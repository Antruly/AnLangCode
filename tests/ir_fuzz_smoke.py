#!/usr/bin/env python3
"""Fixed-seed Core IR and surface .anl mutation fuzz gate.

The gate parses (check), validates, interprets (run) and lowers (emit-llvm)
a deterministic corpus built from .anl and .anlir seeds, including fixed
own/shared/region/reborrow/check.cond seeds and structured ownership
mutations.  Every input must terminate within a fixed budget; rejected
inputs must produce a stable diagnostic code (never a signal, internal error
or sanitizer report).  Every accepted input (fixed control or mutation) is
also lowered to LLVM IR, scanned for banned alias/tbaa/freeze/assume tokens,
compiled with clang -O2 -x ir, and executed to compare normalized stdout and
diagnostics with the reference interpreter.  The whole corpus runs on both
the release compiler and the ASan+UBSan compiler build.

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

POS_OWN = rb"""(anlir 1 (module fuzz.own)
  (types (type struct pair (field left u32) (field right u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (locals (p pair))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (const u32 9))
          (let %2 (make.struct pair (field left %0) (field right %1)))
          (let %3 (own.new %2))
          (let %4 (borrow.shared !a frame (field (deref %3) left)))
          (let %5 (copy (deref %4)))
          (print %5)
          (print " ")
          (loan.end !a)
          (let %6 (own.take %3))
          (store $p %6)
          (let %7 (copy (field $p right)))
          (print %7)
          (print "\n")
          (drop $p)
          (let %8 (const i32 0))
          (return %8))))))
"""

POS_SHARED = rb"""(anlir 1 (module fuzz.shared)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (let %1 (own.new %0))
          (let %2 (const u32 7))
          (let %3 (make.struct box (field h %1) (field n %2)))
          (let %4 (shared.new %3))
          (let %5 (shared.clone %4))
          (let %6 (shared.clone %5))
          (let %7 (shared.clone %6))
          (let %8 (shared.borrow !a frame %7))
          (let %9 (copy (field (deref %8) n)))
          (print %9)
          (loan.end !a)
          (shared.drop %4)
          (shared.drop %5)
          (let %10 (shared.borrow !b frame %6))
          (let %11 (copy (field (deref %10) n)))
          (print " ")
          (print %11)
          (print "\n")
          (loan.end !b)
          (shared.drop %6)
          (shared.drop %7)
          (let %12 (const i32 0))
          (return %12))))))
"""

POS_REGION = rb"""(anlir 1 (module fuzz.region)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u32 3))
          (let %1 (own.new %0))
          (let %2 (const u32 4))
          (let %3 (make.struct box (field h %1) (field n %2)))
          (let %4 (region.open d0))
          (let %5 (region.alloc d0 %3))
          (let %6 (borrow.shared !a d0 (field (deref %5) n)))
          (let %7 (copy (deref %6)))
          (print %7)
          (loan.end !a)
          (let %8 (const u32 9))
          (let %9 (region.alloc d0 %8))
          (let %10 (borrow.shared !b d0 (deref %9)))
          (let %11 (copy (deref %10)))
          (print " ")
          (print %11)
          (loan.end !b)
          (region.close %4)
          (let %12 (region.open d1))
          (let %13 (const u32 11))
          (let %14 (region.alloc d1 %13))
          (let %15 (borrow.shared !c d1 (deref %14)))
          (let %16 (copy (deref %15)))
          (print " ")
          (print %16)
          (loan.end !c)
          (region.close %12)
          (print "\n")
          (let %17 (const i32 0))
          (return %17))))))
"""

POS_REBORROW = rb"""(anlir 1 (module fuzz.reborrow)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects io)
      (locals (x u32))
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (store $x %0)
          (let %1 (borrow.mut !a frame $x))
          (let %2 (reborrow.mut !b frame %1))
          (let %3 (const u32 9))
          (store (deref %2) %3)
          (loan.end !b)
          (loan.end !a)
          (let %4 (borrow.shared !c frame $x))
          (let %5 (reborrow.shared !d frame %4))
          (let %6 (copy (deref %5)))
          (print %6)
          (print "\n")
          (loan.end !d)
          (loan.end !c)
          (let %7 (const i32 0))
          (return %7))))))
"""

POS_CHECK_COND = rb"""(anlir 1 (module fuzz.check_cond)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io abort)
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (let %1 (own.new %0))
          (let %2 (const bool true))
          (check.cond %2)
          (let %3 (own.take %1))
          (print %3)
          (print "\n")
          (let %4 (const i32 0))
          (return %4))))))
"""

# Triggers the vec helper blob (k_anl_vec / header loads), which currently
# emits !tbaa !900004..!900013 attachments.  This fixed control exists to
# expose that divergence from the LLVM_BACKEND.md alias policy; see the IR
# policy gate below.
POS_VEC_HELPER = rb"""(anlir 1 (module fuzz.vec_helper)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u64 4))
          (let %1 (vec.new_u32 %0))
          (let %2 (const u32 7))
          (let %3 (vec.push_u32 %1 %2))
          (let %4 (vec.len_u32 %1))
          (print %4)
          (print "\n")
          (vec.free_u32 %1)
          (let %5 (const u32 0))
          (return %5))))))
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
    b"(borrow.mut !a frame $x)", b"(loan.end !a)", b"(region.open d0)",
    b"(region.close %2)", b"(check.cond %2)", b"(own.new %0)",
    b"(shared.clone %0)", b"(reborrow.shared !b frame %1)",
]

BANNED_IR = ("noalias", "nonnull", "dereferenceable", "!tbaa", "!noalias",
             "getelementptr inbounds i8", "llvm.assume", "freeze")
OWN_OP_RE = re.compile(
    rb"\((?:own\.|shared\.|region\.|borrow\.|reborrow\.|loan\.end|check\.cond)")
OWN_SWAPS = (
    (b"borrow.shared", b"borrow.mut"),
    (b"borrow.mut", b"borrow.shared"),
    (b"reborrow.shared", b"reborrow.mut"),
    (b"reborrow.mut", b"reborrow.shared"),
    (b"own.new", b"own.take"),
    (b"shared.new", b"shared.clone"),
    (b"region.open", b"region.close"),
)
TRAP_RE = re.compile(r"^anl trap:\s+([A-Z][A-Z0-9_]+):\s+(.+)$", re.M)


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
        ("anlir", POS_OWN),
        ("anlir", POS_SHARED),
        ("anlir", POS_REGION),
        ("anlir", POS_REBORROW),
        ("anlir", POS_CHECK_COND),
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


def mutate_ownership(rng, src):
    """Structured mutation over ownership/region instruction lines."""
    lines = src.splitlines(keepends=True)
    targets = [i for i, line in enumerate(lines) if OWN_OP_RE.search(line)]
    if not targets:
        return mutate(rng, src, TOKENS_IR)
    action = rng.randrange(5)
    if action == 0:
        i = rng.choice(targets)
        line = lines[i]
        swaps = []
        for old, new in OWN_SWAPS:
            pos = line.find(old)
            if pos >= 0:
                swaps.append((pos, old, new))
        if swaps:
            pos, old, new = rng.choice(swaps)
            lines[i] = line[:pos] + new + line[pos + len(old):]
            return b"".join(lines)
    elif action == 1 and len(targets) > 1:
        del lines[rng.choice(targets)]
        return b"".join(lines)
    elif action == 2:
        i = rng.choice(targets)
        lines.insert(i + 1, lines[i])
        return b"".join(lines)
    elif action == 3:
        i = rng.choice(targets)
        line = lines[i]
        for old, new in ((b"d0", b"d1"), (b"d1", b"d0"),
                         (b"!a", b"!b"), (b"!b", b"!a"),
                         (b"!c", b"!d"), (b"!d", b"!c")):
            pos = line.find(old)
            if pos >= 0:
                lines[i] = line[:pos] + new + line[pos + len(old):]
                return b"".join(lines)
    matches = list(CONST_RE.finditer(src))
    if matches:
        m = rng.choice(matches)
        value = str(rng.randrange(0, 128)).encode()
        return src[:m.start(2)] + value + src[m.end(2):]
    return mutate(rng, src, TOKENS_IR)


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
    add("pos_own", "positive", ".anlir", POS_OWN, "accept",
        runnable=True, program_output=b"7 9\n", ret=0)
    add("pos_shared", "positive", ".anlir", POS_SHARED, "accept",
        runnable=True, program_output=b"7 7\n", ret=0)
    add("pos_region", "positive", ".anlir", POS_REGION, "accept",
        runnable=True, program_output=b"4 9 11\n", ret=0)
    add("pos_reborrow", "positive", ".anlir", POS_REBORROW, "accept",
        runnable=True, program_output=b"9\n", ret=0)
    add("pos_check_cond", "positive", ".anlir", POS_CHECK_COND, "accept",
        runnable=True, program_output=b"5\n", ret=0)
    add("pos_vec_helper", "positive", ".anlir", POS_VEC_HELPER, "accept",
        runnable=True, program_output=b"1\n", ret=0)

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
            seed_src = rng.choice(ir_seeds)
            if OWN_OP_RE.search(seed_src) and rng.randrange(2) == 0:
                data = mutate_ownership(rng, seed_src)
            else:
                data = mutate(rng, seed_src, TOKENS_IR)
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


def trap_codes(stderr):
    return tuple(m.group(1) for m in TRAP_RE.finditer(
        stderr.decode("utf-8", "replace")))


def trap_signatures(stderr):
    return tuple(f"{m.group(1)}: {m.group(2)}" for m in TRAP_RE.finditer(
        stderr.decode("utf-8", "replace")))


def normalize_interp_stdout(stdout, ret_value):
    """Drop the trailing main-return-value line the interpreter prints."""
    suffix = f"{ret_value}\n".encode()
    if stdout.endswith(suffix):
        return stdout[:-len(suffix)]
    return None


def compile_ir(ll_path, exe_path, label):
    cmd = [CLANG, "-O2", "-x", "ir", str(ll_path), "-o", str(exe_path)]
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=BUILD_TIMEOUT)
    except subprocess.TimeoutExpired:
        fail(f"{label}: clang timeout")
    if proc.returncode != 0:
        fail(f"{label}: clang IR compile failed (rc={proc.returncode})",
             proc.stderr[:2000])
    return proc


def run_native_exe(exe_path, label):
    try:
        proc = subprocess.run([str(exe_path)], cwd=str(ROOT),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=CASE_TIMEOUT)
    except subprocess.TimeoutExpired:
        fail(f"{label}: native timeout")
    if len(proc.stdout) + len(proc.stderr) > OUTPUT_CAP:
        fail(f"{label}: native output cap exceeded ({OUTPUT_CAP} bytes)")
    if proc.returncode < 0:
        fail(f"{label}: native crashed with signal {-proc.returncode}",
             proc.stderr[:2000])
    return proc


def run_round(exe, cases, corpus_dir, env, label, report_out):
    accepted = 0
    rejected = 0
    checks = 0
    case_reports = []
    policy_violations = []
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
            if pr.returncode not in (0, 1, 70):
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
            elif pr.returncode == 70 and not trap_signatures(pr.stderr):
                fail(f"{tag}: runtime trap exited 70 without canonical line",
                     pr.stderr[:2000])
            ll_path = round_dir / (cid + ".ll")
            pe = invoke(exe, ["emit-llvm", str(path), str(ll_path)], env,
                        f"{tag} emit-llvm")
            if pe.returncode != 0:
                fail(f"{tag}: emit-llvm failed on accepted input",
                     pe.stderr[:2000])
            checks += 1
            if not ll_path.is_file() or ll_path.stat().st_size == 0:
                fail(f"{tag}: emit-llvm produced no output")
            ll_bytes = ll_path.read_bytes()
            ll_text = ll_bytes.decode("utf-8", "replace")
            case_violations = [tok for tok in BANNED_IR if tok in ll_text]
            ir_policy_ok = not case_violations
            if case_violations:
                policy_violations.append({
                    "case": cid, "round": label,
                    "tokens": case_violations,
                })
            native = round_dir / (cid + ".bin")
            cproc = compile_ir(ll_path, native, tag)
            native_compile_rc = cproc.returncode
            checks += 1
            nproc = run_native_exe(native, tag)
            checks += 1
            native_output_match = False
            diagnostic_codes_consistent = False
            if pr.returncode == 0:
                norm = normalize_interp_stdout(pr.stdout, nproc.returncode)
                native_output_match = (
                    norm is not None and norm == nproc.stdout and
                    nproc.stderr == b"")
                diagnostic_codes_consistent = (
                    run_codes == () and not trap_signatures(nproc.stderr))
                if not native_output_match:
                    fail(f"{tag}: interpreter/native stdout mismatch",
                         f"interp={pr.stdout[:300]!r} normalized={norm!r} "
                         f"native={nproc.stdout[:300]!r} "
                         f"native_rc={nproc.returncode}",
                         nproc.stderr[:500])
                if not diagnostic_codes_consistent:
                    fail(f"{tag}: interpreter/native diagnostic mismatch",
                         f"run_codes={run_codes!r}",
                         nproc.stderr[:500])
                if case["runnable"]:
                    if nproc.returncode != case["ret"]:
                        fail(f"{tag}: native exit mismatch",
                             f"expected={case['ret']} got={nproc.returncode}")
                    if nproc.stdout != case["program_output"]:
                        fail(f"{tag}: native output mismatch",
                             f"expected={case['program_output']!r} "
                             f"actual={nproc.stdout!r}")
            elif pr.returncode == 70:
                nat_traps = trap_signatures(nproc.stderr)
                native_output_match = (
                    nproc.returncode == 70 and nproc.stdout == pr.stdout and
                    nat_traps == trap_signatures(pr.stderr))
                diagnostic_codes_consistent = (
                    bool(trap_codes(pr.stderr)) and
                    trap_codes(nproc.stderr) == trap_codes(pr.stderr))
                if not native_output_match or not diagnostic_codes_consistent:
                    fail(f"{tag}: interpreter/native runtime trap mismatch",
                         f"interp_rc={pr.returncode} native_rc={nproc.returncode}",
                         f"interp_err={pr.stderr[:500]!r} "
                         f"native_err={nproc.stderr[:500]!r}")
            else:
                native_output_match = nproc.stdout == pr.stdout
                diagnostic_codes_consistent = bool(run_codes) and (
                    trap_codes(pr.stderr) == trap_codes(nproc.stderr))
                if not native_output_match:
                    fail(f"{tag}: interpreter/native failure output mismatch",
                         f"interp={pr.stdout[:300]!r} "
                         f"native={nproc.stdout[:300]!r}",
                         f"interp_err={pr.stderr[:500]!r} "
                         f"native_err={nproc.stderr[:500]!r}")
            case_reports.append({
                "id": cid, "kind": case["kind"], "ext": case["ext"],
                "accepted": True,
                "check_rc": p.returncode, "check_codes": [],
                "check_stderr_sha256": hashlib.sha256(p.stderr).hexdigest(),
                "run_rc": pr.returncode, "run_codes": list(run_codes),
                "run_trap_codes": list(trap_codes(pr.stderr)),
                "run_stderr_sha256": hashlib.sha256(pr.stderr).hexdigest(),
                "emit_rc": pe.returncode, "emit_codes": [],
                "emit_stderr_sha256": hashlib.sha256(pe.stderr).hexdigest(),
                "ir_sha256": hashlib.sha256(ll_bytes).hexdigest(),
                "ir_policy_ok": ir_policy_ok,
                "ir_policy_violations": case_violations,
                "native_compile_rc": native_compile_rc,
                "native_run_rc": nproc.returncode,
                "native_output_match": native_output_match,
                "diagnostic_codes_consistent": diagnostic_codes_consistent,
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
                "ir_sha256": None,
                "ir_policy_ok": None,
                "ir_policy_violations": [],
                "native_compile_rc": None,
                "native_run_rc": None,
                "native_output_match": None,
                "diagnostic_codes_consistent": (
                    check_codes == run_codes == emit_codes),
            })
    if report_out is not None:
        report_out["cases"] = case_reports
    return {"accepted": accepted, "rejected": rejected, "checks": checks,
            "cases": case_reports, "policy_violations": policy_violations}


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
                    "emit_stderr_sha256", "ir_sha256", "ir_policy_ok",
                    "ir_policy_violations", "native_compile_rc",
                    "native_run_rc", "native_output_match",
                    "diagnostic_codes_consistent"):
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
        violations = (release["policy_violations"] +
                      san["policy_violations"])
        report["elapsed"] = round(elapsed, 3)
        report["policy_violations"] = violations
        report["ok"] = not violations
        report_path = os.environ.get("IR_FUZZ_REPORT")
        if report_path:
            Path(report_path).write_text(
                json.dumps(report, indent=2, sort_keys=True) + "\n")
        if violations:
            details = [
                f"{v['round']}/{v['case']}: {','.join(v['tokens'])}"
                for v in violations
            ]
            fail("ir fuzz IR policy violation (banned tokens in emitted IR)",
                 "root cause: internal vec/str/bytes helper blobs emit "
                 "!tbaa attachments (metadata !900004..!900013) contradicting "
                 "docs/LLVM_BACKEND.md alias policy; decision pending issue #1",
                 *details)
        print(f"ir fuzz ok: corpus={len(cases)} "
              f"accepted={release['accepted']}/{san['accepted']} "
              f"rejected={release['rejected']}/{san['rejected']} "
              f"checks={release['checks'] + san['checks']} rounds=2 "
              f"seed=0x{seed:x} iters={iters} corpus_sha256={digest} "
              f"policy_violations=0 "
              f"sanitizer=address+undefined elapsed={elapsed:.3f}s")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
