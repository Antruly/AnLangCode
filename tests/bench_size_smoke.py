#!/usr/bin/env python3
"""Compile-time and binary-size baseline gate for fixed -O2 samples.

For every fixed sample below, `anlangc build <src> -O2 --force` is timed
(default: median of 3 runs) and the produced executable size is measured.
The result is printed as JSON on stdout and compared against
`tests/bench/size_baseline.json`.  Exceeding the per-sample compile-time or
binary-size threshold exits non-zero and still prints the raw measured and
baseline values.

Usage:
  python3 tests/bench_size_smoke.py [--baseline PATH] [--repeat N] [--update]

`make bench` is unchanged; this gate is independent (`make bench-size`).
"""
import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = Path(os.environ.get("BENCH_SIZE_ANLANG", ROOT / "build" / "anlangc"))
DEFAULT_BASELINE = ROOT / "tests" / "bench" / "size_baseline.json"
FORMAT = "anlang-bench-size 1"
SAMPLES = [
    ("startup", "tests/bench/startup.anl"),
    ("fib", "tests/bench/fib.anl"),
    ("loop", "tests/bench/loop.anl"),
    ("array", "tests/bench/array.anl"),
    ("string", "tests/bench/string.anl"),
    ("all", "tests/bench/all.anl"),
]
DEFAULT_TOLERANCE_FACTOR = 3.0
DEFAULT_FLOOR_MS = 25.0
DEFAULT_BINARY_TOLERANCE_FACTOR = 1.15
DEFAULT_BINARY_FLOOR_BYTES = 4096
COMPILE_TIMEOUT = 180.0


def fail(label, *details):
    print("FAIL:", label, file=sys.stderr)
    for detail in details:
        print(detail, file=sys.stderr)
    sys.exit(1)


def cpu_name():
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return "unknown"


def clang_version():
    clang = shutil.which("clang") or "clang"
    try:
        p = subprocess.run([clang, "--version"], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=10)
        if p.returncode == 0:
            return p.stdout.decode("utf-8", "replace").splitlines()[0].strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "unknown"


def compile_sample(anlangc, source, out_path, repeat):
    times = []
    sizes = []
    for _ in range(repeat):
        if out_path.exists():
            out_path.unlink()
        cmd = [str(anlangc), "build", str(source), "-O2", "--force",
               "-o", str(out_path)]
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE,
                                  timeout=COMPILE_TIMEOUT)
        except subprocess.TimeoutExpired:
            fail("bench-size compile timeout", " ".join(cmd))
        dt_ms = (time.perf_counter() - t0) * 1000.0
        if proc.returncode != 0:
            fail("bench-size compile failed", " ".join(cmd),
                 proc.stdout.decode("utf-8", "replace"),
                 proc.stderr.decode("utf-8", "replace"))
        if not out_path.is_file():
            fail("bench-size output missing", str(out_path))
        sizes.append(out_path.stat().st_size)
        times.append(dt_ms)
    if len(set(sizes)) != 1:
        fail("bench-size nondeterministic binary size",
             f"sample={source.name} sizes={sizes}")
    return round(statistics.median(times), 3), sizes[0]


def load_baseline(path):
    if not path.is_file():
        fail("bench-size baseline missing",
             f"{path} (run make bench-size-update to create it)")
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        fail("bench-size baseline invalid JSON", str(path), str(exc))
    if not isinstance(data, dict) or not isinstance(data.get("results"), dict):
        fail("bench-size baseline malformed", str(path))
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--update", action="store_true")
    args = parser.parse_args()
    if args.repeat < 1:
        fail("bench-size --repeat must be >= 1")
    if not ANLANG.is_file():
        fail(f"anlangc missing: {ANLANG}; run make first")

    baseline_path = Path(args.baseline)
    measured = {}
    tmp = Path(tempfile.mkdtemp(prefix="anlbenchsize-"))
    try:
        for name, rel in SAMPLES:
            source = ROOT / rel
            if not source.is_file():
                fail("bench-size sample missing", str(source))
            out = tmp / (name + ".bin")
            compile_ms, binary_bytes = compile_sample(
                ANLANG, source, out, args.repeat)
            measured[name] = {
                "source": rel,
                "compile_ms": compile_ms,
                "binary_bytes": binary_bytes,
            }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if args.update:
        baseline = {
            "format": FORMAT,
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu": cpu_name(),
            "clang": clang_version(),
            "tolerance_factor": DEFAULT_TOLERANCE_FACTOR,
            "floor_ms": DEFAULT_FLOOR_MS,
            "binary_tolerance_factor": DEFAULT_BINARY_TOLERANCE_FACTOR,
            "binary_floor_bytes": DEFAULT_BINARY_FLOOR_BYTES,
            "results": measured,
        }
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text(json.dumps(baseline, indent=2) + "\n")
        print(f"bench-size baseline updated: {baseline_path}", file=sys.stderr)
        print(json.dumps(baseline, indent=2, sort_keys=True))
        return 0

    baseline = load_baseline(baseline_path)
    tf = float(baseline.get("tolerance_factor", DEFAULT_TOLERANCE_FACTOR))
    floor_ms = float(baseline.get("floor_ms", DEFAULT_FLOOR_MS))
    btf = float(baseline.get(
        "binary_tolerance_factor", DEFAULT_BINARY_TOLERANCE_FACTOR))
    bfloor = int(baseline.get(
        "binary_floor_bytes", DEFAULT_BINARY_FLOOR_BYTES))
    base_results = baseline["results"]
    results = {}
    failed = False
    for name, rel in SAMPLES:
        base = base_results.get(name)
        if not isinstance(base, dict):
            fail("bench-size baseline entry missing",
                 f"sample={name} baseline={baseline_path}")
        base_ms = float(base.get("compile_ms", 0.0))
        base_bytes = int(base.get("binary_bytes", 0))
        cur = measured[name]
        limit_ms = max(base_ms * tf, base_ms + floor_ms)
        limit_bytes = max(base_bytes * btf, base_bytes + bfloor)
        # Shared CI runners can show a transient scheduling/disk spike on one
        # sample even though the compiler is unchanged.  If the first median
        # exceeds the compile-time limit, re-measure that sample up to two more
        # times and keep the fastest median; a persistent regression still
        # fails all rounds and is reported below.
        for _retry in range(2):
            if cur["compile_ms"] <= limit_ms:
                break
            retry_tmp = Path(tempfile.mkdtemp(prefix="anlbenchsize-retry-"))
            try:
                retry_ms, retry_bytes = compile_sample(
                    ANLANG, ROOT / rel, retry_tmp / (name + ".bin"),
                    args.repeat)
            finally:
                shutil.rmtree(retry_tmp, ignore_errors=True)
            if retry_bytes != cur["binary_bytes"]:
                fail("bench-size nondeterministic binary size",
                     f"sample={name} first={cur['binary_bytes']} retry={retry_bytes}")
            if retry_ms < cur["compile_ms"]:
                cur["compile_ms"] = retry_ms
                measured[name] = cur
        compile_ok = cur["compile_ms"] <= limit_ms
        binary_ok = cur["binary_bytes"] <= limit_bytes
        if not compile_ok or not binary_ok:
            failed = True
        results[name] = {
            "source": rel,
            "compile_ms": cur["compile_ms"],
            "baseline_compile_ms": base_ms,
            "compile_limit_ms": round(limit_ms, 3),
            "compile_ok": compile_ok,
            "binary_bytes": cur["binary_bytes"],
            "baseline_binary_bytes": base_bytes,
            "binary_limit_bytes": limit_bytes,
            "binary_ok": binary_ok,
        }
        print(f"bench-size {name} compile_ms={cur['compile_ms']:.3f} "
              f"baseline={base_ms:.3f} limit={limit_ms:.3f} "
              f"{'ok' if compile_ok else 'REGRESSION'}", file=sys.stderr)
        print(f"bench-size {name} binary_bytes={cur['binary_bytes']} "
              f"baseline={base_bytes} limit={limit_bytes} "
              f"{'ok' if binary_ok else 'REGRESSION'}", file=sys.stderr)

    output = {
        "format": FORMAT,
        "baseline": str(baseline_path),
        "tolerance_factor": tf,
        "floor_ms": floor_ms,
        "binary_tolerance_factor": btf,
        "binary_floor_bytes": bfloor,
        "results": results,
        "ok": not failed,
    }
    print(json.dumps(output, indent=2, sort_keys=True))
    if failed:
        print("bench-size regression detected", file=sys.stderr)
        return 1
    total_ms = sum(v["compile_ms"] for v in measured.values())
    total_bytes = sum(v["binary_bytes"] for v in measured.values())
    print(f"bench-size ok: samples={len(SAMPLES)} "
          f"compile_total_ms={total_ms:.3f} binary_total_bytes={total_bytes}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
