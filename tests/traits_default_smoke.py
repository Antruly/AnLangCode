#!/usr/bin/env python3
"""BA-005 stage 3 trait default method bodies smoke test.

Covers:
- trait method bodies with Self/parameters/pure functions, omitted impl
  methods falling back to defaults, impl overrides, multi-impl selection,
  default bodies composing pure trait methods via call.trait;
- required-method missing, override signature/effect mismatch, coherence,
  orphan rule, and impure default body diagnostics with stable codes;
- cross-module import expansion and .anh contract retention (trait default
  body changes are detected, impl-only body changes are not, trait-free
  interfaces stay unchanged, native ABI still rejects public traits);
- interpreter vs LLVM native parity, deterministic emit-llvm erasure,
  .anlir Core default bodies, and ASan/LSan runs with the sanitized compiler
  build and native binaries.
Prints TRAIT_DEFAULT_OK on success.
"""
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
ANLANG_SAN = ROOT / "build-san" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make traits-default-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-default-"))
PAIR_COUNT = 0
NEG_COUNT = 0
CONTRACT_COUNT = 0
SAN_COUNT = 0


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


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


def asan_env():
    env = clean_env()
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    return env


def san_env():
    env = clean_env()
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1:abort_on_error=1"
    env["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
    return env


def run(args, env=None, exe=ANLANG, timeout=180):
    return subprocess.run([str(exe)] + [str(a) for a in args], cwd=str(ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def check_no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "AddressSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "SUMMARY: "):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def write_src(name, source, filename="main.anl"):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    p = d / filename
    p.write_text(source, encoding="utf-8")
    return p


def check_dual(label, path, expected_stdout, expected_ret=0):
    global PAIR_COUNT
    rc = run(["check", path])
    text = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    if rc.returncode != 0 or "check ok:" not in text:
        fail(f"{label}: check failed", text)
    ri = run(["run", path])
    expected = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != 0 or ri.stderr or ri.stdout != expected:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}",
             "stdout: " + repr(ri.stdout),
             "expected: " + repr(expected),
             "stderr: " + ri.stderr.decode("utf-8", "replace"))
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run(["build", path, "-o", exe, "--force"])
    if rb.returncode != 0 or rb.stderr:
        fail(f"{label}: native build failed",
             rb.stdout.decode("utf-8", "replace"),
             rb.stderr.decode("utf-8", "replace"))
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    check_no_sanitizer(label, rn.stderr)
    if rn.returncode != expected_ret or rn.stdout != expected_stdout or rn.stderr:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode} expected={expected_ret}",
             "stdout: " + repr(rn.stdout),
             "expected: " + repr(expected_stdout),
             "stderr: " + rn.stderr.decode("utf-8", "replace"))
    PAIR_COUNT += 1


def expect_diag(label, path, code, message_substr, rule):
    global NEG_COUNT
    r = run(["check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{label}: expected failure ({code})", text)
    first = text.splitlines()[0] if text.splitlines() else ""
    if code not in first or f"[{rule}]" not in first:
        fail(f"{label}: wrong diagnostic", first, text)
    if message_substr not in text:
        fail(f"{label}: missing message {message_substr!r}", text)
    if "clang" in text or "defined with type" in text:
        fail(f"{label}: leaked backend diagnostic", text)
    NEG_COUNT += 1
    rj = run(["--json", "check", path])
    textj = (rj.stdout + rj.stderr).decode("utf-8", "replace")
    if rj.returncode == 0:
        fail(f"{label}: expected JSON failure", textj)
    found = False
    for line in textj.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (obj.get("code") == code and obj.get("rule") == rule and
                isinstance(obj.get("line"), int) and
                isinstance(obj.get("column"), int)):
            found = True
            break
    if not found:
        fail(f"{label}: JSON diagnostic missing", textj)
    NEG_COUNT += 1


def test_positive():
    p = write_src("default_const", '''(anl 1
  (module smoke.dm_default_const)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (const bool true))))
  (impl Eq u64)
  (fn main (params) (ret u32) (effects io)
    (if (call.trait Eq eq (const u64 1) (const u64 2))
      (println "default-true") (println "bad"))
    (return (const u32 0))))
''')
    check_dual("default_body_const", p, b"default-true\n")

    p = write_src("default_params", '''(anl 1
  (module smoke.dm_default_params)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (eq a b))))
  (impl Eq u64)
  (impl Eq bool)
  (fn main (params) (ret u32) (effects io)
    (if (call.trait Eq eq (const u64 7) (const u64 7))
      (println "u64-eq") (println "u64-ne"))
    (if (call.trait Eq eq (const bool true) (const bool false))
      (println "bool-eq") (println "bool-ne"))
    (return (const u32 0))))
''')
    check_dual("default_body_self_params", p, b"u64-eq\nbool-ne\n")

    p = write_src("default_return", '''(anl 1
  (module smoke.dm_default_return)
  (type struct S (field x u32))
  (trait Id
    (fn id (params (x Self)) (ret Self) (effects)
      (return x)))
  (impl Id u64)
  (impl Id S)
  (fn main (params) (ret u32) (effects io)
    (println (call.trait Id id (const u64 9)))
    (let s (make S (field x (const u32 7))))
    (let t (call.trait Id id s))
    (println (get t x))
    (drop t)
    (return (const u32 0))))
''')
    check_dual("default_body_returns_self_param", p, b"9\n7\n")

    p = write_src("default_helper", '''(anl 1
  (module smoke.dm_default_helper)
  (fn always (type-params (T)) (params (x T)) (ret bool) (effects)
    (return (const bool true)))
  (fn yes (params) (ret bool) (effects) (return (const bool true)))
  (trait P
    (fn p (params (x Self)) (ret bool) (effects)
      (return (and (call (inst always Self) x) (call yes)))))
  (impl P u64)
  (fn main (params) (ret u32) (effects io)
    (if (call.trait P p (const u64 42))
      (println "helper-ok") (println "bad"))
    (return (const u32 0))))
''')
    check_dual("default_body_pure_helper", p, b"helper-ok\n")

    p = write_src("default_compose", '''(anl 1
  (module smoke.dm_default_compose)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects))
    (fn ne (params (a Self) (b Self)) (ret bool) (effects)
      (return (not (call.trait Eq eq a b)))))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (fn main (params) (ret u32) (effects io)
    (if (call.trait Eq ne (const u64 1) (const u64 2))
      (println "ne-true") (println "bad"))
    (if (call.trait (Eq u64) ne (const u64 1) (const u64 1))
      (println "bad") (println "ne-false"))
    (return (const u32 0))))
''')
    check_dual("default_body_composes_trait_call", p, b"ne-true\nne-false\n")

    p = write_src("override", '''(anl 1
  (module smoke.dm_override)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (const bool true))))
  (impl Eq u64)
  (impl Eq bool
    (fn eq (params (a bool) (b bool)) (ret bool) (effects)
      (return (eq a b))))
  (fn main (params) (ret u32) (effects io)
    (if (call.trait Eq eq (const u64 1) (const u64 2))
      (println "u64-default") (println "bad"))
    (if (call.trait Eq eq (const bool true) (const bool true))
      (println "bool-eq") (println "bad"))
    (if (call.trait Eq eq (const bool true) (const bool false))
      (println "bad") (println "bool-ne"))
    (return (const u32 0))))
''')
    check_dual("impl_overrides_default", p,
               b"u64-default\nbool-eq\nbool-ne\n")

    p = write_src("sizeof_self", '''(anl 1
  (module smoke.dm_sizeof)
  (trait Size
    (fn size (params) (ret u64) (effects)
      (let n (sizeof Self))
      (return n)))
  (impl Size u64)
  (impl Size bool)
  (fn main (params) (ret u32) (effects io)
    (println (call.trait (Size u64) size))
    (println (call.trait (Size bool) size))
    (return (const u32 0))))
''')
    check_dual("default_body_uses_self_sizeof", p, b"8\n1\n")

    # Import expansion preserves trait default bodies and module constants.
    lib = write_src("xmod_lib", '''(anl 1
  (module smoke.dm_xlib)
  (const ANSWER u64 42)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (const bool true))))
  (trait Positive
    (fn positive (params (x Self)) (ret bool) (effects)
      (return (eq ANSWER ANSWER))))
  (impl Eq u64)
  (impl Positive u64)
  (fn helper (params (a u64) (b u64)) (ret bool) (effects)
    (return (call.trait Eq eq a b))))
''', "lib.anl")
    main = write_src("xmod_main", '''(anl 1
  (module smoke.dm_xmain)
  (import "lib.anl" (only helper Positive))
  (fn main (params) (ret u32) (effects io)
    (if (call helper (const u64 1) (const u64 2))
      (println "xmod-default") (println "bad"))
    (if (call.trait Positive positive (const u64 3))
      (println "xmod-const") (println "bad"))
    (return (const u32 0))))
''')
    # Copy lib next to main.
    (main.parent / "lib.anl").write_bytes(lib.read_bytes())
    check_dual("cross_module_import_default", main,
               b"xmod-default\nxmod-const\n")

    # Core .anlir default bodies are accepted as well.
    core = write_src("core", '''(anlir 1
  (module smoke.dm_core)
  (types
    (trait Eq
      (fn eq (params (a Self) (b Self)) (ret bool) (effects)
        (blocks
          (block @entry
            (let %0 (const bool true))
            (return %0)))))
    (impl Eq u64))
  (functions
    (fn main (params) (ret u32) (effects io)
      (blocks
        (block @entry
          (let %0 (const u64 1))
          (let %1 (const u64 2))
          (let %2 (call.trait (Eq u64) eq %0 %1))
          (switch %2 (case true @yes) (case false @no))
        )
        (block @yes (print "core-default\\n") (let %3 (const u32 0)) (return %3))
        (block @no (let %4 (const u32 0)) (return %4)))))
  )
''', "main.anlir")
    check_dual("core_anlir_default_body", core, b"core-default\n")

    # LLVM determinism and trait erasure.
    ll1 = run(["emit-llvm", p])
    ll2 = run(["emit-llvm", p])
    if (ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or
            ll2.stderr or not ll1.stdout or ll1.stdout != ll2.stdout):
        fail("emit-llvm determinism failed", ll1.stderr, ll2.stderr)
    if b"anl_impl_" not in ll1.stdout:
        fail("emit-llvm missing anl_impl_ symbols")
    for forbidden in (b"call.trait", b"(type-params", b"vtable", b"Self"):
        if forbidden in ll1.stdout:
            fail(f"emit-llvm leaked {forbidden!r}")
    global CONTRACT_COUNT
    CONTRACT_COUNT += 1


def test_negative():
    global CONTRACT_COUNT
    cases = [
        ("missing_required", "E_TRAIT_METHOD",
         "impl Eq u64 is missing method eq", "TYPE", '''(anl 1
  (module smoke.dm_neg_missing)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects))
    (fn ne (params (a Self) (b Self)) (ret bool) (effects)
      (return (const bool true))))
  (impl Eq u64)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("override_bad_param", "E_TRAIT_METHOD",
         "method eq has incompatible signature", "TYPE", '''(anl 1
  (module smoke.dm_neg_param)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (const bool true))))
  (impl Eq u64
    (fn eq (params (a u64) (b bool)) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("override_bad_ret", "E_TRAIT_METHOD",
         "method eq has incompatible signature", "TYPE", '''(anl 1
  (module smoke.dm_neg_ret)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (const bool true))))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret u32) (effects)
      (return (const u32 0))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("override_bad_effect", "E_EFFECT_MISMATCH",
         "operation effect is not allowed", "EFFECT", '''(anl 1
  (module smoke.dm_neg_effect)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (const bool true))))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects io)
      (return (eq a b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("coherence_default", "E_IMPL_CONFLICT",
         "conflicting impl of trait Eq for type u64", "TYPE", '''(anl 1
  (module smoke.dm_neg_conflict)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (const bool true))))
  (impl Eq u64)
  (impl Eq u64)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("impure_builtin_body", "E_EFFECT_MISMATCH",
         "trait default method body must only use Self, parameters, and pure functions",
         "EFFECT", '''(anl 1
  (module smoke.dm_neg_impure)
  (trait Bad
    (fn bad (params (x Self)) (ret bool) (effects)
      (println x)
      (return (const bool true))))
  (impl Bad u64)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("impure_call_body", "E_EFFECT_MISMATCH",
         "trait default method body must only call pure functions", "EFFECT",
         '''(anl 1
  (module smoke.dm_neg_impure_call)
  (fn side (params) (ret bool) (effects io)
    (println "side")
    (return (const bool true)))
  (trait Bad
    (fn bad (params (x Self)) (ret bool) (effects)
      (return (call side))))
  (impl Bad u64)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
    ]
    for label, code, msg, rule, src in cases:
        path = write_src("neg_" + label, src)
        expect_diag(label, path, code, msg, rule)

    # Orphan impl with a defaulted method still reports E_ORPHAN_IMPL.
    d = TMP / "neg_orphan"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.dm_orphlib)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (const bool true))))
  (type struct S (field x u32)))
''', encoding="utf-8")
    m = d / "main.anl"
    m.write_text('''(anl 1
  (module smoke.dm_orphmain)
  (import "lib.anl" (only Eq S))
  (impl Eq S)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    expect_diag("orphan_default_impl", m, "E_ORPHAN_IMPL",
                "orphan impl of trait Eq for foreign type S", "TYPE")

    # Command matrix for missing required method: no output artifacts.
    bad = TMP / "neg_missing_required" / "main.anl"
    for cmd in ("check", "run", "parse"):
        r = run([cmd, bad])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode == 0 or "E_TRAIT_METHOD" not in text:
            fail(f"command matrix {cmd} failed", text)
        if cmd == "run" and r.stdout:
            fail("run produced stdout before trait method rejection", r.stdout)
        CONTRACT_COUNT += 1
    ll = TMP / "cmd" / "bad.ll"
    ll.parent.mkdir(exist_ok=True)
    r = run(["emit-llvm", bad, ll])
    if r.returncode == 0 or ll.exists():
        fail("emit-llvm wrote IR for missing impl method")
    exe = TMP / "cmd" / "bad.bin"
    r = run(["build", bad, "-o", exe])
    if r.returncode == 0 or exe.exists():
        fail("build produced binary for missing impl method")
    CONTRACT_COUNT += 2


def test_anh_contract():
    global CONTRACT_COUNT
    d = TMP / "anh_contract"
    d.mkdir()
    lib = d / "lib.anl"
    lib.write_text('''(anl 1
  (module smoke.dm_anh_lib)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (const bool true))))
  (impl Eq u64)
  (impl Eq bool
    (fn eq (params (a bool) (b bool)) (ret bool) (effects)
      (return (eq a b))))
  (fn helper (params (a u64) (b u64)) (ret bool) (effects)
    (return (call.trait Eq eq a b))))
''', encoding="utf-8")
    anh1 = d / "lib.anh"
    anh2 = d / "lib2.anh"
    for out in (anh1, anh2):
        r = run(["anh", lib, "-o", out])
        if r.returncode != 0 or r.stderr:
            fail("anh generation failed", r.stdout, r.stderr)
    if anh1.read_bytes() != anh2.read_bytes():
        fail("anh output is not deterministic")
    text = anh1.read_text()
    for needle in ("(traits", "(trait Eq", "(impl Eq u64)",
                   "(impl Eq bool", "(const bool true)",
                   "(blocks"):
        if needle not in text:
            fail(f"anh missing trait contract text {needle!r}", text)
    r = run(["anh", "--check", anh1, lib])
    if r.returncode != 0 or b"anh check ok: smoke.dm_anh_lib" not in r.stdout:
        fail("anh --check failed for matching trait source", r.stdout, r.stderr)

    # Trait default body change must be detected.
    changed = d / "lib_default_changed.anl"
    changed.write_text(lib.read_text().replace(
        "(return (const bool true))", "(return (const bool false))", 1),
        encoding="utf-8")
    r = run(["anh", "--check", anh1, changed])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "trait Eq" not in err:
        fail("anh --check missed trait default body change", err)
    CONTRACT_COUNT += 1

    # Implementation-only body change does not change the contract.
    impl_changed = d / "lib_impl_changed.anl"
    impl_changed.write_text(lib.read_text().replace(
        "(return (eq a b))", "(return (ne a b))", 1), encoding="utf-8")
    r = run(["anh", "--check", anh1, impl_changed])
    if r.returncode != 0:
        fail("anh --check reacted to impl-only body change",
             r.stderr.decode("utf-8", "replace"))
    CONTRACT_COUNT += 1

    # Stale .anh rejects build verification for an imported module.
    main = d / "main.anl"
    main.write_text('''(anl 1
  (module smoke.dm_anh_main)
  (import "lib.anl" (only helper))
  (fn main (params) (ret u32) (effects io)
    (if (call helper (const u64 1) (const u64 2))
      (println "anh-default") (println "bad"))
    (return (const u32 0))))
''', encoding="utf-8")
    r = run(["build", main, "-o", d / "app.bin", "--force"])
    if r.returncode != 0:
        fail("build with matching trait .anh failed", r.stdout, r.stderr)
    shutil.copyfile(changed, lib)
    r = run(["build", main, "-o", d / "app2.bin", "--force"])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "interface mismatch" not in err or "trait Eq" not in err:
        fail("build accepted stale trait default .anh", err)
    CONTRACT_COUNT += 1

    # Malformed traits section is rejected.
    bad_anh = d / "bad.anh"
    bad_anh.write_text(anh1.read_text().replace("(trait Eq", "(oops Eq", 1),
                        encoding="utf-8")
    r = run(["anh", "--check", bad_anh, lib])
    if r.returncode == 0 or "invalid interface structure" not in r.stderr.decode(
            "utf-8", "replace"):
        fail("malformed traits .anh accepted", r.stdout, r.stderr)
    CONTRACT_COUNT += 1

    # Trait-free .anh output has no traits/impls sections.
    hello = ROOT / "examples" / "hello" / "hello.anl"
    r = run(["anh", hello])
    if r.returncode != 0:
        fail("hello anh failed", r.stderr)
    if b"(traits" in r.stdout or b"(impls" in r.stdout:
        fail("trait-free .anh gained traits/impls sections", r.stdout)
    CONTRACT_COUNT += 1

    # Native ABI explicitly rejects public traits/impls.
    r = run(["anh", "--native", lib])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "public trait" not in err:
        fail("native .anh accepted public trait", r.stdout, r.stderr)
    CONTRACT_COUNT += 1


def test_sanitized_compiler():
    global SAN_COUNT
    ok = write_src("san_ok", '''(anl 1
  (module smoke.dm_san)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (eq a b))))
  (impl Eq u64)
  (fn main (params) (ret u32) (effects io)
    (if (call.trait Eq eq (const u64 5) (const u64 5))
      (println "san-ok") (println "bad"))
    (return (const u32 0))))
''')
    r = run(["check", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized check", r.stderr)
    if r.returncode != 0 or b"check ok:" not in r.stdout:
        fail("sanitized compiler check failed", r.stdout, r.stderr)
    r = run(["run", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized run", r.stderr)
    if r.returncode != 0 or r.stdout != b"san-ok\n0\n":
        fail("sanitized compiler run mismatch", r.stdout, r.stderr)
    r = run(["lower", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized lower", r.stderr)
    if r.returncode != 0 or b"anlir 1" not in r.stdout:
        fail("sanitized compiler lower failed", r.stdout, r.stderr)
    bad = TMP / "neg_override_bad_param" / "main.anl"
    r = run(["check", bad], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized negative", r.stderr)
    if r.returncode == 0 or b"E_TRAIT_METHOD" not in r.stderr:
        fail("sanitized compiler negative mismatch", r.stdout, r.stderr)
    SAN_COUNT += 4


def main():
    test_positive()
    test_negative()
    test_anh_contract()
    test_sanitized_compiler()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAIT_DEFAULT_OK: {PAIR_COUNT} dual-backend positive checks, "
          f"{NEG_COUNT} negative diagnostic checks, {CONTRACT_COUNT} contract "
          f"checks, {SAN_COUNT} sanitized compiler checks, {asan_note}")
    print("traits default smoke ok")


if __name__ == "__main__":
    main()
