#!/usr/bin/env python3
"""Top-level const export in .anh interfaces (vertical slice gate).

Covers:
- public/private top-level `(const NAME TYPE EXPR)` export to canonical .anh
  `(consts ...)` sections (sorted declarations, evaluated scalar/bool/string
  values, private constants omitted) for legacy and `--native` interfaces;
- byte-identical output for modules without public constants (hash-locked
  hello interface);
- `anh --check` and `build` sibling-.anh interface mismatch diagnostics for
  changed const name/type/value, missing/extra consts and tampered interfaces;
- cross-module use of exported constants on interpreter and native backends
  (source import and `.anh` interface import, including const-only `.anh`);
- legacy/native `.anh` negative cases: unsupported const shape types and
  malformed values report stable E_UNSUPPORTED, duplicate names report
  E_DUPLICATE_NAME, and private constants are not importable.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
HELLO = ROOT / "examples" / "hello" / "hello.anl"
HELLO_SHA256 = "4be4404fbee12633da1b4fd956ab0ebcb74e20d0c55f435da7ab87948917d9b5"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anl-anh-const-"))
COUNTS = {"positive": 0, "negative": 0, "mismatch": 0, "boundary": 0}


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


def clean_env(extra=None):
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE", "ANLANG_CLANG",
                "ANLANG_MINGW_GCC", "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD",
                "ASAN_OPTIONS", "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    env["ANLANG_MODULE_GRAPH_DIR"] = str(TMP / "mg")
    if extra:
        env.update(extra)
    return env


def run(args, cwd=None, env=None, timeout=120):
    return subprocess.run([str(ANLANG)] + [str(a) for a in args],
                          cwd=str(cwd or ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def ok(args, label, cwd=None, needles_stdout=()):
    r = run(args, cwd=cwd)
    if r.returncode != 0 or r.stderr:
        fail(label, f"rc={r.returncode}", "stdout:", r.stdout,
             "stderr:", r.stderr)
    for needle in needles_stdout:
        if isinstance(needle, str):
            needle = needle.encode()
        if needle not in r.stdout:
            fail(f"{label}: missing stdout {needle!r}", r.stdout)
    return r


def bad(args, label, needles=(), cwd=None, codes=()):
    r = run(args, cwd=cwd)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{label}: expected failure", text)
    for needle in needles:
        if needle not in text:
            fail(f"{label}: missing {needle!r}", text)
    for code in codes:
        if code not in text:
            fail(f"{label}: missing diagnostic code {code}", text)
    return r


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def run_pair(label, src):
    ri = run(["run", src])
    if ri.returncode != 0 or ri.stderr:
        fail(f"{label}: interpreter failed", ri.stdout, ri.stderr)
    exe = TMP / f"{label}.bin"
    rb = run(["build", src, "-o", exe, "--force"])
    if rb.returncode != 0 or rb.stderr:
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120)
    if rn.returncode != 0 or rn.stderr:
        fail(f"{label}: native run failed", rn.stdout, rn.stderr)
    expected = ri.stdout[:-2] if ri.stdout.endswith(b"0\n") else ri.stdout
    if rn.stdout != expected:
        fail(f"{label}: dual-backend mismatch",
             "interpreter:", ri.stdout, "native:", rn.stdout)
    COUNTS["positive"] += 1
    return expected


# ---------------------------------------------------------------------------
# 1. Export public constants in sorted order; private constants stay hidden.
# ---------------------------------------------------------------------------
case = TMP / "export"
LIB_SRC = '''(anl 1
  (module smoke.anh_lib)
  (const Z u32 7)
  (const B string (str.concat "a" "b"))
  (const P (private) u32 9)
  (const A u32 (add Z 1))
  (const FLAG bool false)
  (const HALF f64 0.5)
  (const NEG i32 (sub 0 3))
  (const UMAX u64 18446744073709551615)
  (fn get (params) (ret u32) (effects) (return A)))
'''
lib = write(case / "lib.anl", LIB_SRC)
anh1 = case / "lib1.anh"
anh2 = case / "lib2.anh"
ok(["anh", lib, "-o", anh1], "legacy anh export")
ok(["anh", lib, "-o", anh2], "legacy anh export #2")
if anh1.read_bytes() != anh2.read_bytes():
    fail("legacy anh export is non-deterministic")
text = anh1.read_text()
for needle in ["(consts", "(const A u32 8)", '(const B string "ab")',
               "(const FLAG bool false)", "(const HALF f64 0.5)",
               "(const NEG i32 -3)",
               "(const UMAX u64 18446744073709551615)",
               "(const Z u32 7)", "(fn get"]:
    if needle not in text:
        fail(f"legacy .anh missing {needle!r}", text)
if "P (private) u32 9" in text or "(const P " in text:
    fail("private const leaked into legacy .anh", text)
order = [name for name in ["A", "B", "FLAG", "HALF", "NEG", "UMAX", "Z"]]
positions = [text.index(f"(const {name} ") for name in order]
if positions != sorted(positions):
    fail("legacy .anh const declarations are not sorted", text)
ok(["anh", "--check", anh1, lib], "legacy anh --check", needles_stdout=(
    "anh check ok: smoke.anh_lib\n",))

native_path = case / "libn.anh"
ok(["anh", "--native", lib, "-o", native_path], "native anh export")
ntext = native_path.read_text()
for needle in ["(abi (version 1)", "(consts", "(const A u32 8)",
               "(const UMAX u64 18446744073709551615)",
               "(const B string \"ab\")"]:
    if needle not in ntext:
        fail(f"native .anh missing {needle!r}", ntext)
if "(const P " in ntext:
    fail("private const leaked into native .anh", ntext)
ok(["anh", "--check", native_path, lib], "native anh --check",
   needles_stdout=("anh check ok: smoke.anh_lib\n",))
COUNTS["positive"] += 1

# Private-only / no-const modules keep no (consts section and existing bytes.
private_only = write(case / "private_only.anl", '''(anl 1
  (module smoke.anh_priv_only)
  (const SECRET (private) u32 5)
  (fn get (params) (ret u32) (effects) (return SECRET)))
''')
r = ok(["anh", private_only], "private-only anh")
if b"(consts" in r.stdout:
    fail("private-only module emitted consts section", r.stdout)
plain = write(case / "plain.anl", '''(anl 1
  (module smoke.anh_plain)
  (fn get (params) (ret u32) (effects) (return (const u32 5))))
''')
r = ok(["anh", plain], "plain anh")
if b"(consts" in r.stdout:
    fail("plain module emitted consts section", r.stdout)
hello = ok(["anh", HELLO], "hello anh")
if b"(consts" in hello.stdout:
    fail("hello module emitted consts section", hello.stdout)
if hashlib.sha256(hello.stdout).hexdigest() != HELLO_SHA256:
    fail("hello .anh bytes changed", hello.stdout)
COUNTS["boundary"] += 1

# ---------------------------------------------------------------------------
# 2. {"anh --check"} and build sibling-.anh mismatch diagnostics.
# ---------------------------------------------------------------------------
proj = TMP / "gate"
plib = write(proj / "lib.anl", '''(anl 1
  (module gate.lib)
  (const BASE u32 40)
  (const HIDDEN (private) u32 2)
  (const TOTAL u32 (add BASE HIDDEN))
  (fn get (params) (ret u32) (effects) (return TOTAL)))
''')
pmain = write(proj / "main.anl", '''(anl 1
  (module gate.main)
  (import "lib.anl" (only TOTAL))
  (fn main (params) (ret u32) (effects io)
    (println TOTAL)
    (return (const u32 0))))
''')
piface = proj / "lib.anh"
ok(["anh", plib, "-o", piface], "gate generate lib.anh")
ptext = piface.read_text()
if "(const TOTAL u32 42)" not in ptext or "BASE u32 40" not in ptext:
    fail("gate .anh missing evaluated constants", ptext)
if "HIDDEN" in ptext:
    fail("gate .anh leaked private const", ptext)
ok(["anh", "--check", piface, plib], "gate matching check")

# Build with matching interface succeeds.
app0 = proj / "app0"
ok(["build", pmain, "-o", app0, "--force"], "gate build matching")
if subprocess.run([str(app0)], stdout=subprocess.PIPE).stdout != b"42\n":
    fail("gate app0 output mismatch")
COUNTS["positive"] += 1

# Tampered const value in .anh is rejected by --check and build.
bad_value = proj / "bad_value.anh"
bad_value.write_text(ptext.replace("(const TOTAL u32 42)",
                                   "(const TOTAL u32 43)"))
bad(["anh", "--check", bad_value, plib], "check tampered const value",
    ["anh check failed", "const TOTAL", "expected", "got"])
piface.write_text(ptext.replace("(const TOTAL u32 42)",
                                "(const TOTAL u32 43)"))
bad(["build", pmain, "-o", proj / "app_bad_value"],
    "build tampered const value",
    ["interface mismatch:", "const TOTAL", "lib.anh"])
if (proj / "app_bad_value").exists() or \
        (proj / "app_bad_value.anlcache").exists():
    fail("build wrote artifact or cache despite const value mismatch")
piface.write_text(ptext)
COUNTS["mismatch"] += 2

# Tampered const type/name/removal are all reported.
bad_type = proj / "bad_type.anh"
bad_type.write_text(ptext.replace("(const BASE u32 40)",
                                  "(const BASE u64 40)"))
bad(["anh", "--check", bad_type, plib], "check tampered const type",
    ["anh check failed", "const BASE", "u32", "u64"])
bad_name = proj / "bad_name.anh"
bad_name.write_text(ptext.replace("(const BASE u32 40)",
                                  "(const RENAMED u32 40)"))
bad(["anh", "--check", bad_name, plib], "check tampered const name",
    ["anh check failed", "const BASE", "const RENAMED"])
missing = proj / "missing_consts.anh"
lines = [ln for ln in ptext.splitlines(keepends=True)
         if "consts" not in ln and "(const " not in ln]
missing.write_text("".join(lines))
bad(["anh", "--check", missing, plib], "check missing consts section",
    ["anh check failed", "const TOTAL", "const BASE"])
# Extra forged public const is an unexpected entry.
forged = proj / "forged_consts.anh"
forged.write_text(ptext.replace(
    "  (consts\n", "  (consts\n    (const EXTRA u32 1)\n"))
bad(["anh", "--check", forged, plib], "check forged const",
    ["anh check failed", "const EXTRA", "unexpected in interface"])
COUNTS["mismatch"] += 4

# Source change without regenerating .anh makes build reject with interface
# mismatch (and leaves no artifact/cache).
write(plib, (proj / "lib.anl").read_text().replace(
    "(const BASE u32 40)", "(const BASE u32 41)"))
bad(["build", pmain, "-o", proj / "app_stale"],
    "build stale const source",
    ["interface mismatch:", "const BASE", "const TOTAL"])
if (proj / "app_stale").exists() or (proj / "app_stale.anlcache").exists():
    fail("build wrote artifact or cache despite stale const interface")
ok(["anh", plib, "-o", piface], "gate regenerate lib.anh")
ok(["build", pmain, "-o", proj / "app_fresh", "--force"],
   "gate build fresh")
COUNTS["mismatch"] += 1

# Native .anh tampered const value fails contract self-consistency and check.
nlib_iface = proj / "libn.anh"
ok(["anh", "--native", plib, "-o", nlib_iface], "gate generate native .anh")
ntext = nlib_iface.read_text()
tampered_native = proj / "libn_bad.anh"
tampered_native.write_text(ntext.replace("(const TOTAL u32 43)",
                                         "(const TOTAL u32 44)"))
bad(["anh", "--check", tampered_native, plib],
    "native check tampered const", ["anh check failed", "contract hash mismatch"])
COUNTS["mismatch"] += 1

# ---------------------------------------------------------------------------
# 3. Cross-module exported constraints: interpreter/native parity from .anl
#    source and from .anh interfaces (native const-only + legacy).
# ---------------------------------------------------------------------------
cross = TMP / "cross"
clib = write(cross / "clib.anl", '''(anl 1
  (module smoke.anh_cross_lib)
  (const X u32 40)
  (const P (private) u32 2)
  (const TOTAL u32 (add X P))
  (const LABEL string (str.concat "ans" "wer"))
  (const FLAG bool true)
  (const HALF f64 0.5)
  (const UMAX u64 18446744073709551615)
  (const IMIN i64 -9223372036854775808)
  (const EMPTY string "")
  (const QUOTE string (str.concat "a\\"b" "\\n"))
  (fn get_total (params) (ret u32) (effects) (return TOTAL)))
''')
cmain = write(cross / "cmain.anl", '''(anl 1
  (module smoke.anh_cross_main)
  (import "clib.anl" (only TOTAL (LABEL L) FLAG HALF UMAX IMIN EMPTY QUOTE))
  (const SUM u64 (add (cast wrap u64 TOTAL) (const u64 2)))
  (fn main (params) (ret u32) (effects io)
    (println TOTAL)
    (println L)
    (println FLAG)
    (println HALF)
    (println UMAX)
    (println IMIN)
    (println (str.len EMPTY))
    (println (str.len QUOTE))
    (println (str.eq QUOTE "a\\"b\\n"))
    (println SUM)
    (println (call smoke.anh_cross_lib.get_total))
    (return (const u32 0))))
''')
expected = (
    b"42\nanswer\ntrue\n0.5\n18446744073709551615\n-9223372036854775808\n"
    b"0\n4\ntrue\n44\n42\n"
)
got = run_pair("cross_source", cmain)
if got != expected:
    fail("cross-module source const output mismatch", got, expected)
COUNTS["boundary"] += 1

# Generate .anh for the cross module and verify it round-trips exact values.
clib_anh = cross / "clib.anh"
ok(["anh", clib, "-o", clib_anh], "cross generate clib.anh")
ctext = clib_anh.read_text()
for needle in ["(const TOTAL u32 42)", "(const LABEL string \"answer\")",
               "(const FLAG bool true)", "(const HALF f64 0.5)",
               "(const UMAX u64 18446744073709551615)",
               "(const IMIN i64 -9223372036854775808)",
               "(const EMPTY string \"\")",
               '(const QUOTE string "a\\"b\\n")']:
    if needle not in ctext:
        fail(f"cross .anh missing {needle!r}", ctext)
if "(const P " in ctext:
    fail("cross .anh leaked private const", ctext)
ok(["anh", "--check", clib_anh, clib], "cross .anh check")

# Const-only native .anh interface: import, run interpreter, build native and
# native-run without requiring a binary library.
nconst_src = write(cross / "nconst.anl", '''(anl 1
  (module smoke.anh_nconst)
  (const ANSWER u32 42)
  (const WORD string "native-const")
  (const BIG u64 18446744073709551615)
  (const SECRET (private) u32 1)
  (fn hidden (private) (params) (ret u32) (effects) (return SECRET)))
''')
nconst_iface = cross / "nconst.anh"
ok(["anh", "--native", nconst_src, "-o", nconst_iface], "native const-only anh")
nconst_text = nconst_iface.read_text()
if "(const ANSWER u32 42)" not in nconst_text or "SECRET" in nconst_text:
    fail("native const-only .anh wrong exports", nconst_text)
nconsumer = write(cross / "nconsumer.anl", '''(anl 1
  (module smoke.anh_nconsumer)
  (import "nconst.anh" (only ANSWER WORD BIG))
  (fn main (params) (ret u32) (effects io)
    (println ANSWER)
    (println WORD)
    (println BIG)
    (println (eq BIG (const u64 18446744073709551615)))
    (return (const u32 0))))
''')
n_expected = b"42\nnative-const\n18446744073709551615\ntrue\n"
ngot = run_pair("native_anh_const_only", nconsumer)
if ngot != n_expected:
    fail("native .anh const consumer mismatch", ngot)
# Same .anh import must not require an .anlo binary in build/native-run.
ok(["native-run", nconsumer], "native-run const-only .anh",
   needles_stdout=(n_expected,))
COUNTS["positive"] += 1

# Legacy .anh import carries types/functions/consts and private is not
# importable (any module has at least one function so the interpreter rejects
# legacy function imports as native imports; build and check consume consts).
legacy_src = write(cross / "legacy.anl", '''(anl 1
  (module smoke.anh_legacy)
  (const LEG u32 11)
  (const LP (private) u32 2)
  (const LSTR string "legacy")
  (fn pubfn (params) (ret u32) (effects) (return LEG)))
''')
legacy_iface = cross / "legacy.anh"
ok(["anh", legacy_src, "-o", legacy_iface], "legacy const anh")
legacy_consumer = write(cross / "legacy_consumer.anl", '''(anl 1
  (module smoke.anh_legacy_consumer)
  (import "legacy.anh" (only LEG LSTR))
  (fn main (params) (ret u32) (effects io)
    (println LEG)
    (println LSTR)
    (return (const u32 0))))
''')
ok(["check", legacy_consumer], "legacy .anh check import")
ok(["build", legacy_consumer, "-o", cross / "legacy_app", "--force"],
   "legacy .anh build import")
if subprocess.run([str(cross / "legacy_app")], stdout=subprocess.PIPE).stdout \
        != b"11\nlegacy\n":
    fail("legacy .anh consumer output mismatch")
bad(["check", write(cross / "legacy_priv.anl", '''(anl 1
  (module smoke.anh_legacy_priv)
  (import "legacy.anh" (only LP))
  (fn main (params) (ret u32) (effects) (return LP)))
''')], "legacy private const import", ["imported name is not exported"])
COUNTS["negative"] += 1
COUNTS["positive"] += 1

# Native private const is likewise not importable.
bad(["check", write(cross / "npriv.anl", '''(anl 1
  (module smoke.anh_npriv)
  (import "nconst.anh" (only SECRET))
  (fn main (params) (ret u32) (effects) (return SECRET)))
''')], "native private const import", ["imported name is not exported"])
COUNTS["negative"] += 1

# ---------------------------------------------------------------------------
# 4. Negative source and .anh cases: duplicate names, illegal types and
#    unsupported const shapes produce stable diagnostics (never ignored).
# ---------------------------------------------------------------------------
dup = write(case / "dup.anl", '''(anl 1 (module smoke.anh_dup)
  (const X u32 1) (const X u32 2)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
bad(["anh", dup], "source duplicate const", ["duplicate top-level const"],
    codes=("E_DUPLICATE_NAME",))
illegal = write(case / "illegal.anl", '''(anl 1 (module smoke.anh_illegal)
  (type struct P (field x u32))
  (const X P (const u32 1))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
bad(["anh", illegal], "source illegal const type", ["unsupported top-level const type"],
    codes=("E_UNSUPPORTED",))
i128src = write(case / "i128.anl", '''(anl 1 (module smoke.anh_i128)
  (const X i128 1)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
bad(["anh", i128src], "source i128 const type",
    ["128-bit integer types (i128/u128) are not supported"],
    codes=("E_UNSUPPORTED",))
dupfn = write(case / "dupfn.anl", '''(anl 1 (module smoke.anh_dupfn)
  (const main u32 1)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
bad(["anh", dupfn], "source const/function duplicate", ["duplicate"],
    codes=("E_DUPLICATE_NAME",))
COUNTS["negative"] += 4

# Malformed/unsupported consts inside .anh interfaces are rejected on import
# with stable diagnostics rather than silently dropped.
bad_native_type = cross / "bad_native_type.anh"
bad_native_type.write_text(nconst_text.replace("(const ANSWER u32 42)",
                                               "(const ANSWER unit 42)"))
bad(["check", write(cross / "bad_native_type_user.anl", '''(anl 1
  (module smoke.anh_bad_native)
  (import "bad_native_type.anh" (only ANSWER))
  (fn main (params) (ret u32) (effects) (return ANSWER)))
''')], "native .anh unsupported const type",
    ["unsupported const type unit"], codes=("E_UNSUPPORTED",))
bad_native_val = cross / "bad_native_val.anh"
bad_native_val.write_text(nconst_text.replace("(const ANSWER u32 42)",
                                              '(const ANSWER u32 "bad")'))
bad(["check", write(cross / "bad_native_val_user.anl", '''(anl 1
  (module smoke.anh_bad_native_val)
  (import "bad_native_val.anh" (only ANSWER))
  (fn main (params) (ret u32) (effects) (return ANSWER)))
''')], "native .anh unsupported const value",
    ["unsupported const value"], codes=("E_UNSUPPORTED",))
bad_native_dup = cross / "bad_native_dup.anh"
bad_native_dup.write_text(nconst_text.replace(
    "  (consts\n", "  (consts\n    (const ANSWER u32 1)\n"))
bad(["check", write(cross / "bad_native_dup_user.anl", '''(anl 1
  (module smoke.anh_bad_native_dup)
  (import "bad_native_dup.anh" (only ANSWER))
  (fn main (params) (ret u32) (effects) (return ANSWER)))
''')], "native .anh duplicate const", ["duplicate const ANSWER"],
    codes=("E_DUPLICATE_NAME",))
bad_legacy_type = cross / "bad_legacy_type.anh"
bad_legacy_type.write_text(legacy_iface.read_text().replace(
    "(const LEG u32 11)", "(const LEG unit 11)"))
bad(["check", write(cross / "bad_legacy_type_user.anl", '''(anl 1
  (module smoke.anh_bad_legacy)
  (import "bad_legacy_type.anh" (only LEG))
  (fn main (params) (ret u32) (effects) (return LEG)))
''')], "legacy .anh unsupported const",
    ["unsupported const"], codes=("E_UNSUPPORTED",))
bad_legacy_dup = cross / "bad_legacy_dup.anh"
bad_legacy_dup.write_text(legacy_iface.read_text().replace(
    "(const LEG u32 11)", "(const LEG u32 11)\n    (const LEG u32 12)"))
bad(["check", write(cross / "bad_legacy_dup_user.anl", '''(anl 1
  (module smoke.anh_bad_legacy_dup)
  (import "bad_legacy_dup.anh" (only LEG))
  (fn main (params) (ret u32) (effects) (return LEG)))
''')], "legacy .anh duplicate const", ["duplicate const"],
    codes=("E_DUPLICATE_NAME",))
COUNTS["negative"] += 5

# Invalid legacy/native interface structure with malformed consts fails cleanly.
for name, content in [
    ("bad_legacy_shape.anh", b"(anh 1 (module x) (consts (const A)) (types) (functions))"),
    ("bad_native_shape.anh", b"(anh 1 (module x) (abi (version 1)) (consts (const A)) (types) (functions))"),
]:
    p = cross / name
    p.write_bytes(content)
    bad(["anh", "--check", p, legacy_src], f"malformed interface {name}",
        ["anh check failed"])
    user = write(cross / f"use_{name}.anl", f'''(anl 1
  (module smoke.anh_bad_shape)
  (import "{name}" (only A))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    bad(["check", user], f"malformed interface import {name}",
        ["native interface"] if "native" in name else ["interface"])
COUNTS["negative"] += 2

shutil.rmtree(TMP, ignore_errors=True)
print(f"ANH_CONST_OK: {COUNTS['positive']} positives, "
      f"{COUNTS['negative']} negatives, {COUNTS['mismatch']} mismatches, "
      f"{COUNTS['boundary']} boundaries")
