#!/usr/bin/env python3
"""Smoke and gate test for the collection benchmark/property suite.

Runs the quick benchmark (real native timing + external CPU/RSS capture +
Python reference checksums + interpreter/native random property sequences),
validates the JSON and Markdown artifacts, and exercises the 25% regression
gate positively (scaled-up baseline passes) and negatively (scaled-down
baseline fails with a nonzero exit code). Also checks a zero-size boundary
workload and a malformed baseline rejection.
"""
import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
BENCH = ROOT / "tests" / "bench" / "collections_bench.py"
MODULES = [
    "std.map", "std.set", "std.strmap", "std.gvec", "std.gmap",
    "std.gset", "std.gstrmap", "std.deque", "std.pq", "std.gpq",
    "std.bitset",
]


def fail(label, *details):
    print(f"collections bench smoke FAIL: {label}")
    for d in details:
        if isinstance(d, bytes):
            d = d.decode("utf-8", "replace")
        print(d)
    sys.exit(1)


def run_cli(args, timeout=300):
    return subprocess.run(
        [sys.executable, str(BENCH), *map(str, args)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=timeout)


def main():
    if not ANLANG.is_file():
        fail("missing anlangc; run make first")
    tmp = Path(tempfile.mkdtemp(prefix="anlcollsmoke-"))
    try:
        # Positive: quick benchmark + property suite.
        qj = tmp / "quick.json"
        qm = tmp / "quick.md"
        r = run_cli(["--quick", "--no-baseline", "--json", qj, "--markdown", qm])
        if r.returncode != 0:
            fail("quick benchmark failed", f"rc={r.returncode}", r.stdout, r.stderr)
        if not qj.is_file() or not qm.is_file():
            fail("quick benchmark did not write JSON and Markdown files")
        try:
            report = json.loads(qj.read_text())
        except json.JSONDecodeError as exc:
            fail("quick JSON invalid", str(exc))
        if report.get("format") != "anlang-collections-bench 1":
            fail("unexpected format", str(report.get("format")))
        if not report.get("quick") or report.get("sizes") != [1000, 5000]:
            fail("quick mode sizes/flags incorrect", report.get("quick"),
                 report.get("sizes"))
        if abs(float(report.get("regression_threshold", 0)) - 0.25) > 1e-9:
            fail("regression threshold is not 25%",
                 str(report.get("regression_threshold")))
        meas = report.get("measurement", {})
        if meas.get("phase_clock") != "time.monotonic_ns":
            fail("missing real phase clock metadata", str(meas))
        if "wait4" not in meas.get("process_usage", ""):
            fail("missing process CPU/RSS capture metadata", str(meas))
        results = report.get("results", {})
        if len(results) != len(MODULES) * 2:
            fail("quick results incomplete", f"entries={len(results)}")
        for module in MODULES:
            for n in (1000, 5000):
                key = f"{module}:{n}"
                row = results.get(key)
                if not row:
                    fail("missing result row", key)
                if not row.get("parity"):
                    fail("parity not ok", key)
                if row.get("checksum") != row.get("python", {}).get("checksum"):
                    fail("Python reference checksum mismatch", key,
                         row.get("checksum"), row.get("python", {}).get("checksum"))
                if not row.get("python", {}).get("match"):
                    fail("Python reference match false", key)
                for metric in ("insert_ms", "lookup_ms", "remove_ms",
                               "cpu_ms", "wall_ms"):
                    val = float(row.get(metric, 0.0))
                    if not math.isfinite(val) or val <= 0.0:
                        fail(f"non-positive real timing {metric}", key, str(val))
                rss = int(row.get("rss_kb", 0))
                if rss < 512:
                    fail("peak RSS not collected", key, str(rss))
                if row.get("repeat") != 1:
                    fail("quick repeat unexpected", key, str(row.get("repeat")))
                if len(row.get("runs", [])) != 1:
                    fail("missing raw run record", key)
        # Reject implausibly identical timings across distinct modules/sizes
        # (guards against synthetic/fake metric tables).
        signatures = {
            (round(row["insert_ms"], 6), round(row["lookup_ms"], 6),
             round(row["remove_ms"], 6), row["rss_kb"])
            for row in results.values()
        }
        if len(signatures) < len(results) // 2:
            fail("metrics are suspiciously identical across workloads")
        md_text = qm.read_text()
        if "## AnLang native" not in md_text or "## Python reference" not in md_text:
            fail("markdown tables missing")
        if "25%" not in md_text:
            fail("markdown missing regression threshold")
        for module in MODULES:
            if f"| {module} |" not in md_text:
                fail("markdown missing module row", module)
        stdout_text = r.stdout.decode("utf-8", "replace")
        if "## AnLang native" not in stdout_text:
            fail("stdout did not include markdown table")
        prop = report.get("property", {})
        if not prop.get("ok") or prop.get("sequences") != len(MODULES):
            fail("property suite incomplete", str(prop))
        if prop.get("checks", 0) < 100 or prop.get("passed") != prop.get("checks"):
            fail("property checks failed/too few", str(prop))
        for module in MODULES:
            m = prop.get("modules", {}).get(module)
            if not m or not m.get("interpreter") or not m.get("native"):
                fail("property backend parity missing", module, str(m))
            if not m.get("sanitizer_clean"):
                fail("property sanitizer not clean", module)
        print(f"quick benchmark ok: {len(results)} rows, "
              f"{prop['checks']} property checks on interpreter+native")

        # Positive gate: baseline 10x slower than measured -> no regression.
        map_row = results["std.map:1000"]
        good_base = tmp / "good_baseline.json"
        good_results = {
            "std.map:1000": {
                "insert_ms": map_row["insert_ms"] * 10.0,
                "lookup_ms": map_row["lookup_ms"] * 10.0,
                "remove_ms": map_row["remove_ms"] * 10.0,
                "cpu_ms": map_row["cpu_ms"] * 10.0,
                "rss_kb": map_row["rss_kb"] * 10,
            }
        }
        good_base.write_text(json.dumps({
            "format": "anlang-collections-bench 1",
            "tolerance": 0.25,
            "results": good_results,
        }))
        pj = tmp / "pos.json"
        pm = tmp / "pos.md"
        rp = run_cli(["--modules", "std.map", "--sizes", "1000",
                      "--repeat", "1", "--no-property",
                      "--baseline", good_base,
                      "--json", pj, "--markdown", pm])
        if rp.returncode != 0:
            fail("positive baseline gate rejected", f"rc={rp.returncode}",
                 rp.stdout, rp.stderr)
        pos = json.loads(pj.read_text())
        if not pos.get("ok") or pos.get("regression"):
            fail("positive baseline report wrong", str(pos.get("gate")))
        gate = pos.get("gate", {}).get("std.map:1000", {})
        if not gate.get("present") or not gate.get("ok"):
            fail("positive gate entry not ok", str(gate))

        # Negative gate: baseline 10x faster than measured -> regression.
        bad_base = tmp / "bad_baseline.json"
        bad_results = {
            "std.map:1000": {
                "insert_ms": map_row["insert_ms"] * 0.1,
                "lookup_ms": map_row["lookup_ms"] * 0.1,
                "remove_ms": map_row["remove_ms"] * 0.1,
                "cpu_ms": map_row["cpu_ms"] * 0.1,
                "rss_kb": max(1, int(map_row["rss_kb"] * 0.1)),
            }
        }
        bad_base.write_text(json.dumps({
            "format": "anlang-collections-bench 1",
            "tolerance": 0.25,
            "results": bad_results,
        }))
        nj = tmp / "neg.json"
        nm = tmp / "neg.md"
        rn = run_cli(["--modules", "std.map", "--sizes", "1000",
                      "--repeat", "1", "--no-property",
                      "--baseline", bad_base,
                      "--json", nj, "--markdown", nm])
        if rn.returncode != 1:
            fail("negative regression gate did not fail", f"rc={rn.returncode}",
                 rn.stdout, rn.stderr)
        if b"regression detected" not in rn.stderr:
            fail("regression diagnostic missing", rn.stderr)
        neg = json.loads(nj.read_text())
        if neg.get("ok") or not neg.get("regression"):
            fail("negative report did not flag regression", str(neg.get("gate")))
        nentry = neg.get("gate", {}).get("std.map:1000", {})
        if nentry.get("ok"):
            fail("negative gate entry marked ok", str(nentry))
        print("baseline 25% gate ok: positive accepted, negative rejected")

        # Malformed baseline negative.
        malformed = tmp / "malformed.json"
        malformed.write_text("{not valid json\n")
        rm = run_cli(["--modules", "std.map", "--sizes", "1000",
                      "--repeat", "1", "--no-property",
                      "--baseline", malformed,
                      "--json", tmp / "mal.json", "--markdown", tmp / "mal.md"])
        if rm.returncode == 0:
            fail("malformed baseline was accepted", rm.stdout, rm.stderr)
        if b"FAIL" not in rm.stderr and b"regression" not in rm.stderr:
            fail("malformed baseline diagnostic missing", rm.stderr)
        print("malformed baseline rejected")

        # Boundary: zero-size benchmark workload (real process, empty phases).
        zj = tmp / "zero.json"
        zm = tmp / "zero.md"
        rz = run_cli(["--modules", "std.map", "--sizes", "0",
                      "--repeat", "1", "--no-property", "--no-baseline",
                      "--json", zj, "--markdown", zm])
        if rz.returncode != 0:
            fail("zero-size boundary workload failed", rz.stdout, rz.stderr)
        zero = json.loads(zj.read_text())
        zrow = zero.get("results", {}).get("std.map:0")
        if not zrow or not zrow.get("parity") or zrow.get("checksum") is None:
            fail("zero-size row missing/incorrect", str(zrow))
        if zrow["checksum"] != zrow["python"]["checksum"]:
            fail("zero-size checksum mismatch")
        if zrow["cpu_ms"] <= 0 or zrow["rss_kb"] < 512:
            fail("zero-size process metrics not real", str(zrow))
        print("zero-size boundary benchmark ok")

        print("collections bench smoke ok")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
