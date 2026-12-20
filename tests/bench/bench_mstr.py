#!/usr/bin/env python3
"""Mutable-string benchmark: std.strbuf vs std.mstr append/finish, reuse and replace.

Generates deterministic AnLang programs into a temporary directory, verifies
their checksums against an independent Python model on both backends, and
measures native runs with interleaved ordering (2 warmup + 7 measured runs).
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ANLANG = ROOT / "build" / "anlangc"
STRBUF = ROOT / "anlang" / "lib" / "std" / "strbuf.anl"
MSTR = ROOT / "anlang" / "lib" / "std" / "mstr.anl"
IO = ROOT / "anlang" / "lib" / "std" / "io.anl"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

MASK = 0xFFFFFFFF
FNV_OFFSET = 2166136261
FNV_PRIME = 16777619

BLOCK = "ab_cd_ef_gh_ij_kl_mn_op_qr_st_uv"
NEEDLE = "NEEDLE_ONE_LONG_OCCURRENCE_PATTERN_0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_!"

# Native benchmark parameters: each program appends up to 16,384,000 bytes
# (below the std.mstr 16 MiB cap) or scans 8-16 KiB inputs repeatedly.
BENCH_N = 16000
BENCH_CHUNK_BASE = "0123456789abcdef"
BENCH_CHUNK_REP = 64  # 1024-byte chunk
BENCH_CYCLES = 20
BENCH_D1_ITERS = 500
BENCH_D2_ITERS = 600
BENCH_D3_ITERS = 1200
BENCH_D4_ITERS = 100000

# Interpreter correctness parameters: the reference interpreter enforces a
# fixed 1,000,000-step execution budget, so the same generated workloads run
# with smaller counts to stay inside it.
INTERP_N = 48
INTERP_CHUNK_REP = 8
INTERP_CYCLES = 3
INTERP_D1_ITERS = 3
INTERP_D2_ITERS = 1
INTERP_D3_ITERS = 3
INTERP_D4_ITERS = 5


def anl_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def checksum_bytes(data):
    n = len(data)
    h = FNV_OFFSET
    h = ((h ^ (n & MASK)) * FNV_PRIME) & MASK
    stride = 1 if n <= 1024 else n >> 10
    i = 0
    while i < n:
        h = ((h ^ data[i]) * FNV_PRIME) & MASK
        i += stride
    return h


CHECKSUM_FN = f'''  (fn checksum (params (s string)) (ret u64) (effects alloc)
    (let n (str.len s))
    (let h (const u64 {FNV_OFFSET}))
    (set h (band (mul (bxor h (band n (const u64 {MASK}))) (const u64 {FNV_PRIME})) (const u64 {MASK})))
    (let stride (const u64 1))
    (if (gt n (const u64 1024)) (do (set stride (shr n (const u64 10)))) (do))
    (let i (const u64 0))
    (while (lt i n) (do
      (let b (cast wrap u64 (str.byte_at s i)))
      (set h (band (mul (bxor h b) (const u64 {FNV_PRIME})) (const u64 {MASK})))
      (set i (add i stride))))
    (return h))
'''


def gen_append_program(kind, n, chunk_base, chunk_rep):
    imp = STRBUF if kind == "A" else MSTR
    if kind == "A":
        only = "new append append_byte finish len clear free"
        body = f'''    (let h (call new (const u64 64)))
    (let i (const u64 0))
    (while (lt i (const u64 {n})) (do
      (let ok (call append h chunk))
      (set i (add i (const u64 1)))))
    (let s (call finish h))
    (call println_u64 (call checksum s))
    (drop s)
    (call free h)'''
    else:
        only = "pool_new pool_destroy with_cap append append_byte reset reuse finish len capacity free replace"
        body = f'''    (let pool (call pool_new (const u64 8)))
    (let h (call with_cap pool (const u64 64)))
    (let i (const u64 0))
    (while (lt i (const u64 {n})) (do
      (let ok (call append pool h chunk))
      (set i (add i (const u64 1)))))
    (let s (call finish pool h))
    (call println_u64 (call checksum s))
    (drop s)
    (let fr (call free pool h))
    (let pd (call pool_destroy pool))'''
    src = f'''(anl 1 (module benchmstr)
  (import "{imp}" (only {only}))
  (import "{IO}" (only println_u64))
{CHECKSUM_FN}  (fn main (params) (ret u32) (effects io alloc)
    (let chunk (str.repeat {anl_str(chunk_base)} (const u64 {chunk_rep})))
{body}
    (return (const u32 0))))
'''
    chunk = (chunk_base * chunk_rep).encode()
    expected = checksum_bytes(chunk * n)
    return src, expected


def gen_reuse_program(n, cycles, chunk_base, chunk_rep):
    src = f'''(anl 1 (module benchmstr)
  (import "{MSTR}" (only pool_new pool_destroy with_cap append append_byte reset reuse finish len capacity free replace))
  (import "{IO}" (only println_u64))
{CHECKSUM_FN}  (fn main (params) (ret u32) (effects io alloc)
    (let chunk (str.repeat {anl_str(chunk_base)} (const u64 {chunk_rep})))
    (let acc (const u64 {FNV_OFFSET}))
    (let pool (call pool_new (const u64 8)))
    (let h (call with_cap pool (const u64 64)))
    (let c (const u64 0))
    (let cap0 (const u64 0))
    (let capok (const bool true))
    (while (lt c (const u64 {cycles})) (do
      (let i (const u64 0))
      (while (lt i (const u64 {n})) (do
        (let ok (call append pool h chunk))
        (set i (add i (const u64 1)))))
      (if (eq c (const u64 0)) (do (set cap0 (call capacity pool h))) (do))
      (let capn (call capacity pool h))
      (if (ne capn cap0) (do (set capok (const bool false))) (do))
      (let ln (call len pool h))
      (set acc (band (mul (bxor acc (band ln (const u64 {MASK}))) (const u64 {FNV_PRIME})) (const u64 {MASK})))
      (if (lt (add c (const u64 1)) (const u64 {cycles}))
        (do (let rr (call reset pool h)))
        (do))
      (set c (add c (const u64 1)))))
    (let s (call finish pool h))
    (let hh (call checksum s))
    (call println_u64 (band (mul (bxor acc hh) (const u64 {FNV_PRIME})) (const u64 {MASK})))
    (drop s)
    (let fr (call free pool h))
    (let pd (call pool_destroy pool))
    (if capok (do) (do (return (const u32 1))))
    (return (const u32 0))))
'''
    chunk = (chunk_base * chunk_rep).encode()
    content = chunk * n
    acc = FNV_OFFSET
    for _ in range(cycles):
        ln = len(content)
        acc = ((acc ^ (ln & MASK)) * FNV_PRIME) & MASK
    hh = checksum_bytes(content)
    expected = ((acc ^ hh) * FNV_PRIME) & MASK
    return src, expected


def gen_replace_program(base_expr, base_bytes, from_s, to_s, iters):
    src = f'''(anl 1 (module benchmstr)
  (import "{MSTR}" (only pool_new pool_destroy with_cap append reset finish len capacity free replace))
  (import "{IO}" (only println_u64))
{CHECKSUM_FN}  (fn main (params) (ret u32) (effects io alloc)
    (let base {base_expr})
    (let pool (call pool_new (const u64 8)))
    (let h (call with_cap pool (const u64 64)))
    (let acc (const u64 {FNV_OFFSET}))
    (let allok (const bool true))
    (let c (const u64 0))
    (while (lt c (const u64 {iters})) (do
      (let rr (call reset pool h))
      (let ap (call append pool h base))
      (let ok (call replace pool h {anl_str(from_s)} {anl_str(to_s)}))
      (set allok (and allok (and ap ok)))
      (let ln (call len pool h))
      (set acc (band (mul (bxor acc (band ln (const u64 {MASK}))) (const u64 {FNV_PRIME})) (const u64 {MASK})))
      (set c (add c (const u64 1)))))
    (let s (call finish pool h))
    (let hash (call checksum s))
    (call println_u64 (band (mul (bxor acc hash) (const u64 {FNV_PRIME})) (const u64 {MASK})))
    (drop s)
    (let fr (call free pool h))
    (let pd (call pool_destroy pool))
    (if allok (do) (do (return (const u32 1))))
    (return (const u32 0))))
'''
    if from_s == "":
        result = base_bytes
    else:
        result = base_bytes.replace(from_s.encode(), to_s.encode())
    acc = FNV_OFFSET
    for _ in range(iters):
        ln = len(result)
        acc = ((acc ^ (ln & MASK)) * FNV_PRIME) & MASK
    hh = checksum_bytes(result)
    expected = ((acc ^ hh) * FNV_PRIME) & MASK
    return src, expected


def repeat_program(reps):
    base = BLOCK * reps
    expr = f'(str.repeat {anl_str(BLOCK)} (const u64 {reps}))'
    return expr, base.encode()


def single_program(prefix_rep, suffix_rep):
    base = (b"0123456789abcdef" * prefix_rep) + NEEDLE.encode() + (
        b"fedcba9876543210" * suffix_rep)
    expr = (
        f'(str.concat (str.concat (str.repeat "0123456789abcdef" '
        f'(const u64 {prefix_rep})) {anl_str(NEEDLE)}) '
        f'(str.repeat "fedcba9876543210" (const u64 {suffix_rep})))'
    )
    return expr, base


def build_workloads(scale):
    """Return [(name, source, expected_checksum)] for 'bench' or 'interp'."""
    if scale == "bench":
        n = BENCH_N
        rep = BENCH_CHUNK_REP
        cycles = BENCH_CYCLES
        d1_iters, d2_iters = BENCH_D1_ITERS, BENCH_D2_ITERS
        d3_iters, d4_iters = BENCH_D3_ITERS, BENCH_D4_ITERS
        d_base_reps = 512
        d_prefix, d_suffix = 512, 512
        d4_base_reps = 512
    else:
        n = INTERP_N
        rep = INTERP_CHUNK_REP
        cycles = INTERP_CYCLES
        d1_iters, d2_iters = INTERP_D1_ITERS, INTERP_D2_ITERS
        d3_iters, d4_iters = INTERP_D3_ITERS, INTERP_D4_ITERS
        d_base_reps = 4
        d_prefix, d_suffix = 1, 1
        d4_base_reps = 4
    out = []
    for kind, name in (("A", "strbuf_append_finish"), ("B", "mstr_append_finish")):
        src, exp = gen_append_program(kind, n, BENCH_CHUNK_BASE, rep)
        out.append((name, src, exp))
    src, exp = gen_reuse_program(n, cycles, BENCH_CHUNK_BASE, rep)
    out.append(("mstr_reset_reuse", src, exp))

    expr, base = repeat_program(d_base_reps)
    src, exp = gen_replace_program(expr, base, "ab", "XYZ", d1_iters)
    out.append(("mstr_replace_repeat", src, exp))

    expr, base = single_program(d_prefix, d_suffix)
    src, exp = gen_replace_program(expr, base, NEEDLE, "R", d2_iters)
    out.append(("mstr_replace_single", src, exp))

    expr, base = repeat_program(d_base_reps)
    src, exp = gen_replace_program(expr, base, "ZZZ_absent_pattern_XYZ", "Y", d3_iters)
    out.append(("mstr_replace_nomatch", src, exp))

    expr, base = repeat_program(d4_base_reps)
    src, exp = gen_replace_program(expr, base, "", "SHOULD_NOT_APPEAR", d4_iters)
    out.append(("mstr_replace_empty_from", src, exp))
    return out


def fail(label, *details):
    print("bench mstr FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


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


def compile_program(src_path, exe_path):
    p = subprocess.run([str(ANLANG), "build", str(src_path), "-o", str(exe_path)],
                       cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        fail(f"compile failed: {src_path.name}", p.stdout, p.stderr)


def run_native(exe_path, env=None):
    t0 = time.perf_counter()
    p = subprocess.run([str(exe_path)], cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, env=env)
    dt = (time.perf_counter() - t0) * 1000.0
    return dt, p


def verify_interpreter(tmp, workloads):
    """Run reduced-scale workloads on interpreter and native for parity."""
    env = asan_env()
    for name, src, expected in workloads:
        src_path = tmp / f"interp_{name}.anl"
        exe_path = tmp / f"interp_{name}"
        src_path.write_text(src)
        expected_line = f"{expected}\n".encode()
        ri = subprocess.run([str(ANLANG), "run", str(src_path)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if ri.returncode != 0:
            fail(f"interpreter run failed: {name}", ri.stdout, ri.stderr)
        interp_out = ri.stdout
        if interp_out == expected_line + b"0\n":
            interp_out = expected_line
        if interp_out != expected_line:
            fail(f"interpreter checksum mismatch: {name}",
                 f"expected {expected_line!r} got {ri.stdout!r}")
        compile_program(src_path, exe_path)
        _, rn = run_native(exe_path, env)
        if rn.returncode != 0:
            fail(f"native correctness run failed: {name}", rn.stdout, rn.stderr)
        check_sanitizer(f"native correctness {name}", rn.stderr)
        if rn.stdout != expected_line:
            fail(f"native checksum mismatch: {name}",
                 f"expected {expected_line!r} got {rn.stdout!r}")
        if interp_out != rn.stdout:
            fail(f"backend mismatch: {name}", interp_out, rn.stdout)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="anlbenchmstr-"))
    interp_workloads = build_workloads("interp")
    verify_interpreter(tmp, interp_workloads)

    bench_workloads = build_workloads("bench")
    items = []
    for name, src, expected in bench_workloads:
        src_path = tmp / f"bench_{name}.anl"
        exe_path = tmp / f"bench_{name}"
        src_path.write_text(src)
        compile_program(src_path, exe_path)
        items.append({"name": name, "exe": exe_path,
                      "expected": f"{expected}\n".encode(),
                      "checksum": expected, "times": []})

    # 2 warmup runs per workload, verified for output and exit status.
    for item in items:
        for _ in range(2):
            _, p = run_native(item["exe"])
            if p.returncode != 0 or p.stdout != item["expected"]:
                fail(f"warmup failed: {item['name']}",
                     f"expected {item['expected']!r} got {p.stdout!r}",
                     p.stderr)

    measured_rounds = 7
    for r in range(measured_rounds):
        shift = r % len(items)
        order = items[shift:] + items[:shift]
        for item in order:
            dt, p = run_native(item["exe"])
            if p.returncode != 0 or p.stdout != item["expected"]:
                fail(f"measured run failed: {item['name']}",
                     f"expected {item['expected']!r} got {p.stdout!r}",
                     p.stderr)
            item["times"].append(dt)

    stats = {}
    print(f"{'workload':<26} {'median_ms':>10} {'min_ms':>9} {'max_ms':>9} {'checksum':>12}")
    for item in items:
        times = sorted(item["times"])
        med = times[len(times) // 2]
        stats[item["name"]] = med
        print(f"{item['name']:<26} {med:10.3f} {times[0]:9.3f} "
              f"{times[-1]:9.3f} {item['checksum']:12d}")

    ratio = stats["strbuf_append_finish"] / stats["mstr_append_finish"]
    c_per_cycle = stats["mstr_reset_reuse"] / BENCH_CYCLES
    reuse_speedup = stats["strbuf_append_finish"] / c_per_cycle
    print(f"PERF strbuf_vs_mstr_ratio={ratio:.4f}")
    print(f"PERF reuse_speedup={reuse_speedup:.4f}")
    failed = []
    if stats["mstr_append_finish"] > stats["strbuf_append_finish"] * 1.05:
        failed.append("mstr_append_finish_slower_than_strbuf_by_more_than_5pct")
    if reuse_speedup < 1.2:
        failed.append("reuse_speedup_below_1.2x")
    for criterion in failed:
        print(f"PERF FAIL {criterion}")
    if not failed:
        print("PERF verdict PASS")
    else:
        print("PERF verdict FAIL (informational in stage 11(d2))")
    print("bench mstr ok")


if __name__ == "__main__":
    main()
