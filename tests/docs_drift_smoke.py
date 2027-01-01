#!/usr/bin/env python3
"""Documentation drift gate for BA-013.

Scans key documentation against the implementation, Makefile and test tree:
  * known stale/contradictory wording is rejected;
  * documented Make targets, test files and implementation symbols exist;
  * relative Markdown links resolve;
  * docs/STDLIB.md and anlang/docs/STDLIB.md are byte-identical and the MCP
    standard-library module count matches lib/std;
  * doc-shown examples still run identically on the reference interpreter and
    the LLVM native backend (positive and negative cases);
  * the scanner's own positive/negative/boundary behaviour is self-tested on
    synthetic fixtures.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
MAKEFILE = ROOT / "Makefile"
CI = ROOT / ".github" / "workflows" / "ci.yml"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
CHECK_SYNC = ROOT / "scripts" / "check_sync.py"
DOCS = ROOT / "docs"
STDLIB_DOC = DOCS / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
MCP = ROOT / "mcp" / "anlang_mcp.py"

KEY_DOCS = [
    "docs/FUNCTION_VALUES.md",
    "docs/CONCURRENCY.md",
    "docs/ANL_FORMAT.md",
    "docs/DEBUGGING.md",
    "docs/LLVM_BACKEND.md",
    "docs/DUAL_ABI.md",
    "docs/WINDOWS.md",
    "docs/RAW_MEMORY.md",
    "docs/C_FFI.md",
    "docs/GENERIC_CALLBACKS.md",
    "docs/GENERIC_STRMAP.md",
    "docs/GENERIC_PQ.md",
    "docs/GENERIC_SET.md",
    "docs/GENERIC_MAP.md",
    "docs/GENERIC_CONTAINERS.md",
    "docs/STDLIB_MEM.md",
    "docs/OS_BACKENDS.md",
    "docs/REPRODUCIBLE_BUILDS.md",
]

STALE_PHRASES = {
    "docs/FUNCTION_VALUES.md": [
        "设计冻结，尚未实现",
        "没有语言级函数值",
        "也没有 `(call.fn ...)`",
        "Core 指令和验证规则均尚未实现",
        "以下测试文件路径为计划新增",
        "新增测试入口（实现阶段添加）",
    ],
    "docs/CONCURRENCY.md": [
        "设计冻结，尚未实现",
        "当前代码库没有线程或原子操作支持",
        "没有 `std.sync`/`std.thread`",
        "内建原语、Core 指令和运行时辅助均尚未实现",
        "Makefile 目标：现有 `make sync-test`",
        "38 stdlib modules",
    ],
    "docs/ANL_FORMAT.md": [
        "只支持整数和布尔表达式，浮点运算、位运算仍待补充",
        "阶段 12(f2b2)-4a 仅完成语法/结构检查",
        "阶段 12(f2b2)-4a 不把该指令重写为单态实例符号",
        "调试实例行映射留待 12(e3)",
        "调试实例 DWARF 行映射留待 12(e3)",
    ],
    "docs/DEBUGGING.md": [
        "表达式求值、DAP/VS Code 调试器适配不在当前范围内",
        "DAP/VS Code 调试器适配不在当前范围内",
    ],
    "docs/LLVM_BACKEND.md": [
        "i128/u128 已完整支持",
    ],
    "docs/DUAL_ABI.md": [
        "当前仅 `x86_64-pc-linux-gnu` ELF64；`--anl-shared` 拒绝非 Linux 目标",
    ],
    "docs/WINDOWS.md": [
        "62 stdlib modules",
    ],
    "docs/RAW_MEMORY.md": [
        "设计冻结，尚未实现",
        "检查规则均尚未实现",
        "`std.thread`/`std.sync` 尚未实现前",
    ],
    "docs/C_FFI.md": [
        "Windows `dllexport`/`.dll` 导出仍属于 C-2 阶段，尚未实现",
        "保持跳过且不记录",
        "函数式宏未记录",
        "函数式宏跳过",
    ],
    "docs/GENERIC_CALLBACKS.md": [
        "设计冻结，尚未实现",
        "仍标注“设计冻结，尚未实现”",
        "提案语法，尚未实现",
        "语义与所有权（提案，尚未实现）",
        "示例（提案，尚未实现",
    ],
    "docs/GENERIC_STRMAP.md": [
        "仅设计文档，尚未实现",
        "尚未存在",
    ],
    "docs/GENERIC_PQ.md": [
        "仅设计文档，尚未实现",
        "尚未存在",
    ],
    "docs/GENERIC_SET.md": [
        "仅设计文档，实现 A/B/C 尚未开始",
        "尚未存在",
    ],
    "docs/GENERIC_MAP.md": [
        "尚未存在",
    ],
    "docs/GENERIC_CONTAINERS.md": [
        "尚未存在",
    ],
    "docs/STDLIB_MEM.md": [
        "计划，尚未实现",
        "模块尚未实现",
    ],
    "docs/OS_BACKENDS.md": [
        "计划接口、尚未实现",
    ],
}

DOC_ASSERTIONS = [
    {
        "doc": "docs/FUNCTION_VALUES.md",
        "must_contain": [
            "v1 已实现",
            "make fnvalue-test",
            "tests/fnvalue_smoke.py",
            "tests/consistency.py",
            "fnref",
            "call.fn",
            "unsafe",
        ],
        "paths": [
            "tests/fnvalue_smoke.py",
            "tests/cases/fnvalues_apply.anl",
            "tests/cases/fnvalues_fold.anl",
            "tests/cases/fnvalues_bad_effect.anl",
            "tests/cases/fnvalues_bad_arity.anl",
        ],
        "targets": ["fnvalue-test"],
        "symbols": [
            ("src/text/frontend.c", 'atom_is(head, "fnref")'),
            ("src/validate/check.c", 'atom_is(head, "fnref")'),
            ("src/validate/check.c", 'atom_is(head, "call.indirect")'),
            ("src/eval/eval.c", 'atom_is(head, "fnref")'),
            ("src/eval/eval.c", 'atom_is(head, "call.indirect")'),
            ("src/backend/llvm.c", 'atom_eq(head, "fnref")'),
            ("src/backend/llvm.c", 'atom_eq(head, "call.indirect")'),
        ],
    },
    {
        "doc": "docs/CONCURRENCY.md",
        "must_contain": [
            "v1 已实现",
            "std.sync",
            "std.thread",
            "sync-atomic-test",
            "sync-mutex-test",
            "thread-test",
            "thread-arena-test",
            "thread-exit-test",
            "anl_thread_drain",
            "runtime/anl_sync_runtime.c",
            "runtime/anl_thread_runtime.c",
            "64 stdlib modules",
        ],
        "paths": [
            "runtime/anl_sync_runtime.c",
            "runtime/anl_thread_runtime.c",
            "lib/std/sync.anl",
            "lib/std/thread.anl",
            "tests/sync_atomic_smoke.py",
            "tests/sync_mutex_smoke.py",
            "tests/sync_eval_smoke.py",
            "tests/sync_runtime_smoke.py",
            "tests/thread_eval_smoke.py",
            "tests/thread_smoke.py",
            "tests/thread_string_arena_smoke.py",
            "tests/thread_exit_smoke.py",
            "tests/cases/sync_bad_order.anl",
            "tests/cases/thread_spawn_sync.anl",
        ],
        "targets": [
            "sync-atomic-test",
            "sync-mutex-test",
            "sync-eval-test",
            "sync-runtime-test",
            "sync-prim-test",
            "thread-eval-test",
            "thread-test",
            "thread-arena-test",
            "thread-exit-test",
        ],
        "symbols": [
            ("runtime/anl_sync_runtime.c", "anl_sync_atomic_new_u64"),
            ("runtime/anl_thread_runtime.c", "anl_thread_spawn"),
            ("runtime/anl_thread_runtime.c", "anl_thread_drain"),
            ("src/backend/llvm.c", "@anl_sync_atomic_new_u64"),
            ("src/backend/llvm.c", "@anl_thread_spawn"),
            ("src/backend/llvm.c", "@anl_thread_drain"),
        ],
    },
    {
        "doc": "docs/ANL_FORMAT.md",
        "must_contain": [
            "浮点",
            "位运算",
            "已支持",
            "i128",
            "u128",
            "E_UNSUPPORTED",
            "mutable global declarations are not supported in AnLang 1.x",
        ],
        "paths": [
            "src/text/frontend.c",
            "tests/cases/fnvalues_apply.anl",
        ],
        "targets": [],
        "symbols": [
            ("src/text/frontend.c", 'atom_is(head, "band")'),
            ("src/text/frontend.c", 'atom_is(head, "fadd")'),
            ("src/eval/eval.c", 'atom_is(items[2], "shl")'),
            ("src/backend/llvm.c", 'atom_eq(aop, "add") ? "fadd"'),
        ],
    },
    {
        "doc": "docs/DEBUGGING.md",
        "must_contain": [
            "DAP",
            "VS Code",
            "node editors/vscode/test/dap_smoke.js",
            "supportsSetVariable",
            "supportsDataBreakpoints",
        ],
        "paths": [
            "editors/vscode/dap.js",
            "editors/vscode/test/dap_smoke.js",
            "tests/cases/debug_demo.anl",
        ],
        "targets": ["debug-test"],
        "symbols": [
            ("editors/vscode/dap.js", "class AnlangDebugAdapter"),
            ("editors/vscode/dap.js", "supportsSetVariable: false"),
            ("editors/vscode/package.json", "anlang.debugRun"),
            ("editors/vscode/package.json", "anlang.inspectMemory"),
        ],
    },
    {
        "doc": "docs/LLVM_BACKEND.md",
        "must_contain": [
            "i128",
            "u128",
            "E_UNSUPPORTED",
            "fnref",
            "call.indirect",
            "sync.*",
            "thread.spawn",
            "proven",
            "make llvm-own-region-test",
            "make win-native-test",
        ],
        "paths": [
            "src/backend/llvm.c",
            "tests/llvm_own_region_smoke.py",
            "tests/win_native_smoke.py",
        ],
        "targets": ["llvm-own-region-test", "win-native-test"],
        "symbols": [
            ("src/backend/llvm.c", 'atom_eq(head, "fnref")'),
            ("src/backend/llvm.c", 'atom_eq(head, "call.indirect")'),
            ("src/backend/llvm.c", "anl_sync_atomic_new_u64"),
            ("src/backend/llvm.c", "anl_thread_spawn"),
        ],
    },
    {
        "doc": "docs/DUAL_ABI.md",
        "must_contain": [
            "原生 ABI",
            "Linux ELF64",
            "--anl-shared",
            "make dual-abi-test",
            "make dual-abi-dynamic-test",
            "make native-module-abi-dep-test",
            "make c-abi-test",
            "Windows",
            "macOS",
        ],
        "paths": [
            "src/abi/dual_abi.c",
            "tests/dual_abi_smoke.py",
            "tests/dual_abi_dynamic_smoke.py",
            "tests/native_module_abi_dep_smoke.py",
        ],
        "targets": ["dual-abi-test", "dual-abi-dynamic-test",
                    "native-module-abi-dep-test", "c-abi-test"],
        "symbols": [
            ("src/abi/dual_abi.c", "anl_dual_meta_format"),
            ("src/abi/dual_abi.c", "anl_dual_interface_parse"),
            ("src/abi/dual_abi.c", "anl_dual_abi_symbol"),
            ("src/main.c", "--anl-shared requires the Linux ELF target"),
        ],
    },
    {
        "doc": "docs/WINDOWS.md",
        "must_contain": [
            "make win-native-test",
            "make win-suite-test",
            "make win-iocp-test",
            "make win-packaging-test",
            "tests/win_suite_smoke.py",
            "tests/win_packaging_smoke.py",
            "scripts/win_test_suite.sh",
            "scripts/win_package.py",
            "scripts/win_package.sh",
            "anlang.windows-package/1",
            "Native AnLang ABI",
            "unverified",
            "64 stdlib modules",
        ],
        "paths": [
            "tests/win_native_smoke.py",
            "tests/win_suite_smoke.py",
            "tests/win_packaging_smoke.py",
            "tests/win_native/linux_hello.ll",
            "tests/win_suite/manifest.txt",
            "scripts/win_test_suite.sh",
            "scripts/win_package.py",
            "scripts/win_package.sh",
            "packaging/windows/install.cmd",
            "packaging/windows/uninstall.cmd",
            "packaging/windows/smoke.cmd",
            "Makefile.win",
            "runtime/anl_win32_libc.c",
        ],
        "targets": ["win-native-test", "win-suite-test", "win-iocp-test",
                    "win-packaging-test"],
        "symbols": [
            ("runtime/anl_win32_libc.c", "__acrt_iob_func"),
            ("src/main.c", "cannot execute a Windows-target program"),
            ("src/backend/llvm.c",
             "e-m:w-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-"
             "f80:128-n8:16:32:64-S128"),
        ],
    },
    {
        "doc": "docs/RAW_MEMORY.md",
        "must_contain": [
            "v1 已实现",
            "make rawptr-smoke-test",
            "make rawptr-layout-test",
            "make bytes-raw-test",
            "repr(C)",
        ],
        "paths": [
            "tests/rawptr_smoke.py",
            "tests/rawptr_layout_smoke.py",
            "tests/rawptr_ops_smoke.py",
            "tests/rawptr_eval_smoke.py",
            "tests/rawptr_llvm_smoke.py",
            "tests/bytes_raw_smoke.py",
        ],
        "targets": [
            "rawptr-smoke-test",
            "rawptr-layout-test",
            "rawptr-ops-test",
            "rawptr-eval-test",
            "rawptr-llvm-test",
            "bytes-raw-test",
        ],
        "symbols": [
            ("src/text/frontend.c", '"rawptr"'),
            ("src/eval/eval.c", 'atom_is(head, "ptr.load")'),
            ("src/backend/llvm.c", "ptr.offset"),
        ],
    },
    {
        "doc": "docs/C_FFI.md",
        "must_contain": [
            "--target windows build --shared",
            "PE32+",
            "make win-native-test",
            "对象式整数宏",
            "函数式宏定义可见性",
            "function-like macro 'NAME' is not supported in bindgen constant expressions",
            "differing redefinition of macro",
            "macro expansion depth exceeds limit of 32",
            "条件编译",
            "unterminated conditional directive",
            "conditional directive nesting exceeds limit of 64",
            "unexpected token after conditional directive expression",
            "sizeof(TYPE)",
            "sizeof requires the baseline x86-64 SysV target",
            "unsupported sizeof type form in bindgen",
            "sizeof is not supported in bindgen constant expressions",
            "_Alignof(TYPE)",
            "_Alignof requires the baseline x86-64 SysV target",
            "unsupported _Alignof type form in bindgen",
            "_Alignof is not supported in bindgen constant expressions",
            "alignof(TYPE)",
            "alignof requires the baseline x86-64 SysV target",
            "unsupported alignof type form in bindgen",
            "alignof is not supported in bindgen constant expressions",
            "casts are not supported in bindgen constant expressions",
            "casts require the baseline x86-64 SysV target",
            "casts to non-integer types are not supported in bindgen constant expressions",
            "unknown type '<tag>' in constant expression cast",
            "incomplete enum '<name>' cannot be used in a cast in bindgen",
            "--include-dir",
            "include_dirs",
            "cannot read angle-bracket include",
            "absolute angle-bracket include path",
            "angle-bracket include nesting exceeds limit of 32",
            "empty angle-bracket include path",
            "invalid character in angle-bracket include path",
            "`_Static_assert`",
            "static_assert",
            "static assertion failed in bindgen constant expression",
            "static assertions are only supported at file scope or inside struct/union member lists in bindgen",
            "expected string literal message in static assertion",
            "variadic C functions require the baseline x86-64 SysV target",
            "(variadic true)",
            "variadic callbacks are not supported by bindgen",
            "#error directive in bindgen",
            "#warning",
            "#errors",
            "C11 匿名 `struct`/`union` 成员",
            "匿名成员偏移加内部字段偏移",
            "带标签无声明符",
            "指针声明符 `*` 后的 `restrict`",
            "restrict qualifier is only allowed on pointer types in bindgen",
            "array qualifier 'restrict' is not supported by bindgen",
            "指针 typedef 基位置 `restrict`",
            "参数数组括号内 `restrict`",
        ],
        "paths": [
            "tests/win_native_smoke.py",
            "tests/c_abi_smoke.py",
        ],
        "targets": ["win-native-test", "c-abi-test"],
        "symbols": [
            ("src/main.c", 'strcmp(argv[i], "--shared") == 0'),
            ("src/main.c", "lib<stem>.so, or .dll for --target windows"),
            ("src/ffi/bindgen.c", "%s requires the baseline x86-64 SysV target"),
            ("src/ffi/bindgen.c", "unsupported %s type form in bindgen"),
            ("src/ffi/bindgen.c", "sizeof is not supported"),
            ("src/ffi/bindgen.c", "is not supported in bindgen constant"),
            ("src/ffi/bindgen.c", 'bg_cexpr_tok_is_name(tok, "alignof")'),
            ("src/ffi/bindgen.c", "casts require the baseline x86-64 SysV target"),
            ("src/ffi/bindgen.c", "casts to non-integer types are not supported"),
            ("src/ffi/bindgen.c", "unknown type '%.*s' in constant expression cast"),
            ("src/ffi/bindgen.c", "incomplete enum '%s' cannot be used in a cast"),
            ("src/ffi/bindgen.c", "function-like macro"),
            ("src/ffi/bindgen.c", "function_like"),
            ("include/anlangc/bindgen.h", "Function-like"),
            ("include/anlangc/bindgen.h", "Integer casts"),
            ("include/anlangc/bindgen.h", "_Alignof"),
            ("include/anlangc/bindgen.h", "alignof"),
            ("include/anlangc/bindgen.h", "include_dirs"),
            ("src/main.c", "--include-dir"),
            ("src/main.c", "requires a non-empty value"),
            ("src/ffi/bindgen.c", "cannot read angle-bracket include"),
            ("src/ffi/bindgen.c", "absolute angle-bracket include path"),
            ("src/ffi/bindgen.c", "angle-bracket include nesting exceeds "),
            ("src/ffi/bindgen.c", "include_dir_count"),
            ("src/ffi/bindgen.c",
             "static assertion failed in bindgen constant expression"),
            ("src/ffi/bindgen.c",
             "inside struct/union member lists in bindgen"),
            ("src/ffi/bindgen.c",
             "expected string literal message in static assertion"),
            ("include/anlangc/bindgen.h", "_Static_assert"),
            ("src/ffi/bindgen.c",
             "variadic C functions require the baseline x86-64 SysV target"),
            ("src/ffi/bindgen.c", "(variadic true)"),
            ("include/anlangc/bindgen.h", "(variadic true)"),
            ("src/ffi/bindgen.c", "#error directive in bindgen"),
            ("include/anlangc/bindgen.h", "#error directive in bindgen"),
            ("include/anlangc/bindgen.h", "#warning"),
            ("include/anlangc/bindgen.h", "C11 anonymous struct/union members"),
            ("src/ffi/bindgen.c", "bg_type_is_anonymous_aggregate"),
            ("src/ffi/bindgen.c",
             "restrict qualifier is only allowed on pointer types in bindgen"),
            ("src/ffi/bindgen.c",
             'bg_tok_is(&p->tok, "restrict")'),
            ("src/ffi/bindgen.c",
             'bg_tok_is(t, "restrict")'),
            ("include/anlangc/bindgen.h", "function-parameter array"),
            ("src/ffi/bindgen.c",
             'bg_cexpr_tok_is_name(&ctx->tok, "restrict")'),
            ("include/anlangc/bindgen.h",
             "restrict qualifier is only allowed on pointer types in bindgen"),
            ("src/ffi/ffi.c", "ffi_resolve_aggregate_layout"),
            ("src/ffi/ffi.c", "anl_ffi_type_desc_has_explicit_layout"),
        ],
    },
    {
        "doc": "docs/GENERIC_CALLBACKS.md",
        "must_contain": [
            "v1 已实现",
            "make generics-callbacks-syntax-test",
            "make generics-borrow-test",
            "std.gvec",
        ],
        "paths": [
            "tests/generics_callbacks_syntax.py",
            "tests/generics_callbacks_interp.py",
            "tests/generics_callbacks_backend.py",
            "tests/generics_borrow_smoke.py",
            "tests/generics_borrow_alias_smoke.py",
            "lib/std/gvec.anl",
        ],
        "targets": [
            "generics-callbacks-syntax-test",
            "generics-borrow-test",
        ],
        "symbols": [
            ("src/backend/llvm.c", 'atom_eq(head, "call.indirect")'),
            ("src/validate/check.c", 'atom_is(head, "fnref")'),
        ],
    },
    {
        "doc": "docs/GENERIC_STRMAP.md",
        "must_contain": ["v1 已实现", "make gstrmap-test", "std.gstrmap"],
        "paths": ["lib/std/gstrmap.anl", "tests/gstrmap_smoke.py"],
        "targets": ["gstrmap-test"],
        "symbols": [("lib/std/gstrmap.anl", "(module std.gstrmap)")],
    },
    {
        "doc": "docs/GENERIC_PQ.md",
        "must_contain": ["v1 已实现", "make gpq-test", "std.gpq"],
        "paths": ["lib/std/gpq.anl", "tests/gpq_smoke.py"],
        "targets": ["gpq-test"],
        "symbols": [("lib/std/gpq.anl", "(module std.gpq)")],
    },
    {
        "doc": "docs/GENERIC_SET.md",
        "must_contain": ["v1 已实现", "make gset-test", "std.gset"],
        "paths": ["lib/std/gset.anl", "tests/gset_smoke.py"],
        "targets": ["gset-test"],
        "symbols": [("lib/std/gset.anl", "(module std.gset)")],
    },
    {
        "doc": "docs/GENERIC_MAP.md",
        "must_contain": ["实现 A/B/C 已完成", "make gmap-test", "std.gmap"],
        "paths": ["lib/std/gmap.anl", "tests/gmap_smoke.py"],
        "targets": ["gmap-test"],
        "symbols": [("lib/std/gmap.anl", "(module std.gmap)")],
    },
    {
        "doc": "docs/GENERIC_CONTAINERS.md",
        "must_contain": ["make gdeque-test", "std.gdeque", "已落地"],
        "paths": ["lib/std/gdeque.anl", "tests/gdeque_smoke.py"],
        "targets": ["gdeque-test"],
        "symbols": [("lib/std/gdeque.anl", "(module std.gdeque)")],
    },
    {
        "doc": "docs/STDLIB_MEM.md",
        "must_contain": ["make mem-arena-test", "make mem-handles-test", "std.mem"],
        "paths": ["lib/std/mem.anl", "tests/mem_arena_smoke.py",
                  "tests/mem_handles_smoke.py"],
        "targets": ["mem-arena-test", "mem-handles-test", "mem-test"],
        "symbols": [("lib/std/mem.anl", "(module std.mem)")],
    },
    {
        "doc": "docs/OS_BACKENDS.md",
        "must_contain": [
            "make kqueue-compile-guard",
            "make io-uring-test",
            "make win-iocp-test",
            "runtime/anl_os_runtime.c",
        ],
        "paths": [
            "runtime/anl_os_runtime.c",
            "runtime/anl_async_runtime.c",
            "tests/io_uring_smoke.py",
            "tests/kqueue_stub_smoke.py",
            "tests/iocp_stub_smoke.py",
        ],
        "targets": ["kqueue-compile-guard", "io-uring-test", "win-iocp-test"],
        "symbols": [
            ("src/backend/llvm.c", "sync.atomic_new_u64"),
        ],
    },
]


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def read_text(path):
    return Path(path).read_text(encoding="utf-8", errors="replace")


def parse_make_targets(makefile_text):
    return set(re.findall(r"^([A-Za-z0-9_.-]+):", makefile_text, re.M))


MAKE_REF_BASE = {
    "test", "all", "clean", "sanitize", "bench", "bench-update",
    "bench-mstr", "kqueue-compile-guard",
}


def extract_make_target_refs(text):
    """Return command-like `make TARGET` references from a document."""
    refs = []
    for m in re.finditer(r"\bmake(?:\s+-[A-Za-z0-9_=./-]+)*\s+([a-z][a-z0-9-]*)",
                         text):
        token = m.group(1)
        if token in MAKE_REF_BASE or token.endswith("-test"):
            refs.append(token)
    return sorted(set(refs))


def strip_code_blocks(text):
    lines = []
    in_fence = False
    fence = ""
    for line in text.splitlines():
        stripped = line.lstrip()
        if not in_fence and (stripped.startswith("```") or
                             stripped.startswith("~~~")):
            in_fence = True
            fence = stripped[:3]
            lines.append("")
            continue
        if in_fence:
            if stripped.startswith(fence):
                in_fence = False
                fence = ""
            lines.append("")
            continue
        lines.append(re.sub(r"`[^`\n]*`", "", line))
    return "\n".join(lines)


def find_broken_links(md_files):
    broken = []
    for md in md_files:
        md = Path(md)
        text = strip_code_blocks(read_text(md))
        targets = re.findall(r"\]\(([^)]+)\)", text)
        for raw in targets:
            target = raw.strip()
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1].strip()
            if not target:
                continue
            if target.startswith(("http://", "https://", "mailto:",
                                  "tel:", "data:", "//")):
                continue
            if target.startswith("#"):
                continue
            # Drop an optional Markdown title and fragment.
            target = target.split("#", 1)[0].strip()
            if not target:
                continue
            if not target.startswith("../"):
                target = target.split(None, 1)[0]
            candidate = (md.parent / target).resolve()
            if not candidate.exists():
                broken.append((str(md), raw.strip()))
    return broken


def relative_doc_files(root):
    root = Path(root)
    files = []
    files.extend(sorted(root.glob("*.md")))
    files.extend(sorted((root / "docs").glob("*.md")))
    files.extend(sorted((root / "editors" / "vscode").glob("*.md")))
    return files


def stdlib_sync_errors(root):
    root = Path(root)
    errors = []
    repo_doc = root / "docs" / "STDLIB.md"
    sub_doc = root / "anlang" / "docs" / "STDLIB.md"
    if not repo_doc.is_file():
        return [f"missing {repo_doc}"]
    if not sub_doc.is_file():
        return [f"missing {sub_doc}"]
    if repo_doc.read_bytes() != sub_doc.read_bytes():
        errors.append("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    text = read_text(repo_doc)
    mods = []
    for f in sorted((root / "lib" / "std").glob("*.anl")):
        m = re.search(r"\(module\s+([^\s\)]+)", read_text(f))
        if m:
            mods.append(m.group(1))
            if m.group(1) not in text:
                errors.append(f"stdlib module missing from STDLIB.md: {m.group(1)}")
    mcp_path = root / "mcp" / "anlang_mcp.py"
    if mcp_path.is_file():
        mcp_text = read_text(mcp_path)
        m = re.search(r"List\s+(\d+)\s+standard library modules", mcp_text)
        if not m:
            errors.append("MCP anlang_stdlib description missing module count")
        elif int(m.group(1)) != len(mods):
            errors.append(
                f"MCP stdlib module count {m.group(1)} != actual {len(mods)}")
    return errors


def stale_phrase_errors(root, stale_map=STALE_PHRASES, docs=KEY_DOCS):
    root = Path(root)
    errors = []
    for rel in docs:
        path = root / rel
        if not path.is_file():
            errors.append(f"key doc missing: {rel}")
            continue
        text = read_text(path)
        for phrase in stale_map.get(rel, []):
            if phrase in text:
                errors.append(f"stale phrase in {rel}: {phrase!r}")
    return errors


def assertion_errors(root, assertions=DOC_ASSERTIONS, makefile_targets=None):
    root = Path(root)
    errors = []
    if makefile_targets is None:
        makefile_targets = parse_make_targets(read_text(root / "Makefile"))
    for spec in assertions:
        rel = spec["doc"]
        path = root / rel
        if not path.is_file():
            errors.append(f"assertion doc missing: {rel}")
            continue
        text = read_text(path)
        for needle in spec.get("must_contain", []):
            if needle not in text:
                errors.append(f"{rel}: missing assertion text {needle!r}")
        for p in spec.get("paths", []):
            if not (root / p).exists():
                errors.append(f"{rel}: referenced path missing: {p}")
        for target in spec.get("targets", []):
            if target not in makefile_targets:
                errors.append(f"{rel}: Makefile target missing: {target}")
        for sym_path, needle in spec.get("symbols", []):
            sp = root / sym_path
            if not sp.is_file():
                errors.append(f"{rel}: symbol source missing: {sym_path}")
            elif needle not in read_text(sp):
                errors.append(
                    f"{rel}: implementation symbol missing in {sym_path}: {needle!r}")
    return errors


def make_ref_errors(root):
    root = Path(root)
    targets = parse_make_targets(read_text(root / "Makefile"))
    errors = []
    for rel in KEY_DOCS:
        path = root / rel
        if not path.is_file():
            continue
        for target in extract_make_target_refs(read_text(path)):
            if target not in targets:
                errors.append(f"{rel}: referenced make target missing: {target}")
    return errors


def gate_wiring_errors(root):
    root = Path(root)
    errors = []
    make_text = read_text(root / "Makefile")
    if not re.search(r"^docs-drift-test\s*:", make_text, re.M):
        errors.append("Makefile target docs-drift-test missing")
    if "tests/docs_drift_smoke.py" not in make_text:
        errors.append("Makefile docs-drift-test does not run tests/docs_drift_smoke.py")
    ai_text = read_text(root / "docs" / "AI_TOOLING.md")
    for needle in ("docs-drift-test", "tests/docs_drift_smoke.py"):
        if needle not in ai_text:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    if "docs-drift-test" not in read_text(root / "scripts" / "check_sync.py"):
        errors.append("scripts/check_sync.py missing docs-drift-test expectation")
    if "docs-drift-test" not in read_text(root / ".github" / "workflows" / "ci.yml"):
        errors.append("CI workflow missing docs-drift-test step")
    if not (root / "tests" / "docs_drift_smoke.py").is_file():
        errors.append("tests/docs_drift_smoke.py missing")
    if not re.search(r"^import-limits-test\s*:", make_text, re.M):
        errors.append("Makefile target import-limits-test missing")
    if "tests/import_limits_smoke.py" not in make_text:
        errors.append("Makefile import-limits-test does not run tests/import_limits_smoke.py")
    for needle in ("import-limits-test", "tests/import_limits_smoke.py",
                   "IMPORT_LIMITS_OK"):
        if needle not in ai_text:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    if "import-limits-test" not in read_text(root / "scripts" / "check_sync.py"):
        errors.append("scripts/check_sync.py missing import-limits-test expectation")
    if "make import-limits-test" not in read_text(root / ".github" / "workflows" / "ci.yml"):
        errors.append("CI workflow missing import-limits-test step")
    if not (root / "tests" / "import_limits_smoke.py").is_file():
        errors.append("tests/import_limits_smoke.py missing")
    if not re.search(r"^closures-bench-test\s*:", make_text, re.M):
        errors.append("Makefile target closures-bench-test missing")
    if "tests/closure_bench_smoke.py" not in make_text:
        errors.append("Makefile closures-bench-test does not run tests/closure_bench_smoke.py")
    for needle in ("closures-bench-test", "tests/closure_bench_smoke.py",
                   "CLOSURES_BENCH_OK"):
        if needle not in ai_text:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    if "closures-bench-test" not in read_text(root / "scripts" / "check_sync.py"):
        errors.append("scripts/check_sync.py missing closures-bench-test expectation")
    if "make closures-bench-test" not in read_text(root / ".github" / "workflows" / "ci.yml"):
        errors.append("CI workflow missing make closures-bench-test step")
    if not (root / "tests" / "closure_bench_smoke.py").is_file():
        errors.append("tests/closure_bench_smoke.py missing")
    if not re.search(r"^closures-borrow-mut-nested-test\s*:", make_text, re.M):
        errors.append("Makefile target closures-borrow-mut-nested-test missing")
    if "tests/closures_borrow_mut_nested_smoke.py" not in make_text:
        errors.append("Makefile closures-borrow-mut-nested-test does not run "
                      "tests/closures_borrow_mut_nested_smoke.py")
    for needle in ("closures-borrow-mut-nested-test",
                   "tests/closures_borrow_mut_nested_smoke.py",
                   "CLOSURES_BORROW_MUT_NESTED_OK"):
        if needle not in ai_text:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    if "closures-borrow-mut-nested-test" not in read_text(root / "scripts" / "check_sync.py"):
        errors.append("scripts/check_sync.py missing closures-borrow-mut-nested-test expectation")
    if "make closures-borrow-mut-nested-test" not in read_text(root / ".github" / "workflows" / "ci.yml"):
        errors.append("CI workflow missing make closures-borrow-mut-nested-test step")
    if not (root / "tests" / "closures_borrow_mut_nested_smoke.py").is_file():
        errors.append("tests/closures_borrow_mut_nested_smoke.py missing")
    if not re.search(r"^closures-borrow-mut-aggregate-test\s*:", make_text, re.M):
        errors.append("Makefile target closures-borrow-mut-aggregate-test missing")
    if "tests/closures_borrow_mut_aggregate_smoke.py" not in make_text:
        errors.append("Makefile closures-borrow-mut-aggregate-test does not run "
                      "tests/closures_borrow_mut_aggregate_smoke.py")
    for needle in ("closures-borrow-mut-aggregate-test",
                   "tests/closures_borrow_mut_aggregate_smoke.py",
                   "CLOSURES_BORROW_MUT_AGGREGATE_OK"):
        if needle not in ai_text:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    if "closures-borrow-mut-aggregate-test" not in read_text(root / "scripts" / "check_sync.py"):
        errors.append("scripts/check_sync.py missing closures-borrow-mut-aggregate-test expectation")
    if "make closures-borrow-mut-aggregate-test" not in read_text(root / ".github" / "workflows" / "ci.yml"):
        errors.append("CI workflow missing make closures-borrow-mut-aggregate-test step")
    if not (root / "tests" / "closures_borrow_mut_aggregate_smoke.py").is_file():
        errors.append("tests/closures_borrow_mut_aggregate_smoke.py missing")
    if not re.search(r"^closures-borrow-mut-inner-test\s*:", make_text, re.M):
        errors.append("Makefile target closures-borrow-mut-inner-test missing")
    if "tests/closures_borrow_mut_inner_smoke.py" not in make_text:
        errors.append("Makefile closures-borrow-mut-inner-test does not run "
                      "tests/closures_borrow_mut_inner_smoke.py")
    for needle in ("closures-borrow-mut-inner-test",
                   "tests/closures_borrow_mut_inner_smoke.py",
                   "CLOSURES_BORROW_MUT_INNER_OK"):
        if needle not in ai_text:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    if "closures-borrow-mut-inner-test" not in read_text(root / "scripts" / "check_sync.py"):
        errors.append("scripts/check_sync.py missing closures-borrow-mut-inner-test expectation")
    if "make closures-borrow-mut-inner-test" not in read_text(root / ".github" / "workflows" / "ci.yml"):
        errors.append("CI workflow missing make closures-borrow-mut-inner-test step")
    if not (root / "tests" / "closures_borrow_mut_inner_smoke.py").is_file():
        errors.append("tests/closures_borrow_mut_inner_smoke.py missing")
    if not re.search(r"^closures-borrow-mut-outer-agg-test\s*:", make_text, re.M):
        errors.append("Makefile target closures-borrow-mut-outer-agg-test missing")
    if "tests/closures_borrow_mut_outer_agg_smoke.py" not in make_text:
        errors.append("Makefile closures-borrow-mut-outer-agg-test does not run "
                      "tests/closures_borrow_mut_outer_agg_smoke.py")
    for needle in ("closures-borrow-mut-outer-agg-test",
                   "tests/closures_borrow_mut_outer_agg_smoke.py",
                   "CLOSURES_BORROW_MUT_OUTER_AGG_OK"):
        if needle not in ai_text:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    if "closures-borrow-mut-outer-agg-test" not in read_text(root / "scripts" / "check_sync.py"):
        errors.append("scripts/check_sync.py missing closures-borrow-mut-outer-agg-test expectation")
    if "make closures-borrow-mut-outer-agg-test" not in read_text(root / ".github" / "workflows" / "ci.yml"):
        errors.append("CI workflow missing make closures-borrow-mut-outer-agg-test step")
    if not (root / "tests" / "closures_borrow_mut_outer_agg_smoke.py").is_file():
        errors.append("tests/closures_borrow_mut_outer_agg_smoke.py missing")
    if not re.search(r"^closures-borrow-mut-handle-test\s*:", make_text, re.M):
        errors.append("Makefile target closures-borrow-mut-handle-test missing")
    if "tests/closures_borrow_mut_handle_smoke.py" not in make_text:
        errors.append("Makefile closures-borrow-mut-handle-test does not run "
                      "tests/closures_borrow_mut_handle_smoke.py")
    for needle in ("closures-borrow-mut-handle-test",
                   "tests/closures_borrow_mut_handle_smoke.py",
                   "CLOSURES_BORROW_MUT_HANDLE_OK"):
        if needle not in ai_text:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    if "closures-borrow-mut-handle-test" not in read_text(root / "scripts" / "check_sync.py"):
        errors.append("scripts/check_sync.py missing closures-borrow-mut-handle-test expectation")
    if "make closures-borrow-mut-handle-test" not in read_text(root / ".github" / "workflows" / "ci.yml"):
        errors.append("CI workflow missing make closures-borrow-mut-handle-test step")
    if not (root / "tests" / "closures_borrow_mut_handle_smoke.py").is_file():
        errors.append("tests/closures_borrow_mut_handle_smoke.py missing")
    if not re.search(r"^closures-borrow-mut-agg-arg-test\s*:", make_text, re.M):
        errors.append("Makefile target closures-borrow-mut-agg-arg-test missing")
    if "tests/closures_borrow_mut_agg_arg_smoke.py" not in make_text:
        errors.append("Makefile closures-borrow-mut-agg-arg-test does not run "
                      "tests/closures_borrow_mut_agg_arg_smoke.py")
    for needle in ("closures-borrow-mut-agg-arg-test",
                   "tests/closures_borrow_mut_agg_arg_smoke.py",
                   "CLOSURES_BORROW_MUT_AGG_ARG_OK"):
        if needle not in ai_text:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    if "closures-borrow-mut-agg-arg-test" not in read_text(root / "scripts" / "check_sync.py"):
        errors.append("scripts/check_sync.py missing closures-borrow-mut-agg-arg-test expectation")
    if "make closures-borrow-mut-agg-arg-test" not in read_text(root / ".github" / "workflows" / "ci.yml"):
        errors.append("CI workflow missing make closures-borrow-mut-agg-arg-test step")
    if not (root / "tests" / "closures_borrow_mut_agg_arg_smoke.py").is_file():
        errors.append("tests/closures_borrow_mut_agg_arg_smoke.py missing")
    if not re.search(r"^closures-borrow-mut-match-test\s*:", make_text, re.M):
        errors.append("Makefile target closures-borrow-mut-match-test missing")
    if "tests/closures_borrow_mut_match_smoke.py" not in make_text:
        errors.append("Makefile closures-borrow-mut-match-test does not run "
                      "tests/closures_borrow_mut_match_smoke.py")
    for needle in ("closures-borrow-mut-match-test",
                   "tests/closures_borrow_mut_match_smoke.py",
                   "CLOSURES_BORROW_MUT_MATCH_OK"):
        if needle not in ai_text:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    if "closures-borrow-mut-match-test" not in read_text(root / "scripts" / "check_sync.py"):
        errors.append("scripts/check_sync.py missing closures-borrow-mut-match-test expectation")
    if "make closures-borrow-mut-match-test" not in read_text(root / ".github" / "workflows" / "ci.yml"):
        errors.append("CI workflow missing make closures-borrow-mut-match-test step")
    if not (root / "tests" / "closures_borrow_mut_match_smoke.py").is_file():
        errors.append("tests/closures_borrow_mut_match_smoke.py missing")
    return errors


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE"):
        env.pop(key, None)
    return env


def run_cmd(cmd, cwd=None, env=None):
    return subprocess.run([str(x) for x in cmd], cwd=str(cwd) if cwd else None,
                          env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)


def extract_section_code(doc_path, heading):
    text = read_text(doc_path)
    idx = text.find(heading)
    if idx < 0:
        fail(f"heading not found in {doc_path}", heading)
    m = re.search(r"```(?:text|anl)?\r?\n(.*?)```", text[idx:], re.S)
    if not m:
        fail(f"code block not found after {heading} in {doc_path}")
    return m.group(1)


OPS_DOC_SNIPPET = '''(anl 1
  (module docs_drift.ops)
  (fn main (params) (ret u32) (effects io)
    (let bits (band (const u32 13) (const u32 6)))
    (let shifted (shl (const u32 1) (const u32 3)))
    (let fused (fadd (const f64 1.5) (const f64 2.25)))
    (println bits)
    (println shifted)
    (println (lt fused (const f64 4.0)))
    (return (const u32 0))))
'''

CONC_DOC_SNIPPET = '''(anl 1
  (module docs_drift.conc)
  (fn worker (params (arg u64)) (ret u64) (effects task)
    (let h (cast wrap i64 arg))
    (let old (sync.atomic_add_u64 h (const u64 1) (const u32 4)))
    (return (const u64 0)))
  (fn main (params) (ret u32) (effects io alloc task)
    (let a (sync.atomic_new_u64 (const u64 0)))
    (let t (thread.spawn (fnref worker) (cast wrap u64 a)))
    (let r (thread.join t))
    (let total (sync.atomic_load_u64 a (const u32 4)))
    (let freed (sync.atomic_free a))
    (println total)
    (println freed)
    (return (const u32 0))))
'''


def check_dual_backend(label, source, expected_stdout, expected_ret, tmp):
    src = tmp / (re.sub(r"[^A-Za-z0-9_]+", "_", label) + ".anl")
    src.write_text(source)
    env = clean_env()
    ri = run_cmd([ANLANG, "run", src], cwd=ROOT, env=env)
    expected_interp = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != 0 or ri.stdout != expected_interp or ri.stderr:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode} stdout={ri.stdout!r} "
             f"expected={expected_interp!r} stderr={ri.stderr!r}")
    exe = tmp / re.sub(r"[^A-Za-z0-9_]+", "_", label)
    rb = run_cmd([ANLANG, "build", src, "-o", exe], cwd=ROOT, env=env)
    if rb.returncode != 0:
        fail(f"{label}: native build failed",
             rb.stdout.decode("utf-8", "replace"),
             rb.stderr.decode("utf-8", "replace"))
    rn = run_cmd([exe], cwd=ROOT, env=env)
    if rn.returncode != expected_ret or rn.stdout != expected_stdout or rn.stderr:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode} stdout={rn.stdout!r} "
             f"expected_ret={expected_ret} stderr={rn.stderr!r}")


def runtime_checks():
    if not ANLANG.exists():
        fail("anlangc missing; run make first")
    tmp = Path(tempfile.mkdtemp(prefix="anl-docs-drift-"))
    count = 0
    try:
        # Positive: extract the complete example from FUNCTION_VALUES.md and
        # verify its documented return value on both backends.
        doc_example = extract_section_code(
            DOCS / "FUNCTION_VALUES.md", "### 3.4 完整示例")
        check_dual_backend("FUNCTION_VALUES example", doc_example, b"", 20, tmp)
        count += 1
        # Positive: float/bit wording now matches implementation on both backends.
        check_dual_backend("ANL_FORMAT float/bit", OPS_DOC_SNIPPET,
                           b"4\n8\ntrue\n", 0, tmp)
        count += 1
        # Positive: concurrency wording matches interpreter/native behavior.
        check_dual_backend("CONCURRENCY atomic/thread", CONC_DOC_SNIPPET,
                           b"1\ntrue\n", 0, tmp)
        count += 1
        # Negative: documented diagnostics fail on interpreter and native paths.
        env = clean_env()
        negatives = [
            ("tests/cases/fnvalues_bad_effect.anl", "E_EFFECT_MISMATCH"),
            ("tests/cases/sync_bad_order.anl", "E_TYPE_INVALID"),
        ]
        for rel, code in negatives:
            for subcmd in ("run", "build"):
                args = [ANLANG, subcmd, ROOT / rel]
                if subcmd == "build":
                    args += ["-o", tmp / (Path(rel).stem + "-bad")]
                r = run_cmd(args, cwd=ROOT, env=env)
                text = (r.stdout + r.stderr).decode("utf-8", "replace")
                if r.returncode == 0 or code not in text:
                    fail(f"negative doc fixture {rel} via {subcmd}",
                         f"rc={r.returncode}", text)
            count += 1
        # Boundary: document-runnable concurrency fixture still matches both
        # backends (the doc points at it for spawn/join behavior). Run it in
        # place so its relative import resolves.
        fixture = ROOT / "tests" / "cases" / "thread_spawn_sync.anl"
        ri = run_cmd([ANLANG, "run", fixture], cwd=ROOT, env=env)
        if (ri.returncode != 0 or ri.stdout != b"2000\n0\n" or ri.stderr):
            fail("thread_spawn_sync fixture: interpreter mismatch",
                 f"rc={ri.returncode} stdout={ri.stdout!r} stderr={ri.stderr!r}")
        exe = tmp / "thread_spawn_sync"
        rb = run_cmd([ANLANG, "build", fixture, "-o", exe], cwd=ROOT, env=env)
        if rb.returncode != 0:
            fail("thread_spawn_sync fixture: native build failed",
                 rb.stderr.decode("utf-8", "replace"))
        rn = run_cmd([exe], cwd=ROOT, env=env)
        if (rn.returncode != 0 or rn.stdout != b"2000\n" or rn.stderr):
            fail("thread_spawn_sync fixture: native mismatch",
                 f"rc={rn.returncode} stdout={rn.stdout!r} stderr={rn.stderr!r}")
        count += 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return count


def self_tests():
    """Positive/negative/boundary checks of this gate's own scanners."""
    checks = 0
    tmp = Path(tempfile.mkdtemp(prefix="anl-docs-drift-self-"))
    try:
        # Link checker: valid relative links, fragment/external/mail and code
        # samples are accepted; missing relative links are rejected.
        docs = tmp / "docs"
        docs.mkdir(parents=True)
        (tmp / "README.md").write_text("# Root\n")
        (docs / "real.md").write_text("# Real\n")
        good = docs / "good.md"
        good.write_text(
            "[local](real.md)\n"
            "[local-frag](real.md#section)\n"
            "[frag](#here)\n"
            "[root](../README.md)\n"
            "[title](real.md \"title\")\n"
            "[external](https://example.com/x)\n"
            "[mail](mailto:nobody@example.com)\n"
            "`[inline](missing-inline.md)`\n"
            "```text\n[fenced](missing-fenced.md)\n```\n")
        if find_broken_links([good]):
            fail("self-test: valid links rejected", find_broken_links([good]))
        bad = docs / "bad.md"
        bad.write_text("[broken](missing.md)\n"
                       "[broken-frag](missing.md#x)\n")
        broken = find_broken_links([bad])
        if len(broken) != 2:
            fail("self-test: broken links not detected", broken)
        checks += 1

        # Stale-phrase checker: exact forbidden wording is rejected; clean
        # docs and phrase-free text pass.
        sroot = tmp / "stale"
        (sroot / "docs").mkdir(parents=True)
        (sroot / "docs" / "clean.md").write_text("v1 已实现\n")
        if stale_phrase_errors(sroot, {"docs/clean.md": ["设计冻结，尚未实现"]},
                               ["docs/clean.md"]):
            fail("self-test: clean doc flagged stale")
        (sroot / "docs" / "stale.md").write_text("设计冻结，尚未实现\n")
        if not stale_phrase_errors(sroot, {"docs/stale.md": ["设计冻结，尚未实现"]},
                                   ["docs/stale.md"]):
            fail("self-test: stale phrase not detected")
        checks += 1

        # STDLIB sync checker: identical copies + matching MCP count pass;
        # differing copies and count mismatch fail.
        lroot = tmp / "stdlib"
        (lroot / "docs").mkdir(parents=True)
        (lroot / "anlang" / "docs").mkdir(parents=True)
        (lroot / "lib" / "std").mkdir(parents=True)
        (lroot / "mcp").mkdir(parents=True)
        (lroot / "lib" / "std" / "a.anl").write_text(
            "(anl 1 (module std.a))\n")
        (lroot / "docs" / "STDLIB.md").write_text("# std\na std.a\n")
        (lroot / "anlang" / "docs" / "STDLIB.md").write_text("# std\na std.a\n")
        (lroot / "mcp" / "anlang_mcp.py").write_text(
            '"List 1 standard library modules"\n')
        if stdlib_sync_errors(lroot):
            fail("self-test: valid stdlib sync rejected", stdlib_sync_errors(lroot))
        (lroot / "anlang" / "docs" / "STDLIB.md").write_text("different\n")
        if not any("differ" in e for e in stdlib_sync_errors(lroot)):
            fail("self-test: STDLIB byte mismatch not detected")
        (lroot / "anlang" / "docs" / "STDLIB.md").write_text("# std\na std.a\n")
        (lroot / "mcp" / "anlang_mcp.py").write_text(
            '"List 2 standard library modules"\n')
        if not any("count 2" in e for e in stdlib_sync_errors(lroot)):
            fail("self-test: MCP count mismatch not detected")
        checks += 1

        # Assertion checker: missing target/path/symbol/text all detected.
        aroot = tmp / "assert"
        (aroot / "src").mkdir(parents=True)
        (aroot / "tests").mkdir(parents=True)
        (aroot / "docs").mkdir(parents=True)
        (aroot / "Makefile").write_text("foo-test:\n\t@true\n")
        (aroot / "src" / "impl.c").write_text(
            'int f(void) { return atom_eq(x, "sym"); }\n')
        (aroot / "tests" / "t.py").write_text("print('ok')\n")
        (aroot / "docs" / "d.md").write_text(
            "make foo-test refers to tests/t.py and sym\n")
        spec = [{
            "doc": "docs/d.md",
            "must_contain": ["make foo-test", "sym"],
            "paths": ["tests/t.py"],
            "targets": ["foo-test"],
            "symbols": [("src/impl.c", '"sym"')],
        }]
        if assertion_errors(aroot, spec):
            fail("self-test: valid assertion rejected",
                 assertion_errors(aroot, spec))
        bad_spec = [{
            "doc": "docs/d.md",
            "must_contain": ["absent-text"],
            "paths": ["tests/missing.py"],
            "targets": ["missing-test"],
            "symbols": [("src/impl.c", "absent-symbol")],
        }]
        errs = assertion_errors(aroot, bad_spec)
        if len(errs) < 4:
            fail("self-test: missing assertions not all detected", errs)
        checks += 1

        # Make-reference checker: unknown *-test targets fail; prose/flags ignored.
        mroot = tmp / "makeref"
        (mroot / "docs").mkdir(parents=True)
        (mroot / "Makefile").write_text("test:\n\t@true\ngood-test:\n\t@true\n")
        doc = mroot / "docs" / "FUNCTION_VALUES.md"
        doc.write_text("`make good-test`; make -j4; make sure; make bogus-test\n")
        refs = extract_make_target_refs(read_text(doc))
        if refs != ["bogus-test", "good-test"]:
            fail("self-test: make ref extraction wrong", refs)
        checks += 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return checks


def main():
    if not MAKEFILE.is_file():
        fail("Makefile missing")
    makefile_text = read_text(MAKEFILE)
    targets = parse_make_targets(makefile_text)

    errors = []
    errors.extend(stale_phrase_errors(ROOT))
    errors.extend(assertion_errors(ROOT, DOC_ASSERTIONS, targets))
    errors.extend(make_ref_errors(ROOT))
    errors.extend(stdlib_sync_errors(ROOT))
    errors.extend(gate_wiring_errors(ROOT))
    link_files = relative_doc_files(ROOT)
    broken = find_broken_links(link_files)
    for md, target in broken:
        errors.append(f"broken relative link in {md}: {target}")
    if errors:
        fail("documentation drift checks failed", *errors)

    self_count = self_tests()
    runtime_count = runtime_checks()
    print(
        f"docs drift smoke ok: {len(KEY_DOCS)} key docs, "
        f"{len(link_files)} linked markdown files, "
        f"{len(DOC_ASSERTIONS)} doc assertions, "
        f"{len(targets)} Makefile targets, "
        f"{self_count} scanner self-test groups, "
        f"{runtime_count} dual-backend doc checks")


if __name__ == "__main__":
    main()
