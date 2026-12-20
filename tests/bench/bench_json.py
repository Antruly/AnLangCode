#!/usr/bin/env python3
"""Cross-language JSON validation + DOM benchmark (anlang/C/C++/Rust/Go/Python)."""
import json, os, platform, shutil, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "tests" / "bench" / "json"
ANLANG = ROOT / "build" / "anlangc"
BUILD = ROOT / "build"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
# deterministic nested JSON workload ~34KB
arr = []
for i in range(250):
    arr.append({
        "id": i, "name": f"item-{i:04d}", "active": (i % 2 == 0),
        "score": round(i * 1.25, 2),
        "tags": ["alpha", "beta", "gamma"],
        "meta": {"x": i * 3, "ok": True, "note": "json-bench"},
    })
doc = json.dumps({"items": arr, "count": len(arr), "ok": True}, separators=(",", ":"))
(BUILD / "json_bench.json").write_text(doc)
DATA_SIZE = len(doc.encode())


def run(cmd, env=None):
    t0 = time.perf_counter()
    try:
        p = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=env)
    except FileNotFoundError:
        return None, None
    return (time.perf_counter() - t0) * 1000.0, p


def have_tool(cmd0):
    if os.sep in cmd0:
        return Path(cmd0).exists()
    return shutil.which(cmd0) is not None


tmp = Path(tempfile.mkdtemp(prefix="uvjsonbench-"))
clang = os.environ.get("ANLANG_CLANG", "clang")
cc = os.environ.get("CC", "gcc")
cxx = os.environ.get("CXX", "g++")
clangxx = "clang++"
rustc = "rustc"
go = "go"
table = []
DEFAULT_EXPECTED = f"100\n{DATA_SIZE}\n".encode()
DOM_EXPECTED = f"100\n{100 * len(arr)}\n{100 * len(arr)}\n{DATA_SIZE}\n".encode()


def bench(name, compile_cmd, run_cmd, exe=None, expected=None, env=None):
    if not have_tool(compile_cmd[0]):
        print(f"{name}: skipped (toolchain missing: {compile_cmd[0]})")
        table.append((name, None, None, None, "skipped (toolchain missing)"))
        return
    ct, cp = run(compile_cmd, env)
    if ct is None or cp.returncode != 0:
        err = (cp.stderr if cp is not None else b"").decode("utf-8", "replace")[:200]
        print(name, "compile failed:", err)
        table.append((name, None, None, None, "compile failed"))
        return
    times = []
    out = b""
    for _ in range(3):
        t, rp = run(run_cmd, env)
        if t is None or rp.returncode != 0:
            err = (rp.stderr if rp is not None else b"").decode("utf-8", "replace")[:200]
            print(name, "run failed:", err)
            table.append((name, None, None, None, "run failed"))
            return
        times.append(t)
        out = rp.stdout
    times.sort()
    exp = DEFAULT_EXPECTED if expected is None else expected
    status = "ok" if out == exp else "MISMATCH"
    size = exe.stat().st_size / 1024.0 if exe and exe.exists() else 0.0
    table.append((name, times[1], ct, size, status))


# AnLang validation benchmark
def compile_uv():
    d, p = run([str(ANLANG), "build", str(BENCH / "bench.anl"), "-o", str(tmp / "uv")])
    return d, p.stdout + p.stderr, p.returncode


ct, cp, crc = compile_uv()
if crc != 0:
    print("anlang compile failed:", cp.decode("utf-8", "replace")[:300])
else:
    times = []
    out = b""
    for _ in range(3):
        t, rp = run([str(tmp / "uv")])
        times.append(t)
        out = rp.stdout
    times.sort()
    table.append(("anlang", times[1], ct, (tmp / "uv").stat().st_size / 1024.0,
                  "ok" if out == DEFAULT_EXPECTED else "MISMATCH"))

# AnLang native DOM (opt-in pure AnLang parser) and yyjson DOM backends
env_native = dict(os.environ, ANLANG_JSON_BACKEND="native")
env_yyjson = dict(os.environ, ANLANG_JSON_BACKEND="yyjson")
bench("anlang-yyjson-dom",
      [str(ANLANG), "build", str(BENCH / "bench_dom.anl"), "-o", str(tmp / "dom_yy")],
      [str(tmp / "dom_yy")], tmp / "dom_yy", expected=DOM_EXPECTED, env=env_yyjson)
bench("anlang-native-dom",
      [str(ANLANG), "build", str(BENCH / "bench_dom.anl"), "-o", str(tmp / "dom_native")],
      [str(tmp / "dom_native")], tmp / "dom_native", expected=DOM_EXPECTED, env=env_native)

bench("C/clang", [clang, "-O2", str(BENCH / "bench.c"), "-o", str(tmp / "c_clang")],
      [str(tmp / "c_clang")], tmp / "c_clang")
bench("C/gcc", [cc, "-O2", str(BENCH / "bench.c"), "-o", str(tmp / "c_gcc")],
      [str(tmp / "c_gcc")], tmp / "c_gcc")
bench("C++/clang++", [clangxx, "-O2", "-x", "c++", str(BENCH / "bench.c"),
                      "-o", str(tmp / "cpp_clang")],
      [str(tmp / "cpp_clang")], tmp / "cpp_clang")
bench("C++/g++", [cxx, "-O2", "-x", "c++", str(BENCH / "bench.c"),
                  "-o", str(tmp / "cpp_gcc")],
      [str(tmp / "cpp_gcc")], tmp / "cpp_gcc")
bench("Rust/rustc", [rustc, "-O", str(BENCH / "bench.rs"), "-o", str(tmp / "rs")],
      [str(tmp / "rs")], tmp / "rs")
# Go build needs src file path; benchmark expects build/json_bench.json relative cwd
bench("Go/go", [go, "build", "-o", str(tmp / "go"), str(BENCH / "bench.go")],
      [str(tmp / "go")], tmp / "go")
bench("Python", ["python3", "-B", os.path.relpath(BENCH / "bench.py", ROOT)],
      ["python3", "-B", os.path.relpath(BENCH / "bench.py", ROOT)], None)

# Optional third-party JSON libraries (yyjson / jsoncpp / nlohmann/json).
# Set JSON_LIBS_DIR to a directory containing:
#   yyjson/src/{yyjson.h,yyjson.c}
#   jsoncpp/include/json/json.h, jsoncpp-build/lib/libjsoncpp.a
#   nlohmann/json.hpp
libs = Path(os.environ.get("JSON_LIBS_DIR", str(ROOT / "build" / "jsonlibs")))
if (libs / "yyjson" / "src" / "yyjson.c").exists():
    bench("yyjson", [clang, "-O2", f"-I{libs}/yyjson/src", str(BENCH / "bench_yyjson.c"),
                     str(libs / "yyjson/src/yyjson.c"), "-o", str(tmp / "yyjson")],
          [str(tmp / "yyjson")], tmp / "yyjson")
if (libs / "jsoncpp" / "include" / "json" / "json.h").exists() and (libs / "jsoncpp-build" / "lib" / "libjsoncpp.a").exists():
    bench("jsoncpp", [cxx, "-O2", f"-I{libs}/jsoncpp/include", str(BENCH / "bench_jsoncpp.cpp"),
                      str(libs / "jsoncpp-build/lib/libjsoncpp.a"), "-o", str(tmp / "jsoncpp")],
          [str(tmp / "jsoncpp")], tmp / "jsoncpp")
if (libs / "nlohmann" / "json.hpp").exists():
    bench("nlohmann/json", [cxx, "-O2", f"-I{libs}", str(BENCH / "bench_nlohmann.cpp"),
                            "-o", str(tmp / "nlohmann")],
          [str(tmp / "nlohmann")], tmp / "nlohmann")

print(f"JSON benchmark: {DATA_SIZE} bytes x 100 iterations")
print(f"{'toolchain':<20} {'run_ms':>10} {'compile_ms':>10} {'binary_kb':>10}  status")
for name, ms, cms, kb, st in table:
    if ms is None:
        print(f"{name:<20} {'-':>10} {'-':>10} {'-':>10}  {st}")
    else:
        print(f"{name:<20} {ms:10.3f} {cms:10.3f} {kb:10.1f}  {st}")
# cleanup
shutil.rmtree(tmp, ignore_errors=True)
try:
    (BUILD / "json_bench.json").unlink()
except OSError:
    pass
