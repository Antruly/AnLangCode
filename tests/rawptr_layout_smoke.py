#!/usr/bin/env python3
"""Verify raw pointer type syntax, repr(C) layout and layout intrinsics."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

tmp = Path(tempfile.mkdtemp(prefix="anlrawptr-"))

TYPE_DECLS = """
  (type struct header (repr c)
    (field magic u32)
    (field length u32)
    (field next (rawptr-mut header)))
  (type struct packed_pair (repr c packed)
    (field tag u8)
    (field value u32))
  (type struct inner (repr c)
    (field a u8)
    (field b u64))
  (type struct outer (repr c)
    (field x u8)
    (field in inner))
"""


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)


def probe(expr, expected):
    src = tmp / "probe.anl"
    src.write_text(
        "(anl 1\n  (module example.rawptr_layout_probe)\n" + TYPE_DECLS +
        "\n  (fn main (params) (ret u64) (effects)\n"
        f"    (return {expr})))\n"
    )
    r = run([str(ANLANG), "run", str(src)])
    if r.returncode != 0 or r.stderr:
        fail(f"probe {expr}: run failed",
             "stdout: " + repr(r.stdout), "stderr: " + repr(r.stderr))
    text = r.stdout.decode("utf-8", "replace").strip()
    if text != str(expected):
        fail(f"probe {expr}: expected {expected}, got {text!r}")


# x86-64 System V layout assertions.
probe("(sizeof header)", 16)
probe("(alignof header)", 8)
probe("(offsetof header magic)", 0)
probe("(offsetof header length)", 4)
probe("(offsetof header next)", 8)
probe("(sizeof packed_pair)", 5)
probe("(alignof packed_pair)", 1)
probe("(offsetof packed_pair value)", 1)
probe("(sizeof inner)", 16)
probe("(alignof inner)", 8)
probe("(offsetof inner b)", 8)
probe("(sizeof outer)", 24)
probe("(alignof outer)", 8)
probe("(offsetof outer in)", 8)
probe("(sizeof (array u32 3))", 12)
probe("(alignof (array u32 3))", 4)
probe("(sizeof (rawptr u8))", 8)
probe("(alignof (rawptr u8))", 8)

fixture = ROOT / "tests/cases/rawptr_layout.anl"
lower = run([str(ANLANG), "lower", str(fixture)])
if lower.returncode != 0:
    fail("lower failed", lower.stderr)
lowtext = lower.stdout.decode("utf-8", "replace")
for needle in ["(repr c)", "(repr c packed)", "(ptr-mut header)",
               "(ptr u8)", "(const u64 16)", "(const u64 5)",
               "(const u64 1)"]:
    if needle not in lowtext:
        fail(f"lower output missing {needle!r}", lowtext)
for banned in ["(rawptr", "(sizeof ", "(alignof ", "(offsetof "]:
    if banned in lowtext:
        fail(f"lower output still contains {banned!r}", lowtext)

ri = run([str(ANLANG), "run", str(fixture)])
rn = run([str(ANLANG), "native-run", str(fixture)])
if ri.returncode != 0 or ri.stderr:
    fail("fixture interpreter run failed",
         "rc: " + str(ri.returncode), "stderr: " + ri.stderr.decode("utf-8", "replace"))
if rn.returncode != 0 or rn.stderr:
    fail("fixture native-run failed",
         "rc: " + str(rn.returncode), "stderr: " + rn.stderr.decode("utf-8", "replace"))
# The interpreter prints the program return value (0) on stdout; the native
# executable exposes it as its exit status. Compare the program stdout after
# removing that diagnostic return-value line.
interp_program_stdout = ri.stdout
if interp_program_stdout in (b"0\n", b"0"):
    interp_program_stdout = b""
if interp_program_stdout != rn.stdout:
    fail("fixture stdout mismatch across backends",
         "interp: " + repr(ri.stdout), "native: " + repr(rn.stdout))

# Import expansion must rewrite rawptr types and preserve repr markers.
impl = tmp / "types.anl"
impl.write_text("""(anl 1
  (module example.rawptr_layout_import_types)
  (type struct header (repr c)
    (field magic u32)
    (field next (rawptr-mut header)))
  (type struct packed_pair (repr c packed)
    (field tag u8)
    (field value u32))
  (fn dummy (params) (ret unit) (effects)))
""")
user = tmp / "importer.anl"
user.write_text("""(anl 1
  (module example.rawptr_layout_importer)
  (import "types.anl" (only header packed_pair))
  (fn main
    (params)
    (ret u32)
    (effects)
    (let total (add (add (sizeof header) (offsetof header next))
                    (sizeof packed_pair)))
    (return (if (eq total (const u64 29)) (const u32 0) (const u32 1)))))
""")
r = run([str(ANLANG), "run", str(user)])
if r.returncode != 0 or r.stderr or r.stdout.strip() != b"0":
    fail("import expansion failed",
         "rc: " + str(r.returncode), "stdout: " + repr(r.stdout),
         "stderr: " + repr(r.stderr))

negative = [
    ("tests/cases/rawptr_layout_bad_safe_sig.anl", "E_TYPE_INVALID"),
    ("tests/cases/rawptr_layout_bad_safe_ret.anl", "E_TYPE_INVALID"),
    ("tests/cases/rawptr_layout_bad_plain_field.anl", "E_TYPE_INVALID"),
    ("tests/cases/rawptr_layout_bad_target_string.anl", "E_TYPE_INVALID"),
    ("tests/cases/rawptr_layout_bad_sizeof_plain.anl", "E_TYPE_INVALID"),
    ("tests/cases/rawptr_layout_bad_offsetof_field.anl", "E_UNKNOWN_NAME"),
    ("tests/cases/rawptr_layout_bad_repr_enum.anl", "E_TYPE_INVALID"),
    ("tests/cases/rawptr_layout_bad_repr_packed_extra.anl", "E_TYPE_INVALID"),
    ("tests/cases/rawptr_layout_bad_repr_unknown.anl", "E_TYPE_INVALID"),
    ("tests/cases/rawptr_layout_bad_ptr_const.anlir", "E_TYPE_INVALID"),
]
for rel, code in negative:
    r = run([str(ANLANG), "check", str(ROOT / rel)])
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or code not in combined:
        fail(f"{rel}: expected nonzero check with {code}",
             "rc: " + str(r.returncode), "combined: " + combined)

print("rawptr layout smoke ok")
