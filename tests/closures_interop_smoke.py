#!/usr/bin/env python3
"""S4-a closure interop rejection contract and audit gate.

Covers:
- generic templates/functions and generic type actual arguments containing
  closure types/expressions reject with stable `E_UNSUPPORTED`/`E_TRAIT_BOUND`
  diagnostics in `.anl`, `.anlir` and imports;
- coroutine slots/bodies and `thread.spawn` reject captured closures with
  stable `E_UNSUPPORTED`/`E_TYPE_MISMATCH` diagnostics;
- FFI/extern boundaries (`.anlbind`, typed `lib.symbol`, `call.fnptr`,
  `(export c)`, C ABI `--shared`/`--static`, native `.anl.so`, public
  `.anh`/`anhi`/imported `.anh`, malformed `(closures ...)` interface sections
  and `.anlir` sections) reject closures/segments with no artifacts;
- cross-module closure internals still import and run on both backends with
  ASan/LSan, `.anh`/`anhi`/summary hide internal lift symbols and closure
  tokens, and internal closure body edits invalidate build caches while
  keeping `.anh` bytes stable and `closures_codegen` unemitted (1.0 reserved);
- S4-b cache fingerprint audit: closure signature/capture-mode/borrow/borrow-mut/
  unsafe/layout edits invalidate `.anlcache` and preserve `.anh` bytes; imported
  module closure edits invalidate dependent builds; concrete module-internal
  generic instances with closure type arguments emit distinct `.anlinstcache`
  keys when capture mode/type, safety or signature changes; public interface and
  generic-template rejection paths run before stale cache reuse;
- docs/CLOSURES.md, CORE_IR.md, ANL_FORMAT.md, LANGUAGE_COMPLETION.md,
  AI_TOOLING.md, Makefile, CI, check_sync, CHANGELOG and skills stay synced.
Prints CLOSURES_INTEROP_OK and `closures interop smoke ok` on success.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ABI = ROOT / "tests" / "ffi" / "x86_64-linux.anlabi"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-interop-", dir="/tmp"))
NEG = 0
CORE_NEG = 0
CMD_COUNT = 0
DOC = 0
POS = 0


def fail(label, *details):
    print("FAIL:", label)
    for d in details:
        if isinstance(d, bytes):
            d = d.decode("utf-8", "replace")
        print(d)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE", "ANLANG_CLANG",
                "ANLANG_MINGW_GCC", "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD",
                "LD_LIBRARY_PATH", "ASAN_OPTIONS", "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    env["TMPDIR"] = str(TMP / "tmp")
    env["XDG_CACHE_HOME"] = str(TMP / "xdg")
    (TMP / "tmp").mkdir(exist_ok=True)
    (TMP / "xdg").mkdir(exist_ok=True)
    return env


def asan_env():
    env = clean_env()
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    return env


def run(args, cwd=ROOT, timeout=180, env=None):
    return subprocess.run([str(a) for a in args], cwd=str(cwd),
                          env=env or clean_env(), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)


def write_case(name, filename, source):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    p = d / filename
    p.write_text(source, encoding="utf-8")
    return p


def check_no_crash(label, text):
    for needle in ("Segmentation fault", "AddressSanitizer", "LeakSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:", "clang"):
        if needle in text:
            fail(f"{label}: crash/leak artifact leaked: {needle}", text)


def expect_diag(label, r, code, rule, message, stdout_ok=False):
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{label}: expected exit 1, got {r.returncode}", text)
    first = text.splitlines()[0] if text.splitlines() else ""
    if not re.match(
            r"^" + re.escape(code) + r" \[" + re.escape(rule) +
            r"\] at \d+:\d+: " + re.escape(message) + r"$", first):
        fail(f"{label}: diagnostic mismatch",
             f"expected {code} [{rule}] ... {message}", "got: " + repr(first),
             text)
    check_no_crash(label, text)
    if not stdout_ok and r.stdout:
        fail(f"{label}: rejected command printed to stdout", r.stdout)
    return text


def expect_reject(label, source, code, rule, message, filename="main.anl",
                  core=False, cmds=("check",)):
    global NEG, CORE_NEG, CMD_COUNT
    p = write_case("neg_" + label, filename, source)
    r = run([ANLANG, "check", p])
    expect_diag(label, r, code, rule, message)
    CMD_COUNT += 1
    rj = run([ANLANG, "--json", "check", p])
    jtext = (rj.stdout + rj.stderr).decode("utf-8", "replace")
    found = False
    for line in jtext.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (obj.get("code") == code and obj.get("rule") == rule and
                obj.get("message") == message):
            found = True
            break
    if rj.returncode != 1 or not found:
        fail(f"{label}: JSON diagnostic mismatch", jtext)
    CMD_COUNT += 1
    for cmd in cmds:
        if cmd == "check":
            continue
        rr = run([ANLANG, cmd, p])
        expect_diag(f"{label}/{cmd}", rr, code, rule, message)
        CMD_COUNT += 1
    ll = TMP / f"neg_{label}.ll"
    rb = run([ANLANG, "emit-llvm", p, ll])
    if rb.returncode != 1 or ll.exists():
        fail(f"{label}: emit-llvm rejection/artifact contract failed",
             rb.stdout, rb.stderr)
    exe = TMP / f"neg_{label}.bin"
    rn = run([ANLANG, "build", p, "-o", exe])
    if rn.returncode != 1 or exe.exists():
        fail(f"{label}: build rejection/artifact contract failed",
             rn.stdout, rn.stderr)
    CMD_COUNT += 2
    if core:
        CORE_NEG += 1
    else:
        NEG += 1


def expect_ffi_reject(label, binding_text, anl_source, code, needle):
    global CMD_COUNT
    d = TMP / ("ffi_" + label)
    d.mkdir(parents=True, exist_ok=True)
    binding = d / "b.anlbind"
    binding.write_text(binding_text, encoding="utf-8")
    src = d / "main.anl"
    src.write_text(anl_source, encoding="utf-8")
    r = run([ANLANG, "ffi-check", ABI, binding, src])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or code not in text or needle not in text:
        fail(f"{label}: ffi-check rejection mismatch",
             f"rc={r.returncode} expected {code} / {needle}", text)
    check_no_crash(label, text)
    CMD_COUNT += 1


def expect_interface_reject(label, source):
    global NEG, CMD_COUNT
    p = write_case("iface_" + label, "main.anl", source)
    code = "E_UNSUPPORTED"
    rule = "INTERFACE"
    msg = "closure types are not allowed in module interfaces in this version"
    for cmd, args in (("anh", [ANLANG, "anh", p, "-o",
                               TMP / f"iface_{label}.anh"]),
                      ("anhi", [ANLANG, "anhi", p,
                                TMP / f"iface_{label}.anhi"])):
        r = run(args)
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if (r.returncode != 1 or code not in text or rule not in text or
                msg not in text):
            fail(f"{label}/{cmd}: public interface rejection failed", text)
        check_no_crash(f"{label}/{cmd}", text)
        out = Path(str(args[-1]))
        if out.exists():
            fail(f"{label}/{cmd}: artifact written on rejection", str(out))
        CMD_COUNT += 1
    NEG += 1


def expect_cmd_matrix(label, source, code, rule, message):
    global NEG, CMD_COUNT
    p = write_case("matrix_" + label, "main.anl", source)
    for cmd in ("check", "run", "native-run"):
        r = run([ANLANG, cmd, p])
        expect_diag(f"{label}/{cmd}", r, code, rule, message)
        CMD_COUNT += 1
    for extra, out in (
            ("emit_llvm", [ANLANG, "emit-llvm", p, TMP / f"{label}.ll"]),
            ("build", [ANLANG, "build", p, "-o", TMP / f"{label}.bin"]),
            ("shared", [ANLANG, "build", "--shared", p, "-o",
                        TMP / f"lib{label}.so"]),
            ("static", [ANLANG, "build", "--static", p, "-o",
                        TMP / f"lib{label}.anla"])):
        r = run(out)
        expect_diag(f"{label}/{extra}", r, code, rule, message)
        if Path(str(out[-1])).exists():
            fail(f"{label}/{extra}: artifact written on rejection", str(out[-1]))
        CMD_COUNT += 1
    # Native .anl.so public interfaces reject closure types at export stage.
    out = TMP / f"lib{label}.anl.so"
    r = run([ANLANG, "build", "--anl-shared", p, "-o", out])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if (r.returncode != 1 or
            "closure types are not allowed in module interfaces in this "
            "version" not in text or r.stdout):
        fail(f"{label}/anl_shared: native module rejection failed", text)
    check_no_crash(f"{label}/anl_shared", text)
    if out.exists() or Path(str(out)[:-3] + ".anh").exists():
        fail(f"{label}/anl_shared: artifact written on rejection", str(out))
    CMD_COUNT += 1
    NEG += 1


def test_generic_boundary():
    expect_reject("generic_fn_param_closure", '''(anl 1
  (module smoke.interop_generic_param)
  (fn use (type-params (T))
    (params (f (closure (params (x T)) (ret u32) (effects)
                        (captures (copy u32))))
            (v T))
    (ret u32) (effects alloc)
    (let r (call.fn f v))
    (drop f)
    (return r))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    expect_reject("generic_fn_ret_closure", '''(anl 1
  (module smoke.interop_generic_ret)
  (fn make (type-params (T))
    (params (x T))
    (ret (closure (params u32) (ret u32) (effects)
                  (captures (copy u32))))
    (effects alloc abort)
    (abort))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    expect_reject("generic_fn_body_closure", '''(anl 1
  (module smoke.interop_generic_body)
  (fn apply (type-params (T))
    (params (x T)) (ret u32) (effects alloc)
    (let f (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return y)))
    (let v (call.fn f (const u32 7)))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    expect_reject("generic_type_field_closure", '''(anl 1
  (module smoke.interop_generic_field)
  (type struct Box (type-params (T))
    (field f (closure (params u32) (ret u32) (effects)
                      (captures (copy u32)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    expect_reject("closure_declares_type_params", '''(anl 1
  (module smoke.interop_closure_tparams)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let c (closure (type-params (U)) (params (y U)) (ret U) (effects)
              (captures x)
              (return y)))
    (drop c)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    expect_reject("generic_type_arg_template_closure", '''(anl 1
  (module smoke.interop_generic_targ)
  (type struct Box (type-params (T)) (field value T))
  (fn f (type-params (T))
    (params (b (Box (closure (params T) (ret u32) (effects)
                              (captures (copy u32))))))
    (ret u32) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    expect_reject("core_generic_template_closure", '''(anlir 1
  (module smoke.interop_core_generic)
  (functions
    (fn use
      (type-params (T))
      (params (f (closure (params u32) (ret u32) (effects)
                          (captures (copy u32)))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version",
       filename="main.anlir", core=True)

    expect_reject("generic_trait_bound_closure", '''(anl 1
  (module smoke.interop_generic_bound)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn same (type-params (T)) (bounds (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let c (closure (params) (ret u32) (effects) (captures x)
              (return x)))
    (let r (call (inst same (closure (params) (ret u32) (effects)
                                      (captures (copy u32)))) c c))
    (return (const u32 0))))
''', "E_TRAIT_BOUND", "TYPE",
       "in instance smoke.interop_generic_bound.same<(closure (params) "
       "(ret u32) (effects) (captures (copy u32)))>: no impl of trait Eq "
       "for type (closure (params) (ret u32) (effects) "
       "(captures (copy u32)))")


def test_coroutine_boundary():
    expect_reject("coro_param_closure_slot", '''(anl 1
  (module smoke.interop_coro_param)
  (coro c (params (f (closure (params u32) (ret u32) (effects)
                              (captures (copy u32)))))
          (ret i64) (yield i64) (effects)
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure values are not supported in coroutine slots in this version")

    expect_reject("coro_ret_closure_slot", '''(anl 1
  (module smoke.interop_coro_ret)
  (coro c (params)
          (ret (closure (params u32) (ret u32) (effects)
                        (captures (copy u32))))
          (yield i64) (effects)
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure values are not supported in coroutine slots in this version")

    expect_reject("coro_yield_closure_slot", '''(anl 1
  (module smoke.interop_coro_yield)
  (coro c (params) (ret i64)
          (yield (closure (params u32) (ret u32) (effects)
                          (captures (copy u32))))
          (effects)
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure values are not supported in coroutine slots in this version")

    expect_reject("coro_generic_box_closure_slot", '''(anl 1
  (module smoke.interop_coro_box)
  (type struct Box (type-params (T)) (field value T))
  (coro c (params (b (Box (closure (params u32) (ret u32) (effects)
                                      (captures (copy u32))))))
          (ret i64) (yield i64) (effects)
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure values are not supported in coroutine slots in this version")

    expect_reject("coro_body_closure", '''(anl 1
  (module smoke.interop_coro_body)
  (coro c (params) (ret i64) (yield i64) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures x)
              (return x)))
    (drop f)
    (yield (const i64 1))
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", "closure is not supported inside coro",
       cmds=("run",))

    spawn_msg = ("thread.spawn worker must be (fn (params u64) (ret u64) "
                 "(effects ... task)), got <type>")
    expect_reject("thread_spawn_copy_closure", '''(anl 1
  (module smoke.interop_spawn_copy)
  (fn main (params) (ret u32) (effects alloc task)
    (let x (const u64 1))
    (let c (closure (params (arg u64)) (ret u64) (effects task)
              (captures x)
              (return (add arg x))))
    (let h (thread.spawn c (const u64 0)))
    (let r (thread.join h))
    (drop c)
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE", spawn_msg)

    expect_reject("thread_spawn_move_closure", '''(anl 1
  (module smoke.interop_spawn_move)
  (fn main (params) (ret u32) (effects alloc task)
    (let x (const u64 1))
    (let c (closure (params (arg u64)) (ret u64) (effects task)
              (captures (move x))
              (return (add arg x))))
    (let h (thread.spawn c (const u64 0)))
    (let r (thread.join h))
    (drop c)
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE", spawn_msg)


def test_ffi_and_interface_boundary():
    global NEG, CMD_COUNT
    export_msg = "closure type is not allowed in C ABI signatures"
    expect_cmd_matrix("export_c_param_closure", '''(anl 1
  (module smoke.interop_export_c_param)
  (fn cb (params (f (closure (params u32) (ret u32) (effects)
                              (captures (copy u32)))))
    (ret u32) (effects) (export c)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", export_msg)

    expect_reject("export_c_ret_closure", '''(anl 1
  (module smoke.interop_export_c_ret)
  (fn cb (params)
    (ret (closure (params u32) (ret u32) (effects)
                  (captures (copy u32))))
    (effects alloc abort) (export c)
    (abort))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", export_msg)

    expect_ffi_reject("anlbind_param_closure", '''(anlbind 1 (id example.badclosure)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "libbad.so"))
  (functions
    (fn f (symbol "f")
      (params (cb (closure (params u32) (ret u32) (effects)
                           (captures (copy u32)))))
      (ret u32) (effects pure) (unwind none))))
''', '''(anl 1
  (module smoke.interop_ffi_badbind)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "FORMAT [FFI]", "unknown FFI type form")

    expect_ffi_reject("anlbind_ret_closure", '''(anlbind 1 (id example.badclosure2)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "libbad.so"))
  (functions
    (fn f (symbol "f")
      (params) (ret (closure (params u32) (ret u32) (effects)
                             (captures (copy u32))))
      (effects pure) (unwind none))))
''', '''(anl 1
  (module smoke.interop_ffi_badbind2)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "FORMAT [FFI]", "unknown FFI type form")

    expect_ffi_reject("call_fnptr_closure", '''(anlbind 1 (id example.min)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "libmin.so"))
  (functions))
''', '''(anl 1
  (module smoke.interop_call_fnptr)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let c (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return (add x y))))
    (let r (unsafe (call.fnptr c (const u32 2))))
    (drop c)
    (return r)))
''', "E_TYPE_INVALID [ANL]", "call.fnptr requires a foreign function")

    expect_reject("typed_lib_symbol_closure", '''(anl 1
  (module smoke.interop_libsym)
  (fn main (params) (ret u32) (effects alloc io)
    (let h (unsafe (lib.open "x.anl.so")))
    (let f (unsafe (lib.symbol h "x"
      (fn (params (cb (closure (params u32) (ret u32) (effects)
                               (captures (copy u32)))))
          (ret u32) (effects)))))
    (unsafe (lib.close h))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "V16",
       "native module symbol type: native module symbol types must be scalar "
       "atoms")

    expect_interface_reject("public_param_closure", '''(anl 1
  (module smoke.interop_pub_param)
  (fn take (params (f (closure (params u32) (ret u32) (effects)
                               (captures (copy u32)))))
    (ret u32) (effects alloc)
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')

    expect_interface_reject("public_ret_closure", '''(anl 1
  (module smoke.interop_pub_ret)
  (fn make (params)
    (ret (closure (params u32) (ret u32) (effects)
                  (captures (copy u32))))
    (effects alloc abort) (abort))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')

    expect_interface_reject("public_type_closure_field", '''(anl 1
  (module smoke.interop_pub_type)
  (type struct Holder
    (field f (closure (params u32) (ret u32) (effects)
                      (captures (copy u32)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')

    expect_interface_reject("public_generic_arg_closure", '''(anl 1
  (module smoke.interop_pub_generic)
  (type struct Box (type-params (T)) (field value T))
  (fn make (params)
    (ret (Box (closure (params u32) (ret u32) (effects)
                        (captures (copy u32)))))
    (effects alloc abort) (abort))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')

    expect_interface_reject("public_unsafe_closure", '''(anl 1
  (module smoke.interop_pub_unsafe)
  (fn make (params)
    (ret (closure (safety unsafe) (params u32) (ret u32) (effects)
                  (captures (copy u32))))
    (effects alloc abort) (abort))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')

    expect_interface_reject("public_borrow_closure", '''(anl 1
  (module smoke.interop_pub_borrow)
  (fn make (params)
    (ret (closure (regions r0) (params u32) (ret u32) (effects)
                  (captures (borrow r0 u32))))
    (effects alloc abort) (abort))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')

    # Importing a companion .anh carrying a closure signature must reject.
    imp = TMP / "import_anh_closure"
    imp.mkdir(parents=True, exist_ok=True)
    (imp / "lib.anl").write_text('''(anl 1
  (module smoke.interop_implib)
  (fn make (params)
    (ret (closure (params u32) (ret u32) (effects) (captures (copy u32))))
    (effects alloc abort)
    (abort)))
''', encoding="utf-8")
    (imp / "lib.anh").write_text('''(anh 1
  (module smoke.interop_implib)
  (types)
  (functions
    (fn make
      (params)
      (ret (closure (params u32) (ret u32) (effects) (captures (copy u32))))
      (effects alloc abort))))
''', encoding="utf-8")
    imp_main = imp / "main.anl"
    imp_main.write_text('''(anl 1
  (module smoke.interop_impmain)
  (import "lib.anl" (only make))
  (fn main (params) (ret u32) (effects alloc) (return (const u32 0))))
''', encoding="utf-8")
    for cmd in ("check", "run"):
        r = run([ANLANG, cmd, imp_main])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if (r.returncode != 1 or "E_UNSUPPORTED [INTERFACE]" not in text or
                "closure types are not allowed in module interfaces in this "
                "version" not in text):
            fail(f"import .anh closure/{cmd}: rejection failed", text)
        check_no_crash(f"import .anh closure/{cmd}", text)
        CMD_COUNT += 1
    ll = imp / "main.ll"
    rb = run([ANLANG, "emit-llvm", imp_main, ll])
    if rb.returncode != 1 or ll.exists():
        fail("import .anh closure: emit-llvm artifact contract failed",
             rb.stdout, rb.stderr)
    NEG += 1

    # Malformed/future (closures ...) interface sections are rejected whole.
    sec = TMP / "import_closures_section"
    sec.mkdir(parents=True, exist_ok=True)
    (sec / "lib.anl").write_text('''(anl 1
  (module smoke.interop_seclib)
  (fn f (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    (sec / "main.anl").write_text('''(anl 1
  (module smoke.interop_secmain)
  (import "lib.anl" (only f))
  (fn main (params) (ret u32) (effects) (return (call f))))
''', encoding="utf-8")
    variants = {
        "abi1": "(closures (abi-version 1))",
        "empty": "(closures)",
        "abi99": "(closures (abi-version 99))",
        "duplicate": "(closures (abi-version 1)) (closures (abi-version 1))",
    }
    for name, section in variants.items():
        (sec / "lib.anh").write_text(f'''(anh 1
  (module smoke.interop_seclib)
  (types)
  (functions
    (fn f (params) (ret u32) (effects)))
  {section}
)
''', encoding="utf-8")
        r = run([ANLANG, "check", sec / "main.anl"])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or "invalid interface structure" not in text:
            fail(f"anh closures section {name}: rejection failed", text)
        check_no_crash(f"anh closures section {name}", text)
        rc = run([ANLANG, "anh", "--check", sec / "lib.anh", sec / "lib.anl"])
        ctext = (rc.stdout + rc.stderr).decode("utf-8", "replace")
        if rc.returncode != 1 or "invalid interface structure" not in ctext:
            fail(f"anh --check closures section {name}: rejection failed", ctext)
        check_no_crash(f"anh --check closures section {name}", ctext)
        CMD_COUNT += 2
    NEG += 1

    expect_reject("anlir_closures_section", '''(anlir 1
  (module smoke.interop_core_section)
  (closures (abi-version 1))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "FORMAT", "SYNTAX", "expected (functions ...) section",
       filename="main.anlir", core=True)


def test_cross_module_and_cache():
    global POS, DOC, CMD_COUNT
    # Internal closure crossing a source import stays module-internal and
    # runs identically on interpreter and native ASan/LSan backends.
    imp = TMP / "positive_import"
    imp.mkdir(parents=True, exist_ok=True)
    (imp / "lib.anl").write_text('''(anl 1
  (module smoke.interop_poslib)
  (fn plus (private) (params (a u32) (b u32)) (ret u32) (effects)
    (return (add a b)))
  (fn make
    (params (k u32))
    (ret (closure (params u32) (ret u32) (effects) (captures (copy u32))))
    (effects alloc)
    (return
      (closure (params (y u32)) (ret u32) (effects) (captures k)
        (return (call plus k y))))))
''', encoding="utf-8")
    main = imp / "main.anl"
    main.write_text('''(anl 1
  (module smoke.interop_posmain)
  (import "lib.anl" (only make))
  (fn main (params) (ret u32) (effects alloc)
    (let f (call make (const u32 10)))
    (let r (call.fn f (const u32 5)))
    (drop f)
    (return r)))
''', encoding="utf-8")
    ri = run([ANLANG, "run", main])
    if ri.returncode != 0 or ri.stdout != b"15\n" or ri.stderr:
        fail("positive import closure interpreter failed", ri.stdout, ri.stderr)
    exe = imp / "app"
    rb = run([ANLANG, "build", main, "-o", exe])
    if rb.returncode != 0 or rb.stderr or not exe.exists():
        fail("positive import closure build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    nerr = rn.stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "UndefinedBehaviorSanitizer",
                   "runtime error:"):
        if needle in nerr:
            fail("positive import closure sanitizer report", needle, nerr)
    if rn.returncode != 15 or rn.stdout != b"" or rn.stderr:
        fail("positive import closure native mismatch", rn.stdout, rn.stderr)
    ll1 = run([ANLANG, "emit-llvm", main])
    ll2 = run([ANLANG, "emit-llvm", main])
    if (ll1.returncode != 0 or ll2.returncode != 0 or ll1.stderr or
            ll2.stderr or not ll1.stdout or ll1.stdout != ll2.stdout):
        fail("positive import closure emit-llvm determinism failed",
             ll1.stderr, ll2.stderr)
    POS += 1

    # Internal closure body edits invalidate build cache content while the
    # public .anh stays byte-identical and no closures_codegen field appears.
    cache = TMP / "cache_stability"
    cache.mkdir(parents=True, exist_ok=True)
    csrc = cache / "main.anl"
    build_app = cache / "app"
    def write_closure_module(k):
        csrc.write_text(f'''(anl 1
  (module smoke.interop_cache)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 {k}))
    (let f (closure (params) (ret u32) (effects) (captures x)
              (return (add x (const u32 10)))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', encoding="utf-8")
    write_closure_module(1)
    ah1 = run([ANLANG, "anh", csrc])
    if ah1.returncode != 0 or ah1.stderr:
        fail("cache closure .anh baseline failed", ah1.stderr)
    b1 = run([ANLANG, "build", csrc, "-o", build_app])
    if b1.returncode != 0 or b1.stderr or not build_app.exists():
        fail("cache closure build 1 failed", b1.stdout, b1.stderr)
    run1 = subprocess.run([str(build_app)], cwd=str(ROOT), env=asan_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=180)
    if run1.returncode != 11 or run1.stderr:
        fail("cache closure run 1 mismatch", run1.stdout, run1.stderr)
    cache_path = Path(str(build_app) + ".anlcache")
    if not cache_path.exists():
        fail("cache closure missing build cache", str(cache_path))
    lines1 = cache_path.read_text(encoding="utf-8").splitlines()
    if (len(lines1) != 3 or lines1[0] != "anlangc-build-cache 1" or
            any("closures_codegen" in ln for ln in lines1)):
        fail("cache closure build cache format mismatch", lines1)
    ll_a = run([ANLANG, "emit-llvm", csrc])
    if ll_a.returncode != 0 or ll_a.stderr:
        fail("cache closure emit-llvm 1 failed", ll_a.stderr)
    write_closure_module(2)
    ah2 = run([ANLANG, "anh", csrc])
    if ah2.returncode != 0 or ah2.stderr or ah1.stdout != ah2.stdout:
        fail("cache closure .anh changed after internal body edit",
             ah1.stdout, ah2.stdout, ah2.stderr)
    annotate = run([ANLANG, "anhi", csrc])
    summ = run([ANLANG, "summary", csrc])
    if (annotate.returncode != 0 or annotate.stderr or
            summ.returncode != 0 or summ.stderr):
        fail("cache closure anhi/summary failed", annotate.stderr, summ.stderr)
    for token in (b"closure", b"anl_closure_", b"closures_codegen"):
        if (token in ah2.stdout or token in annotate.stdout or
                token in summ.stdout):
            fail("cache closure .anh/anhi/summary leaked closure internals",
                 token)
    b2 = run([ANLANG, "build", csrc, "-o", build_app])
    if b2.returncode != 0 or b2.stderr:
        fail("cache closure build 2 failed", b2.stdout, b2.stderr)
    run2 = subprocess.run([str(build_app)], cwd=str(ROOT), env=asan_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=180)
    if run2.returncode != 12 or run2.stderr:
        fail("cache closure stale cache reused after body edit",
             run2.stdout, run2.stderr)
    ll_b = run([ANLANG, "emit-llvm", csrc])
    if ll_b.returncode != 0 or ll_b.stderr or ll_a.stdout == ll_b.stdout:
        fail("cache closure IR did not change after body edit", ll_b.stderr)
    CMD_COUNT += 4
    DOC += 1


def cache_fingerprint(path):
    for line in Path(str(path) + ".anlcache").read_text(
            encoding="utf-8").splitlines():
        if line.startswith("fingerprint=") and len(line) == 76:
            return line[len("fingerprint="):]
    fail("missing build cache fingerprint", str(path))


def run_native(label, exe, expected):
    p = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=180)
    text = (p.stdout + p.stderr).decode("utf-8", "replace")
    check_no_crash(label, text)
    if p.returncode != expected or p.stdout != b"" or p.stderr != b"":
        fail(f"{label}: native result mismatch (expected rc={expected})",
             p.stdout, p.stderr, f"rc={p.returncode}")


def test_cache_fingerprint_audit():
    global POS, DOC, CMD_COUNT
    # 1. Build cache fingerprints cover closure signature/capture/safety/layout
    # state while public .anh bytes stay stable across internal closure edits.
    cache_dir = TMP / "cache_fp"
    cache_dir.mkdir(parents=True, exist_ok=True)
    src = cache_dir / "main.anl"
    out = cache_dir / "app"
    anh = cache_dir / "main.anh"
    variants = [
        ("copy", '''(let x (const u32 3))
    (let f (closure (params) (ret u32) (effects) (captures x)
              (return (add x (const u32 1)))))
    (let r (call.fn f))
    (drop f)
    (return r)''', 4),
        ("move", '''(let x (const u32 3))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (return (add x (const u32 1)))))
    (let r (call.fn f))
    (drop f)
    (return r)''', 4),
        ("borrow", '''(let x (const u32 3))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (add (deref x) (const u32 1)))))
    (let r (call.fn f))
    (drop f)
    (return r)''', 4),
        ("borrow_mut", '''(let x (const u32 3))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 1)))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (return r)''', 4),
        ("unsafe", '''(let x (const u32 3))
    (let f (closure (safety unsafe) (params) (ret u32) (effects) (captures x)
              (return (add x (const u32 1)))))
    (let r (unsafe (call.fn f)))
    (drop f)
    (return r)''', 4),
        ("layout_sig", '''(let x (const u32 3))
    (let y (const u32 2))
    (let f (closure (params (a u32)) (ret u32) (effects) (captures x y)
              (return (add a (add x y)))))
    (let r (call.fn f (const u32 1)))
    (drop f)
    (return r)''', 6),
    ]
    anh_bytes = None
    fingerprints = set()
    for name, body, expected in variants:
        src.write_text(f'''(anl 1
  (module smoke.interop_cachefp)
  (fn run (params) (ret u32) (effects alloc)
    {body})
  (fn main (params) (ret u32) (effects alloc)
    (return (call run))))
''', encoding="utf-8")
        r = run([ANLANG, "anh", src, "-o", anh])
        if r.returncode != 0 or r.stderr or not anh.exists():
            fail(f"cache audit {name}: anh failed", r.stdout, r.stderr)
        data = anh.read_bytes()
        if anh_bytes is None:
            anh_bytes = data
        elif data != anh_bytes:
            fail(f"cache audit {name}: .anh bytes changed for internal closure")
        for token in (b"closure", b"anl_closure_", b"closures_codegen"):
            if token in data:
                fail(f"cache audit {name}: .anh leaked closure internals",
                     token)
        b = run([ANLANG, "build", src, "-o", out])
        if b.returncode != 0 or b.stderr or not out.exists():
            fail(f"cache audit {name}: build failed", b.stdout, b.stderr)
        if b"up to date" in b.stderr:
            fail(f"cache audit {name}: stale cache hit after closure edit",
                 b.stderr)
        fp = cache_fingerprint(out)
        if fp in fingerprints:
            fail(f"cache audit {name}: duplicate build fingerprint", fp)
        fingerprints.add(fp)
        if b"closures_codegen" in Path(str(out) + ".anlcache").read_bytes():
            fail(f"cache audit {name}: closures_codegen emitted in 1.0 cache")
        run_native(f"cache audit {name}", out, expected)
        CMD_COUNT += 3
    # Public interface rejection still runs with a valid cached build present.
    src.write_text('''(anl 1
  (module smoke.interop_cachefp)
  (fn make (params)
    (ret (closure (params) (ret u32) (effects) (captures (copy u32))))
    (effects alloc abort) (abort))
  (fn run (params) (ret u32) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc) (return (call run))))
''', encoding="utf-8")
    r = run([ANLANG, "anh", src, "-o", anh])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if (r.returncode != 1 or
            "E_UNSUPPORTED [INTERFACE]" not in text or
            "closure types are not allowed in module interfaces" not in text):
        fail("cache audit public rejection: interface change accepted", text)
    check_no_crash("cache audit public rejection", text)
    if not anh.exists() or anh.read_bytes() != anh_bytes:
        fail("cache audit public rejection: existing .anh was overwritten")
    CMD_COUNT += 1
    POS += 1

    # 2. Editing a closure inside an imported source module invalidates the
    # dependent entry build cache fingerprint and native output.
    imp_dir = TMP / "cache_import"
    imp_dir.mkdir(parents=True, exist_ok=True)
    lib = imp_dir / "lib.anl"
    main = imp_dir / "main.anl"
    imp_out = imp_dir / "app"
    main.write_text('''(anl 1
  (module smoke.interop_cacheimp_main)
  (import "lib.anl" (only make))
  (fn main (params) (ret u32) (effects alloc)
    (let f (call make (const u32 1)))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', encoding="utf-8")
    imp_fp1 = None
    for k, expected in ((10, 11), (20, 21)):
        lib.write_text(f'''(anl 1
  (module smoke.interop_cacheimp_lib)
  (fn make (params (x u32))
    (ret (closure (params) (ret u32) (effects) (captures (move u32))))
    (effects alloc)
    (return (closure (params) (ret u32) (effects) (captures (move x))
              (return (add x (const u32 {k})))))))
''', encoding="utf-8")
        b = run([ANLANG, "build", main, "-o", imp_out])
        if b.returncode != 0 or b.stderr or not imp_out.exists():
            fail(f"cache import edit {k}: build failed", b.stdout, b.stderr)
        if b"up to date" in b.stderr:
            fail(f"cache import edit {k}: stale cache hit after import edit",
                 b.stderr)
        fp = cache_fingerprint(imp_out)
        if k == 10:
            imp_fp1 = fp
        elif fp == imp_fp1:
            fail("cache import edit: fingerprint unchanged after import edit")
        run_native(f"cache import edit {k}", imp_out, expected)
        CMD_COUNT += 2
    POS += 1

    # 3. Concrete module-internal generic instances with a closure type
    # argument keep working and each closure type change yields a distinct
    # .anlinstcache key (capture mode/type, safety, signature).
    inst_dir = TMP / "cache_inst"
    inst_dir.mkdir(parents=True, exist_ok=True)
    inst_src = inst_dir / "main.anl"
    inst_out = inst_dir / "app"
    inst_cases = [
        ("copy_u32", '''(let x (const u32 3))
    (let f (closure (params) (ret u32) (effects) (captures x)
              (return (add x (const u32 1)))))
    (let g (call (inst id (closure (params) (ret u32) (effects)
                                   (captures (copy u32)))) f))
    (let r (call.fn g))
    (drop g)
    (return r)''', 4),
        ("move_u32", '''(let x (const u32 3))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (return (add x (const u32 1)))))
    (let g (call (inst id (closure (params) (ret u32) (effects)
                                   (captures (move u32)))) f))
    (let r (call.fn g))
    (drop g)
    (return r)''', 4),
        ("unsafe_copy", '''(let x (const u32 3))
    (let f (closure (safety unsafe) (params) (ret u32) (effects) (captures x)
              (return (add x (const u32 1)))))
    (let g (unsafe (call (inst id (closure (safety unsafe) (params) (ret u32)
                                          (effects) (captures (copy u32)))) f)))
    (let r (unsafe (call.fn g)))
    (drop g)
    (return r)''', 4),
        ("sig_param", '''(let x (const u32 3))
    (let f (closure (params (a u32)) (ret u32) (effects) (captures x)
              (return (add x a))))
    (let g (call (inst id (closure (params u32) (ret u32) (effects)
                                   (captures (copy u32)))) f))
    (let r (call.fn g (const u32 1)))
    (drop g)
    (return r)''', 4),
        ("copy_bool", '''(let b (const bool true))
    (let f (closure (params) (ret u32) (effects) (captures b)
              (return (if b (const u32 1) (const u32 2)))))
    (let g (call (inst id (closure (params) (ret u32) (effects)
                                   (captures (copy bool)))) f))
    (let r (call.fn g))
    (drop g)
    (return r)''', 1),
    ]
    inst_keys = set()
    inst_fps = set()
    for name, body, expected in inst_cases:
        inst_src.write_text(f'''(anl 1
  (module smoke.interop_cacheinst)
  (fn id (type-params (T)) (params (v T)) (ret T) (effects) (return v))
  (fn main (params) (ret u32) (effects alloc)
    {body}))
''', encoding="utf-8")
        b = run([ANLANG, "build", inst_src, "-o", inst_out])
        if b.returncode != 0 or b.stderr or not inst_out.exists():
            fail(f"cache inst {name}: build failed", b.stdout, b.stderr)
        manifest_path = Path(str(inst_out) + ".anlinstcache")
        if not manifest_path.exists():
            fail(f"cache inst {name}: missing .anlinstcache")
        raw = manifest_path.read_text(encoding="utf-8")
        lines = raw.splitlines()
        if (not lines or lines[0] != "anlangc-instance-cache 1" or
                "closures_codegen" in raw):
            fail(f"cache inst {name}: unexpected manifest format", lines)
        entries = [ln for ln in lines if ln.startswith("instance=")]
        if len(entries) != 1 or " key=" not in entries[0]:
            fail(f"cache inst {name}: expected one instance entry", entries)
        key = entries[0].split(" key=", 1)[1]
        if len(key) != 64 or key in inst_keys:
            fail(f"cache inst {name}: duplicate/invalid instance key", key)
        inst_keys.add(key)
        fp = cache_fingerprint(inst_out)
        if fp in inst_fps:
            fail(f"cache inst {name}: duplicate build fingerprint", fp)
        inst_fps.add(fp)
        run_native(f"cache inst {name}", inst_out, expected)
        CMD_COUNT += 2
    # Generic templates still reject closures before reusing any stale cache.
    inst_src.write_text('''(anl 1
  (module smoke.interop_cacheinst)
  (fn apply (type-params (T))
    (params (x T)) (ret u32) (effects alloc)
    (let f (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return y)))
    (let v (call.fn f (const u32 7)))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    for label, args in (
            ("check", [ANLANG, "check", inst_src]),
            ("build", [ANLANG, "build", inst_src, "-o", inst_out])):
        r = run(args)
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if (r.returncode != 1 or
                "generic closures are not supported in this version" not in
                text or "up to date" in text):
            fail(f"cache inst generic reject/{label}: stale cache or wrong diag",
                 text)
        check_no_crash(f"cache inst generic reject/{label}", text)
        CMD_COUNT += 1
    POS += 1
    DOC += 1


def test_docs_sync():
    global DOC
    closures = (ROOT / "docs" / "CLOSURES.md").read_text(encoding="utf-8")
    for needle in ("make closures-interop-test",
                   "tests/closures_interop_smoke.py",
                   "CLOSURES_INTEROP_OK", "S4-a", "S4-b",
                   "缓存指纹", "anlinstcache",
                   "1.0 仅预留", "invalid interface structure"):
        if needle not in closures:
            fail(f"docs/CLOSURES.md missing interop audit text {needle!r}")
    for rel in ("docs/AI_TOOLING.md", "docs/ANL_FORMAT.md",
                "docs/CORE_IR.md", "docs/LANGUAGE_COMPLETION.md",
                "CHANGELOG.md", "Makefile", "scripts/check_sync.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for needle in ("closures-interop-test", "closures_interop_smoke.py"):
            if needle not in text:
                fail(f"{rel} missing closure interop sync ref {needle!r}")
    ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8")
    if "make closures-interop-test" not in ci_text:
        fail("CI workflow missing make closures-interop-test step")
    if "CLOSURES_INTEROP_OK" not in (ROOT / "docs" / "AI_TOOLING.md").read_text(encoding="utf-8"):
        fail("docs/AI_TOOLING.md missing CLOSURES_INTEROP_OK")
    if not re.search(r"^closures-interop-test\s*:\s*all\s*$",
                     (ROOT / "Makefile").read_text(encoding="utf-8"), re.M):
        fail("Makefile missing closures-interop-test target")
    DOC += 1


def main():
    test_generic_boundary()
    test_coroutine_boundary()
    test_ffi_and_interface_boundary()
    test_cross_module_and_cache()
    test_cache_fingerprint_audit()
    test_docs_sync()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"closures interop smoke ok ({POS} positives, {NEG} negatives, "
          f"{CORE_NEG} core negatives, {CMD_COUNT} command checks, "
          f"{DOC} doc/audit checks)")
    print("CLOSURES_INTEROP_OK")


if __name__ == "__main__":
    main()
