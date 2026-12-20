#!/usr/bin/env python3
"""Negative safety checks: validator/checker must reject unsafe/invalid inputs."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
cases = {
"uninitialized_read": "(anlir 1 (module t.a) (functions (fn f (params) (ret unit) (effects) (locals (x u32)) (blocks (block @entry (let %0 (copy $x)) (return))))))",
"missing_alloc_effect": "(anlir 1 (module t.b) (functions (fn f (params) (ret unit) (effects) (blocks (block @entry (let %0 (const u32 1)) (let %1 (own.new %0)) (drop %1) (return))))))",
"missing_abort_effect": "(anlir 1 (module t.c) (functions (fn f (params) (ret unit) (effects) (blocks (block @entry (abort))))))",
"unconsumed_owned": "(anlir 1 (module t.d) (functions (fn f (params) (ret unit) (effects alloc) (locals (x (own u32))) (blocks (block @entry (let %0 (const u32 1)) (let %1 (own.new %0)) (store $x %1) (return))))))",
"double_borrow_mut": "(anlir 1 (module t.e) (functions (fn f (params (x u32)) (ret unit) (effects) (blocks (block @entry (let %0 (borrow.mut !a frame $x)) (let %1 (borrow.mut !b frame $x)) (loan.end !b) (loan.end !a) (return))))))",
"use_after_loan_end": "(anlir 1 (module t.f) (functions (fn f (params (x u32)) (ret unit) (effects) (blocks (block @entry (let %0 (borrow.shared !a frame $x)) (loan.end !a) (let %1 (copy (deref %0))) (return))))))",
}
with tempfile.TemporaryDirectory(prefix="anlsafety-") as td:
    for name, src in cases.items():
        p = Path(td) / (name + ".anlir")
        p.write_text(src + "\n")
        r = subprocess.run([str(ANLANG), "check", str(p)], cwd=str(ROOT),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode == 0:
            print("expected rejection:", name); sys.exit(1)
print(f"safety smoke ok: {len(cases)} invalid cases rejected")
