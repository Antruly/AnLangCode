#!/usr/bin/env python3
"""JSON dimension benchmarks: path queries, writer/format ops, peak RSS,
binary size, and compile time.

AnLang side uses the pure AnLang std.json implementation. The optional C
control uses the yyjson C library when its sources are available (looked up
in $JSON_LIBS_DIR/yyjson/src, build/jsonlibs/yyjson/src, third_party/yyjson).
If the sources are absent the C column is reported as skipped.

Writer/format ops are verified byte-for-byte against the C equivalent before
timing (emit mode); C equivalents are hand-written to mirror std.json
semantics exactly (see tests/bench/json/bench_c_ops.c).
"""
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "tests" / "bench" / "json"
ANLANG = ROOT / "build" / "anlangc"
BUILD = ROOT / "build"
sys.path.insert(0, str(ROOT / "tests" / "bench"))
import bench_dom_parity as bdp  # noqa: E402

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def pick_cpu():
    taskset = shutil.which("taskset")
    if not taskset:
        return None
    try:
        cpus = sorted(os.sched_getaffinity(0))
        cpu = str(cpus[0]) if cpus else "0"
        if subprocess.run([taskset, "-c", cpu, "true"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0:
            return (taskset, cpu)
    except OSError:
        pass
    return None


def run_compile(cmd):
    r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    if r.returncode != 0:
        print((r.stdout + r.stderr).decode("utf-8", "replace")[:3000])
        raise SystemExit("compile failed: " + " ".join(map(str, cmd)))


def run_timed(cmd, rounds, checksum_lines, pin=None):
    full = list(cmd)
    if pin:
        full = [pin[0], "-c", pin[1]] + full
    r = subprocess.run(full, cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    if r.returncode != 0:
        print(r.stderr.decode("utf-8", "replace")[:2000])
        raise SystemExit("run failed: " + " ".join(map(str, full)))
    lines = [x for x in r.stdout.decode("utf-8", "replace").splitlines() if x.strip()]
    if len(lines) != rounds + checksum_lines:
        raise SystemExit(f"unexpected output {lines[:8]}")
    ns = [int(x) for x in lines[:rounds]]
    chk = [int(x) for x in lines[rounds:]]
    return ns, chk


def main():
    rounds = 5
    tmp = Path(tempfile.mkdtemp(prefix="anljsondim-"))
    pin = pick_cpu()
    print("pinned CPU:", pin[1] if pin else "unpinned")

    yy_src = bdp.find_yyjson_src()
    clang = os.environ.get("ANLANG_CLANG", "clang")

    # Inputs
    d34 = bdp.make_doc_34k()
    p34 = tmp / "doc_34k.json"
    p34.write_bytes(d34)
    docs = json.loads(d34.decode())
    docs["meta"] = {"ok": True}
    dq = json.dumps(docs, separators=(",", ":")).encode()
    pq = tmp / "query_doc.json"
    pq.write_bytes(dq)
    d5 = bdp.make_doc_5mb()
    p5 = tmp / "doc_5m.json"
    p5.write_bytes(d5)
    raw = (d34.decode() + '\n"quote" \\ tab\t uni ü\n').encode("utf-8")
    raw = (raw * ((34000 // len(raw)) + 1))[:34000]
    praw = tmp / "ops_raw.txt"
    praw.write_bytes(raw)
    pesc = tmp / "ops_esc.txt"
    pesc.write_bytes(json.dumps(d34.decode())[1:-1].encode("utf-8"))

    # Build AnLang binaries
    q_anl = tmp / "query_anl"
    run_compile([str(ANLANG), "build", str(BENCH / "bench_query_inproc.anl"),
                 "-o", str(q_anl)])
    dom_anl = tmp / "dom_anl"
    run_compile([str(ANLANG), "build", str(BENCH / "bench_dom_inproc.anl"),
                 "-o", str(dom_anl)])
    ops_anl = tmp / "ops_anl"
    run_compile([str(ANLANG), "build", str(BENCH / "bench_ops_inproc.anl"),
                 "-o", str(ops_anl)])
    c_valid = tmp / "c_valid"
    run_compile([clang, "-O2", str(BENCH / "bench_c_valid.c"), "-o", str(c_valid)])
    c_ops = tmp / "c_ops"
    run_compile([clang, "-O2", str(BENCH / "bench_c_ops.c"), "-o", str(c_ops)])
    c_dom = c_q = None
    if yy_src:
        c_dom = tmp / "c_yyjson_dom"
        run_compile([clang, "-O2", f"-I{yy_src}",
                     str(BENCH / "bench_yyjson_dom.c"), str(yy_src / "yyjson.c"),
                     "-o", str(c_dom)])
        c_q = tmp / "c_yyjson_query"
        run_compile([clang, "-O2", f"-I{yy_src}",
                     str(BENCH / "bench_yyjson_query.c"), str(yy_src / "yyjson.c"),
                     "-o", str(c_q)])
    else:
        print("yyjson source not found; C yyjson controls skipped")

    results = {"method": {"pinned_cpu": pin[1] if pin else None,
                          "rounds": rounds},
               "query": {}, "ops": {}, "rss_kb": {}, "sizes_kb": {},
               "compile_ms": {}}

    # ---- B5 path queries: 100k mixed iterations (6 queries each) ----
    q_iters = 100000
    q_rows = {}
    def run_q(name, exe):
        ns, chk = run_timed([str(exe), str(pq), str(q_iters), "100", str(rounds)],
                            rounds, 1, pin=pin)
        if chk != [385 * q_iters]:
            raise SystemExit(f"query checksum mismatch {name}: {chk}")
        us_mix = [n / q_iters / 1000.0 for n in ns]
        q_rows[name] = {"min_ns_per_mix": min(n / q_iters for n in ns),
                        "median_ns_per_mix": statistics.median(n / q_iters for n in ns),
                        "min_ns_per_query": min(n / q_iters for n in ns) / 6.0,
                        "median_ns_per_query": statistics.median(n / q_iters for n in ns) / 6.0,
                        "rounds_ns": ns}
    run_q("anlang-native", q_anl)
    if c_q:
        run_q("C yyjson direct", c_q)
    results["query"] = q_rows
    print("\n== path queries (100,000 x 6 mixed queries, 34KB doc) ==")
    print(f"{'backend':<18} {'ns/mix min':>12} {'ns/mix med':>12} {'ns/query med':>13}")
    for k, r in q_rows.items():
        print(f"{k:<18} {r['min_ns_per_mix']:12.1f} {r['median_ns_per_mix']:12.1f} "
              f"{r['median_ns_per_query']:13.1f}")
    if "C yyjson direct" in q_rows:
        a = q_rows["anlang-native"]["median_ns_per_mix"]
        c = q_rows["C yyjson direct"]["median_ns_per_mix"]
        print(f"   anlang-native vs C (median): {(c - a) / c * 100:+.1f}%")

    # ---- B6 writer / format ops: 1000 iterations each ----
    ops_spec = {
        "minify": p34, "pretty": p34, "escape": praw, "quote": praw,
        "unescape": pesc,
    }
    op_rows = {}
    can_ops = True
    for op, inp in ops_spec.items():
        a_emit = subprocess.run([str(ops_anl), op, str(inp), "0", "0", "0", "emit"],
                                cwd=str(ROOT), stdout=subprocess.PIPE, check=True).stdout
        if op == "minify" or op == "pretty":
            pass
        c_emit = None
        if can_ops:
            c_emit = subprocess.run([str(c_ops), op, str(inp), "0", "0", "0", "emit"],
                                    cwd=str(ROOT), stdout=subprocess.PIPE, check=True).stdout
            if a_emit != c_emit:
                raise SystemExit(f"ops parity mismatch for {op}")
        a_ns, a_chk = run_timed([str(ops_anl), op, str(inp), "1000", "20", str(rounds)],
                                rounds, 1, pin=pin)
        row = {"parity": "ok" if c_emit is not None else "not-checked-no-c",
               "anlang_min_us": min(a_ns) / 1000.0 / 1000.0,
               "anlang_median_us": statistics.median(a_ns) / 1000.0 / 1000.0,
               "anlang_rounds_ns": a_ns, "anlang_checksum": a_chk}
        if c_emit is not None:
            c_ns, c_chk = run_timed([str(c_ops), op, str(inp), "1000", "20", str(rounds)],
                                    rounds, 1, pin=pin)
            if c_chk != a_chk:
                raise SystemExit(f"ops checksum mismatch for {op}")
            row["c_min_us"] = min(c_ns) / 1000.0 / 1000.0
            row["c_median_us"] = statistics.median(c_ns) / 1000.0 / 1000.0
            row["c_rounds_ns"] = c_ns
        op_rows[op] = row
    results["ops"] = op_rows
    print("\n== writer/format ops (1000 iterations, 34KB input, indent=2) ==")
    print(f"{'op':<10} {'backend':<14} {'us/op min':>10} {'us/op med':>10} {'parity':>8}")
    for op, r in op_rows.items():
        print(f"{op:<10} {'anlang':<14} {r['anlang_min_us']:10.1f} {r['anlang_median_us']:10.1f} {r['parity']:>8}")
        if "c_min_us" in r:
            print(f"{'':<10} {'C equiv':<14} {r['c_min_us']:10.1f} {r['c_median_us']:10.1f} {'ok':>8}")

    # ---- B7 peak RSS parsing 34KB / 5MB ----
    def maxrss_kb(cmd):
        r = subprocess.run(["/usr/bin/time", "-f", "%M"] + cmd, cwd=str(ROOT),
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if r.returncode != 0:
            return None
        try:
            return int(r.stderr.decode().strip().splitlines()[-1])
        except Exception:
            return None
    rss = {}
    for label, path in [("34k", p34), ("5m", p5)]:
        rss[label] = {}
        rss[label]["anlang-native"] = maxrss_kb([str(dom_anl), str(path), "1", "0", "1"])
        if c_dom:
            rss[label]["C yyjson"] = maxrss_kb([str(c_dom), str(path), "1", "0", "1"])
    results["rss_kb"] = rss
    print("\n== peak RSS (parse once, KB) ==")
    for label, row in rss.items():
        print(label, row)

    # ---- binary size (stripped) ----
    sizes = {}
    def strip_size(exe):
        if not exe:
            return None
        dst = tmp / (exe.name + ".stripped")
        shutil.copy2(exe, dst)
        strip = shutil.which("strip")
        if strip:
            subprocess.run([strip, "-s", str(dst)], check=False)
        return round(dst.stat().st_size / 1024.0, 1)
    sizes["anlang-native-dom"] = strip_size(dom_anl)
    sizes["anlang-native-query"] = strip_size(q_anl)
    if c_dom:
        sizes["C yyjson dom"] = strip_size(c_dom)
        sizes["C yyjson query"] = strip_size(c_q)
    results["sizes_kb"] = sizes
    print("\n== stripped binary size (KB) ==", sizes)

    # ---- compile time median of 3 ----
    def timed_compile(cmd, n=3):
        vals = []
        for i in range(n):
            t0 = time.perf_counter()
            run_compile(cmd + []) if False else None
            r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            if r.returncode != 0:
                return None
            vals.append((time.perf_counter() - t0) * 1000.0)
        return statistics.median(vals)
    comp = {}
    out_path = tmp / "ct_dom"
    comp["anlangc build dom"] = timed_compile(
        [str(ANLANG), "build", str(BENCH / "bench_dom_inproc.anl"),
         "-o", str(out_path), "--force"])
    comp["anlangc build query"] = timed_compile(
        [str(ANLANG), "build", str(BENCH / "bench_query_inproc.anl"),
         "-o", str(tmp / "ct_q"), "--force"])
    if yy_src:
        comp["C clang -O2 dom+yyjson"] = timed_compile(
            [clang, "-O2", f"-I{yy_src}", str(BENCH / "bench_yyjson_dom.c"),
             str(yy_src / "yyjson.c"), "-o", str(tmp / "ct_c")])
    results["compile_ms"] = comp
    print("\n== compile time (median ms) ==", {k: (round(v, 1) if v else None) for k, v in comp.items()})

    out = BUILD / "bench_json_dimensions.json"
    out.write_text(json.dumps(results, indent=2))
    print("wrote", out)
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
