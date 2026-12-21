#!/usr/bin/env python3
"""Performance sanity gate for provider-adjacent micro workloads.

This is a pathological-regression guard, not a tight SLA benchmark: release
(-O2) native binaries run fixed-size deterministic workloads and must finish
each workload well inside a generous wall-clock ceiling while producing exact
deterministic checksums. Timings are reported for visibility; no tight timing
assertions are made. Interpreter correctness is covered by the conformance and
security suites.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import provider_testlib as T  # noqa: E402


LOOP_ITERS = 500
BYTES_ITERS = 20000
STRING_ITERS = 20000
VEC_ITERS = 4000
# Generous ceilings (3 seconds each) catch hangs, blocking regressions,
# pathological O(n^2) behaviour or memory thrash without being flaky on CI.
THRESHOLDS_NS = {
    "loop_ready": 3_000_000_000,
    "bytes_ops": 3_000_000_000,
    "string_ops": 3_000_000_000,
    "containers": 3_000_000_000,
}


def expected_checksums():
    bsum = sum((i & 255) for i in range(BYTES_ITERS))
    ab = b"ab" * 1024
    ssum = sum(ab[i & 2047] for i in range(STRING_ITERS))
    vsum = sum((i & 255) for i in range(VEC_ITERS))
    return bsum, ssum, vsum


PERF_SOURCE = '''
(anl 1 (module provperf)
  (import "ROOT/lib/std/async.anl"
    (only new add remove wait ready_handle ready_events timer_new timer_read
          timer_close read_event (close async_close)))
  (import "ROOT/lib/std/time.anl" (only monotonic_ns))
  (import "ROOT/lib/std/vec.anl"
    (only (new vnew) (push vpush) (len vlen) (get_or vget) (free vfree)))
  (import "ROOT/lib/std/string.anl"
    (only repeat byte_at length println_string))
  (import "ROOT/lib/std/io.anl" (only println_u64 println_i64 println_bool))
  (import "ROOT/lib/std/testing.anl" (only assert_true assert_eq_i64 assert_eq_u64))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let lp (call new))
    (call assert_true (gt lp (const i64 0)))
    (let tm (call timer_new (const i64 5) (const i64 0)))
    (call assert_true (gt tm (const i64 0)))
    (call assert_true (call add lp tm (call read_event)))
    (call assert_eq_i64 (call wait lp (const i64 1000)) (const i64 1))
    (let t0 (call monotonic_ns))
    (let i (const u64 0))
    (let okc (const u64 0))
    (while (lt i (const u64 500))
      (do
        (let n (call wait lp (const i64 0)))
        (if (and (eq n (const i64 1))
                 (and (eq (call ready_handle lp (const i64 0)) tm)
                      (eq (band (call ready_events lp (const i64 0))
                                (call read_event))
                          (call read_event))))
          (do (set okc (add okc (const u64 1))))
          (do))
        (set i (add i (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call assert_true (gt (call timer_read tm) (const i64 0)))
    (call assert_true (call remove lp tm))
    (call timer_close tm)
    (call async_close lp)
    (call println_string "loop_ready")
    (call println_u64 okc)
    (call println_u64 (sub t1 t0))

    (let h (bytes.new (const u64 256)))
    (call assert_true (bytes.append_str h
      "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"))
    (let t2 (call monotonic_ns))
    (let j (const u64 0))
    (let bsum (const u64 0))
    (while (lt j (const u64 20000))
      (do
        (let idx (band j (const u64 127)))
        (let sv (cast wrap u32 (band j (const u64 255))))
        (call assert_true (bytes.set_u8 h idx sv))
        (let v (bytes.get_u8 h idx (const u32 0)))
        (set bsum (add bsum (cast wrap u64 v)))
        (set j (add j (const u64 1)))))
    (let t3 (call monotonic_ns))
    (call assert_eq_u64 (bytes.len h) (const u64 256))
    (bytes.free h)
    (call println_string "bytes_ops")
    (call println_u64 bsum)
    (call println_u64 (sub t3 t2))

    (let big (call repeat "ab" (const u64 1024)))
    (let slen (call length big))
    (let t4 (call monotonic_ns))
    (let k (const u64 0))
    (let ssum (const u64 0))
    (while (lt k (const u64 20000))
      (do
        (let b (call byte_at big (band k (const u64 2047))))
        (set ssum (add ssum (cast wrap u64 b)))
        (set k (add k (const u64 1)))))
    (let t5 (call monotonic_ns))
    (call println_string "string_ops")
    (call println_u64 ssum)
    (call println_u64 (sub t5 t4))
    (call println_string "string_len")
    (call println_u64 slen)

    (let vh (call vnew (const u64 16)))
    (let t6 (call monotonic_ns))
    (let m (const u64 0))
    (while (lt m (const u64 4000))
      (do
        (let p (call vpush vh (cast wrap u32 (band m (const u64 255)))))
        (call assert_true p)
        (set m (add m (const u64 1)))))
    (let q (const u64 0))
    (let vsum (const u64 0))
    (while (lt q (const u64 4000))
      (do
        (let gv (call vget vh q (const u32 0)))
        (set vsum (add vsum (cast wrap u64 gv)))
        (set q (add q (const u64 1)))))
    (let t7 (call monotonic_ns))
    (let vlen1 (call vlen vh))
    (call vfree vh)
    (call println_string "containers")
    (call println_u64 vsum)
    (call println_u64 (sub t7 t6))
    (call println_string "vec_len")
    (call println_u64 vlen1)
    (call println_string "perf end")
    (return (const u32 0))))
'''


def parse_output(label, text):
    lines = [ln.strip() for ln in text.decode("utf-8", "replace").splitlines() if ln.strip()]
    values = {}
    i = 0
    while i < len(lines):
        name = lines[i]
        i += 1
        nums = []
        while i < len(lines) and lines[i].lstrip("-").isdigit():
            nums.append(int(lines[i]))
            i += 1
        values[name] = nums
    if "perf end" not in values:
        T.fail(f"perf {label}: missing end marker", text)
    return values


def run_perf(label, exe, env_extra, expected):
    bsum_exp, ssum_exp, vsum_exp = expected
    result = T.run([exe], env=T.clean_env(env_extra), timeout=30)
    if result.returncode != 0 or result.stderr.strip():
        T.fail(f"perf {label}: native run failed",
               f"rc={result.returncode}",
               f"stdout={result.stdout!r}",
               f"stderr={result.stderr!r}")
    values = parse_output(label, result.stdout)
    for name in ("loop_ready", "bytes_ops", "string_ops", "containers"):
        if name not in values or len(values[name]) != 2:
            T.fail(f"perf {label}: missing metric {name}", result.stdout)
    okc, loop_ns = values["loop_ready"]
    bsum, bytes_ns = values["bytes_ops"]
    ssum, string_ns = values["string_ops"]
    vsum, vec_ns = values["containers"]
    slen = values.get("string_len", [None])[0]
    vlen = values.get("vec_len", [None])[0]
    checks = [
        ("loop_ready count", okc, LOOP_ITERS),
        ("bytes checksum", bsum, bsum_exp),
        ("string checksum", ssum, ssum_exp),
        ("string len", slen, 2048),
        ("container checksum", vsum, vsum_exp),
        ("container len", vlen, VEC_ITERS),
    ]
    for name, got, want in checks:
        if got != want:
            T.fail(f"perf {label}: deterministic check failed: {name}",
                   f"got={got} want={want}")
    metrics = {
        "loop_ready": loop_ns,
        "bytes_ops": bytes_ns,
        "string_ops": string_ns,
        "containers": vec_ns,
    }
    for name, ns in metrics.items():
        if ns < 0:
            T.fail(f"perf {label}: negative metric {name}={ns}")
        if ns > THRESHOLDS_NS[name]:
            T.fail(f"perf {label}: threshold exceeded for {name}",
                   f"observed={ns}ns threshold={THRESHOLDS_NS[name]}ns")
    print(f"perf {label}: "
          f"loop_ready={loop_ns}ns bytes={bytes_ns}ns "
          f"string={string_ns}ns containers={vec_ns}ns")
    return metrics


def main():
    T.require_anlangc()
    tmp = T.make_tmp("anl-provider-perf-")
    try:
        uring_ok, uring_errno, _ = T.detect_io_uring(tmp)
        src = T.write_source(tmp, "perf.anl", PERF_SOURCE)
        T.check_source(src, env=T.clean_env(), label="perf")
        exe = T.build_native(src, tmp / "perf_bin", label="perf")
        expected = expected_checksums()
        run_perf("epoll", exe, {}, expected)
        if uring_ok:
            run_perf("io_uring", exe, {"ANLANG_ASYNC_BACKEND": "io_uring"}, expected)
        else:
            print(f"perf io_uring skipped errno={uring_errno}")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    print("provider perf smoke ok")


if __name__ == "__main__":
    main()
