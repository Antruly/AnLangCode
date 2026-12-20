#!/usr/bin/env python3
"""Benchmark std.simd.find_any vs scalar_find_any and str.find on ~2MB of text."""
import platform
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

PATTERN = b"name:alice,age:30\n"
TARGET = b'"'
TARGET_SIZE = 2_000_000
REPEATS = TARGET_SIZE // len(PATTERN)
SCALAR_ITERS = 5
SIMD_ITERS = 60
INDEX_ITERS = 40
RUNS = 5


def check_sum_idx(size, iters):
    return iters * (size - 1) - sum(i & 7 for i in range(iters))


def make_source(tmp):
    # JSON-like field text repeated to ~2MB with the target quote at the end;
    # each scan therefore traverses the whole buffer.
    src = f'''(anl 1 (module simd_bench)
  (import "{ROOT}/lib/std/simd.anl" (only find_any scalar_find_any))
  (import "{ROOT}/lib/std/string.anl" (only index_of))
  (fn main (params) (ret u32) (effects io alloc)
    (let body (str.repeat "name:alice,age:30\\n" (const u64 {REPEATS})))
    (let quote "\\"")
    (let text (str.concat body quote))
    (let size (str.len text))
    (println size)

    (let i1 (const u64 0))
    (let acc1 (const u64 0))
    (let s1 (time.monotonic_ns))
    (while (lt i1 (const u64 {SCALAR_ITERS})) (do
      (let from1 (band i1 (const u64 7)))
      (set acc1 (add acc1 (call scalar_find_any text quote from1)))
      (set i1 (add i1 (const u64 1)))))
    (let e1 (time.monotonic_ns))
    (println acc1)
    (println (sub e1 s1))

    (let i2 (const u64 0))
    (let acc2 (const u64 0))
    (let s2 (time.monotonic_ns))
    (while (lt i2 (const u64 {SIMD_ITERS})) (do
      (let from2 (band i2 (const u64 7)))
      (set acc2 (add acc2 (call find_any text quote from2)))
      (set i2 (add i2 (const u64 1)))))
    (let e2 (time.monotonic_ns))
    (println acc2)
    (println (sub e2 s2))

    (let i3 (const u64 0))
    (let acc3 (const u64 0))
    (let s3 (time.monotonic_ns))
    (while (lt i3 (const u64 {INDEX_ITERS})) (do
      (let off (band i3 (const u64 7)))
      (let view (str.slice text off (sub size off)))
      (set acc3 (add acc3 (call index_of view quote)))
      (set i3 (add i3 (const u64 1)))))
    (let e3 (time.monotonic_ns))
    (println acc3)
    (println (sub e3 s3))
    (return (const u32 0))))
'''
    path = tmp / "bench_simd.anl"
    path.write_text(src)
    return path


def main():
    tmp = Path(tempfile.mkdtemp(prefix="anlsimdbench-"))
    src = make_source(tmp)
    exe = tmp / "bench_simd"
    rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rb.returncode != 0:
        sys.stderr.write((rb.stdout + rb.stderr).decode("utf-8", "replace"))
        sys.exit(1)

    runs = []
    size = 0
    for _ in range(RUNS):
        rp = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        if rp.returncode != 0:
            sys.stderr.write(rp.stderr.decode("utf-8", "replace"))
            sys.exit(1)
        vals = [int(x) for x in rp.stdout.split()]
        if len(vals) != 7:
            sys.stderr.write(f"unexpected benchmark output: {rp.stdout!r}\n")
            sys.exit(1)
        size = vals[0]
        expected_scalar = SCALAR_ITERS * (size - 1)
        expected_simd = SIMD_ITERS * (size - 1)
        expected_idx = check_sum_idx(size, INDEX_ITERS)
        if vals[1] != expected_scalar or vals[3] != expected_simd or vals[5] != expected_idx:
            sys.stderr.write(f"checksum mismatch: {vals}\n")
            sys.exit(1)
        runs.append((vals[2], vals[4], vals[6]))

    med = [statistics.median(r[i] for r in runs) for i in range(3)]
    mbytes = size / 1_000_000.0
    scalar_ns_mb = med[0] / SCALAR_ITERS / mbytes
    simd_ns_mb = med[1] / SIMD_ITERS / mbytes
    index_ns_mb = med[2] / INDEX_ITERS / mbytes
    print(f"machine: {platform.machine()} {platform.system()} {platform.release()} | clang {subprocess.run(['clang', '--version'], stdout=subprocess.PIPE, text=True).stdout.splitlines()[0]}")
    print(f"SIMD scan benchmark: {size} bytes (~{mbytes:.2f} MB), {RUNS} runs, median elapsed")
    print(f"{'config':<18} {'iters':>6} {'elapsed_ms':>11} {'ns/MB':>10} {'speedup':>8}")
    rows = [
        ("scalar_find_any", SCALAR_ITERS, med[0], scalar_ns_mb, 1.0),
        ("std.simd.find_any", SIMD_ITERS, med[1], simd_ns_mb,
         scalar_ns_mb / simd_ns_mb if simd_ns_mb else 0.0),
        ("std.string.index_of", INDEX_ITERS, med[2], index_ns_mb,
         scalar_ns_mb / index_ns_mb if index_ns_mb else 0.0),
    ]
    for name, iters, ns, per_mb, speedup in rows:
        print(f"{name:<18} {iters:6d} {ns / 1e6:11.3f} {per_mb:10.2f} {speedup:8.2f}x")


if __name__ == "__main__":
    main()
