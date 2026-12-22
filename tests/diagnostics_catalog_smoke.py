#!/usr/bin/env python3
"""Diagnostic error-code catalog gate.

Scans `src/` for every `E_` diagnostic code and verifies `docs/DIAGNOSTICS.md`:

- every error code emitted/declared in `src/` has a catalog entry;
- every error code referenced anywhere in the catalog exists in `src/`;
- every catalog entry documents name, stage, trigger, dual-backend behaviour,
  and a machine-readable example mode;
- every runnable example actually fails with the documented error-code prefix
  on the reference interpreter and the frontend/native paths (`check`, `run`,
  `emit-llvm`, `native-run`) or the FFI commands (`ffi-check`, `ffi-run`,
  `ffi-emit-llvm`), matching the leading diagnostic code exactly;
- runtime-only diagnostics pass `check`, fail under the interpreter with the
  documented code prefix, and trap/abort under the native backend;
- reserved codes documented as having no emitter are skipped explicitly and
  the gate verifies that `src/` really has no emitter for them, so adding one
  later fails until a runnable example is documented;
- missing tools (clang) or unsupported platforms are reported as explicit
  `SKIP:` lines rather than silently passing;
- the gate self-tests positive, missing-entry, wrong-prefix, extra-reference,
  missing-example and reserved-with-emitter cases against synthetic trees;
- repo sync (Makefile, CI, docs/AI_TOOLING.md, scripts/check_sync.py, skills)
  is asserted when run against the repository root.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ANLANG = ROOT / "build" / "anlangc"
DOCS_REL = Path("docs") / "DIAGNOSTICS.md"
FFI_ABI_REL = Path("tests") / "ffi" / "x86_64-linux.anlabi"
SELF_PATH = Path(__file__).resolve()

CODE_RE = re.compile(r"\bE_[A-Z][A-Z0-9_]*\b")
HEADING_RE = re.compile(r"^## `(E_[A-Z0-9_]+)`\s*$", re.M)
META_RE = re.compile(r"^- \*\*(.+?)\*\*:\s*(.*)$")
DIAG_LINE_RE = re.compile(r"^(E_[A-Z0-9_]+) \[([^\]\n]+)\] at \d+:\d+: ")

REQUIRED_META = ("名称", "阶段", "触发条件", "双后端一致行为", "示例模式")
VALID_MODES = {"check", "ffi", "runtime", "reserved"}
SOURCE_LANGS = {"anl", "anlir"}


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD", "ASAN_OPTIONS",
                "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    return env


def clang_available():
    candidate = os.environ.get("ANLANG_CLANG") or "clang"
    return shutil.which(candidate) is not None


def run_anlang(anlang, args, cwd, timeout=90):
    return subprocess.run([str(anlang)] + [str(a) for a in args],
                          cwd=str(cwd), env=clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def combined_text(proc):
    return (proc.stdout + b"\n" + proc.stderr).decode("utf-8", "replace")


def first_diag_code(text):
    for line in text.splitlines():
        line = line.strip()
        match = DIAG_LINE_RE.match(line)
        if match:
            return match.group(1)
    return None


def scan_source_codes(root):
    codes = set()
    for path in sorted((root / "src").rglob("*")):
        if path.suffix not in (".c", ".h") or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        codes.update(CODE_RE.findall(text))
    return codes


def code_has_emitter(root, code):
    stem = code[2:]
    tokens = (f"ANL_DIAG_{stem}", f"ANL_DIAG_{code}", f'"{code}"')
    diag_c = (root / "src" / "diag" / "diag.c").resolve()
    for path in sorted((root / "src").rglob("*")):
        if path.suffix != ".c" or not path.is_file():
            continue
        if path.resolve() == diag_c:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if any(token in text for token in tokens):
            return True
    return False


def parse_catalog(text):
    errors = []
    entries = {}
    headings = list(HEADING_RE.finditer(text))
    for index, match in enumerate(headings):
        code = match.group(1)
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        body = text[match.end():end]
        if code in entries:
            errors.append(f"duplicate catalog entry: {code}")
            continue
        meta = {}
        blocks = []
        in_fence = False
        lang = None
        buf = []
        for raw_line in body.splitlines():
            stripped = raw_line.strip()
            if not in_fence:
                meta_match = META_RE.match(stripped)
                if meta_match and meta_match.group(1) not in meta:
                    meta[meta_match.group(1)] = meta_match.group(2).strip()
                if stripped.startswith("```"):
                    in_fence = True
                    lang = stripped[3:].strip()
                    buf = []
            else:
                if stripped == "```":
                    blocks.append((lang, "\n".join(buf) + "\n"))
                    in_fence = False
                    lang = None
                    buf = []
                else:
                    buf.append(raw_line)
        if in_fence:
            errors.append(f"{code}: unterminated fenced code block")
        entries[code] = {"meta": meta, "blocks": blocks, "body": body}
    return entries, errors


def validate_catalog_shape(source_codes, doc_text, entries):
    errors = []
    doc_codes = set(entries)
    for code in sorted(source_codes - doc_codes):
        errors.append(f"source error code missing from docs/DIAGNOSTICS.md: {code}")
    for code in sorted(doc_codes - source_codes):
        errors.append(f"docs/DIAGNOSTICS.md references error code not in src/: {code}")
    for code in sorted(set(CODE_RE.findall(doc_text)) - source_codes):
        if code not in doc_codes:
            errors.append(f"docs/DIAGNOSTICS.md prose references unknown error code: {code}")
    for code in sorted(entries):
        entry = entries[code]
        meta = entry["meta"]
        for key in REQUIRED_META:
            if not meta.get(key):
                errors.append(f"{code}: missing catalog field **{key}**")
        mode = meta.get("示例模式", "")
        if mode and mode not in VALID_MODES:
            errors.append(f"{code}: invalid 示例模式 {mode!r}")
        blocks = entry["blocks"]
        if mode == "reserved":
            if not meta.get("跳过原因"):
                errors.append(f"{code}: reserved entry missing **跳过原因**")
            if blocks:
                errors.append(f"{code}: reserved entry must not include an example code block")
        elif mode == "ffi":
            sources = [b for b in blocks if b[0] in SOURCE_LANGS]
            bindings = [b for b in blocks if b[0] == "anlbind"]
            if len(sources) != 1 or len(bindings) != 1 or len(blocks) != 2:
                errors.append(f"{code}: ffi entry needs exactly one .anl/.anlir source and one .anlbind block")
        elif mode in ("check", "runtime"):
            sources = [b for b in blocks if b[0] in SOURCE_LANGS]
            if len(sources) != 1 or len(blocks) != 1:
                errors.append(f"{code}: {mode} entry needs exactly one .anl/.anlir example block")
        else:
            if blocks:
                errors.append(f"{code}: entry without a valid 示例模式 has code blocks")
    return errors


def verify_reserved(root, code, entries, errors, skipped):
    if code_has_emitter(root, code):
        errors.append(
            f"{code}: documented as reserved but src/ now has an emitter; "
            "add a runnable minimal example and update 示例模式")
        return
    skipped.append(f"{code} (reserved code has no emitter in src/)")
    print(f"SKIP: {code} reserved: no emitter in src/; explicit catalog skip")


def verify_check_mode(anlang, code, blocks, cases_dir, errors, stats):
    lang, source = blocks[0]
    src = cases_dir / f"{code.lower().replace('_', '-')}.{lang}"
    src.write_text(source, encoding="utf-8")
    ll = cases_dir / f"{code.lower().replace('_', '-')}.ll"
    commands = [
        ("check", ["check", src]),
        ("run", ["run", src]),
        ("emit-llvm", ["emit-llvm", src, ll]),
    ]
    if clang_available():
        commands.append(("native-run", ["native-run", src]))
    else:
        print(f"SKIP: {code} native-run: clang not found")
        stats["skips"].append(f"{code} native-run (clang not found)")
    for label, args in commands:
        proc = run_anlang(anlang, args, cases_dir)
        text = combined_text(proc)
        if proc.returncode == 0:
            errors.append(f"{code} [{label}]: expected rejection, got rc=0\n{text}")
            continue
        actual = first_diag_code(text)
        if actual != code:
            errors.append(
                f"{code} [{label}]: expected diagnostic prefix {code}, got {actual!r}\n{text}")
            continue
        stats["commands"] += 1
    if ll.exists():
        errors.append(f"{code} [emit-llvm]: output file was created despite rejection")
    # JSON diagnostics must carry the same code.
    proc = run_anlang(anlang, ["--json", "check", src], cases_dir)
    json_codes = []
    for line in combined_text(proc).splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "code" in obj:
            json_codes.append(obj["code"])
    if proc.returncode == 0 or code not in json_codes:
        errors.append(
            f"{code} [--json check]: expected JSON code {code}, got {json_codes!r}\n"
            f"{combined_text(proc)}")
    else:
        stats["json"] += 1


def verify_ffi_mode(anlang, root, code, blocks, cases_dir, errors, stats):
    if sys.platform != "linux":
        print(f"SKIP: {code} ffi: platform {sys.platform} is not linux")
        stats["skips"].append(f"{code} ffi (platform {sys.platform})")
        return
    abi = root / FFI_ABI_REL
    if not abi.is_file():
        print(f"SKIP: {code} ffi: missing ABI fixture {abi}")
        stats["skips"].append(f"{code} ffi (missing ABI fixture)")
        return
    source_block = next(b for b in blocks if b[0] in SOURCE_LANGS)
    binding_block = next(b for b in blocks if b[0] == "anlbind")
    slug = code.lower().replace("_", "-")
    src = cases_dir / f"{slug}.{source_block[0]}"
    bind = cases_dir / f"{slug}.anlbind"
    ll = cases_dir / f"{slug}.ll"
    src.write_text(source_block[1], encoding="utf-8")
    bind.write_text(binding_block[1], encoding="utf-8")
    commands = [
        ("ffi-check", ["ffi-check", abi, bind, src]),
        ("ffi-run", ["ffi-run", abi, bind, src]),
        ("ffi-emit-llvm", ["ffi-emit-llvm", abi, bind, src, ll]),
    ]
    for label, args in commands:
        proc = run_anlang(anlang, args, cases_dir)
        text = combined_text(proc)
        if proc.returncode == 0:
            errors.append(f"{code} [{label}]: expected rejection, got rc=0\n{text}")
            continue
        actual = first_diag_code(text)
        if actual != code:
            errors.append(
                f"{code} [{label}]: expected diagnostic prefix {code}, got {actual!r}\n{text}")
            continue
        stats["commands"] += 1
    if ll.exists():
        errors.append(f"{code} [ffi-emit-llvm]: output file was created despite rejection")


def verify_runtime_mode(anlang, code, blocks, cases_dir, errors, stats):
    lang, source = blocks[0]
    src = cases_dir / f"{code.lower().replace('_', '-')}.{lang}"
    src.write_text(source, encoding="utf-8")
    proc = run_anlang(anlang, ["check", src], cases_dir)
    if proc.returncode != 0:
        errors.append(f"{code} [runtime check]: expected check to pass\n{combined_text(proc)}")
    else:
        stats["commands"] += 1
    proc = run_anlang(anlang, ["run", src], cases_dir)
    text = combined_text(proc)
    if proc.returncode == 0:
        errors.append(f"{code} [run]: expected runtime rejection, got rc=0\n{text}")
    else:
        actual = first_diag_code(text)
        if actual != code:
            errors.append(
                f"{code} [run]: expected diagnostic prefix {code}, got {actual!r}\n{text}")
        else:
            stats["commands"] += 1
    if clang_available():
        proc = run_anlang(anlang, ["native-run", src], cases_dir)
        if proc.returncode == 0:
            errors.append(
                f"{code} [native-run]: expected runtime trap/abort, got rc=0\n"
                f"{combined_text(proc)}")
        else:
            stats["commands"] += 1
    else:
        print(f"SKIP: {code} native-run: clang not found")
        stats["skips"].append(f"{code} native-run (clang not found)")


def check_repo_sync(root):
    errors = []
    docs_path = root / DOCS_REL
    if not docs_path.is_file() or docs_path.stat().st_size == 0:
        errors.append("docs/DIAGNOSTICS.md missing or empty")
    if not (root / "tests" / "diagnostics_catalog_smoke.py").is_file():
        errors.append("tests/diagnostics_catalog_smoke.py missing")
    makefile = (root / "Makefile").read_text(encoding="utf-8")
    if not re.search(r"^diagnostics-catalog-test\s*:", makefile, re.M):
        errors.append("Makefile target missing: diagnostics-catalog-test")
    ci = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    if "make diagnostics-catalog-test" not in ci:
        errors.append("CI workflow missing make diagnostics-catalog-test step")
    ai_doc = (root / "docs" / "AI_TOOLING.md").read_text(encoding="utf-8")
    for needle in ("make diagnostics-catalog-test",
                   "tests/diagnostics_catalog_smoke.py",
                   "docs/DIAGNOSTICS.md"):
        if needle not in ai_doc:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    check_sync = (root / "scripts" / "check_sync.py").read_text(encoding="utf-8")
    for needle in ("diagnostics-catalog-test",
                   "tests/diagnostics_catalog_smoke.py",
                   "docs/DIAGNOSTICS.md"):
        if needle not in check_sync:
            errors.append(f"scripts/check_sync.py missing {needle!r}")
    stdlib_doc = root / "docs" / "STDLIB.md"
    submodule_doc = root / "anlang" / "docs" / "STDLIB.md"
    if not submodule_doc.is_file():
        errors.append("anlang/docs/STDLIB.md missing")
    elif stdlib_doc.read_bytes() != submodule_doc.read_bytes():
        errors.append("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    catalog_text = docs_path.read_text(encoding="utf-8")
    if "## `E_TRAIT_OBJECT`" not in catalog_text:
        errors.append("docs/DIAGNOSTICS.md missing E_TRAIT_OBJECT entry")
    diag_h = root / "include" / "anlangc" / "diag.h"
    if diag_h.is_file() and "ANL_DIAG_E_TRAIT_OBJECT" not in diag_h.read_text(encoding="utf-8"):
        errors.append("include/anlangc/diag.h missing ANL_DIAG_E_TRAIT_OBJECT")
    return errors


def run_catalog(root, anlang, run_self_test=True):
    rules = []
    errors = []
    docs_path = root / DOCS_REL
    if not docs_path.is_file():
        print(f"docs/DIAGNOSTICS.md missing under {root}", file=sys.stderr)
        return 1
    doc_text = docs_path.read_text(encoding="utf-8")
    source_codes = scan_source_codes(root)
    if not source_codes:
        print(f"no E_ error codes found under {root / 'src'}", file=sys.stderr)
        return 1
    entries, parse_errors = parse_catalog(doc_text)
    errors.extend(parse_errors)
    errors.extend(validate_catalog_shape(source_codes, doc_text, entries))
    stats = {"commands": 0, "json": 0, "skips": [], "examples": 0}
    if not errors:
        cases_dir = Path(tempfile.mkdtemp(prefix="anl-diag-catalog-"))
        try:
            for code in sorted(source_codes):
                entry = entries[code]
                mode = entry["meta"]["示例模式"]
                before = len(errors)
                if mode == "reserved":
                    verify_reserved(root, code, entries, errors, stats["skips"])
                elif mode == "check":
                    verify_check_mode(anlang, code, entry["blocks"], cases_dir,
                                      errors, stats)
                elif mode == "ffi":
                    verify_ffi_mode(anlang, root, code, entry["blocks"], cases_dir,
                                    errors, stats)
                elif mode == "runtime":
                    verify_runtime_mode(anlang, code, entry["blocks"], cases_dir,
                                        errors, stats)
                if len(errors) == before:
                    stats["examples"] += 1
        finally:
            shutil.rmtree(cases_dir, ignore_errors=True)
    if root.resolve() == ROOT.resolve():
        errors.extend(check_repo_sync(root))
    if errors:
        print("diagnostics catalog smoke failed:", file=sys.stderr)
        for error in errors:
            print(" -", error, file=sys.stderr)
        return 1
    for skip in stats["skips"]:
        print(f"skip: {skip}")
    print(f"diagnostics catalog scan ok: {len(source_codes)} source codes, "
          f"{len(entries)} catalog entries")
    print(f"diagnostics catalog examples ok: {stats['examples']} entries, "
          f"{stats['commands']} command checks, {stats['json']} JSON checks, "
          f"{len(stats['skips'])} skips")
    if run_self_test:
        self_errors, self_count = self_tests(anlang)
        if self_errors:
            print("diagnostics catalog self-tests failed:", file=sys.stderr)
            for error in self_errors:
                print(" -", error, file=sys.stderr)
            return 1
        print(f"diagnostics catalog self-tests ok: {self_count} cases")
    print("DIAGNOSTICS_CATALOG_OK: "
          f"{len(source_codes)} error codes verified "
          f"({len(stats['skips'])} explicit skips)")
    return 0


def synthetic_source():
    return (
        '/* synthetic diagnostic table for catalog gate self-tests */\n'
        'const char *anl_diag_code_name(int code) {\n'
        '  switch (code) {\n'
        '    case 0: return "E_UNKNOWN_NAME";\n'
        '    case 1: return "E_TYPE_INVALID";\n'
        '  }\n'
        '  return "UNKNOWN";\n'
        '}\n'
    )


def synthetic_emitters():
    return (
        '/* emitters plus an ANL_DIAG_E_* boundary token */\n'
        'void use(int x) { (void)x; }\n'
        '/* ANL_DIAG_E_UNKNOWN_NAME must not be scanned as another E_ code */\n'
        'void use_more(void) {\n'
        '  (void)ANL_DIAG_UNKNOWN_NAME;\n'
        '  (void)ANL_DIAG_TYPE_INVALID;\n'
        '}\n'
    )


UNKNOWN_EXAMPLE = """(anl 1
  (module example.diag_unknown_name)
  (fn main (params) (ret unit) (effects)
    (let f (fnref no_such_fn))
    (return)))
"""

INVALID_EXAMPLE = """(anl 1
  (module example.diag_type_invalid)
  (fn f (type-params ()) (params) (ret unit) (effects) (return))
  (fn main (params) (ret unit) (effects) (return)))
"""


def entry_text(code, name, mode, example=None, skip_reason=None):
    lines = [
        f"## `{code}`",
        "",
        f"- **名称**: {name}",
        "- **阶段**: 自测合成阶段",
        "- **触发条件**: 自测合成触发条件。",
        "- **双后端一致行为**: 自测合成双后端一致行为。",
        f"- **示例模式**: {mode}",
    ]
    if skip_reason is not None:
        lines.append(f"- **跳过原因**: {skip_reason}")
    if example is not None:
        lines += ["", "```anl", example.rstrip("\n"), "```"]
    lines.append("")
    return "\n".join(lines)


def synthetic_docs(entries):
    return "# synthetic diagnostics catalog\n\n" + "\n".join(entries)


def write_self_case(base, name, docs_text):
    root = base / name
    (root / "src" / "diag").mkdir(parents=True, exist_ok=True)
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "src" / "diag" / "diag.c").write_text(synthetic_source(),
                                                  encoding="utf-8")
    (root / "src" / "use.c").write_text(synthetic_emitters(), encoding="utf-8")
    (root / "docs" / "DIAGNOSTICS.md").write_text(docs_text, encoding="utf-8")
    return root


def run_self_cli(root, anlang):
    return subprocess.run(
        [sys.executable, str(SELF_PATH), "--root", str(root),
         "--anlang", str(anlang), "--skip-self-test"],
        cwd=str(ROOT), env=clean_env(), stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=180)


def self_tests(anlang):
    base = Path(tempfile.mkdtemp(prefix="anl-diag-catalog-selftest-"))
    errors = []
    count = 0

    def expect_failure(label, docs, needles):
        nonlocal count
        root = write_self_case(base, label.replace(" ", "_"), docs)
        proc = run_self_cli(root, anlang)
        text = combined_text(proc)
        if proc.returncode == 0:
            errors.append(f"self-test {label}: gate unexpectedly passed\n{text}")
            return
        for needle in needles:
            if needle not in text:
                errors.append(f"self-test {label}: missing {needle!r}\n{text}")
                return
        count += 1

    try:
        good_unknown = entry_text("E_UNKNOWN_NAME", "未知名", "check",
                                  UNKNOWN_EXAMPLE)
        good_invalid = entry_text("E_TYPE_INVALID", "非法类型", "check",
                                  INVALID_EXAMPLE)

        # 1. Positive synthetic catalog passes.
        root = write_self_case(base, "positive",
                               synthetic_docs([good_unknown, good_invalid]))
        proc = run_self_cli(root, anlang)
        text = combined_text(proc)
        if proc.returncode != 0 or "DIAGNOSTICS_CATALOG_OK" not in text:
            errors.append(f"self-test positive: gate failed\n{text}")
        else:
            count += 1

        # 2. Missing source error code in docs must fail.
        expect_failure("missing entry", synthetic_docs([good_unknown]),
                       ["source error code missing from docs/DIAGNOSTICS.md: E_TYPE_INVALID"])

        # 3. Example triggering a different code prefix must fail.
        wrong_unknown = entry_text("E_UNKNOWN_NAME", "未知名", "check",
                                   INVALID_EXAMPLE)
        expect_failure("wrong prefix",
                       synthetic_docs([wrong_unknown, good_invalid]),
                       ["expected diagnostic prefix E_UNKNOWN_NAME, got 'E_TYPE_INVALID'"])

        # 4. Catalog referencing a code absent from src/ must fail.
        ghost = entry_text("E_GHOST", "幽灵码", "check", UNKNOWN_EXAMPLE)
        expect_failure("extra doc code",
                       synthetic_docs([good_unknown, good_invalid, ghost]),
                       ["docs/DIAGNOSTICS.md references error code not in src/: E_GHOST"])

        # 5. Missing minimal example block must fail.
        no_example = (
            "## `E_UNKNOWN_NAME`\n\n"
            "- **名称**: 未知名\n"
            "- **阶段**: 自测\n"
            "- **触发条件**: 自测\n"
            "- **双后端一致行为**: 自测\n"
            "- **示例模式**: check\n\n"
        )
        expect_failure("missing example",
                       synthetic_docs([no_example, good_invalid]),
                       ["E_UNKNOWN_NAME: check entry needs exactly one .anl/.anlir example block"])

        # 6. Reserved entry with a real emitter in src/ must fail.
        reserved_bad = entry_text(
            "E_TYPE_INVALID", "非法类型", "reserved",
            skip_reason="自测保留码")
        expect_failure("reserved with emitter",
                       synthetic_docs([good_unknown, reserved_bad]),
                       ["E_TYPE_INVALID: documented as reserved but src/ now has an emitter"])
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return errors, count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT),
                        help="repository root to validate (default: repo root)")
    parser.add_argument("--anlang", default=None,
                        help="path to anlangc (default: ROOT/build/anlangc)")
    parser.add_argument("--skip-self-test", action="store_true",
                        help="skip the positive/negative self-tests")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    anlang = (Path(args.anlang).resolve() if args.anlang
              else root / "build" / "anlangc")
    if not anlang.is_file():
        print(f"anlangc missing: {anlang}; run make first", file=sys.stderr)
        sys.exit(1)
    sys.exit(run_catalog(root, anlang, run_self_test=not args.skip_self_test))


if __name__ == "__main__":
    main()
