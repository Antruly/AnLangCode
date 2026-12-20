#!/usr/bin/env python3
"""Deterministic parser/checker/validator mutation smoke fuzzing."""
import random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
rng = random.Random(20261219)
seeds = [
    (ROOT / "tests/cases/smoke.anlir").read_text(),
    (ROOT / "tests/bench/startup.anl").read_text(),
    '''(anl 1 (module fuzz.seed)
      (fn main (params) (ret u32) (effects io)
        (let x (const u32 1))
        (if (eq x (const u32 1)) (do (println x)) (do))
        (return (const u32 0))))
''',
]
tokens = ["(", ")", "()", "let", "%9999", "$missing", "u32", "i64", "string",
          "result", "match", "abort", "unsafe", "store", "drop", "return",
          "(const u32 999999999999999999999)", "#|", "|#", "\"unterminated"]
def mutate(src: str) -> str:
    mode = rng.randrange(4)
    if mode == 0:
        i = rng.randrange(len(src) + 1)
        return src[:i] + rng.choice(tokens) + src[i:]
    if mode == 1 and src:
        i = rng.randrange(len(src))
        j = min(len(src), i + rng.randrange(1, 12))
        return src[:i] + src[j:]
    if mode == 2 and src:
        i = rng.randrange(len(src))
        return src[:i] + rng.choice(tokens) + src[i + 1:]
    return src[: rng.randrange(len(src) + 1)]
tmp = Path(tempfile.mkdtemp(prefix="anlfuzz-"))
count = 0
with tempfile.TemporaryDirectory(prefix="anlfuzz-") as td:
    for i in range(160):
        src = mutate(rng.choice(seeds))
        p = Path(td) / f"f{i}.anl"
        p.write_text(src)
        try:
            r = subprocess.run([str(ANLANG), "check", str(p)], cwd=str(ROOT),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=3)
        except subprocess.TimeoutExpired:
            print("fuzz timeout on case", i); sys.exit(1)
        if r.returncode not in (0, 1):
            print("fuzz crash/abnormal exit", i, r.returncode)
            print(r.stderr.decode("utf-8", "replace")[:500]); sys.exit(1)
        count += 1
print(f"fuzz smoke ok: {count} mutated inputs")
