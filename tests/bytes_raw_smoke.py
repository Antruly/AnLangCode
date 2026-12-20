#!/usr/bin/env python3
"""Smoke-test bytes.new_from_raw / bytes.append_raw / bytes.copy_to_raw on the
interpreter and native backends, plus unsafe/type checks."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

SOURCE = '''(anl 1
  (module cabi.bytes_raw_smoke)
  (fn main
    (params)
    (ret u32)
    (effects io alloc)
    (let arr (array u8 (const u8 65) (const u8 66) (const u8 67) (const u8 68)))
    (let base (unsafe (ptr.to_u64 (addr arr))))
    (let p (unsafe (ptr.from_u64 u8 base)))
    (let h (unsafe (bytes.new_from_raw p (const u64 4))))
    (println (ne h (const i64 0)))
    (println (bytes.len h))
    (unsafe (ptr.store p (const u8 90)))
    (let s1 (bytes.to_string h))
    (println s1)
    (drop s1)
    (println (unsafe (bytes.append_raw h p (const u64 4))))
    (println (bytes.len h))
    (let s2 (bytes.to_string h))
    (println s2)
    (drop s2)
    (println (bytes.get_u8 h (const u64 0) (const u32 999)))
    (println (bytes.get_u8 h (const u64 4) (const u32 999)))
    (let dst (array u8 (const u8 0) (const u8 0) (const u8 0) (const u8 0) (const u8 0) (const u8 0)))
    (let dbase (unsafe (ptr.to_u64 (addr dst))))
    (let dp (unsafe (ptr.from_u64 u8 dbase)))
    (println (unsafe (bytes.copy_to_raw h (const u64 1) dp (const u64 3))))
    (let d (unsafe (bytes.new_from_raw dp (const u64 4))))
    (println (bytes.get_u8 d (const u64 0) (const u32 999)))
    (println (bytes.get_u8 d (const u64 1) (const u32 999)))
    (println (bytes.get_u8 d (const u64 2) (const u32 999)))
    (println (bytes.get_u8 d (const u64 3) (const u32 999)))
    (let pn (unsafe (ptr.null u8)))
    (println (unsafe (bytes.copy_to_raw h (const u64 8) pn (const u64 0))))
    (println (unsafe (bytes.copy_to_raw h (const u64 9) dp (const u64 0))))
    (println (unsafe (bytes.copy_to_raw h (const u64 7) dp (const u64 2))))
    (println (unsafe (bytes.copy_to_raw h (const u64 0) pn (const u64 1))))
    (println (unsafe (bytes.copy_to_raw (const i64 0) (const u64 0) dp (const u64 0))))
    (let h0 (unsafe (bytes.new_from_raw pn (const u64 0))))
    (println (ne h0 (const i64 0)))
    (println (bytes.len h0))
    (println (unsafe (bytes.new_from_raw pn (const u64 1))))
    (println (unsafe (bytes.append_raw h0 pn (const u64 0))))
    (println (unsafe (bytes.append_raw h0 pn (const u64 1))))
    (println (unsafe (bytes.append_raw (const i64 0) p (const u64 0))))
    (println (unsafe (bytes.append_raw (const i64 0) p (const u64 1))))
    (println (unsafe (bytes.append_raw h pn (const u64 1))))
    (let s3 (bytes.to_string h))
    (println s3)
    (drop s3)
    (println (unsafe (bytes.append_raw h pn (const u64 0))))
    (println (unsafe (bytes.new_from_raw p (const u64 281474976710657))))
    (println (unsafe (bytes.append_raw h p (const u64 281474976710657))))
    (println (unsafe (bytes.copy_to_raw h (const u64 0) dp (const u64 281474976710657))))
    (bytes.free h)
    (bytes.free h0)
    (bytes.free d)
    (return (const u32 0))))
'''

EXPECTED = b"""true
4
ABCD
true
8
ABCDZBCD
65
90
true
66
67
68
0
true
false
false
false
false
true
0
0
true
false
false
false
false
ABCDZBCD
true
0
false
false
"""

NEGATIVE_UNSAFE = '''(anl 1
  (module cabi.bytes_raw_bad)
  (fn main
    (params)
    (ret u32)
    (effects alloc)
    (let arr (array u8 (const u8 1) (const u8 2)))
    (let base (unsafe (ptr.to_u64 (addr arr))))
    (let p (unsafe (ptr.from_u64 u8 base)))
    (let h (bytes.new_from_raw p (const u64 2)))
    (bytes.free h)
    (return (const u32 0))))
'''

NEGATIVE_READONLY_DST = '''(anl 1
  (module cabi.bytes_raw_bad2)
  (fn copy_ro
    (params (p (rawptr u8)))
    (ret bool)
    (effects alloc)
    (safety unsafe)
    (let h (bytes.new (const u64 4)))
    (let ok (bytes.copy_to_raw h (const u64 0) p (const u64 0)))
    (bytes.free h)
    (return ok))
  (fn main
    (params)
    (ret u32)
    (effects alloc)
    (return (const u32 0))))
'''


def fail(msg, proc=None, extra=b""):
    print(msg)
    if proc is not None:
        print("rc:", proc.returncode)
        print("stdout:", proc.stdout.decode("utf-8", "replace"))
        print("stderr:", proc.stderr.decode("utf-8", "replace"))
    if extra:
        sys.stdout.buffer.write(extra)
    sys.exit(1)


def run(cmd):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)


tmp = Path(tempfile.mkdtemp(prefix="anlbytesraw-"))
try:
    src = tmp / "bytes_raw.anl"
    src.write_text(SOURCE)
    chk = run([str(ANLANG), "check", str(src)])
    if chk.returncode != 0:
        fail("check failed", chk)

    ri = run([str(ANLANG), "run", str(src)])
    if ri.returncode != 0:
        fail("interpreter failed", ri)
    interp = ri.stdout
    if interp.endswith(b"0\n"):
        interp = interp[:-2]
    if interp != EXPECTED:
        fail("interpreter output mismatch", ri,
             b"\ngot:\n" + interp + b"\nexpected:\n" + EXPECTED)

    for cpu in ("baseline", "native"):
        exe = tmp / f"bytes_raw_{cpu}"
        rb = run([str(ANLANG), "build", str(src), "-o", str(exe),
                  "--cpu", cpu])
        if rb.returncode != 0:
            fail(f"{cpu} build failed", rb)
        rn = run([str(exe)])
        if rn.returncode != 0:
            fail(f"{cpu} run failed", rn)
        if rn.stdout != EXPECTED:
            fail(f"{cpu} output mismatch", rn,
                 b"\ngot:\n" + rn.stdout + b"\nexpected:\n" + EXPECTED)

    # Raw bytes builtins must require an unsafe context.
    bad = tmp / "bad_unsafe.anl"
    bad.write_text(NEGATIVE_UNSAFE)
    r = run([str(ANLANG), "check", str(bad)])
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_UNSAFE_CONTEXT" not in combined:
        fail("safe bytes.new_from_raw was not rejected with E_UNSAFE_CONTEXT",
             r)

    # copy_to_raw requires a mutable raw pointer destination.
    bad2 = tmp / "bad_ro_dst.anl"
    bad2.write_text(NEGATIVE_READONLY_DST)
    r = run([str(ANLANG), "check", str(bad2)])
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_TYPE_MISMATCH" not in combined:
        fail("copy_to_raw with readonly dst was not rejected", r)

    print("bytes raw smoke ok")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
