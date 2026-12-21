#!/usr/bin/env python3
"""Verify std.gstrmap generic string-key map module on interpreter and native backends."""
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(*args, cwd=ROOT, env=None):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(cwd),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env)


def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def split_interp(stdout, expected):
    if stdout == expected + b"0\n":
        return stdout.splitlines()[:-1]
    if stdout == expected:
        return stdout.splitlines()
    return None


ANLS = ROOT / "anlang" / "lib" / "std"
module_text = (ANLS / "gstrmap.anl").read_text()
for forbidden in ("unsafe", "ptr."):
    if forbidden in module_text:
        fail(f"gstrmap.anl contains forbidden token {forbidden!r}")
print("gstrmap.anl source check: no unsafe/ptr.* tokens")

# ---------------------------------------------------------------------------
# Expected stdout.
# ---------------------------------------------------------------------------
expected_lines = [
    "helpers",
    "1048576",
    "8",
    "72",
    "32",
    "524288",
    "7454429843038498817",
    "256",
    "512",
    "16777216",
    "16777216",
    "true", "true", "true", "false",
    "11", "11", "22", "22",
    "32", "16777216", "32", "64", "16777216",
    "17280346270528514342",
    "17855485835299497893",
    "2359138498798950578",
    "2", "3", "5",
    "u16 fresh ok",
    "helpers ok",
    "new",
    "8", "8", "8", "16", "16",
    "1048576", "1", "true",
    "new ok",
]
for label, base, fb, fba, fbb, fbu16 in [
    ("u8", 10, 200, 11, 12, 13),
    ("u32", 1000, 3000000000, 21, 22, 23),
    ("u64", 100000, 9000000000000, 31, 32, 33),
]:
    expected_lines.extend([
        label,
        "8", "5", str(fb),
        "5",
        str(base + 10), str(base + 2), str(base),
        str(base + 3), str(base + 4),
        str(fb),
        str(fba), str(fbb), str(fbu16),
        "true",
        "values ok",
    ])
expected_lines.extend([
    "full",
    "16",
    "8",
    "false",
    "33",
    "7",
    "full ok",
    "keycopy",
    "true", "false", "901",
    "10", "55", "901", "true",
    "keycopy ok",
    "invalid",
    "0", "0", "false", "77", "false",
    "invalid ok",
    "forged",
    "false", "0", "0", "false", "55", "false", "true",
    "forged ok",
    "corrupt",
    "corrupt ok",
    "free", "1", "8",
    "free ok",
])

# ---------------------------------------------------------------------------
# Stage B generated source and expected output.
# ---------------------------------------------------------------------------
remove_anl_parts = []
for label in ("u8", "u32", "u64"):
    remove_anl_parts.append(f'''  (fn test_remove_{label}
    (params) (ret unit) (effects io alloc abort)
    (println "remove-{label}")
    (let m (call new (const u64 8)))
    (call assert_true (call (inst put {label}) m "r0" (const {label} 10)))
    (call assert_true (call (inst put {label}) m "r1" (const {label} 11)))
    (call assert_true (call (inst put {label}) m "r2" (const {label} 12)))
    (call assert_true (call (inst put {label}) m "r3" (const {label} 13)))
    (call assert_eq_u64 (call len m) (const u64 4))
    (let snap (bytes.to_string m))
    (call assert_false (call remove m "missing"))
    (call assert_true (str.eq (bytes.to_string m) snap))
    (call assert_false (call remove (const i64 0) "r0"))
    (call assert_true (call remove m "r1"))
    (call assert_false (call contains m "r1"))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or {label}) m "r1" (const {label} 99)))
      (const u64 99))
    (call assert_eq_u64 (call len m) (const u64 3))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 24) (const u64 999))
      (const u64 1))
    (let snap2 (bytes.to_string m))
    (call assert_false (call remove m "r1"))
    (call assert_true (str.eq (bytes.to_string m) snap2))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or {label}) m "r0" (const {label} 0)))
      (const u64 10))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or {label}) m "r2" (const {label} 0)))
      (const u64 12))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or {label}) m "r3" (const {label} 0)))
      (const u64 13))
    (let kl_before (bytes.load_u64_le m (const u64 56) (const u64 0)))
    (call assert_true (call (inst put {label}) m "r1" (const {label} 21)))
    (call assert_eq_u64 (call len m) (const u64 4))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 24) (const u64 999))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 56) (const u64 0))
      (add kl_before (const u64 2)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or {label}) m "r1" (const {label} 0)))
      (const u64 21))
    (call assert_true (call remove m "r0"))
    (call assert_true (call remove m "r1"))
    (call assert_true (call remove m "r2"))
    (call assert_true (call remove m "r3"))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 24) (const u64 999))
      (const u64 4))
    (call assert_false (call contains m "r0"))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or {label}) m "r2" (const {label} 77)))
      (const u64 77))
    (call println_u64 (call len m))
    (call println_u64 (bytes.load_u64_le m (const u64 24) (const u64 999)))
    (call println_bool (call contains m "r1"))
    (call println_u64
      (cast wrap u64 (call (inst get_or {label}) m "r2" (const {label} 77))))
    (call free m)
    (println "remove ok")
    (return (const unit)))
''')
    expected_lines.extend([
        f"remove-{label}",
        "0", "4", "false", "77",
        "remove ok",
    ])

growth_puts_0_5 = "\n".join(
    f'    (call assert_true (call (inst put u32) m "g{i}" (const u32 {100 + i})))'
    for i in range(6))
growth_puts_7_11 = "\n".join(
    f'    (call assert_true (call (inst put u32) m "g{i}" (const u32 {100 + i})))'
    for i in range(7, 12))
growth_checks = "\n".join(
    f'''    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) m "g{i}" (const u32 0)))
      (const u64 {100 + i}))'''
    for i in range(13))
growth_anl = f'''  (fn test_growth
    (params) (ret unit) (effects io alloc abort)
    (let m (call new (const u64 8)))
{growth_puts_0_5}
    (call assert_eq_u64 (call capacity m) (const u64 8))
    (call assert_eq_u64 (call len m) (const u64 6))
    (call assert_true (call (inst put u32) m "g6" (const u32 106)))
    (call assert_eq_u64 (call capacity m) (const u64 16))
    (call assert_eq_u64 (call len m) (const u64 7))
{growth_puts_7_11}
    (call assert_eq_u64 (call capacity m) (const u64 16))
    (call assert_eq_u64 (call len m) (const u64 12))
    (call assert_true (call (inst put u32) m "g12" (const u32 112)))
    (call assert_eq_u64 (call capacity m) (const u64 32))
    (call assert_eq_u64 (call len m) (const u64 13))
{growth_checks}
    (println "growth")
    (call println_u64 (call capacity m))
    (call println_u64 (call len m))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "g0" (const u32 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "g6" (const u32 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "g12" (const u32 0))))
    (call free m)
    (println "growth ok")
    (return (const unit)))
'''
expected_lines.extend([
    "growth",
    "32", "13", "100", "106", "112",
    "growth ok",
])

fuzz_keys = [""] + [chr(ord("a") + i) for i in range(15)]
assert len(fuzz_keys) == 16
fuzz_key_zero = '    (if (eq i (const u64 0)) (do (return "")) (do))'
fuzz_key_rest = "\n".join(
    f'    (if (eq i (const u64 {idx})) (do (return "{key}")) (do))'
    for idx, key in enumerate(fuzz_keys[1:], start=1))
fuzz_key_anl = f'''  (fn fuzz_key
    (params (i u64)) (ret string) (effects alloc)
{fuzz_key_zero}
{fuzz_key_rest}
    (return "{fuzz_keys[-1]}"))
'''
FUZZ_STEPS = 40
FUZZ_SEED = 0x67737472
FUZZ_MUL = 6364136223846793005
FUZZ_INC = 1442695040888963407
MASK64 = (1 << 64) - 1
fuzz_anl_parts = [fuzz_key_anl]
fuzz_expected = []
for label, ty, vmask in (("u8", "u8", 0xff),
                         ("u32", "u32", 0xffffffff),
                         ("u64", "u64", MASK64)):
    fuzz_anl_parts.append(f'''  (fn test_fuzz_{label}
    (params) (ret unit) (effects io alloc abort)
    (println "fuzz-{label}")
    (let m (call new (const u64 8)))
    (let x (const u64 {FUZZ_SEED}))
    (let step (const u64 0))
    (while (lt step (const u64 {FUZZ_STEPS})) (do
      (set x (add (mul x (const u64 {FUZZ_MUL}))
        (const u64 {FUZZ_INC})))
      (let op (band (shr x (const u64 60)) (const u64 7)))
      (let kidx (band (shr x (const u64 3)) (const u64 15)))
      (let key (call fuzz_key kidx))
      (if (lt op (const u64 4))
        (do
          (let ok_put (call (inst put {ty}) m key (cast wrap {ty} x)))
          (call println_bool ok_put))
        (do
          (if (eq op (const u64 4))
            (do
              (let ok_rm (call remove m key))
              (call println_bool ok_rm))
            (do
              (if (eq op (const u64 5))
                (do
                  (call println_u64
                    (cast wrap u64
                      (call (inst get_or {ty}) m key (const {ty} 0)))))
                (do
                  (if (eq op (const u64 6))
                    (do (call println_bool (call contains m key)))
                    (do (call println_bool (call clear m))))))))))
      (call println_u64 (call len m))
      (set step (add step (const u64 1)))))
    (println "fuzz-{label}-keys")
    (let j (const u64 0))
    (while (lt j (const u64 16)) (do
      (let k (call fuzz_key j))
      (call println_bool (call contains m k))
      (call println_u64
        (cast wrap u64
          (call (inst get_or {ty}) m k (const {ty} 0))))
      (set j (add j (const u64 1)))))
    (call println_u64 (call len m))
    (call free m)
    (println "fuzz-{label} ok")
    (return (const unit)))
''')
    fuzz_expected.append(f"fuzz-{label}")
    ref = {}
    x = FUZZ_SEED
    for _ in range(FUZZ_STEPS):
        x = (x * FUZZ_MUL + FUZZ_INC) & MASK64
        op = (x >> 60) & 7
        key = fuzz_keys[(x >> 3) & 15]
        value = x & vmask
        if op < 4:
            ref[key] = value
            fuzz_expected.append("true")
        elif op == 4:
            hit = key in ref
            if hit:
                del ref[key]
            fuzz_expected.append("true" if hit else "false")
        elif op == 5:
            fuzz_expected.append(str(ref.get(key, 0)))
        elif op == 6:
            fuzz_expected.append("true" if key in ref else "false")
        else:
            ref.clear()
            fuzz_expected.append("true")
        fuzz_expected.append(str(len(ref)))
    fuzz_expected.append(f"fuzz-{label}-keys")
    for key in fuzz_keys:
        fuzz_expected.append("true" if key in ref else "false")
        fuzz_expected.append(str(ref.get(key, 0)))
    fuzz_expected.append(str(len(ref)))
    fuzz_expected.append(f"fuzz-{label} ok")
expected_lines.extend(["clear", "16", "0", "0", "4", "0",
                       "false", "88", "clear ok"])
expected_lines.extend(["compact", "8", "5", "0", "10", "false", "56",
                       "compact ok"])
expected_lines.extend(["maxcap", "1048576", "734004", "false", "42", "true",
                       "maxcap ok"])
expected_lines.extend(fuzz_expected)

# ---------------------------------------------------------------------------
# Stage C: fixed-seed tombstone/adversarial fuzz.
# ---------------------------------------------------------------------------
TOMB_STEPS = 80
TOMB_SEED = 0x67737472
tomb_anl_parts = []
tomb_expected = []
for label, ty, vmask in (("u8", "u8", 0xff),
                         ("u32", "u32", 0xffffffff),
                         ("u64", "u64", MASK64)):
    tomb_anl_parts.append(f'''  (fn test_tomb_fuzz_{label}
    (params) (ret unit) (effects io alloc abort)
    (println "tomb-fuzz-{label}")
    (let m (call new (const u64 8)))
    (let x (const u64 {TOMB_SEED}))
    (let step (const u64 0))
    (while (lt step (const u64 {TOMB_STEPS})) (do
      (set x (add (mul x (const u64 {FUZZ_MUL}))
        (const u64 {FUZZ_INC})))
      (let op (band (shr x (const u64 59)) (const u64 15)))
      (let kidx (band (shr x (const u64 7)) (const u64 15)))
      (let key (call fuzz_key kidx))
      (if (lt op (const u64 6))
        (do
          (let ok_put (call (inst put {ty}) m key (cast wrap {ty} x)))
          (call println_bool ok_put))
        (do
          (if (lt op (const u64 12))
            (do (call println_bool (call remove m key)))
            (do
              (if (lt op (const u64 14))
                (do
                  (call println_u64
                    (cast wrap u64
                      (call (inst get_or {ty}) m key (const {ty} 0)))))
                (do
                  (if (eq op (const u64 14))
                    (do (call println_bool (call contains m key)))
                    (do (call println_bool (call clear m))))))))))
      (call println_u64 (call len m))
      (set step (add step (const u64 1)))))
    (println "tomb-fuzz-{label}-keys")
    (let j (const u64 0))
    (while (lt j (const u64 16)) (do
      (let k (call fuzz_key j))
      (call println_bool (call contains m k))
      (call println_u64
        (cast wrap u64
          (call (inst get_or {ty}) m k (const {ty} 0))))
      (set j (add j (const u64 1)))))
    (call println_u64 (call len m))
    (call free m)
    (println "tomb-fuzz-{label} ok")
    (return (const unit)))
''')
    tomb_expected.append(f"tomb-fuzz-{label}")
    ref = {}
    x = TOMB_SEED
    for _ in range(TOMB_STEPS):
        x = (x * FUZZ_MUL + FUZZ_INC) & MASK64
        op = (x >> 59) & 15
        key = fuzz_keys[(x >> 7) & 15]
        value = x & vmask
        if op < 6:
            ref[key] = value
            tomb_expected.append("true")
        elif op < 12:
            hit = key in ref
            if hit:
                del ref[key]
            tomb_expected.append("true" if hit else "false")
        elif op < 14:
            tomb_expected.append(str(ref.get(key, 0)))
        elif op == 14:
            tomb_expected.append("true" if key in ref else "false")
        else:
            ref.clear()
            tomb_expected.append("true")
        tomb_expected.append(str(len(ref)))
    tomb_expected.append(f"tomb-fuzz-{label}-keys")
    for key in fuzz_keys:
        tomb_expected.append("true" if key in ref else "false")
        tomb_expected.append(str(ref.get(key, 0)))
    tomb_expected.append(str(len(ref)))
    tomb_expected.append(f"tomb-fuzz-{label} ok")

FORGED_SEED = 0x67737471
FORGED_RANDOM = 6
FORGED_ITERS = 16
forged_variants = [
    (0, "(const u64 0)", "(call magic)"),
    (0, "(const u64 1)", "(call magic)"),
    (0, "(const u64 123)", "(call magic)"),
    (8, "(const u64 7)", "(const u64 8)"),
    (8, "(const u64 16)", "(const u64 8)"),
    (8, "(const u64 1048577)", "(const u64 8)"),
    (16, "(const u64 9)", "(const u64 1)"),
    (24, "(const u64 8)", "(const u64 0)"),
    (24, "(const u64 9)", "(const u64 0)"),
    (32, "(const u64 2)", "(const u64 4)"),
    (32, "(const u64 0)", "(const u64 4)"),
    (40, "(const u64 0)", "seg1u"),
    (40, "hself", "seg1u"),
    (40, "keysu", "seg1u"),
    (48, "(const u64 0)", "keysu"),
    (48, "hself", "keysu"),
    (48, "seg1u", "keysu"),
    (56, "(const u64 6)", "klen"),
    (56, "(const u64 4)", "klen"),
    (64, "seg1u", "(const u64 0)"),
]
forged_calls = []
x = FORGED_SEED
for _ in range(FORGED_ITERS):
    x = (x * FUZZ_MUL + FUZZ_INC) & MASK64
    off, bad, good = forged_variants[(x >> 32) % len(forged_variants)]
    forged_calls.append(
        f'    (call corrupt_full mf segi keyi (const u64 {off}) '
        f'{bad} {good})')
forged_fuzz_anl = f'''  (fn corrupt_full
    (params (m i64) (seg i64) (keys i64) (off u64) (bad u64) (good u64))
    (ret unit) (effects alloc abort)
    (call assert_true (bytes.store_u64_le m off bad))
    (let hs (bytes.to_string m))
    (let ss (bytes.to_string seg))
    (let ks (bytes.to_string keys))
    (call assert_false (call valid_header m))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_eq_u64 (call capacity m) (const u64 0))
    (call assert_false (call contains m "alpha"))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u8) m "alpha" (const u8 61)))
      (const u64 61))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) m "alpha" (const u32 77)))
      (const u64 77))
    (call assert_eq_u64
      (call (inst get_or u64) m "alpha" (const u64 88)) (const u64 88))
    (call assert_false (call (inst put u8) m "alpha" (const u8 8)))
    (call assert_false (call (inst put u32) m "alpha" (const u32 8)))
    (call assert_false (call (inst put u64) m "alpha" (const u64 8)))
    (call assert_false (call remove m "alpha"))
    (call assert_false (call clear m))
    (call assert_false (call rehash m (const u64 16)))
    (call free m)
    (call assert_true (str.eq (bytes.to_string m) hs))
    (call assert_true (str.eq (bytes.to_string seg) ss))
    (call assert_true (str.eq (bytes.to_string keys) ks))
    (call assert_true (bytes.store_u64_le m off good))
    (call assert_true (call valid_header m))
    (call assert_eq_u64 (call len m) (const u64 1))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) m "alpha" (const u32 0)))
      (const u64 7))
    (return (const unit)))

  (fn test_forged_fuzz
    (params) (ret unit) (effects io alloc abort)
    (println "forged-fuzz")
    (let mf (call new (const u64 8)))
    (call assert_true (call (inst put u32) mf "alpha" (const u32 7)))
    (let seg1u (bytes.load_u64_le mf (const u64 40) (const u64 0)))
    (let keysu (bytes.load_u64_le mf (const u64 48) (const u64 0)))
    (let segi (cast wrap i64 seg1u))
    (let keyi (cast wrap i64 keysu))
    (let hself (cast wrap u64 mf))
    (let klen (bytes.len keyi))
{chr(10).join(forged_calls)}
    (call assert_true (call valid_header mf))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) mf "alpha" (const u32 0)))
      (const u64 7))
    (let rh (bytes.new (const u64 72)))
    (call assert_true (bytes.set_len rh (const u64 72)))
    (let rhx (const u64 {FORGED_SEED}))
    (let ri (const u64 0))
    (while (lt ri (const u64 {FORGED_RANDOM})) (do
      (set rhx (add (mul rhx (const u64 {FUZZ_MUL}))
        (const u64 {FUZZ_INC})))
      (let fi (const u64 0))
      (while (lt fi (const u64 9)) (do
        (set rhx (add (mul rhx (const u64 {FUZZ_MUL}))
          (const u64 {FUZZ_INC})))
        (call assert_true
          (bytes.store_u64_le rh (mul fi (const u64 8)) rhx))
        (set fi (add fi (const u64 1)))))
      (let snap (bytes.to_string rh))
      (call assert_false (call valid_header rh))
      (call assert_eq_u64 (call len rh) (const u64 0))
      (call assert_eq_u64 (call capacity rh) (const u64 0))
      (call assert_false (call contains rh "alpha"))
      (call assert_eq_u64
        (cast wrap u64 (call (inst get_or u8) rh "alpha" (const u8 44)))
        (const u64 44))
      (call assert_eq_u64
        (cast wrap u64 (call (inst get_or u32) rh "alpha" (const u32 55)))
        (const u64 55))
      (call assert_eq_u64
        (call (inst get_or u64) rh "alpha" (const u64 66))
        (const u64 66))
      (call assert_false (call (inst put u8) rh "alpha" (const u8 1)))
      (call assert_false (call (inst put u32) rh "alpha" (const u32 1)))
      (call assert_false (call (inst put u64) rh "alpha" (const u64 1)))
      (call assert_false (call remove rh "alpha"))
      (call assert_false (call clear rh))
      (call assert_false (call rehash rh (const u64 16)))
      (call free rh)
      (call assert_true (str.eq (bytes.to_string rh) snap))
      (set ri (add ri (const u64 1)))))
    (bytes.free rh)
    (call free mf)
    (println "forged-fuzz ok")
    (return (const unit)))
'''
expected_lines.extend(tomb_expected)
expected_lines.extend(["forged-fuzz", "forged-fuzz ok"])
expected_lines.append("gstrmap smoke ok")
remove_anl = "\n".join(remove_anl_parts)
fuzz_anl = "\n".join(fuzz_anl_parts)
tomb_anl = "\n".join(tomb_anl_parts)

# ---------------------------------------------------------------------------
# AnLang smoke program.
# ---------------------------------------------------------------------------
tmp = Path(tempfile.mkdtemp(prefix="anlgstrmap-"))
src = tmp / "gstrmap_smoke.anl"
body = f'''(anl 1 (module gstrmap_smoke_test)
  (import "{ANLS}/gstrmap.anl"
    (only new len capacity contains get_or put remove clear rehash free
          max_cap initial_cap header_len slot_size seg_slots magic
          seg_payload supported valid_header valid load_elem store_elem
          seg_for slot_off hash_of tag_of key_equals))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64))
  (import "{ANLS}/io.anl" (only println_u64 println_bool))

  (fn test_helpers
    (params) (ret unit) (effects io alloc abort)
    (println "helpers")
    (call assert_eq_u64 (call max_cap) (const u64 1048576))
    (call assert_eq_u64 (call initial_cap) (const u64 8))
    (call assert_eq_u64 (call header_len) (const u64 72))
    (call assert_eq_u64 (call slot_size) (const u64 32))
    (call assert_eq_u64 (call seg_slots) (const u64 524288))
    (call assert_eq_u64 (call magic) (const u64 7454429843038498817))
    (call assert_eq_u64 (call seg_payload (const u64 8)) (const u64 256))
    (call assert_eq_u64 (call seg_payload (const u64 16)) (const u64 512))
    (call assert_eq_u64 (call seg_payload (const u64 524288))
      (const u64 16777216))
    (call assert_eq_u64 (call seg_payload (const u64 1048576))
      (const u64 16777216))
    (call assert_true (call (inst supported u8)))
    (call assert_true (call (inst supported u32)))
    (call assert_true (call (inst supported u64)))
    (call assert_false (call (inst supported u16)))
    (call assert_eq_i64 (call seg_for (const i64 11) (const i64 22)
      (const u64 524287)) (const i64 11))
    (call assert_eq_i64 (call seg_for (const i64 11) (const i64 22)
      (const u64 524288)) (const i64 22))
    (call assert_eq_u64 (call slot_off (const u64 524287))
      (const u64 16777216))
    (call assert_eq_u64 (call slot_off (const u64 524289)) (const u64 64))
    (call assert_eq_u64 (call slot_off (const u64 1048575))
      (const u64 16777216))
    (call assert_eq_u64 (call hash_of "") (const u64 17280346270528514342))
    (call assert_eq_u64 (call hash_of "alpha")
      (const u64 17855485835299497893))
    (call assert_eq_u64 (call hash_of "beta") (const u64 2359138498798950578))
    (call assert_eq_u64 (call tag_of (const u64 0)) (const u64 2))
    (call assert_eq_u64 (call tag_of (const u64 1)) (const u64 3))
    (call assert_eq_u64 (call tag_of (const u64 5)) (const u64 5))
    (let ek (bytes.new (const u64 8)))
    (call assert_true (bytes.set_len ek (const u64 3)))
    (call assert_true (bytes.set_u8 ek (const u64 0) (const u32 97)))
    (call assert_true (bytes.set_u8 ek (const u64 1) (const u32 98)))
    (call assert_true (bytes.set_u8 ek (const u64 2) (const u32 99)))
    (call assert_true
      (call key_equals ek (const u64 0) (const u64 3) "abc" (const u64 3)))
    (call assert_true
      (call key_equals ek (const u64 1) (const u64 2) "bc" (const u64 2)))
    (call assert_false
      (call key_equals ek (const u64 0) (const u64 3) "abd" (const u64 3)))
    (call assert_false
      (call key_equals ek (const u64 0) (const u64 3) "abc" (const u64 2)))
    (call assert_false
      (call key_equals ek (const u64 7) (const u64 1) "x" (const u64 1)))
    (bytes.free ek)
    (let mu (call new (const u64 8)))
    (let su (bytes.to_string mu))
    (call assert_false (call (inst put u16) mu "k" (const u16 5)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u16) mu "k" (const u16 9)))
      (const u64 9))
    (call assert_true (str.eq (bytes.to_string mu) su))
    (call free mu)
    (call println_u64 (call max_cap))
    (call println_u64 (call initial_cap))
    (call println_u64 (call header_len))
    (call println_u64 (call slot_size))
    (call println_u64 (call seg_slots))
    (call println_u64 (call magic))
    (call println_u64 (call seg_payload (const u64 8)))
    (call println_u64 (call seg_payload (const u64 16)))
    (call println_u64 (call seg_payload (const u64 524288)))
    (call println_u64 (call seg_payload (const u64 1048576)))
    (call println_bool (call (inst supported u8)))
    (call println_bool (call (inst supported u32)))
    (call println_bool (call (inst supported u64)))
    (call println_bool (call (inst supported u16)))
    (call println_u64
      (cast wrap u64 (call seg_for (const i64 11) (const i64 22)
        (const u64 0))))
    (call println_u64
      (cast wrap u64 (call seg_for (const i64 11) (const i64 22)
        (const u64 524287))))
    (call println_u64
      (cast wrap u64 (call seg_for (const i64 11) (const i64 22)
        (const u64 524288))))
    (call println_u64
      (cast wrap u64 (call seg_for (const i64 11) (const i64 22)
        (const u64 1048575))))
    (call println_u64 (call slot_off (const u64 0)))
    (call println_u64 (call slot_off (const u64 524287)))
    (call println_u64 (call slot_off (const u64 524288)))
    (call println_u64 (call slot_off (const u64 524289)))
    (call println_u64 (call slot_off (const u64 1048575)))
    (call println_u64 (call hash_of ""))
    (call println_u64 (call hash_of "alpha"))
    (call println_u64 (call hash_of "beta"))
    (call println_u64 (call tag_of (const u64 0)))
    (call println_u64 (call tag_of (const u64 1)))
    (call println_u64 (call tag_of (const u64 5)))
    (println "u16 fresh ok")
    (println "helpers ok")
    (return (const unit)))

  (fn test_new
    (params) (ret unit) (effects io alloc abort)
    (call assert_eq_i64 (call new (const u64 1048577)) (const i64 0))
    (call assert_eq_i64 (call new (const u64 18446744073709551615))
      (const i64 0))
    (let m0 (call new (const u64 0)))
    (let m1 (call new (const u64 1)))
    (let m8 (call new (const u64 8)))
    (let m9 (call new (const u64 9)))
    (let m12 (call new (const u64 12)))
    (let mm (call new (const u64 1048576)))
    (call assert_true (gt m0 (const i64 0)))
    (call assert_true (gt m1 (const i64 0)))
    (call assert_true (gt m8 (const i64 0)))
    (call assert_true (gt m9 (const i64 0)))
    (call assert_true (gt m12 (const i64 0)))
    (call assert_true (gt mm (const i64 0)))
    (call assert_eq_u64 (call capacity m0) (const u64 8))
    (call assert_eq_u64 (call capacity m1) (const u64 8))
    (call assert_eq_u64 (call capacity m8) (const u64 8))
    (call assert_eq_u64 (call capacity m9) (const u64 16))
    (call assert_eq_u64 (call capacity m12) (const u64 16))
    (call assert_eq_u64 (call capacity mm) (const u64 1048576))
    (call assert_eq_u64 (call len mm) (const u64 0))
    (call assert_true (call valid_header mm))
    (call assert_true (call (inst valid u8) mm))
    (call assert_false (call (inst valid u16) mm))
    (call assert_true (call (inst put u8) mm "max" (const u8 65)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u8) mm "max" (const u8 0)))
      (const u64 65))
    (call assert_eq_u64 (call len mm) (const u64 1))
    (println "new")
    (call println_u64 (call capacity m0))
    (call println_u64 (call capacity m1))
    (call println_u64 (call capacity m8))
    (call println_u64 (call capacity m9))
    (call println_u64 (call capacity m12))
    (call println_u64 (call capacity mm))
    (call println_u64 (call len mm))
    (call println_bool (call valid_header mm))
    (call free m0)
    (call free m1)
    (call free m8)
    (call free m9)
    (call free m12)
    (call free mm)
    (call assert_eq_i64 (call new (const u64 1048577)) (const i64 0))
    (println "new ok")
    (return (const unit)))

  (fn test_u8
    (params) (ret unit) (effects io alloc abort)
    (println "u8")
    (let m (call new (const u64 8)))
    (call assert_eq_u64 (call capacity m) (const u64 8))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_false (call contains m "alpha"))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u8) m "alpha" (const u8 200)))
      (const u64 200))
    (call assert_true (call (inst put u8) m "" (const u8 10)))
    (call assert_true (call (inst put u8) m "alpha" (const u8 11)))
    (call assert_true (call (inst put u8) m "beta" (const u8 12)))
    (let bb (bytes.new (const u64 8)))
    (call assert_true (bytes.set_len bb (const u64 5)))
    (call assert_true (bytes.set_u8 bb (const u64 0) (const u32 65)))
    (call assert_true (bytes.set_u8 bb (const u64 1) (const u32 0)))
    (call assert_true (bytes.set_u8 bb (const u64 2) (const u32 255)))
    (call assert_true (bytes.set_u8 bb (const u64 3) (const u32 67)))
    (call assert_true (bytes.set_u8 bb (const u64 4) (const u32 0)))
    (let bin (bytes.slice_to_string bb (const u64 0) (const u64 5)))
    (bytes.free bb)
    (call assert_true (call (inst put u8) m bin (const u8 13)))
    (call assert_true (call (inst put u8) m "caf\\u{{e9}}" (const u8 14)))
    (call assert_eq_u64 (call len m) (const u64 5))
    (call assert_true (call contains m ""))
    (call assert_true (call contains m "alpha"))
    (call assert_true (call contains m "beta"))
    (call assert_true (call contains m bin))
    (call assert_true (call contains m "caf\\u{{e9}}"))
    (call assert_false (call contains m "missing"))
    (call assert_true (call (inst put u8) m "alpha" (const u8 20)))
    (call assert_eq_u64 (call len m) (const u64 5))
    (let snap (bytes.to_string m))
    (call assert_false (call (inst put u16) m "bad" (const u16 1)))
    (call assert_false (call (inst put u32) m "bad" (const u32 1)))
    (call assert_false (call (inst put u64) m "bad" (const u64 1)))
    (call assert_true (str.eq (bytes.to_string m) snap))
    (call println_u64 (call capacity m))
    (call println_u64 (call len m))
    (call println_u64
      (cast wrap u64 (call (inst get_or u8) m "missing" (const u8 200))))
    (call println_u64 (call len m))
    (call println_u64
      (cast wrap u64 (call (inst get_or u8) m "alpha" (const u8 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u8) m "beta" (const u8 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u8) m "" (const u8 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u8) m bin (const u8 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u8) m "caf\\u{{e9}}" (const u8 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u8) m "missing" (const u8 200))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "alpha" (const u32 11))))
    (call println_u64 (call (inst get_or u64) m "alpha" (const u64 12)))
    (call println_u64
      (cast wrap u64 (call (inst get_or u16) m "alpha" (const u16 13))))
    (call println_bool (str.eq (bytes.to_string m) snap))
    (call free m)
    (println "values ok")
    (return (const unit)))

  (fn test_u32
    (params) (ret unit) (effects io alloc abort)
    (println "u32")
    (let m (call new (const u64 8)))
    (call assert_eq_u64 (call capacity m) (const u64 8))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_false (call contains m "alpha"))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) m "alpha"
        (const u32 3000000000)))
      (const u64 3000000000))
    (call assert_true (call (inst put u32) m "" (const u32 1000)))
    (call assert_true (call (inst put u32) m "alpha" (const u32 1001)))
    (call assert_true (call (inst put u32) m "beta" (const u32 1002)))
    (let bb (bytes.new (const u64 8)))
    (call assert_true (bytes.set_len bb (const u64 5)))
    (call assert_true (bytes.set_u8 bb (const u64 0) (const u32 65)))
    (call assert_true (bytes.set_u8 bb (const u64 1) (const u32 0)))
    (call assert_true (bytes.set_u8 bb (const u64 2) (const u32 255)))
    (call assert_true (bytes.set_u8 bb (const u64 3) (const u32 67)))
    (call assert_true (bytes.set_u8 bb (const u64 4) (const u32 0)))
    (let bin (bytes.slice_to_string bb (const u64 0) (const u64 5)))
    (bytes.free bb)
    (call assert_true (call (inst put u32) m bin (const u32 1003)))
    (call assert_true (call (inst put u32) m "caf\\u{{e9}}" (const u32 1004)))
    (call assert_eq_u64 (call len m) (const u64 5))
    (call assert_true (call contains m ""))
    (call assert_true (call contains m "alpha"))
    (call assert_true (call contains m "beta"))
    (call assert_true (call contains m bin))
    (call assert_true (call contains m "caf\\u{{e9}}"))
    (call assert_false (call contains m "missing"))
    (call assert_true (call (inst put u32) m "alpha" (const u32 1010)))
    (call assert_eq_u64 (call len m) (const u64 5))
    (let snap (bytes.to_string m))
    (call assert_false (call (inst put u16) m "bad" (const u16 1)))
    (call assert_false (call (inst put u8) m "bad" (const u8 1)))
    (call assert_false (call (inst put u64) m "bad" (const u64 1)))
    (call assert_true (str.eq (bytes.to_string m) snap))
    (call println_u64 (call capacity m))
    (call println_u64 (call len m))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "missing"
        (const u32 3000000000))))
    (call println_u64 (call len m))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "alpha" (const u32 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "beta" (const u32 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "" (const u32 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m bin (const u32 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "caf\\u{{e9}}"
        (const u32 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "missing" (const u32 3000000000))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u8) m "alpha" (const u8 21))))
    (call println_u64 (call (inst get_or u64) m "alpha" (const u64 22)))
    (call println_u64
      (cast wrap u64 (call (inst get_or u16) m "alpha" (const u16 23))))
    (call println_bool (str.eq (bytes.to_string m) snap))
    (call free m)
    (println "values ok")
    (return (const unit)))

  (fn test_u64
    (params) (ret unit) (effects io alloc abort)
    (println "u64")
    (let m (call new (const u64 8)))
    (call assert_eq_u64 (call capacity m) (const u64 8))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_false (call contains m "alpha"))
    (call assert_eq_u64
      (call (inst get_or u64) m "alpha" (const u64 9000000000000))
      (const u64 9000000000000))
    (call assert_true (call (inst put u64) m "" (const u64 100000)))
    (call assert_true (call (inst put u64) m "alpha" (const u64 100001)))
    (call assert_true (call (inst put u64) m "beta" (const u64 100002)))
    (let bb (bytes.new (const u64 8)))
    (call assert_true (bytes.set_len bb (const u64 5)))
    (call assert_true (bytes.set_u8 bb (const u64 0) (const u32 65)))
    (call assert_true (bytes.set_u8 bb (const u64 1) (const u32 0)))
    (call assert_true (bytes.set_u8 bb (const u64 2) (const u32 255)))
    (call assert_true (bytes.set_u8 bb (const u64 3) (const u32 67)))
    (call assert_true (bytes.set_u8 bb (const u64 4) (const u32 0)))
    (let bin (bytes.slice_to_string bb (const u64 0) (const u64 5)))
    (bytes.free bb)
    (call assert_true (call (inst put u64) m bin (const u64 100003)))
    (call assert_true (call (inst put u64) m "caf\\u{{e9}}" (const u64 100004)))
    (call assert_eq_u64 (call len m) (const u64 5))
    (call assert_true (call contains m ""))
    (call assert_true (call contains m "alpha"))
    (call assert_true (call contains m "beta"))
    (call assert_true (call contains m bin))
    (call assert_true (call contains m "caf\\u{{e9}}"))
    (call assert_false (call contains m "missing"))
    (call assert_true (call (inst put u64) m "alpha" (const u64 100010)))
    (call assert_eq_u64 (call len m) (const u64 5))
    (let snap (bytes.to_string m))
    (call assert_false (call (inst put u16) m "bad" (const u16 1)))
    (call assert_false (call (inst put u8) m "bad" (const u8 1)))
    (call assert_false (call (inst put u32) m "bad" (const u32 1)))
    (call assert_true (str.eq (bytes.to_string m) snap))
    (call println_u64 (call capacity m))
    (call println_u64 (call len m))
    (call println_u64
      (call (inst get_or u64) m "missing" (const u64 9000000000000)))
    (call println_u64 (call len m))
    (call println_u64
      (call (inst get_or u64) m "alpha" (const u64 0)))
    (call println_u64
      (call (inst get_or u64) m "beta" (const u64 0)))
    (call println_u64
      (call (inst get_or u64) m "" (const u64 0)))
    (call println_u64
      (call (inst get_or u64) m bin (const u64 0)))
    (call println_u64
      (call (inst get_or u64) m "caf\\u{{e9}}" (const u64 0)))
    (call println_u64
      (call (inst get_or u64) m "missing" (const u64 9000000000000)))
    (call println_u64
      (cast wrap u64 (call (inst get_or u8) m "alpha" (const u8 31))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "alpha" (const u32 32))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u16) m "alpha" (const u16 33))))
    (call println_bool (str.eq (bytes.to_string m) snap))
    (call free m)
    (println "values ok")
    (return (const unit)))

  (fn test_full
    (params) (ret unit) (effects io alloc abort)
    (let mf (call new (const u64 8)))
    (call assert_true (call (inst put u32) mf "k0" (const u32 0)))
    (call assert_true (call (inst put u32) mf "k1" (const u32 1)))
    (call assert_true (call (inst put u32) mf "k2" (const u32 2)))
    (call assert_true (call (inst put u32) mf "k3" (const u32 3)))
    (call assert_true (call (inst put u32) mf "k4" (const u32 4)))
    (call assert_true (call (inst put u32) mf "k5" (const u32 5)))
    (call assert_eq_u64 (call capacity mf) (const u64 8))
    (call assert_eq_u64 (call len mf) (const u64 6))
    (call assert_true (call (inst put u32) mf "k6" (const u32 6)))
    (call assert_eq_u64 (call capacity mf) (const u64 16))
    (call assert_eq_u64 (call len mf) (const u64 7))
    (call assert_true (call (inst put u32) mf "k7" (const u32 7)))
    (call assert_eq_u64 (call len mf) (const u64 8))
    (let snap (bytes.to_string mf))
    (call assert_false (call (inst put u16) mf "k8" (const u16 8)))
    (call assert_true (str.eq (bytes.to_string mf) snap))
    (call assert_false (call contains mf "k8"))
    (call assert_true (call (inst put u32) mf "k3" (const u32 33)))
    (call assert_eq_u64 (call len mf) (const u64 8))
    (println "full")
    (call println_u64 (call capacity mf))
    (call println_u64 (call len mf))
    (call println_bool (call contains mf "k8"))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) mf "k3" (const u32 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) mf "k7" (const u32 0))))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) mf "k3" (const u32 0)))
      (const u64 33))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) mf "k7" (const u32 0)))
      (const u64 7))
    (call free mf)
    (println "full ok")
    (return (const unit)))

  (fn test_keycopy
    (params) (ret unit) (effects io alloc abort)
    (let kb (bytes.new (const u64 8)))
    (call assert_true (bytes.set_len kb (const u64 4)))
    (call assert_true (bytes.set_u8 kb (const u64 0) (const u32 107)))
    (call assert_true (bytes.set_u8 kb (const u64 1) (const u32 101)))
    (call assert_true (bytes.set_u8 kb (const u64 2) (const u32 121)))
    (call assert_true (bytes.set_u8 kb (const u64 3) (const u32 49)))
    (let mk (call new (const u64 8)))
    (let view (bytes.as_string kb (const u64 0) (const u64 4)))
    (call assert_true (call (inst put u64) mk view (const u64 900)))
    (call assert_true (bytes.set_u8 kb (const u64 0) (const u32 88)))
    (bytes.free kb)
    (call assert_true (call contains mk "key1"))
    (call assert_false (call contains mk "Xey1"))
    (call assert_eq_u64
      (call (inst get_or u64) mk "key1" (const u64 0)) (const u64 900))
    (call assert_true (call (inst put u64) mk "second" (const u64 55)))
    (call assert_eq_u64 (call len mk) (const u64 2))
    (call assert_eq_u64
      (bytes.load_u64_le mk (const u64 56) (const u64 999)) (const u64 10))
    (let kh (cast wrap i64 (bytes.load_u64_le mk (const u64 48) (const u64 0))))
    (let ksnap (bytes.to_string kh))
    (call assert_true (call (inst put u64) mk "key1" (const u64 901)))
    (call assert_eq_u64
      (bytes.load_u64_le mk (const u64 56) (const u64 999)) (const u64 10))
    (call assert_true (str.eq (bytes.to_string kh) ksnap))
    (println "keycopy")
    (call println_bool (call contains mk "key1"))
    (call println_bool (call contains mk "Xey1"))
    (call println_u64
      (call (inst get_or u64) mk "key1" (const u64 0)))
    (call println_u64 (bytes.load_u64_le mk (const u64 56) (const u64 999)))
    (call println_u64 (call (inst get_or u64) mk "second" (const u64 0)))
    (call println_u64 (call (inst get_or u64) mk "key1" (const u64 0)))
    (call println_bool (str.eq (bytes.to_string kh) ksnap))
    (call free mk)
    (println "keycopy ok")
    (return (const unit)))

  (fn test_invalid
    (params) (ret unit) (effects io alloc abort)
    (call assert_eq_u64 (call len (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call capacity (const i64 0)) (const u64 0))
    (call assert_false (call contains (const i64 0) "a"))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) (const i64 0) "a" (const u32 77)))
      (const u64 77))
    (call assert_false (call (inst put u32) (const i64 0) "a" (const u32 1)))
    (call assert_false (call remove (const i64 0) "a"))
    (call assert_false (call clear (const i64 0)))
    (call assert_false (call rehash (const i64 0) (const u64 16)))
    (call free (const i64 0))
    (call assert_eq_u64 (call len (const i64 -1)) (const u64 0))
    (call assert_eq_u64 (call capacity (const i64 -1)) (const u64 0))
    (call assert_false (call contains (const i64 -1) "a"))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) (const i64 -1) "a" (const u32 88)))
      (const u64 88))
    (call assert_false (call (inst put u32) (const i64 -1) "a" (const u32 1)))
    (call assert_false (call (inst put u16) (const i64 -1) "a" (const u16 1)))
    (call assert_false (call remove (const i64 -1) "a"))
    (call assert_false (call clear (const i64 -1)))
    (call assert_false (call rehash (const i64 -1) (const u64 16)))
    (call free (const i64 -1))
    (println "invalid")
    (call println_u64 (call len (const i64 0)))
    (call println_u64 (call capacity (const i64 0)))
    (call println_bool (call contains (const i64 0) "a"))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) (const i64 0) "a" (const u32 77))))
    (call println_bool (call (inst put u32) (const i64 0) "a" (const u32 1)))
    (println "invalid ok")
    (return (const unit)))

  (fn test_forged
    (params) (ret unit) (effects io alloc abort)
    (let fh (bytes.new (const u64 72)))
    (call assert_true (bytes.set_len fh (const u64 72)))
    (call assert_true (bytes.store_u64_le fh (const u64 0) (call magic)))
    (call assert_true (bytes.store_u64_le fh (const u64 8) (const u64 8)))
    (call assert_true (bytes.store_u64_le fh (const u64 16) (const u64 0)))
    (call assert_true (bytes.store_u64_le fh (const u64 24) (const u64 0)))
    (call assert_true (bytes.store_u64_le fh (const u64 32) (const u64 0)))
    (call assert_true (bytes.store_u64_le fh (const u64 40) (const u64 0)))
    (call assert_true (bytes.store_u64_le fh (const u64 48) (const u64 0)))
    (call assert_true (bytes.store_u64_le fh (const u64 56) (const u64 0)))
    (call assert_true (bytes.store_u64_le fh (const u64 64) (const u64 0)))
    (let fsnap (bytes.to_string fh))
    (call assert_false (call valid_header fh))
    (call assert_eq_u64 (call len fh) (const u64 0))
    (call assert_eq_u64 (call capacity fh) (const u64 0))
    (call assert_false (call contains fh "a"))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) fh "a" (const u32 55)))
      (const u64 55))
    (call assert_false (call (inst put u32) fh "a" (const u32 1)))
    (call assert_false (call remove fh "a"))
    (call assert_false (call clear fh))
    (call assert_false (call rehash fh (const u64 16)))
    (call free fh)
    (call assert_true (str.eq (bytes.to_string fh) fsnap))
    (let f64 (bytes.new (const u64 64)))
    (call assert_true (bytes.set_len f64 (const u64 64)))
    (call assert_true (bytes.store_u64_le f64 (const u64 0) (call magic)))
    (let f64snap (bytes.to_string f64))
    (call assert_false (call valid_header f64))
    (call assert_false (call remove f64 "a"))
    (call assert_false (call clear f64))
    (call assert_false (call rehash f64 (const u64 16)))
    (call free f64)
    (call assert_true (str.eq (bytes.to_string f64) f64snap))
    (println "forged")
    (call println_bool (call valid_header fh))
    (call println_u64 (call len fh))
    (call println_u64 (call capacity fh))
    (call println_bool (call contains fh "a"))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) fh "a" (const u32 55))))
    (call println_bool (call (inst put u32) fh "a" (const u32 1)))
    (call println_bool (str.eq (bytes.to_string fh) fsnap))
    (bytes.free fh)
    (bytes.free f64)
    (println "forged ok")
    (return (const unit)))

  (fn corrupt_one
    (params (m i64) (seg i64) (keys i64) (off u64) (bad u64) (good u64))
    (ret unit) (effects alloc abort)
    (call assert_true (bytes.store_u64_le m off bad))
    (let hs (bytes.to_string m))
    (let ss (bytes.to_string seg))
    (let ks (bytes.to_string keys))
    (call assert_false (call valid_header m))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_eq_u64 (call capacity m) (const u64 0))
    (call assert_false (call contains m "alpha"))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) m "alpha" (const u32 77)))
      (const u64 77))
    (call assert_false (call (inst put u32) m "alpha" (const u32 8)))
    (call assert_false (call (inst put u32) m "beta" (const u32 9)))
    (call assert_false (call remove m "alpha"))
    (call assert_false (call clear m))
    (call assert_false (call rehash m (const u64 16)))
    (call free m)
    (call assert_true (str.eq (bytes.to_string m) hs))
    (call assert_true (str.eq (bytes.to_string seg) ss))
    (call assert_true (str.eq (bytes.to_string keys) ks))
    (call assert_true (bytes.store_u64_le m off good))
    (call assert_true (call valid_header m))
    (call assert_eq_u64 (call len m) (const u64 1))
    (return (const unit)))

  (fn test_corrupt
    (params) (ret unit) (effects io alloc abort)
    (let mc (call new (const u64 8)))
    (call assert_true (call (inst put u32) mc "alpha" (const u32 7)))
    (let seg1 (bytes.load_u64_le mc (const u64 40) (const u64 0)))
    (let keys1 (bytes.load_u64_le mc (const u64 48) (const u64 0)))
    (let segi (cast wrap i64 seg1))
    (let keyi (cast wrap i64 keys1))
    (let hself (cast wrap u64 mc))
    (call corrupt_one mc segi keyi (const u64 0) (const u64 123)
      (call magic))
    (call corrupt_one mc segi keyi (const u64 8) (const u64 7)
      (const u64 8))
    (call corrupt_one mc segi keyi (const u64 8) (const u64 1048577)
      (const u64 8))
    (call corrupt_one mc segi keyi (const u64 8) (const u64 16)
      (const u64 8))
    (call corrupt_one mc segi keyi (const u64 16) (const u64 9)
      (const u64 1))
    (call corrupt_one mc segi keyi (const u64 24) (const u64 9)
      (const u64 0))
    (call corrupt_one mc segi keyi (const u64 24) (const u64 8)
      (const u64 0))
    (call corrupt_one mc segi keyi (const u64 32) (const u64 2)
      (const u64 4))
    (call corrupt_one mc segi keyi (const u64 32) (const u64 0)
      (const u64 4))
    (call corrupt_one mc segi keyi (const u64 40) hself seg1)
    (call corrupt_one mc segi keyi (const u64 40) (const u64 0) seg1)
    (call corrupt_one mc segi keyi (const u64 48) seg1 keys1)
    (call corrupt_one mc segi keyi (const u64 48) (const u64 0) keys1)
    (call corrupt_one mc segi keyi (const u64 56) (const u64 4)
      (const u64 5))
    (call corrupt_one mc segi keyi (const u64 56) (const u64 6)
      (const u64 5))
    (call corrupt_one mc segi keyi (const u64 64) seg1 (const u64 0))
    (call assert_true (call valid_header mc))
    (call assert_eq_u64 (call len mc) (const u64 1))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) mc "alpha" (const u32 0)))
      (const u64 7))
    (call free mc)
    (println "corrupt")
    (println "corrupt ok")
    (return (const unit)))

  (fn test_free
    (params) (ret unit) (effects io alloc abort)
    (let m (call new (const u64 8)))
    (call assert_true (call (inst put u64) m "k" (const u64 9)))
    (call assert_eq_u64 (call len m) (const u64 1))
    (call assert_eq_u64 (call capacity m) (const u64 8))
    (println "free")
    (call println_u64 (call len m))
    (call println_u64 (call capacity m))
    (call free m)
    (let m2 (call new (const u64 0)))
    (call free m2)
    (println "free ok")
    (return (const unit)))

  (fn test_clear
    (params) (ret unit) (effects io alloc abort)
    (let m (call new (const u64 8)))
    (call assert_true (call (inst put u32) m "cl0" (const u32 1)))
    (call assert_true (call (inst put u32) m "cl1" (const u32 2)))
    (call assert_true (call (inst put u32) m "cl2" (const u32 3)))
    (call assert_true (call (inst put u32) m "cl3" (const u32 4)))
    (call assert_true (call (inst put u32) m "cl4" (const u32 5)))
    (call assert_true (call (inst put u32) m "cl5" (const u32 6)))
    (call assert_true (call (inst put u32) m "cl6" (const u32 7)))
    (call assert_eq_u64 (call capacity m) (const u64 16))
    (call assert_eq_u64 (call len m) (const u64 7))
    (call assert_true (call remove m "cl0"))
    (call assert_eq_u64 (call len m) (const u64 6))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 24) (const u64 999))
      (const u64 1))
    (call assert_true (call clear m))
    (call assert_eq_u64 (call capacity m) (const u64 16))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 24) (const u64 999))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 32) (const u64 999))
      (const u64 4))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 56) (const u64 999))
      (const u64 0))
    (let kh (cast wrap i64 (bytes.load_u64_le m (const u64 48) (const u64 0))))
    (call assert_eq_u64 (bytes.len kh) (const u64 0))
    (call assert_false (call contains m "cl0"))
    (call assert_false (call contains m "cl1"))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) m "cl1" (const u32 88)))
      (const u64 88))
    (println "clear")
    (call println_u64 (call capacity m))
    (call println_u64 (call len m))
    (call println_u64 (bytes.load_u64_le m (const u64 24) (const u64 999)))
    (call println_u64 (bytes.load_u64_le m (const u64 32) (const u64 999)))
    (call println_u64 (bytes.load_u64_le m (const u64 56) (const u64 999)))
    (call println_bool (call contains m "cl0"))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "cl1" (const u32 88))))
    (call assert_false (call (inst put u8) m "bad" (const u8 1)))
    (call assert_true (call (inst put u32) m "after" (const u32 55)))
    (call assert_eq_u64 (call len m) (const u64 1))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) m "after" (const u32 0)))
      (const u64 55))
    (call assert_true (call clear m))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_eq_u64 (call capacity m) (const u64 16))
    (let e (call new (const u64 0)))
    (call assert_true (call clear e))
    (call assert_eq_u64 (call capacity e) (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le e (const u64 32) (const u64 999))
      (const u64 0))
    (call assert_eq_u64 (call len e) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le e (const u64 56) (const u64 999))
      (const u64 0))
    (call free e)
    (call free m)
    (println "clear ok")
    (return (const unit)))

  (fn test_compact
    (params) (ret unit) (effects io alloc abort)
    (let m (call new (const u64 8)))
    (call assert_true (call (inst put u64) m "c0" (const u64 50)))
    (call assert_true (call (inst put u64) m "c1" (const u64 51)))
    (call assert_true (call (inst put u64) m "c2" (const u64 52)))
    (call assert_true (call (inst put u64) m "c3" (const u64 53)))
    (call assert_true (call (inst put u64) m "c4" (const u64 54)))
    (call assert_true (call (inst put u64) m "c5" (const u64 55)))
    (call assert_eq_u64 (call capacity m) (const u64 8))
    (call assert_eq_u64 (call len m) (const u64 6))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 56) (const u64 999))
      (const u64 12))
    (call assert_true (call remove m "c0"))
    (call assert_true (call remove m "c1"))
    (call assert_eq_u64 (call len m) (const u64 4))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 24) (const u64 999))
      (const u64 2))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 56) (const u64 999))
      (const u64 12))
    (call assert_true (call (inst put u64) m "c6" (const u64 56)))
    (call assert_eq_u64 (call capacity m) (const u64 8))
    (call assert_eq_u64 (call len m) (const u64 5))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 24) (const u64 999))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 56) (const u64 999))
      (const u64 10))
    (call assert_false (call contains m "c0"))
    (call assert_false (call contains m "c1"))
    (call assert_eq_u64
      (call (inst get_or u64) m "c2" (const u64 0)) (const u64 52))
    (call assert_eq_u64
      (call (inst get_or u64) m "c5" (const u64 0)) (const u64 55))
    (call assert_eq_u64
      (call (inst get_or u64) m "c6" (const u64 0)) (const u64 56))
    (println "compact")
    (call println_u64 (call capacity m))
    (call println_u64 (call len m))
    (call println_u64 (bytes.load_u64_le m (const u64 24) (const u64 999)))
    (call println_u64 (bytes.load_u64_le m (const u64 56) (const u64 999)))
    (call println_bool (call contains m "c0"))
    (call println_u64
      (call (inst get_or u64) m "c6" (const u64 0)))
    (call free m)
    (println "compact ok")
    (return (const unit)))

  (fn test_maxcap
    (params) (ret unit) (effects io alloc abort)
    (let m (call new (const u64 1048576)))
    (call assert_true (call valid_header m))
    (call assert_eq_u64 (call capacity m) (const u64 1048576))
    (call assert_true (bytes.store_u64_le m (const u64 16) (const u64 734004)))
    (call assert_true (bytes.store_u64_le m (const u64 32) (const u64 4)))
    (call assert_true (call valid_header m))
    (let snap (bytes.to_string m))
    (call assert_false (call (inst put u32) m "overflow" (const u32 1)))
    (call assert_true (str.eq (bytes.to_string m) snap))
    (call assert_eq_u64 (call len m) (const u64 734004))
    (call assert_false (call contains m "overflow"))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or u32) m "overflow" (const u32 42)))
      (const u64 42))
    (call assert_false (call remove m "overflow"))
    (call assert_true (str.eq (bytes.to_string m) snap))
    (let seg2 (bytes.load_u64_le m (const u64 64) (const u64 0)))
    (call assert_true (gt seg2 (const u64 0)))
    (call assert_true (bytes.store_u64_le m (const u64 64) (const u64 0)))
    (let badsnap (bytes.to_string m))
    (call assert_false (call valid_header m))
    (call assert_false (call (inst put u32) m "x" (const u32 1)))
    (call assert_false (call remove m "x"))
    (call assert_false (call clear m))
    (call assert_false (call rehash m (const u64 524288)))
    (call assert_true (str.eq (bytes.to_string m) badsnap))
    (call assert_true (bytes.store_u64_le m (const u64 64) seg2))
    (call assert_true (call valid_header m))
    (println "maxcap")
    (call println_u64 (call capacity m))
    (call println_u64 (call len m))
    (call println_bool (call contains m "overflow"))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m "overflow" (const u32 42))))
    (call println_bool (call valid_header m))
    (call free m)
    (println "maxcap ok")
    (return (const unit)))

{remove_anl}
{growth_anl}
{fuzz_anl}
{tomb_anl}
{forged_fuzz_anl}

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call test_helpers)
    (call test_new)
    (call test_u8)
    (call test_u32)
    (call test_u64)
    (call test_full)
    (call test_keycopy)
    (call test_invalid)
    (call test_forged)
    (call test_corrupt)
    (call test_free)
    (call test_remove_u8)
    (call test_remove_u32)
    (call test_remove_u64)
    (call test_growth)
    (call test_clear)
    (call test_compact)
    (call test_maxcap)
    (call test_fuzz_u8)
    (call test_fuzz_u32)
    (call test_fuzz_u64)
    (call test_tomb_fuzz_u8)
    (call test_tomb_fuzz_u32)
    (call test_tomb_fuzz_u64)
    (call test_forged_fuzz)
    (println "gstrmap smoke ok")
    (return (const u32 0))))
'''
src.write_text(body)
expected = ("\n".join(expected_lines) + "\n").encode()

# Interpreter.
ri = run("run", src)
if ri.returncode != 0:
    fail("interpreter failed", f"rc={ri.returncode}", ri.stderr)
if ri.stderr:
    fail("interpreter wrote diagnostics", ri.stderr)
interp_lines = split_interp(ri.stdout, expected)
if interp_lines is None:
    fail("interpreter stdout mismatch",
         f"expected: {expected!r}", f"got: {ri.stdout!r}")
print("interpreter stdout:")
sys.stdout.write(ri.stdout.decode("utf-8"))

# Native with ASan/LSan.
exe = tmp / "gstrmap_smoke"
rb = run("build", src, "-o", exe)
if rb.returncode != 0 or rb.stderr:
    fail("native build failed", rb.stderr)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=asan_env())
if rn.returncode != 0:
    fail("native executable failed", f"rc={rn.returncode}", rn.stderr)
check_sanitizer("native", rn.stderr)
if rn.stderr:
    fail("native executable wrote stderr", rn.stderr)
if rn.stdout != expected:
    fail("native stdout mismatch",
         f"expected: {expected!r}", f"got: {rn.stdout!r}")
if interp_lines != rn.stdout.splitlines():
    fail("interpreter/native stdout lines differ",
         interp_lines, rn.stdout.splitlines())
print("native stdout:")
sys.stdout.write(rn.stdout.decode("utf-8"))
print("native ASan/LSan: clean")

# emit-llvm determinism and monomorphized symbols.
ll1 = run("emit-llvm", src)
ll2 = run("emit-llvm", src)
if ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or ll2.stderr:
    fail("emit-llvm failed", ll1.stderr, ll2.stderr)
if ll1.stdout != ll2.stdout:
    fail("emit-llvm is not deterministic")
h1 = sha256(ll1.stdout)
h2 = sha256(ll2.stdout)
if b"anl_mono_" not in ll1.stdout:
    fail("emit-llvm missing monomorphized instances")
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in ll1.stdout:
        fail(f"emit-llvm leaked {forbidden!r}")
syms = sorted(set(m.decode() for m in
                  re.findall(rb"anl_mono_[A-Za-z0-9_]+", ll1.stdout)))
for needle in ("gstrmap_5F_5Fsupported__",
               "gstrmap_5F_5Fvalid__",
               "gstrmap_5F_5Fload_5Felem__",
               "gstrmap_5F_5Fstore_5Felem__",
               "gstrmap_5F_5Fput__",
               "gstrmap_5F_5Fget_5For__"):
    if not any(needle in sym for sym in syms):
        fail(f"emit-llvm missing monomorphized instance for {needle}")
for needle in ("put__1_2_u8", "put__1_3_u32", "put__1_3_u64",
               "get_5For__1_2_u8", "get_5For__1_3_u32", "get_5For__1_3_u64"):
    if not any(needle in sym for sym in syms):
        fail(f"emit-llvm missing value instance for {needle}")
print(f"emit-llvm sha256 run1={h1} run2={h2} identical=yes")
print(f"emit-llvm anl_mono symbols ({len(syms)}):",
      ", ".join(syms[:10]))

# Cross-module use: anh templates + consuming program with explicit inst.
cross = tmp / "cross"
cross.mkdir()
lib_src = cross / "gstrmap_lib.anl"
lib_src.write_text(f'''(anl 1
  (module gstrmap_cross_lib)
  (import "{ANLS}/gstrmap.anl"
    (only new len capacity contains get_or put remove clear rehash free))
  (fn roundtrip_u64
    (params (x u64)) (ret u64) (effects alloc)
    (let m (call new (const u64 8)))
    (let ok (call (inst put u64) m "k" x))
    (let v (call (inst get_or u64) m "k" (const u64 0)))
    (let n (call len m))
    (call free m)
    (if ok (do (return (add v n))) (do))
    (return (const u64 0)))
  (fn query_u8
    (params (x u8)) (ret u64) (effects alloc)
    (let m (call new (const u64 8)))
    (let ok (call (inst put u8) m "byte" x))
    (let v (call (inst get_or u8) m "byte" (const u8 0)))
    (let has (call contains m "byte"))
    (call free m)
    (if (and ok has) (do (return (add (cast wrap u64 v) (const u64 1)))) (do))
    (return (const u64 0)))
  (fn cap_u32
    (params) (ret u64) (effects alloc)
    (let m (call new (const u64 0)))
    (let c (call capacity m))
    (let ok (call (inst put u32) m "cap" (const u32 41)))
    (let v (call (inst get_or u32) m "cap" (const u32 0)))
    (call free m)
    (if ok (do (return (add c (cast wrap u64 v)))) (do))
    (return (const u64 0)))
  (fn map_roundtrip
    (type-params (T))
    (params (key string) (value T) (fallback T))
    (ret T)
    (effects alloc)
    (let m (call new (const u64 8)))
    (let ok (call (inst put T) m key value))
    (let v (call (inst get_or T) m key fallback))
    (let n (call len m))
    (call free m)
    (drop ok)
    (drop n)
    (return v)))
''')
lib_anh = cross / "gstrmap_lib.anh"
lib_anh2 = cross / "gstrmap_lib2.anh"
r1 = run("anh", lib_src, "-o", lib_anh)
r2 = run("anh", lib_src, "-o", lib_anh2)
if r1.returncode != 0 or r1.stderr or r2.returncode != 0 or r2.stderr:
    fail("anh generation failed", r1.stderr, r2.stderr)
if not lib_anh.exists() or not lib_anh2.exists():
    fail("anh did not write interface files")
if lib_anh.read_bytes() != lib_anh2.read_bytes():
    fail("anh output is not deterministic")
anh_text = lib_anh.read_text()
anh_needles = [
    "(templates",
    "(fn std__gstrmap__max_cap",
    "(fn std__gstrmap__initial_cap",
    "(fn std__gstrmap__header_len",
    "(fn std__gstrmap__slot_size",
    "(fn std__gstrmap__seg_slots",
    "(fn std__gstrmap__magic",
    "(fn std__gstrmap__seg_payload",
    "(fn std__gstrmap__seg_for",
    "(fn std__gstrmap__slot_off",
    "(fn std__gstrmap__valid_header",
    "(fn std__gstrmap__hash_of",
    "(fn std__gstrmap__tag_of",
    "(fn std__gstrmap__key_equals",
    "(fn std__gstrmap__new",
    "(fn std__gstrmap__len",
    "(fn std__gstrmap__capacity",
    "(fn std__gstrmap__contains",
    "(fn std__gstrmap__remove",
    "(fn std__gstrmap__clear",
    "(fn std__gstrmap__rehash",
    "(fn std__gstrmap__free",
    "(fn std__gstrmap__supported (type-params (T))",
    "(fn std__gstrmap__valid (type-params (T))",
    "(fn std__gstrmap__load_elem (type-params (T))",
    "(fn std__gstrmap__store_elem (type-params (T))",
    "(fn std__gstrmap__get_or (type-params (T))",
    "(fn std__gstrmap__put (type-params (T))",
    "(fn map_roundtrip (type-params (T))",
    "(call (inst std__gstrmap__put T)",
    "(call (inst std__gstrmap__get_or T)",
]
for needle in anh_needles:
    if needle not in anh_text:
        fail(f"cross-module .anh missing {needle!r}", anh_text)
print(f"cross-module .anh sha256={sha256(lib_anh.read_bytes())}")
for needle in anh_needles:
    print(f"  anh templates contains: {needle}")
rchk = run("anh", "--check", lib_anh, lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gstrmap_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

cross_src = cross / "gstrmap_cross_main.anl"
cross_src.write_text(f'''(anl 1
  (module gstrmap_cross_main)
  (import "{lib_src}" (only roundtrip_u64 query_u8 cap_u32))
  (import "{ANLS}/gstrmap.anl"
    (only new len contains get_or put free))
  (import "{ANLS}/io.anl" (only println_u64))
  (import "{ANLS}/testing.anl" (only assert_true))
  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call println_u64 (call roundtrip_u64 (const u64 41)))
    (call println_u64 (call query_u8 (const u8 7)))
    (call println_u64 (call cap_u32))
    (let m (call new (const u64 8)))
    (call assert_true (call (inst put u64) m "x" (const u64 123)))
    (call assert_true (call contains m "x"))
    (call println_u64 (call (inst get_or u64) m "x" (const u64 0)))
    (call free m)
    (let m2 (call new (const u64 8)))
    (call assert_true (call (inst put u32) m2 "y" (const u32 9)))
    (call println_u64
      (cast wrap u64 (call (inst get_or u32) m2 "y" (const u32 0))))
    (call println_u64 (call len m2))
    (call free m2)
    (return (const u32 0))))
''')
cross_expected = b"42\n8\n49\n123\n9\n1\n"
rc = run("check", cross_src)
if (rc.returncode != 0 or rc.stderr or
        b"check ok: gstrmap_cross_main" not in rc.stdout):
    fail("cross check failed", rc.stdout, rc.stderr)
print("cross check:", rc.stdout.decode("utf-8").strip())
rr = run("run", cross_src)
if rr.returncode != 0 or rr.stderr:
    fail("cross interpreter failed", f"rc={rr.returncode}", rr.stderr)
cross_interp_lines = split_interp(rr.stdout, cross_expected)
if cross_interp_lines is None:
    fail("cross interpreter stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rr.stdout!r}")
cross_exe = cross / "gstrmap_cross_main"
rb2 = run("build", cross_src, "-o", cross_exe)
if rb2.returncode != 0 or rb2.stderr:
    fail("cross native build failed", rb2.stderr)
print("cross build with matching .anh: ok")
rxn = subprocess.run([str(cross_exe)], cwd=str(ROOT),
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     env=asan_env())
if rxn.returncode != 0:
    fail("cross native executable failed", f"rc={rxn.returncode}", rxn.stderr)
check_sanitizer("cross native", rxn.stderr)
if rxn.stderr:
    fail("cross native executable wrote stderr", rxn.stderr)
if rxn.stdout != cross_expected:
    fail("cross native stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rxn.stdout!r}")
if cross_interp_lines != rxn.stdout.splitlines():
    fail("cross interpreter/native stdout lines differ",
         cross_interp_lines, rxn.stdout.splitlines())
print("cross program stdout:")
sys.stdout.write(rxn.stdout.decode("utf-8"))

# Stage C: .anh template round-trip change detection and interface
# consumption through the checked .anh.
lib_text = lib_src.read_text()
body_mut_text = lib_text.replace(
    "    (let n (call len m))\n    (call free m)\n    (drop ok)\n",
    "    (let n (call len m))\n"
    "    (let extra (call capacity m))\n"
    "    (drop extra)\n"
    "    (call free m)\n    (drop ok)\n", 1)
if body_mut_text == lib_text:
    fail("failed to construct generic template body edit")
lib_body = cross / "gstrmap_lib_body.anl"
lib_body.write_text(body_mut_text)
rbody = run("check", lib_body)
if (rbody.returncode != 0 or rbody.stderr or
        b"check ok: gstrmap_cross_lib" not in rbody.stdout):
    fail("template body edit check failed", rbody.stdout, rbody.stderr)
rbody_chk = run("anh", "--check", lib_anh, lib_body)
body_err = rbody_chk.stderr.decode("utf-8", "replace")
if rbody_chk.returncode != 1:
    fail("template body edit --check expected rc=1",
         f"rc={rbody_chk.returncode}", body_err)
for needle in ("anh check failed:", "template function map_roundtrip:",
               "(extra u64)"):
    if needle not in body_err:
        fail(f"template body edit --check missing {needle!r}", body_err)
print("anh template body change: detected")

sig_mut_text = lib_text.replace(
    "    (params (key string) (value T) (fallback T))\n",
    "    (params (key string) (value T) (fallback T) (extra u64))\n", 1)
if sig_mut_text == lib_text:
    fail("failed to construct generic template signature edit")
lib_sig = cross / "gstrmap_lib_sig.anl"
lib_sig.write_text(sig_mut_text)
rsig = run("anh", "--check", lib_anh, lib_sig)
sig_err = rsig.stderr.decode("utf-8", "replace")
if rsig.returncode != 1:
    fail("template signature edit --check expected rc=1",
         f"rc={rsig.returncode}", sig_err)
for needle in ("anh check failed:", "template function map_roundtrip:",
               "(params (key string) (value T) (fallback T) (extra u64))"):
    if needle not in sig_err:
        fail(f"template signature edit --check missing {needle!r}", sig_err)
print("anh template signature change: detected")

# Mutating the imported std.gstrmap template body in a temp copy is also
# detected through the lib module's .anh.
gstrmap_src_text = (ANLS / "gstrmap.anl").read_text()
if '(import "mem.anl"' not in gstrmap_src_text:
    fail("gstrmap.anl mem import missing")
dep_mut_text = gstrmap_src_text.replace(
    '(import "mem.anl"', f'(import "{ANLS}/mem.anl"', 1)
put_sig_line = ("    (params (h i64) (key string) (value T)) (ret bool) "
                "(effects alloc)\n")
if put_sig_line not in dep_mut_text:
    fail("gstrmap put template signature not found")
dep_mut_text = dep_mut_text.replace(
    put_sig_line,
    put_sig_line +
    "    (let fuzz_noop (const u64 0))\n"
    "    (drop fuzz_noop)\n", 1)
dep_mut = cross / "gstrmap_dep_mut.anl"
dep_mut.write_text(dep_mut_text)
lib_dep = cross / "gstrmap_lib_depmut.anl"
lib_dep.write_text(lib_text.replace(f"{ANLS}/gstrmap.anl",
                                    str(dep_mut), 1))
rdep = run("check", lib_dep)
if (rdep.returncode != 0 or rdep.stderr or
        b"check ok: gstrmap_cross_lib" not in rdep.stdout):
    fail("std.gstrmap template mutation check failed",
         rdep.stdout, rdep.stderr)
rdep_chk = run("anh", "--check", lib_anh, lib_dep)
dep_err = rdep_chk.stderr.decode("utf-8", "replace")
if rdep_chk.returncode != 1:
    fail("std.gstrmap template change --check expected rc=1",
         f"rc={rdep_chk.returncode}", dep_err)
for needle in ("anh check failed:", "template function std__gstrmap__put:",
               "(fuzz_noop u64)"):
    if needle not in dep_err:
        fail(f"std.gstrmap template change --check missing {needle!r}",
             dep_err)
print("anh std.gstrmap template change: detected")

# Deleting the std.gstrmap put template entry from .anh is rejected with the
# documented E_TYPE_INVALID [INTERFACE] missing-template diagnostic.
anh_lines = lib_anh.read_text().splitlines(keepends=True)
kept_lines = [ln for ln in anh_lines
              if "(fn std__gstrmap__put (type-params (T))" not in ln]
if len(kept_lines) != len(anh_lines) - 1:
    fail("failed to delete std__gstrmap__put template entry",
         f"before={len(anh_lines)} after={len(kept_lines)}")
missing_anh = cross / "gstrmap_lib_missing.anh"
missing_anh.write_text("".join(kept_lines))
rmiss = run("anh", "--check", missing_anh, lib_src)
miss_err = rmiss.stderr.decode("utf-8", "replace")
if rmiss.returncode != 1:
    fail("missing template --check expected rc=1",
         f"rc={rmiss.returncode}", miss_err)
for needle in ("anh check failed:",
               "template function std__gstrmap__put: missing in interface",
               "E_TYPE_INVALID [INTERFACE] generic template for "
               "gstrmap_cross_lib.std__gstrmap__put<T> is missing "
               "from interface"):
    if needle not in miss_err:
        fail(f"missing template --check missing {needle!r}", miss_err)
print("anh missing std.gstrmap template: E_TYPE_INVALID detected")

# Cross-module interface consumption example through the checked .anh:
# generic lib templates instantiate (inst std__gstrmap__put T) /
# (inst std__gstrmap__get_or T), and the consumer also consumes the
# qualified mangled template names directly.
iface_src = cross / "gstrmap_iface_main.anl"
iface_src.write_text(f'''(anl 1
  (module gstrmap_iface_main)
  (import "{lib_src}" (only map_roundtrip))
  (import "{ANLS}/gstrmap.anl" (only new len get_or free))
  (import "{ANLS}/io.anl" (only println_u64))
  (import "{ANLS}/testing.anl" (only assert_true))
  (fn main
    (params) (ret u32) (effects io alloc abort)
    (let a (call (inst map_roundtrip u64) "k" (const u64 55)
      (const u64 0)))
    (call println_u64 a)
    (let b (call (inst map_roundtrip u8) "b" (const u8 9) (const u8 0)))
    (call println_u64 (cast wrap u64 b))
    (let c (call (inst map_roundtrip u32) "c" (const u32 12)
      (const u32 0)))
    (call println_u64 (cast wrap u64 c))
    (let m (call new (const u64 8)))
    (call assert_true
      (call (inst std__gstrmap__put u32) m "q" (const u32 7)))
    (let v (call (inst std__gstrmap__get_or u32) m "q" (const u32 0)))
    (call println_u64 (cast wrap u64 v))
    (call free m)
    (let m2 (call new (const u64 8)))
    (call assert_true
      (call (inst std__gstrmap__put u8) m2 "z" (const u8 3)))
    (call println_u64
      (cast wrap u64
        (call (inst std__gstrmap__get_or u8) m2 "z" (const u8 0))))
    (call free m2)
    (return (const u32 0))))
''')
iface_expected = b"55\n9\n12\n7\n3\n"
ric = run("check", iface_src)
if (ric.returncode != 0 or ric.stderr or
        b"check ok: gstrmap_iface_main" not in ric.stdout):
    fail("interface consumer check failed", ric.stdout, ric.stderr)
print("interface consumer check:", ric.stdout.decode("utf-8").strip())
rir = run("run", iface_src)
if rir.returncode != 0 or rir.stderr:
    fail("interface consumer interpreter failed",
         f"rc={rir.returncode}", rir.stderr)
iface_interp_lines = split_interp(rir.stdout, iface_expected)
if iface_interp_lines is None:
    fail("interface consumer interpreter stdout mismatch",
         f"expected: {iface_expected!r}", f"got: {rir.stdout!r}")
iface_exe = cross / "gstrmap_iface_main"
rib = run("build", iface_src, "-o", iface_exe)
if rib.returncode != 0 or rib.stderr:
    fail("interface consumer build failed", rib.stderr)
print("interface consumer build through checked .anh: ok")
rin = subprocess.run([str(iface_exe)], cwd=str(ROOT),
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     env=asan_env())
if rin.returncode != 0:
    fail("interface consumer native failed", f"rc={rin.returncode}",
         rin.stderr)
check_sanitizer("interface consumer native", rin.stderr)
if rin.stderr:
    fail("interface consumer native wrote stderr", rin.stderr)
if rin.stdout != iface_expected:
    fail("interface consumer native stdout mismatch",
         f"expected: {iface_expected!r}", f"got: {rin.stdout!r}")
if iface_interp_lines != rin.stdout.splitlines():
    fail("interface consumer interpreter/native lines differ",
         iface_interp_lines, rin.stdout.splitlines())
print("interface consumer stdout:")
sys.stdout.write(rin.stdout.decode("utf-8"))

ill1 = run("emit-llvm", iface_src)
ill2 = run("emit-llvm", iface_src)
if (ill1.returncode != 0 or ill1.stderr or
        ill2.returncode != 0 or ill2.stderr):
    fail("interface consumer emit-llvm failed", ill1.stderr, ill2.stderr)
if ill1.stdout != ill2.stdout:
    fail("interface consumer emit-llvm is not deterministic")
ih1 = sha256(ill1.stdout)
ih2 = sha256(ill2.stdout)
if b"anl_mono_" not in ill1.stdout:
    fail("interface consumer emit-llvm missing monomorphized instances")
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in ill1.stdout:
        fail(f"interface consumer emit-llvm leaked {forbidden!r}")
isyms = sorted(set(m.decode() for m in
                   re.findall(rb"anl_mono_[A-Za-z0-9_]+", ill1.stdout)))
for needle in ("map_5Froundtrip__1_2_u8",
               "map_5Froundtrip__1_3_u32",
               "map_5Froundtrip__1_3_u64",
               "gstrmap_5F_5Fput__1_2_u8",
               "gstrmap_5F_5Fput__1_3_u32",
               "gstrmap_5F_5Fput__1_3_u64",
               "gstrmap_5F_5Fget_5For__1_2_u8",
               "gstrmap_5F_5Fget_5For__1_3_u32",
               "gstrmap_5F_5Fget_5For__1_3_u64"):
    if not any(needle in sym for sym in isyms):
        fail(f"interface consumer emit-llvm missing symbol {needle}")
print(f"interface consumer emit-llvm sha256 run1={ih1} run2={ih2} identical=yes")

# Consumer check fails with E_TYPE_INVALID when the dependency generic
# template signature changes.
iface_sig_src = cross / "gstrmap_iface_main_sig.anl"
iface_sig_src.write_text(
    iface_src.read_text().replace(str(lib_src), str(lib_sig), 1))
rsig_consumer = run("check", iface_sig_src)
sig_consumer_err = rsig_consumer.stderr.decode("utf-8", "replace")
if rsig_consumer.returncode != 1:
    fail("consumer mutated signature check expected rc=1",
         f"rc={rsig_consumer.returncode}", sig_consumer_err)
for needle in ("E_TYPE_INVALID", "call argument count mismatch"):
    if needle not in sig_consumer_err:
        fail(f"consumer mutated signature check missing {needle!r}",
             sig_consumer_err)
print("consumer template signature change check: E_TYPE_INVALID detected")

# Consumer build fails with interface mismatch when the checked .anh is
# tampered to drop a std.gstrmap template entry; no output or cache remains.
orig_anh_bytes = lib_anh.read_bytes()
lib_anh.write_text("".join(kept_lines))
tampered_exe = cross / "gstrmap_iface_tampered"
rtamp = run("build", iface_src, "-o", tampered_exe)
tamp_err = rtamp.stderr.decode("utf-8", "replace")
if rtamp.returncode != 1:
    fail("tampered .anh build expected rc=1",
         f"rc={rtamp.returncode}", tamp_err)
for needle in ("interface mismatch:", "gstrmap_lib.anh",
               "E_TYPE_INVALID [INTERFACE] generic template for "
               "gstrmap_cross_lib.std__gstrmap__put<T> is missing "
               "from interface"):
    if needle not in tamp_err:
        fail(f"tampered .anh build missing {needle!r}", tamp_err)
if (tampered_exe.exists() or
        Path(str(tampered_exe) + ".anlcache").exists()):
    fail("tampered .anh build left output or cache")
lib_anh.write_bytes(orig_anh_bytes)
print("consumer build with tampered .anh: interface mismatch detected")

# Negative probes.
probes = [
    ("wrong key type",
     f'''(anl 1 (module gstrmap_bad_key)
  (import "{ANLS}/gstrmap.anl" (only new put free))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call new (const u64 8)))
    (let ok (call (inst put u32) m (const u64 1) (const u32 2)))
    (drop ok)
    (call free m)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("wrong value type",
     f'''(anl 1 (module gstrmap_bad_value)
  (import "{ANLS}/gstrmap.anl" (only new put free))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call new (const u64 8)))
    (let ok (call (inst put u32) m "k" (const u64 1)))
    (drop ok)
    (call free m)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("wrong fallback type",
     f'''(anl 1 (module gstrmap_bad_fallback)
  (import "{ANLS}/gstrmap.anl" (only new get_or free))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call new (const u64 8)))
    (let v (call (inst get_or u32) m "k" (const u64 1)))
    (drop v)
    (call free m)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("put wrong arity",
     f'''(anl 1 (module gstrmap_bad_put_arity)
  (import "{ANLS}/gstrmap.anl" (only new put free))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call new (const u64 8)))
    (let ok (call (inst put u32) m "k"))
    (drop ok)
    (call free m)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID",)),
    ("get_or wrong arity",
     f'''(anl 1 (module gstrmap_bad_get_arity)
  (import "{ANLS}/gstrmap.anl" (only new get_or free))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call new (const u64 8)))
    (let v (call (inst get_or u32) m "k"))
    (drop v)
    (call free m)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID",)),
    ("wrong type-arg arity",
     f'''(anl 1 (module gstrmap_bad_targs)
  (import "{ANLS}/gstrmap.anl" (only new put free))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call new (const u64 8)))
    (let ok (call (inst put u32 u64) m "k" (const u32 1)))
    (drop ok)
    (call free m)
    (return (const u32 0))))
''',
     ("E_TYPE_MISMATCH", "expects 1 type argument")),
    ("omitted inst put",
     f'''(anl 1 (module gstrmap_bad_inst)
  (import "{ANLS}/gstrmap.anl" (only new put free))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call new (const u64 8)))
    (let ok (call put m "k" (const u32 1)))
    (drop ok)
    (call free m)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "has type parameters; use (call (inst", "put")),
    ("omitted inst get_or",
     f'''(anl 1 (module gstrmap_bad_inst_get)
  (import "{ANLS}/gstrmap.anl" (only new get_or free))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call new (const u64 8)))
    (let v (call get_or m "k" (const u32 1)))
    (drop v)
    (call free m)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "has type parameters; use (call (inst", "get_or")),
    ("effect mismatch new",
     f'''(anl 1 (module gstrmap_bad_effect)
  (import "{ANLS}/gstrmap.anl" (only new free))
  (fn pure_make (params) (ret i64) (effects)
    (return (call new (const u64 8))))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call pure_make))
    (call free m)
    (return (const u32 0))))
''',
     ("E_EFFECT_MISMATCH",
      "operation effect is not allowed by function declaration")),
    ("effect mismatch put",
     f'''(anl 1 (module gstrmap_bad_effect_put)
  (import "{ANLS}/gstrmap.anl" (only put))
  (fn pure_put (params (m i64)) (ret bool) (effects)
    (return (call (inst put u32) m "k" (const u32 1))))
  (fn main (params) (ret u32) (effects alloc)
    (let ok (call pure_put (const i64 0)))
    (drop ok)
    (return (const u32 0))))
''',
     ("E_EFFECT_MISMATCH",
      "operation effect is not allowed by function declaration")),
    ("consumed handle",
     f'''(anl 1 (module gstrmap_bad_moved)
  (import "{ANLS}/gstrmap.anl" (only new put free))
  (type struct HandleBox (field h i64))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call new (const u64 8)))
    (let b (make HandleBox (field h m)))
    (drop b)
    (let h (get b h))
    (let ok (call (inst put u32) h "k" (const u32 1)))
    (drop ok)
    (call free m)
    (return (const u32 0))))
''',
     ("E_INIT_READ", "use of moved local")),
]
for idx, (label, text, needles) in enumerate(probes):
    probe = tmp / f"gstrmap_probe_{idx}.anl"
    probe.write_text(text)
    rp = run("check", probe)
    perr = rp.stderr.decode("utf-8", "replace")
    if rp.returncode != 1:
        fail(f"{label}: expected rc=1", f"rc={rp.returncode}", perr)
    for needle in needles:
        if needle not in perr:
            fail(f"{label}: missing {needle!r}", perr)
    print(f"{label}:", f"rc={rp.returncode}",
          perr.strip().splitlines()[0])

print("gstrmap smoke ok")
