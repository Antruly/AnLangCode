#!/usr/bin/env python3
"""Fixed-seed Core IR and surface .anl mutation fuzz gate.

The gate parses (check), validates, interprets (run) and lowers (emit-llvm)
a deterministic corpus built from .anl and .anlir seeds.  Every input must
terminate within a fixed budget and exit with 0 or 1; rejected inputs must
produce a stable diagnostic code (never a signal, internal error or
sanitizer report).  Positive controls are additionally executed on the
reference interpreter and as clang -O2 native binaries on both the release
compiler and the ASan+UBSan compiler build.

Environment overrides:
  FUZZ_SEED                 corpus seed (int, default 0x5EED0001)
  FUZZ_ITERS                number of deterministic mutations (default 48)
  IR_FUZZ_EXTRA_DIR         extra .anl/.anlir files appended to the corpus
  IR_FUZZ_ANLANG            release compiler path (default build/anlangc)
  IR_FUZZ_ANLANG_SAN        sanitized compiler (default build-san/anlangc)
  IR_FUZZ_REPORT            optional path for a JSON per-case report
"""
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = Path(os.environ.get("IR_FUZZ_ANLANG", ROOT / "build" / "anlangc"))
ANLANG_SAN = Path(os.environ.get(
    "IR_FUZZ_ANLANG_SAN", ROOT / "build-san" / "anlangc"))
CLANG = os.environ.get("IR_FUZZ_CLANG") or shutil.which("clang") or "clang"
DEFAULT_SEED = 0x5EED0001
DEFAULT_ITERS = 48
CASE_TIMEOUT = 5.0
BUILD_TIMEOUT = 120.0
OUTPUT_CAP = 256 * 1024

DIAG_LINE_RE = re.compile(
    r"^([A-Z][A-Z0-9_]*)\s+\[([A-Z0-9_-]+)\]\s+at\s+.+$", re.M)
FALLBACK_RE = re.compile(r"^anlangc:\s+[^:\n]+:\s+([A-Z][A-Z0-9_]*)\s*$", re.M)
CODE_RE = re.compile(r"^(FORMAT|E_[A-Z0-9_]+)$")

SAN_ENV = dict(os.environ)
SAN_ENV["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1:abort_on_error=1"
SAN_ENV["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
SAN_ENV.pop("LD_PRELOAD", None)

POS_ANL = b"""(anl 1
  (module fuzz.pos)
  (fn main (params) (ret u32) (effects io)
    (println (add (const u32 20) (const u32 22)))
    (return (const u32 0))))
"""

POS_CORE = b"""(anlir 1
  (module fuzz.irpos)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects io)
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (print %0)
          (let %1 (const u32 0))
          (return %1))))))
"""

POS_BOUNDARY = b"""(anl 1
  (module fuzz.bound)
  (fn main (params) (ret u32) (effects io)
    (println (const u64 18446744073709551615))
    (return (const u32 0))))
"""

POS_STARTUP = b"""(anl 1
  (module fuzz.startup)
  (fn main (params) (ret u32) (effects)
    (return (const u32 0))))
"""

NEG_UNPARSEABLE = b"""(anl 1 (module fuzz.bad)
  (fn main (params) (ret u32) (effects)
    (return (const u32 0)))
"""

NEG_TYPE_ERROR = b"""(anl 1
  (module fuzz.type)
  (fn main (params) (ret u32) (effects)
    (return (const string 1))))
"""

NEG_OPERAND_MISMATCH = b"""(anl 1
  (module fuzz.mismatch)
  (fn main (params) (ret u32) (effects)
    (return (add (const u32 1) (const u64 2)))))
"""

NEG_I128 = b"""(anl 1
  (module fuzz.i128)
  (fn main (params) (ret u128) (effects)
    (return (const u128 0))))
"""

NEG_BAD_CORE = b"""(anlir 1
  (module fuzz.badcore)
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (unknown.op %0))
          (return (const u32 0)))))))
"""

NEG_CORE_TYPE = b"""(anlir 1
  (module fuzz.corebadtype)
  (functions
    (fn main
      (params)
      (ret u64)
      (effects)
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (return %0))))))
"""

DEEP_NESTING = (
    b"(anl 1 (module fuzz.deep) (fn main (params) (ret u32) (effects io) "
    b"(println " + b"(add (const u32 1) " * 256 + b"(const u32 0)" +
    b")" * 256 + b") (return (const u32 0))))\n"
)

TOKENS_ANL = [
    b"(", b")", b"()", b"let", b"%9999", b"$missing", b"u32", b"i64",
    b"string", b"result", b"match", b"abort", b"unsafe", b"store", b"drop",
    b"return", b"(const u32 999999999999999999999)", b"#|", b"|#",
    b"\"unterminated", b"\x00", b"\xff", b"(i128 0)", b"(u128 0)",
]
TOKENS_IR = [
    b"(", b")", b"()", b"let", b"%9999", b"$missing", b"u32", b"i64",
    b"(const u32 1)", b"(return", b"(print", b"(add", b"(move",
    b"(borrow.shared", b"@entry", b"#|", b"|#", b"\x00", b"\xff",
    b"(drop $missing)", b"(unknown.op %0)", b"(i128 0)",
]


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def parse_env_int(name, default, minimum=0):
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw, 0)
    except ValueError:
        raise SystemExit(f"invalid {name}: {raw!r}")
    if value < minimum:
        raise SystemExit(f"{name} must be >= {minimum}, got {value}")
    return value


def read_seed(rel):
    path = ROOT / rel
    if not path.is_file():
        fail("ir fuzz seed missing", str(path))
    return path.read_bytes()


def base_seeds():
    return [
        ("anl", POS_ANL),
        ("anl", POS_STARTUP),
        ("anl", POS_BOUNDARY),
        ("anlir", POS_CORE),
        ("anl", read_seed("tests/bench/startup.anl")),
        ("anlir", read_seed("tests/cases/eval_add.anlir")),
        ("anlir", read_seed("tests/cases/smoke.anlir")),
    ]


CONST_RE = re.compile(rb"(const\s+(?:u32|u64)\s+)(\d+)")


def mutate(rng, src, tokens):
    mode = rng.randrange(7)
    if mode == 6:
        matches = list(CONST_RE.finditer(src))
        if matches:
            m = rng.choice(matches)
            value = str(rng.randrange(0, 128)).encode()
            return src[:m.start(2)] + value + src[m.end(2):]
        i = rng.randrange(len(src) + 1)
        return src[:i] + rng.choice(tokens) + src[i:]
    if mode == 0:
        i = rng.randrange(len(src) + 1)
        return src[:i] + rng.choice(tokens) + src[i:]
    if mode == 1 and src:
        i = rng.randrange(len(src))
        j = min(len(src), i + rng.randrange(1, 24))
        return src[:i] + src[j:]
    if mode == 2 and src:
        i = rng.randrange(len(src))
        j = min(len(src), i + rng.randrange(1, 8))
        return src[:i] + rng.choice(tokens) + src[j:]
    if mode == 3 and src:
        return src[:rng.randrange(len(src) + 1)]
    if mode == 4:
        i = rng.randrange(len(src) + 1)
        return src[:i] + bytes([rng.randrange(256)]) + src[i:]
    if src:
        i = rng.randrange(len(src))
        tok = rng.choice(tokens)
        return src[:i] + tok[:1] + src[i + 1:]
    return src


def build_corpus(seed, iters, extra_dir):
    cases = []

    def add(case_id, kind, ext, data, expect, expected_code=None,
            runnable=False, program_output=b"", ret=0):
        cases.append({
            "id": case_id,
            "kind": kind,
            "ext": ext,
            "data": data,
            "expect": expect,
            "expected_code": expected_code,
            "runnable": runnable,
            "program_output": program_output,
            "ret": ret,
        })

    # Positive controls: must parse, check, interpret and lower on both
    # interpreter and native backends.
    add("pos_anl", "positive", ".anl", POS_ANL, "accept", runnable=True,
        program_output=b"42\n", ret=0)
    add("pos_core", "positive", ".anlir", POS_CORE, "accept", runnable=True,
        program_output=b"7", ret=0)
    add("pos_boundary_u64", "boundary", ".anl", POS_BOUNDARY, "accept",
        runnable=True, program_output=b"18446744073709551615\n", ret=0)
    add("pos_startup", "positive", ".anl", POS_STARTUP, "accept",
        runnable=True, program_output=b"", ret=0)

    # Explicit negative and boundary controls with stable diagnostic codes.
    add("neg_unparseable", "negative", ".anl", NEG_UNPARSEABLE, "reject",
        expected_code="FORMAT")
    add("neg_type_error", "negative", ".anl", NEG_TYPE_ERROR, "reject",
        expected_code="E_TYPE_INVALID")
    add("neg_operand_mismatch", "negative", ".anl", NEG_OPERAND_MISMATCH,
        "reject", expected_code="E_TYPE_INVALID")
    add("neg_i128", "negative", ".anl", NEG_I128, "reject",
        expected_code="E_UNSUPPORTED")
    add("neg_bad_core", "negative", ".anlir", NEG_BAD_CORE, "reject",
        expected_code="FORMAT")
    add("neg_core_type", "negative", ".anlir", NEG_CORE_TYPE, "reject",
        expected_code="E_TYPE_MISMATCH")
    add("neg_empty", "boundary", ".anl", b"", "reject",
        expected_code="FORMAT")
    add("neg_nul", "boundary", ".anl",
        POS_ANL + b"\x00", "reject", expected_code="FORMAT")
    add("neg_deep", "boundary", ".anl", DEEP_NESTING, "reject",
        expected_code="FORMAT")
    add("neg_bad_paren_core", "boundary", ".anlir", b"(anlir 1 (module x",
        "reject", expected_code="FORMAT")

    rng = random.Random(seed)
    seeds = base_seeds()
    anl_seeds = [data for ext, data in seeds if ext == "anl"]
    ir_seeds = [data for ext, data in seeds if ext == "anlir"]
    for idx in range(iters):
        if idx % 2 == 0:
            ext = "anl"
            data = mutate(rng, rng.choice(anl_seeds), TOKENS_ANL)
        else:
            ext = "anlir"
            data = mutate(rng, rng.choice(ir_seeds), TOKENS_IR)
        add(f"mut_{idx:03d}_{ext[1:]}", "mutation", ext, data, "any")

    if extra_dir:
        extra_root = Path(extra_dir)
        if not extra_root.is_dir():
            fail("IR_FUZZ_EXTRA_DIR is not a directory", str(extra_root))
        for path in sorted(extra_root.iterdir()):
            if not path.is_file() or path.suffix not in (".anl", ".anlir"):
                continue
            add(f"injected_{path.stem}", "injected", path.suffix,
                path.read_bytes(), "any")

    return cases


def corpus_digest(seed, iters, cases):
    h = hashlib.sha256()
    h.update(f"{seed}:{iters}".encode())
    for case in cases:
        h.update(case["id"].encode())
        h.update(case["ext"].encode())
        h.update(case["data"])
    return h.hexdigest()


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("ERROR: AddressSanitizer", "SUMMARY: AddressSanitizer",
                   "AddressSanitizer:DEADLYSIGNAL", "LeakSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr[:2000])


def invoke(exe, args, env, label):
    cmd = [str(exe)] + [str(a) for a in args]
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=CASE_TIMEOUT)
    except subprocess.TimeoutExpired:
        fail(f"{label}: timeout after {CASE_TIMEOUT}s", " ".join(cmd))
    if len(proc.stdout) + len(proc.stderr) > OUTPUT_CAP:
        fail(f"{label}: output cap exceeded ({OUTPUT_CAP} bytes)",
             " ".join(cmd))
    check_sanitizer(label, proc.stderr)
    if proc.returncode < 0:
        fail(f"{label}: crashed with signal {-proc.returncode}",
             " ".join(cmd), proc.stderr[:2000])
    return proc


def diag_codes(stderr):
    text = stderr.decode("utf-8", "replace")
    codes = [m.group(1) for m in DIAG_LINE_RE.finditer(text)]
    if not codes:
        codes = [m.group(1) for m in FALLBACK_RE.finditer(text)]
    return tuple(codes)


def require_diag(label, proc, expected=None):
    if proc.returncode != 1:
        fail(f"{label}: expected exit 1 for rejected input, got "
             f"{proc.returncode}", proc.stderr[:2000])
    if not proc.stderr:
        fail(f"{label}: rejected input produced no diagnostics")
    codes = diag_codes(proc.stderr)
    if not codes:
        fail(f"{label}: rejected input has no stable diagnostic code",
             proc.stderr[:2000])
    for code in codes:
        if not CODE_RE.match(code):
            fail(f"{label}: unexpected diagnostic code {code!r}",
                 proc.stderr[:2000])
    if expected is not None and expected not in codes:
        fail(f"{label}: expected diagnostic code {expected}",
             proc.stderr[:2000])
    return codes


def compile_and_run_native(ll_path, exe_path, expected, label):
    cmd = [CLANG, "-O2", str(ll_path), "-o", str(exe_path)]
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=BUILD_TIMEOUT)
    except subprocess.TimeoutExpired:
        fail(f"{label}: clang timeout")
    if proc.returncode != 0:
        fail(f"{label}: clang failed", proc.stderr[:2000])
    try:
        run = subprocess.run([str(exe_path)], cwd=str(ROOT),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             timeout=CASE_TIMEOUT)
    except subprocess.TimeoutExpired:
        fail(f"{label}: native timeout")
    if run.returncode != 0:
        fail(f"{label}: native exited {run.returncode}",
             run.stderr[:2000])
    if run.stdout != expected:
        fail(f"{label}: native output mismatch",
             f"expected={expected!r} actual={run.stdout!r}")
    if run.stderr:
        fail(f"{label}: native stderr not clean", run.stderr[:2000])


def run_round(exe, cases, corpus_dir, env, label, report_out):
    accepted = 0
    rejected = 0
    checks = 0
    case_reports = []
    round_dir = corpus_dir / label
    round_dir.mkdir(parents=True, exist_ok=True)
    for case in cases:
        cid = case["id"]
        path = corpus_dir / (cid + case["ext"])
        tag = f"{label}/{cid}"
        p = invoke(exe, ["check", str(path)], env, f"{tag} check")
        if p.returncode not in (0, 1):
            fail(f"{tag}: check abnormal exit {p.returncode}", p.stderr[:2000])
        checks += 1
        if p.returncode == 0:
            accepted += 1
            if case["expect"] == "reject":
                fail(f"{tag}: expected rejection but check accepted",
                     case["data"][:300])
            pr = invoke(exe, ["run", str(path)], env, f"{tag} run")
            if pr.returncode not in (0, 1):
                fail(f"{tag}: run abnormal exit {pr.returncode}",
                     pr.stderr[:2000])
            checks += 1
            if case["runnable"]:
                expected_interp = (case["program_output"] +
                                   f"{case['ret']}\n".encode())
                if pr.returncode != 0:
                    fail(f"{tag}: interpreter failed on positive control",
                         pr.stderr[:2000])
                if pr.stdout != expected_interp:
                    fail(f"{tag}: interpreter output mismatch",
                         f"expected={expected_interp!r} actual={pr.stdout!r}")
            run_codes = ()
            if pr.returncode == 1:
                run_codes = require_diag(f"{tag} run", pr)
            ll_path = round_dir / (cid + ".ll")
            pe = invoke(exe, ["emit-llvm", str(path), str(ll_path)], env,
                        f"{tag} emit-llvm")
            if pe.returncode != 0:
                fail(f"{tag}: emit-llvm failed on accepted input",
                     pe.stderr[:2000])
            checks += 1
            if case["runnable"]:
                if not ll_path.is_file() or ll_path.stat().st_size == 0:
                    fail(f"{tag}: emit-llvm produced no output")
                native = round_dir / (cid + ".bin")
                compile_and_run_native(
                    ll_path, native, case["program_output"], tag)
                checks += 1
            emit_codes = ()
            check_codes = ()
            case_reports.append({
                "id": cid, "kind": case["kind"], "ext": case["ext"],
                "accepted": True,
                "check_rc": p.returncode, "check_codes": [],
                "check_stderr_sha256": hashlib.sha256(p.stderr).hexdigest(),
                "run_rc": pr.returncode, "run_codes": list(run_codes),
                "run_stderr_sha256": hashlib.sha256(pr.stderr).hexdigest(),
                "emit_rc": pe.returncode, "emit_codes": list(emit_codes),
                "emit_stderr_sha256": hashlib.sha256(pe.stderr).hexdigest(),
            })
        else:
            rejected += 1
            check_codes = require_diag(
                f"{tag} check", p, case["expected_code"])
            if case["expect"] == "accept":
                fail(f"{tag}: positive control was rejected",
                     p.stderr[:2000])
            pr = invoke(exe, ["run", str(path)], env, f"{tag} run")
            run_codes = require_diag(f"{tag} run", pr,
                                     case["expected_code"])
            checks += 1
            pe = invoke(exe, ["emit-llvm", str(path)], env,
                        f"{tag} emit-llvm")
            emit_codes = require_diag(f"{tag} emit-llvm", pe,
                                      case["expected_code"])
            checks += 1
            case_reports.append({
                "id": cid, "kind": case["kind"], "ext": case["ext"],
                "accepted": False,
                "check_rc": p.returncode, "check_codes": list(check_codes),
                "check_stderr_sha256": hashlib.sha256(p.stderr).hexdigest(),
                "run_rc": pr.returncode, "run_codes": list(run_codes),
                "run_stderr_sha256": hashlib.sha256(pr.stderr).hexdigest(),
                "emit_rc": pe.returncode, "emit_codes": list(emit_codes),
                "emit_stderr_sha256": hashlib.sha256(pe.stderr).hexdigest(),
            })
    if report_out is not None:
        report_out["cases"] = case_reports
    return {"accepted": accepted, "rejected": rejected, "checks": checks,
            "cases": case_reports}


def compare_rounds(release_cases, san_cases):
    if len(release_cases) != len(san_cases):
        fail("round case count mismatch",
             f"release={len(release_cases)} san={len(san_cases)}")
    for rcase, scase in zip(release_cases, san_cases):
        if rcase["id"] != scase["id"]:
            fail("round case ordering mismatch",
                 f"{rcase['id']} != {scase['id']}")
        for key in ("accepted", "check_rc", "check_codes",
                    "check_stderr_sha256", "run_rc", "run_codes",
                    "run_stderr_sha256", "emit_rc", "emit_codes",
                    "emit_stderr_sha256"):
            if rcase[key] != scase[key]:
                fail("release/sanitized diagnostic mismatch",
                     f"case={rcase['id']} field={key}",
                     f"release={rcase[key]!r} san={scase[key]!r}")


def main():
    started = time.monotonic()
    if not ANLANG.is_file():
        raise SystemExit(f"anlangc missing: {ANLANG}; run make first")
    if not ANLANG_SAN.is_file():
        raise SystemExit(
            f"sanitized anlangc missing: {ANLANG_SAN}; "
            "run make SANITIZE=1 build-san/anlangc")
    seed = parse_env_int("FUZZ_SEED", DEFAULT_SEED)
    iters = parse_env_int("FUZZ_ITERS", DEFAULT_ITERS)
    extra_dir = os.environ.get("IR_FUZZ_EXTRA_DIR") or None
    cases = build_corpus(seed, iters, extra_dir)
    digest = corpus_digest(seed, iters, cases)
    positive = sum(1 for c in cases if c["kind"] == "positive")
    negative = sum(1 for c in cases if c["kind"] == "negative")
    boundary = sum(1 for c in cases if c["kind"] == "boundary")
    mutation = sum(1 for c in cases if c["kind"] == "mutation")
    injected = sum(1 for c in cases if c["kind"] == "injected")

    print(f"ir fuzz stats: corpus={len(cases)} positive={positive} "
          f"negative={negative} boundary={boundary} mutation={mutation} "
          f"injected={injected} seed=0x{seed:x} iters={iters} "
          f"corpus_sha256={digest}")

    tmp = Path(tempfile.mkdtemp(prefix="anlirfuzz-"))
    try:
        corpus_dir = tmp / "corpus"
        corpus_dir.mkdir()
        for case in cases:
            (corpus_dir / (case["id"] + case["ext"])).write_bytes(case["data"])

        report = {
            "seed": seed,
            "iters": iters,
            "corpus_cases": len(cases),
            "corpus_sha256": digest,
            "rounds": {},
        }
        r0 = time.monotonic()
        release_meta = {"cases": None}
        release = run_round(ANLANG, cases, corpus_dir, dict(os.environ),
                            "release", release_meta)
        release["elapsed"] = round(time.monotonic() - r0, 3)
        report["rounds"]["release"] = {
            "accepted": release["accepted"],
            "rejected": release["rejected"],
            "checks": release["checks"],
            "elapsed": release["elapsed"],
            "cases": release_meta["cases"],
        }
        print(f"ir fuzz round release ok: corpus={len(cases)} "
              f"accepted={release['accepted']} rejected={release['rejected']} "
              f"checks={release['checks']} elapsed={release['elapsed']:.3f}s")

        r1 = time.monotonic()
        san_meta = {"cases": None}
        san = run_round(ANLANG_SAN, cases, corpus_dir, SAN_ENV,
                        "san", san_meta)
        san["elapsed"] = round(time.monotonic() - r1, 3)
        report["rounds"]["san"] = {
            "accepted": san["accepted"],
            "rejected": san["rejected"],
            "checks": san["checks"],
            "elapsed": san["elapsed"],
            "cases": san_meta["cases"],
        }
        compare_rounds(release_meta["cases"], san_meta["cases"])
        print(f"ir fuzz round san ok: corpus={len(cases)} "
              f"accepted={san['accepted']} rejected={san['rejected']} "
              f"checks={san['checks']} elapsed={san['elapsed']:.3f}s "
              "sanitizer=address+undefined")

        elapsed = time.monotonic() - started
        report["elapsed"] = round(elapsed, 3)
        report["ok"] = True
        report_path = os.environ.get("IR_FUZZ_REPORT")
        if report_path:
            Path(report_path).write_text(
                json.dumps(report, indent=2, sort_keys=True) + "\n")
        print(f"ir fuzz ok: corpus={len(cases)} "
              f"accepted={release['accepted']}/{san['accepted']} "
              f"rejected={release['rejected']}/{san['rejected']} "
              f"checks={release['checks'] + san['checks']} rounds=2 "
              f"seed=0x{seed:x} iters={iters} corpus_sha256={digest} "
              f"sanitizer=address+undefined elapsed={elapsed:.3f}s")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
