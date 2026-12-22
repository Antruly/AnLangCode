#!/usr/bin/env python3
"""Benchmark suite and performance baseline for anlang vs C, C++, Rust."""
import json
import os
import platform
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "tests" / "bench"
ANLANG = ROOT / "build" / "anlangc"
BASELINE = BENCH / "baseline.json"
EXPECTED = "199999990000000\n7200000\n7000000\n2550000\n317811\n160000\n300000\n"

def run(cmd, cwd=ROOT):
    t0 = time.perf_counter()
    p = subprocess.run(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    dt = (time.perf_counter() - t0) * 1000.0
    return dt, p.stdout, p.stderr, p.returncode

def run_usage(cmd, cwd=ROOT):
    """Run once and capture wall time, CPU time and peak RSS.

    /usr/bin/time runs the child from a tiny parent, which avoids Linux
    fork-inherited maxrss pollution from the Python benchmark harness.
    """
    time_bin = "/usr/bin/time"
    marker = "ANLBENCH_RUSAGE"
    if Path(time_bin).exists():
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        t0 = time.perf_counter()
        p = subprocess.run([time_bin, "-f", f"{marker} %U %S %M"] + list(cmd),
                           cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        dt = (time.perf_counter() - t0) * 1000.0
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu_ms = ((after.ru_utime - before.ru_utime) +
                  (after.ru_stime - before.ru_stime)) * 1000.0
        err = p.stderr.decode("utf-8", "replace")
        rss_kb = 0
        for line in err.splitlines():
            if line.startswith(marker + " "):
                parts = line.split()
                if len(parts) >= 4:
                    rss_kb = int(parts[3])
        return dt, cpu_ms, rss_kb, p.stdout, err.encode(), p.returncode
    t0 = time.perf_counter()
    with tempfile.TemporaryFile() as outf, tempfile.TemporaryFile() as errf:
        p = subprocess.Popen(cmd, cwd=str(cwd), stdout=outf, stderr=errf)
        _, status, ru = os.wait4(p.pid, 0)
        dt = (time.perf_counter() - t0) * 1000.0
        p.returncode = os.waitstatus_to_exitcode(status)
        outf.seek(0); errf.seek(0)
        out = outf.read(); err = errf.read()
    cpu_ms = (ru.ru_utime + ru.ru_stime) * 1000.0
    return dt, cpu_ms, int(ru.ru_maxrss), out, err, p.returncode

def min_time(fn, repeats):
    best = None
    last = None
    for _ in range(repeats):
        last = fn()
        if last[3] != 0:
            return last
        best = last[0] if best is None else min(best, last[0])
    return best, last[1], last[2], 0

def code_lines(path):
    n = 0
    for ln in path.read_text().splitlines():
        t = ln.strip()
        if not t or t.startswith(";") or t.startswith("//"):
            continue
        n += 1
    return n

def median_time(fn, repeats):
    times = []
    last = None
    for _ in range(repeats):
        last = fn()
        if last[3] != 0:
            return last
        times.append(last[0])
    times.sort()
    mid = times[len(times)//2]
    return mid, last[1], last[2], 0

def find_tool(name):
    p = shutil.which(name)
    if p:
        return p
    raise SystemExit(f"missing required tool: {name}")

def main():
    update = "--update" in sys.argv[1:]
    if not ANLANG.exists():
        raise SystemExit(f"missing {ANLANG}; run make first")
    clang = find_tool("clang")
    clangxx = shutil.which("clang++")
    rustc = shutil.which("rustc")
    tmp = Path(tempfile.mkdtemp(prefix="anlbench-"))
    results = {}
    bins = {}

    def compile_anl():
        dt1, o1, e1, r1 = run([str(ANLANG), "emit-llvm", str(BENCH / "all.anl"), str(tmp / "all.ll")])
        if r1 != 0:
            return dt1, o1, e1, r1
        dt2, o2, e2, r2 = run([clang, "-O2", str(tmp / "all.ll"), "-o", str(tmp / "all_anl")])
        return dt1 + dt2, o1 + o2, e1 + e2, r2

    def compile_c():
        return run([clang, "-O2", str(BENCH / "all.c"), "-o", str(tmp / "all_c")])

    def compile_cpp():
        if not clangxx:
            return 0.0, b"", b"clang++ unavailable", 127
        return run([clangxx, "-O2", str(BENCH / "all.cpp"), "-o", str(tmp / "all_cpp")])

    def compile_rust():
        if not rustc:
            return 0.0, b"", b"rustc unavailable", 127
        return run([rustc, "-O", str(BENCH / "all.rs"), "-o", str(tmp / "all_rs")])

    goc = shutil.which("go")
    javac = shutil.which("javac")
    java = shutil.which("java")
    mcs = shutil.which("mcs")
    mono = shutil.which("mono")
    pyc = shutil.which("python3")
    gcc = shutil.which("gcc")
    gxx = shutil.which("g++")

    def compile_go():
        if not goc: return 0.0, b"", b"go unavailable", 127
        return run([goc, "build", "-o", str(tmp / "all_go"), str(BENCH / "all.go")])

    def compile_py():
        if not pyc: return 0.0, b"", b"python3 unavailable", 127
        return run([pyc, "-B", "-c",
                    "compile(open('tests/bench/all.py').read(),'all.py','exec')"])

    def compile_java():
        if not javac: return 0.0, b"", b"javac unavailable", 127
        return run([javac, "-d", str(tmp), str(BENCH / "All.java")])

    def compile_cs():
        if not mcs or not mono: return 0.0, b"", b"mcs/mono unavailable", 127
        return run([mcs, "-optimize+", "-out:" + str(tmp / "all_cs.exe"),
                    str(BENCH / "all.cs")])

    def compile_gcc():
        if not gcc: return 0.0, b"", b"gcc unavailable", 127
        return run([gcc, "-O2", str(BENCH / "all.c"), "-o", str(tmp / "all_gcc")])

    def compile_gxx():
        if not gxx: return 0.0, b"", b"g++ unavailable", 127
        return run([gxx, "-O2", str(BENCH / "all.cpp"), "-o", str(tmp / "all_gxx")])

    cases = [
        ("anlang/clang", compile_anl, lambda: run([str(tmp / "all_anl")])),
        ("c/clang", compile_c, lambda: run([str(tmp / "all_c")])),
        ("c/gcc", compile_gcc, lambda: run([str(tmp / "all_gcc")])),
        ("cpp/clang++", compile_cpp, lambda: run([str(tmp / "all_cpp")])),
        ("cpp/g++", compile_gxx, lambda: run([str(tmp / "all_gxx")])),
        ("rust/rustc", compile_rust, lambda: run([str(tmp / "all_rs")])),
        ("go/go", compile_go, lambda: run([str(tmp / "all_go")])),
        ("python/python3", compile_py, lambda: run([pyc, "-B", str(BENCH / "all.py")]) if pyc else (0, b"", b"python3 unavailable", 127)),
        ("csharp/mono", compile_cs, lambda: run([mono, str(tmp / "all_cs.exe")]) if mono else (0, b"", b"mono unavailable", 127)),
        ("java/javac", compile_java, lambda: run([java, "-cp", str(tmp), "All"]) if java else (0, b"", b"java unavailable", 127)),
    ]
    sources = {
        "anlang/clang": BENCH / "all.anl", "c/clang": BENCH / "all.c",
        "c/gcc": BENCH / "all.c", "cpp/clang++": BENCH / "all.cpp",
        "cpp/g++": BENCH / "all.cpp", "rust/rustc": BENCH / "all.rs",
        "go/go": BENCH / "all.go", "python/python3": BENCH / "all.py",
        "csharp/mono": BENCH / "all.cs", "java/javac": BENCH / "All.java",
    }
    case_cmds = {
        "anlang/clang": lambda: [str(tmp / "all_anl")],
        "c/clang": lambda: [str(tmp / "all_c")],
        "c/gcc": lambda: [str(tmp / "all_gcc")],
        "cpp/clang++": lambda: [str(tmp / "all_cpp")],
        "cpp/g++": lambda: [str(tmp / "all_gxx")],
        "rust/rustc": lambda: [str(tmp / "all_rs")],
        "go/go": lambda: [str(tmp / "all_go")],
        "python/python3": lambda: [pyc, "-B", str(BENCH / "all.py")] if pyc else [],
        "csharp/mono": lambda: [mono, str(tmp / "all_cs.exe")] if mono else [],
        "java/javac": lambda: [java, "-cp", str(tmp), "All"] if java else [],
    }
    def artifact_bytes(name):
        if name == "python/python3":
            return BENCH.joinpath("all.py").stat().st_size if (BENCH / "all.py").exists() else 0
        if name == "java/javac":
            return sum(p.stat().st_size for p in tmp.glob("All*.class"))
        artifacts = {
            "anlang/clang": tmp / "all_anl", "c/clang": tmp / "all_c",
            "c/gcc": tmp / "all_gcc", "cpp/clang++": tmp / "all_cpp",
            "cpp/g++": tmp / "all_gxx", "rust/rustc": tmp / "all_rs",
            "go/go": tmp / "all_go", "csharp/mono": tmp / "all_cs.exe",
        }
        p = artifacts.get(name)
        return p.stat().st_size if p and p.exists() else 0
    # Build startup-only binaries once for process startup overhead measurement.
    def build_startup_anl():
        d1, o1, e1, r1 = run([str(ANLANG), "emit-llvm", str(BENCH / "startup.anl"), str(tmp / "startup.ll")])
        if r1 != 0: return d1, o1, e1, r1
        d2, o2, e2, r2 = run([clang, "-O2", str(tmp / "startup.ll"), "-o", str(tmp / "startup_anl")])
        return d1 + d2, o1 + o2, e1 + e2, r2
    def build_startup_cc(cmd, out):
        return run(cmd([clang if not cmd.__name__.startswith("g") else gcc, "-O2",
                        str(BENCH / "startup.c"), "-o", out]))
    def build_startup_cxx(cmd, out):
        return run(cmd([clangxx if not cmd.__name__.startswith("g") else gxx, "-O2",
                        str(BENCH / "startup.cpp"), "-o", out]))
    # direct startup builds
    startup = {}
    def st_compile(name, cmds):
        for c in cmds:
            dt, o, e, rc = c
            if rc != 0:
                startup[name] = None
                return
    def run_cmd(c):
        dt, o, e, rc = run(c)
        if rc != 0: raise RuntimeError(e.decode("utf-8", "replace"))
    # build startup programs
    if True:
        run_cmd([str(ANLANG), "emit-llvm", str(BENCH / "startup.anl"), str(tmp / "startup.ll")])
        run_cmd([clang, "-O2", str(tmp / "startup.ll"), "-o", str(tmp / "startup_anl")])
        run_cmd([clang, "-O2", str(BENCH / "startup.c"), "-o", str(tmp / "startup_c")])
        if gcc: run_cmd([gcc, "-O2", str(BENCH / "startup.c"), "-o", str(tmp / "startup_gcc")])
        if clangxx: run_cmd([clangxx, "-O2", str(BENCH / "startup.cpp"), "-o", str(tmp / "startup_cpp")])
        if gxx: run_cmd([gxx, "-O2", str(BENCH / "startup.cpp"), "-o", str(tmp / "startup_gxx")])
        if rustc: run_cmd([rustc, "-O", str(BENCH / "startup.rs"), "-o", str(tmp / "startup_rs")])
        if goc: run_cmd([goc, "build", "-o", str(tmp / "startup_go"), str(BENCH / "startup.go")])
        if mcs and mono: run_cmd([mcs, "-optimize+", "-out:" + str(tmp / "startup_cs.exe"), str(BENCH / "startup.cs")])
        if javac: run_cmd([javac, "-d", str(tmp), str(BENCH / "Startup.java")])
    startup_cmds = {
        "anlang/clang": [str(tmp / "startup_anl")],
        "c/clang": [str(tmp / "startup_c")],
        "c/gcc": [str(tmp / "startup_gcc")],
        "cpp/clang++": [str(tmp / "startup_cpp")],
        "cpp/g++": [str(tmp / "startup_gxx")],
        "rust/rustc": [str(tmp / "startup_rs")],
        "go/go": [str(tmp / "startup_go")],
        "python/python3": [pyc, "-B", str(BENCH / "startup.py")],
        "csharp/mono": [mono, str(tmp / "startup_cs.exe")],
        "java/javac": [java, "-cp", str(tmp), "Startup"],
    }
    print(f"{'toolchain':<16} {'loc':>5} {'compile_ms':>11} {'startup_ms':>10} {'run_ms':>9} {'compute_ms':>10} {'cpu_ms':>9} {'cpu_%':>7} {'rss_kb':>9} {'bin_kb':>8}  status")
    for name, comp, rrunner in cases:
        src = sources[name]
        loc = code_lines(src)
        cms, co, ce, crc = median_time(comp, 3)
        if crc != 0:
            print(f"{name:<16} {loc:5d} {'n/a':>12} {'n/a':>10} {'n/a':>10} {'n/a':>10}  unavailable ({ce.decode('utf-8','replace').strip()})")
            continue
        rms, ro, re_, rrc = median_time(rrunner, 5)
        ok = (rrc == 0 and ro.decode("utf-8", "replace") == EXPECTED)
        sc = startup_cmds.get(name)
        sms = 0.0
        if sc:
            st, _, _, srcode = median_time(lambda c=sc: run(c), 5)
            if srcode == 0: sms = st
        compute = max(0.0, rms - sms)
        cmd_use = case_cmds.get(name, lambda: [])()
        if cmd_use:
            samples = [run_usage(cmd_use) for _ in range(3)]
            if any(x[5] != 0 for x in samples):
                cpu_ms, cpu_pct, rss_kb = 0.0, 0.0, 0
            else:
                samples.sort(key=lambda x: x[1])
                udt, cpu_ms, rss_kb, uo, ue, urc = samples[1]
                cpu_pct = (cpu_ms / udt * 100.0) if udt > 0 else 0.0
        else:
            cpu_ms, cpu_pct, rss_kb = 0.0, 0.0, 0
        bin_bytes = artifact_bytes(name)
        results[name] = {"loc": loc, "compile_ms": round(cms, 3),
                         "startup_ms": round(sms, 3), "run_ms": round(rms, 3),
                         "compute_ms": round(compute, 3),
                         "cpu_ms": round(cpu_ms, 3), "cpu_pct": round(cpu_pct, 1),
                         "peak_rss_kb": rss_kb, "binary_bytes": bin_bytes,
                         "output_ok": ok}
        print(f"{name:<16} {loc:5d} {cms:11.3f} {sms:10.3f} {rms:9.3f} {compute:10.3f} {cpu_ms:9.3f} {cpu_pct:7.1f} {rss_kb:9d} {bin_bytes/1024.0:8.1f}  {'ok' if ok else 'OUTPUT MISMATCH'}")
        if not ok:
            raise SystemExit(f"{name}: unexpected output:\\n{ro.decode('utf-8','replace')}")

    baseline = None
    if BASELINE.exists():
        baseline = json.loads(BASELINE.read_text())
    shutil.rmtree(tmp, ignore_errors=True)
    if update or baseline is None:
        if isinstance(baseline, dict):
            # Keep rows for toolchains unavailable on the updating host so the
            # gate does not silently lose coverage on other runners.
            for old_name, old_row in baseline.get("results", {}).items():
                results.setdefault(old_name, old_row)
        data = {
            "expected_output": EXPECTED,
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu": next((ln.split(":",1)[1].strip() for ln in Path("/proc/cpuinfo").read_text().splitlines() if ln.startswith("model name")), "unknown"),
            "tolerance_factor": 3.0,
            "floor_ms": 5.0,
            "compile_reference": "c/clang",
            "results": results,
        }
        BASELINE.write_text(json.dumps(data, indent=2) + "\n")
        print(f"\nbaseline updated: {BASELINE}")
        shutil.rmtree(tmp, ignore_errors=True)
        return 0
    factor = float(baseline.get("tolerance_factor", 3.0))
    floor = float(baseline.get("floor_ms", 5.0))
    # Absolute compile times depend on host speed and compiler toolchain
    # version.  Normalize compile_ms by a same-run reference compile
    # (c/clang against the reference's own baseline) so the gate tracks
    # regressions rather than machine/toolchain drift, while still retaining
    # the documented tolerance and floor.
    ref_name = baseline.get("compile_reference", "c/clang")
    base_ref = baseline.get("results", {}).get(ref_name, {})
    cur_ref = results.get(ref_name, {})
    compile_scale = None
    old_ref_ms = base_ref.get("compile_ms")
    cur_ref_ms = cur_ref.get("compile_ms")
    if isinstance(old_ref_ms, (int, float)) and old_ref_ms > 0 and \
            isinstance(cur_ref_ms, (int, float)):
        compile_scale = cur_ref_ms / float(old_ref_ms)
    failed = False
    print("\ncomparison to baseline:")
    if compile_scale is not None:
        print(f"  compile_ms reference {ref_name}: "
              f"{cur_ref_ms:.3f} ms vs baseline {old_ref_ms:.3f} ms "
              f"(scale {compile_scale:.3f})")
    for name, vals in results.items():
        base = baseline.get("results", {}).get(name)
        if not base:
            continue
        for metric in ("compile_ms", "run_ms", "compute_ms"):
            cur = vals[metric]
            old = float(base[metric])
            effective_old = old
            scale_note = ""
            if metric == "compile_ms" and compile_scale is not None:
                effective_old = old * compile_scale
                scale_note = f"  ref-scaled {effective_old:8.3f} ms"
            limit = max(effective_old * factor, effective_old + floor)
            status = "ok" if cur <= limit else "REGRESSION"
            if status != "ok":
                failed = True
            print(f"  {name:<16} {metric:<10} {cur:9.3f} ms  baseline {old:8.3f} ms{scale_note}  ratio {cur/effective_old if effective_old else 0:5.2f}  {status}")
    if failed:
        print("\nperformance regression detected")
        shutil.rmtree(tmp, ignore_errors=True)
        return 1
    print("\nbenchmark ok")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
