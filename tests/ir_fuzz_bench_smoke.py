#!/usr/bin/env python3
"""Smoke tests for the IR fuzz gate and the bench-size baseline gate.

Covers positive and negative paths:
  * normal fixed-seed Core IR / .anl corpus passes reproducibly;
  * injected unparseable and type-error inputs are rejected with stable
    diagnostic codes on both release and ASan+UBSan compilers;
  * accepted fuzz cases carry native compile/run parity and IR policy fields,
    and the fixed own/shared/region/reborrow/check.cond/vec seeds are present;
  * tampering with tests/bench/size_baseline.json makes the gate exit
    non-zero while still printing raw measured and baseline values.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLANG_SAN = ROOT / "build-san" / "anlangc"
BASELINE = ROOT / "tests" / "bench" / "size_baseline.json"
IR_FUZZ = ROOT / "tests" / "ir_fuzz_smoke.py"
BENCH_SIZE = ROOT / "tests" / "bench_size_smoke.py"


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run_cmd(cmd, env=None, timeout=300):
    try:
        return subprocess.run([str(c) for c in cmd], cwd=str(ROOT), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        fail("command timeout", " ".join(str(c) for c in cmd))


def run_ir_fuzz(extra_dir, report_path, seed, iters):
    env = dict(os.environ)
    env["FUZZ_SEED"] = str(seed)
    env["FUZZ_ITERS"] = str(iters)
    env["IR_FUZZ_EXTRA_DIR"] = str(extra_dir)
    env["IR_FUZZ_REPORT"] = str(report_path)
    proc = run_cmd([sys.executable, IR_FUZZ], env=env, timeout=300)
    if proc.returncode != 0:
        fail("ir fuzz gate failed", proc.stdout.decode("utf-8", "replace"),
             proc.stderr.decode("utf-8", "replace"))
    out = proc.stdout.decode("utf-8", "replace")
    if "ir fuzz ok:" not in out or "corpus=" not in out:
        fail("ir fuzz success marker/corpus count missing", out)
    if "sanitizer=address+undefined" not in out:
        fail("ir fuzz sanitizer round marker missing", out)
    try:
        report = json.loads(report_path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        fail("ir fuzz report missing/invalid", str(report_path), str(exc))
    if not report.get("ok"):
        fail("ir fuzz report not ok")
    return out, report


def check_ir_fuzz(tmp):
    for path, what in ((ANLANG, "release"), (ANLANG_SAN, "sanitized")):
        if not path.is_file():
            fail(f"{what} anlangc missing: {path}",
                 "run make ir-fuzz-bench-test")
    extra = tmp / "injected"
    extra.mkdir()
    (extra / "bad_syntax.anl").write_text(
        "(anl 1 (module smoke.bad)\n"
        "  (fn main (params) (ret u32) (effects)\n"
        "    (return (const u32 0)))\n", encoding="utf-8")
    (extra / "bad_type.anl").write_text(
        "(anl 1 (module smoke.badtype)\n"
        "  (fn main (params) (ret u32) (effects)\n"
        "    (return (const string 1))))\n", encoding="utf-8")

    seed = 0x5EED0001
    out1, report1 = run_ir_fuzz(extra, tmp / "report1.json", seed, 4)
    out2, report2 = run_ir_fuzz(extra, tmp / "report2.json", seed, 4)
    if report1["corpus_sha256"] != report2["corpus_sha256"]:
        fail("ir fuzz corpus is not reproducible for the same seed")
    if report1["corpus_cases"] != report2["corpus_cases"]:
        fail("ir fuzz corpus case count differs between runs")
    if out1.count("ir fuzz ok:") != 1 or out2.count("ir fuzz ok:") != 1:
        fail("ir fuzz success marker count unexpected")

    for round_name in ("release", "san"):
        cases = {c["id"]: c for c in report1["rounds"][round_name]["cases"]}
        for cid, expected_code in (("injected_bad_syntax", "FORMAT"),
                                   ("injected_bad_type", "E_TYPE_INVALID")):
            case = cases.get(cid)
            if case is None:
                fail(f"injected input missing from {round_name} report", cid)
            if case["accepted"]:
                fail(f"injected input accepted on {round_name}", cid)
            if expected_code not in case["check_codes"]:
                fail(f"injected input wrong check code on {round_name}",
                     f"{cid}: expected {expected_code} got "
                     f"{case['check_codes']}")
            if not case["run_codes"] or not case["emit_codes"]:
                fail(f"injected input missing run/emit diagnostics on "
                     f"{round_name}", cid)
        pos = cases.get("pos_anl")
        if not pos or not pos["accepted"]:
            fail(f"positive control not accepted on {round_name}")
        for fixed in ("pos_own", "pos_shared", "pos_region",
                      "pos_reborrow", "pos_check_cond", "pos_vec_helper"):
            c = cases.get(fixed)
            if not c or not c["accepted"]:
                fail(f"fixed ownership/helper seed missing on {round_name}",
                     fixed)
        for cid, case in cases.items():
            if not isinstance(case.get("diagnostic_codes_consistent"), bool):
                fail(f"diagnostic_codes_consistent missing on {round_name}", cid)
            if case["accepted"]:
                for key in ("ir_policy_ok", "ir_policy_violations",
                            "native_compile_rc", "native_run_rc",
                            "native_output_match"):
                    if key not in case:
                        fail(f"accepted case missing {key} on {round_name}",
                             cid)
                if case["native_compile_rc"] != 0:
                    fail(f"accepted case native compile failed on {round_name}",
                         f"{cid}: {case['native_compile_rc']}")
                if case["native_output_match"] is not True:
                    fail(f"accepted case native output mismatch on "
                         f"{round_name}", cid)
                if not isinstance(case["ir_policy_ok"], bool):
                    fail(f"accepted case ir_policy_ok not boolean on "
                         f"{round_name}", cid)
    if not isinstance(report1.get("policy_violations"), list):
        fail("ir fuzz report missing policy_violations list")
    return report1["corpus_cases"], report1["corpus_sha256"]


def check_bench_size(tmp):
    if not BASELINE.is_file():
        fail("size baseline missing", str(BASELINE))
    proc = run_cmd([sys.executable, BENCH_SIZE, "--repeat", "1"], timeout=300)
    if proc.returncode != 0:
        fail("bench-size positive run failed",
             proc.stdout.decode("utf-8", "replace"),
             proc.stderr.decode("utf-8", "replace"))
    try:
        data = json.loads(proc.stdout.decode("utf-8"))
    except json.JSONDecodeError as exc:
        fail("bench-size stdout is not valid JSON", str(exc),
             proc.stdout.decode("utf-8", "replace"))
    if not data.get("ok"):
        fail("bench-size positive output not ok", data)
    if len(data.get("results", {})) < 4:
        fail("bench-size sample results missing", data)
    for name, result in data["results"].items():
        if result["compile_ms"] <= 0 or result["binary_bytes"] <= 0:
            fail("bench-size raw measurement missing", name, result)
        if not result["compile_ok"] or not result["binary_ok"]:
            fail("bench-size positive result not ok", name, result)
    stderr = proc.stderr.decode("utf-8", "replace")
    if "bench-size ok:" not in stderr:
        fail("bench-size success marker missing", stderr)

    baseline = json.loads(BASELINE.read_text())
    tampered = json.loads(json.dumps(baseline))
    if "startup" not in tampered.get("results", {}):
        fail("size baseline missing startup entry")
    tampered["results"]["startup"]["binary_bytes"] = 1
    tampered_path = tmp / "tampered_size_baseline.json"
    tampered_path.write_text(json.dumps(tampered, indent=2) + "\n")
    bad = run_cmd([sys.executable, BENCH_SIZE, "--baseline",
                   str(tampered_path), "--repeat", "1"], timeout=300)
    if bad.returncode == 0:
        fail("bench-size did not fail on tampered baseline",
             bad.stdout.decode("utf-8", "replace"),
             bad.stderr.decode("utf-8", "replace"))
    try:
        bad_json = json.loads(bad.stdout.decode("utf-8"))
    except json.JSONDecodeError as exc:
        fail("tampered bench-size stdout is not valid JSON", str(exc),
             bad.stdout.decode("utf-8", "replace"))
    if bad_json.get("ok"):
        fail("tampered bench-size output reports ok")
    startup = bad_json.get("results", {}).get("startup", {})
    if startup.get("binary_ok") is not False:
        fail("tampered bench-size did not flag startup binary", startup)
    if startup.get("binary_bytes", 0) <= 1:
        fail("tampered bench-size missing raw measured bytes", startup)
    if startup.get("baseline_binary_bytes") != 1:
        fail("tampered bench-size missing tampered baseline value", startup)
    bad_err = bad.stderr.decode("utf-8", "replace")
    if "REGRESSION" not in bad_err or "binary_bytes=" not in bad_err:
        fail("tampered bench-size missing raw regression output", bad_err)
    if "bench-size regression detected" not in bad_err:
        fail("tampered bench-size missing regression marker", bad_err)
    return data["results"]


def main():
    started = time.monotonic()
    tmp = Path(tempfile.mkdtemp(prefix="anlirfuzzbench-"))
    try:
        corpus_cases, digest = check_ir_fuzz(tmp)
        results = check_bench_size(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    elapsed = time.monotonic() - started
    print(f"ir fuzz bench smoke ok: corpus_cases={corpus_cases} "
          f"corpus_sha256={digest} bench_samples={len(results)} "
          f"elapsed={elapsed:.3f}s")


if __name__ == "__main__":
    main()
