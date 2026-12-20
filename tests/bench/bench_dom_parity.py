#!/usr/bin/env python3
"""Reliable in-process JSON DOM benchmark: yyjson C vs pure AnLang std.json.

Measures parse_result (or yyjson_read) + free + /count + /items length for
1000 iterations (default) on two documents:
  * 34KB nested document (same shape as bench_json.py)
  * ~5MB mixed long-string / array / number document generated here

Each backend is compiled into its own binary and run pinned to one CPU when
taskset is available. Five timed rounds are collected after warmup; the script
reports min and median microseconds per parse and ns/byte, plus checksum
parity across backends.

Outputs a table and writes build/bench_dom_parity.json.

The C yyjson control needs yyjson sources (default third_party/yyjson, or
build/jsonlibs/yyjson/src, or $JSON_LIBS_DIR/yyjson/src).
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "tests" / "bench" / "json"
ANLANG = ROOT / "build" / "anlangc"
BUILD = ROOT / "build"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def make_doc_34k():
    arr = []
    for i in range(250):
        arr.append({
            "id": i, "name": f"item-{i:04d}", "active": (i % 2 == 0),
            "score": round(i * 1.25, 2),
            "tags": ["alpha", "beta", "gamma"],
            "meta": {"x": i * 3, "ok": True, "note": "json-bench"},
        })
    doc = {"items": arr, "count": len(arr), "ok": True}
    return json.dumps(doc, separators=(",", ":")).encode("utf-8")


def make_doc_5mb():
    target = 5_000_000
    arr = []
    for i in range(250):
        arr.append({
            "id": i, "name": f"item-{i:04d}", "active": (i % 2 == 0),
            "score": round(i * 1.25, 2),
            "tags": ["alpha", "beta", "gamma"],
            "meta": {"x": i * 3, "ok": True, "note": "json-bench"},
        })
    chunks = []
    for i in range(3000):
        base = f"chunk-{i:05d}-"
        chunks.append((base + "abcdefghij0123456789_" * 16)[:300])
    nums = [(i * 7919) % 100000 for i in range(20000)]
    escaped = "".join(
        ("\n" if k % 97 == 0 else ('"' if k % 631 == 0 else ("\\" if k % 853 == 0 else
         ("é" if k % 1009 == 0 else "abcdefghijklmnopqrstuvwxyz0123456789"[(k * 7) % 36]))))
        for k in range(120_000)
    )
    pattern = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-_"
    base_doc = {"items": arr, "count": len(arr), "ok": True,
                "chunks": chunks, "nums": nums, "escaped": escaped}
    # Size the long blob so the whole UTF-8 document is ~target bytes.
    stub = dict(base_doc, blob="")
    stub_bytes = len(json.dumps(stub, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    blob_len = max(0, target - stub_bytes)
    repeats = (blob_len // len(pattern)) + 1
    blob = (pattern * repeats)[:blob_len]
    doc = dict(base_doc, blob=blob)
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def find_yyjson_src():
    cands = []
    jl = os.environ.get("JSON_LIBS_DIR")
    if jl:
        cands.append(Path(jl) / "yyjson" / "src")
    cands.append(BUILD / "jsonlibs" / "yyjson" / "src")
    cands.append(ROOT / "third_party" / "yyjson")
    for d in cands:
        if (d / "yyjson.c").exists() and (d / "yyjson.h").exists():
            return d
    return None


def pick_cpu():
    taskset = shutil.which("taskset")
    if not taskset:
        return None
    try:
        cpus = sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = [0]
    if not cpus:
        return None
    cpu = str(cpus[0])
    try:
        r = subprocess.run([taskset, "-c", cpu, "true"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        if r.returncode == 0:
            return (taskset, cpu)
    except OSError:
        pass
    return None


def compile_cmd(cmd, env=None):
    r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, env=env)
    if r.returncode != 0:
        print("compile failed:", " ".join(map(str, cmd)))
        print((r.stdout + r.stderr).decode("utf-8", "replace")[:3000])
        raise SystemExit(1)


def run_timed(cmd, rounds, checksum_lines, env=None, pin=None):
    full = list(cmd)
    if pin:
        full = [pin[0], "-c", pin[1]] + full
    r = subprocess.run(full, cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, env=env)
    if r.returncode != 0:
        print("run failed:", " ".join(map(str, full)))
        print(r.stderr.decode("utf-8", "replace")[:2000])
        raise SystemExit(1)
    lines = [x for x in r.stdout.decode("utf-8", "replace").splitlines() if x.strip() != ""]
    want = rounds + checksum_lines
    if len(lines) != want:
        raise SystemExit(f"unexpected output line count {len(lines)} != {want}: {lines[:6]}")
    ns = [int(x) for x in lines[:rounds]]
    checks = [int(x) for x in lines[rounds:]]
    return ns, checks


def stats(ns_list, iters, nbytes):
    vals_us = [ns / iters / 1000.0 for ns in ns_list]
    vals_nb = [ns / iters / nbytes for ns in ns_list]
    return {
        "rounds_ns": ns_list,
        "min_us": min(vals_us),
        "median_us": statistics.median(vals_us),
        "min_ns_per_byte": min(vals_nb),
        "median_ns_per_byte": statistics.median(vals_nb),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--iters-34k", type=int, default=1000)
    ap.add_argument("--warm-34k", type=int, default=50)
    ap.add_argument("--iters-5m", type=int, default=10)
    ap.add_argument("--warm-5m", type=int, default=2)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--json-out", default=str(BUILD / "bench_dom_parity.json"))
    args = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="anljsondom-"))
    pin = pick_cpu()
    if pin:
        print(f"pinned CPU: {pin[1]} via taskset")
    else:
        print("taskset unavailable; running unpinned")

    docs = {}
    d34 = make_doc_34k()
    p34 = tmp / "doc_34k.json"
    p34.write_bytes(d34)
    docs["34k"] = {"path": p34, "bytes": len(d34), "iters": args.iters_34k, "warm": args.warm_34k}
    d5 = make_doc_5mb()
    p5 = tmp / "doc_5m.json"
    p5.write_bytes(d5)
    docs["5m"] = {"path": p5, "bytes": len(d5), "iters": args.iters_5m, "warm": args.warm_5m}
    print(f"inputs: 34k={len(d34)} bytes, 5m={len(d5)} bytes")

    src = BENCH / "bench_dom_inproc.anl"
    exe_native = tmp / "dom_native"
    compile_cmd([str(ANLANG), "build", str(src), "-o", str(exe_native)])

    vsrc = BENCH / "bench_valid_inproc.anl"
    vexe_native = tmp / "valid_native"
    compile_cmd([str(ANLANG), "build", str(vsrc), "-o", str(vexe_native)])

    clang = os.environ.get("ANLANG_CLANG", "clang")
    yy_src = find_yyjson_src()
    c_dom = None
    if yy_src:
        c_dom = tmp / "c_yyjson_dom"
        compile_cmd([clang, "-O2", f"-I{yy_src}", str(BENCH / "bench_yyjson_dom.c"),
                     str(yy_src / "yyjson.c"), "-o", str(c_dom)])
    else:
        print("yyjson source not found; skipping C yyjson control")
    c_valid = tmp / "c_valid"
    compile_cmd([clang, "-O2", str(BENCH / "bench_c_valid.c"), "-o", str(c_valid)])

    results = {"method": {
        "pinned_cpu": pin[1] if pin else None,
        "rounds": args.rounds,
        "iters_34k": args.iters_34k, "warm_34k": args.warm_34k,
        "iters_5m": args.iters_5m, "warm_5m": args.warm_5m,
    }, "inputs": {}, "dom": {}, "validate": {}}

    for key, info in docs.items():
        nbytes = info["bytes"]
        iters = info["iters"]
        warm = info["warm"]
        rounds = args.rounds
        results["inputs"][key] = {"bytes": nbytes, "iters": iters, "warm": warm}

        dom_rows = {}
        checks = {}
        backends = [
            ("AnLang native", exe_native, None, 4),
        ]
        if c_dom:
            backends.append(("C yyjson", c_dom, None, 4))
        for name, exe, env, nchecks in backends:
            ns, chk = run_timed([str(exe), str(info["path"]), str(iters), str(warm),
                                 str(rounds)], rounds, nchecks, env=env, pin=pin)
            dom_rows[name] = stats(ns, iters, nbytes)
            checks[name] = chk
            dom_rows[name]["checksum"] = chk
        # checksum parity: ok, count_sum, items_sum, bytes
        ref = next(iter(checks.values()))
        expect_ok = iters
        expect_sum = 250 * iters
        for name, chk in checks.items():
            if chk != ref:
                raise SystemExit(f"checksum mismatch {key} {name}: {chk} vs {ref}")
            if chk != [expect_ok, expect_sum, expect_sum, nbytes]:
                raise SystemExit(f"unexpected checksum {key} {name}: {chk}")
        results["dom"][key] = dom_rows

        # validation control (no DOM); native vs yyjson vs C hand-written
        val_rows = {}
        vchecks = {}
        vbackends = [
            ("AnLang native", vexe_native, None, 2),
            ("C validate", c_valid, None, 2),
        ]
        for name, exe, env, nchecks in vbackends:
            ns, chk = run_timed([str(exe), str(info["path"]), str(iters), str(warm),
                                 str(rounds)], rounds, nchecks, env=env, pin=pin)
            val_rows[name] = stats(ns, iters, nbytes)
            val_rows[name]["checksum"] = chk
            vchecks[name] = chk
        vref = next(iter(vchecks.values()))
        for name, chk in vchecks.items():
            if chk != vref or chk != [iters, nbytes]:
                raise SystemExit(f"validate checksum mismatch {key} {name}: {chk} vs {vref}")
        results["validate"][key] = val_rows

    def fmt_table(title, data):
        print(f"\n== {title} ==")
        for key in docs:
            info = docs[key]
            print(f"-- {key}: {info['bytes']} bytes, {info['iters']} iters x {args.rounds} rounds")
            print(f"{'backend':<16} {'min_us':>10} {'med_us':>10} {'min_ns/B':>10} {'med_ns/B':>10}  rounds_ns")
            for name, row in data[key].items():
                print(f"{name:<16} {row['min_us']:10.3f} {row['median_us']:10.3f} "
                      f"{row['min_ns_per_byte']:10.3f} {row['median_ns_per_byte']:10.3f}  "
                      f"{row['rounds_ns']}")
            if "C yyjson" in data[key] and "AnLang native" in data[key]:
                ref = data[key]["C yyjson"]["median_us"]
                nat = data[key]["AnLang native"]["median_us"]
                ref_min = data[key]["C yyjson"]["min_us"]
                nat_min = data[key]["AnLang native"]["min_us"]
                print(f"   native vs C yyjson (median): {(ref - nat) / ref * 100:+.2f}%"
                      f" | (min): {(ref_min - nat_min) / ref_min * 100:+.2f}%")
            if "C validate" in data[key]:
                ref = data[key]["C validate"]["median_us"]
                nat = data[key]["AnLang native"]["median_us"]
                print(f"   AnLang native vs C validate (median): {(ref - nat) / ref * 100:+.2f}%")

    fmt_table("DOM parse+free+queries", results["dom"])
    fmt_table("validation (no DOM)", results["validate"])

    out = Path(args.json_out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2))
    print(f"\nwrote {out}")
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
