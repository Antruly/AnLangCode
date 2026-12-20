#!/usr/bin/env python3
"""Verify std.map conditional write helpers against a Python reference."""
import os, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
MASK = 0xFFFFFFFF
stmts = []
expected = []


def emit_bool(expr, val):
    stmts.append(f"    (call println_bool {expr})")
    expected.append("true" if val else "false")


def emit_u32(expr, val):
    stmts.append(f"    (call println_u32 {expr})")
    expected.append(str(val & MASK))


def emit_u64(expr, val):
    stmts.append(f"    (call println_u64 {expr})")
    expected.append(str(val))


def call_u32(name, args):
    return "(call " + name + " " + " ".join(args) + ")"


def ref_set_if_absent(d, k, fb):
    if k in d:
        return False
    d[k] = fb & MASK
    return True


def ref_get_or_insert(d, k, fb):
    if k in d:
        return d[k]
    d[k] = fb & MASK
    return d[k]


def ref_increment(d, k, delta):
    if k in d:
        d[k] = (d[k] + delta) & MASK
    else:
        d[k] = delta & MASK
    return True


def ref_remove(d, k):
    if k in d:
        del d[k]
        return True
    return False


def emit_op(h, d, op, k, val, checks=None):
    if op == "set_if_absent":
        ret = ref_set_if_absent(d, k, val)
        if checks is not None:
            assert ret is checks
        emit_bool(call_u32("set_if_absent", [h, f"(const u32 {k})", f"(const u32 {val})"]), ret)
    elif op == "get_or_insert":
        ret = ref_get_or_insert(d, k, val)
        if checks is not None:
            assert ret == checks
        emit_u32(call_u32("get_or_insert", [h, f"(const u32 {k})", f"(const u32 {val})"]), ret)
    elif op == "increment":
        ret = ref_increment(d, k, val)
        if checks is not None:
            assert ret is checks
        emit_bool(call_u32("increment", [h, f"(const u32 {k})", f"(const u32 {val})"]), ret)
    elif op == "remove":
        ret = ref_remove(d, k)
        if checks is not None:
            assert ret is checks
        emit_bool(call_u32("remove", [h, f"(const u32 {k})"]), ret)
    else:
        raise AssertionError(op)


def em_get(h, d, k, fallback=0):
    emit_u32(call_u32("get_or", [h, f"(const u32 {k})", f"(const u32 {fallback})"]),
             d.get(k, fallback))


def em_len(h, d):
    emit_u64(f"(call len {h})", len(d))


# Fixed scenario from the task table.
global_stmts = []
global_expected = []
stmts.append("    (let m (call new (const u64 2)))")
d = {}
emit_op("m", d, "set_if_absent", 5, 50, checks=True)
em_len("m", d)
em_get("m", d, 5)
assert len(d) == 1 and d[5] == 50
emit_op("m", d, "set_if_absent", 5, 99, checks=False)
em_get("m", d, 5)
em_len("m", d)
assert d[5] == 50
emit_op("m", d, "get_or_insert", 7, 70, checks=70)
em_len("m", d)
em_get("m", d, 7)
assert len(d) == 2 and d[7] == 70
emit_op("m", d, "get_or_insert", 7, 999, checks=70)
em_len("m", d)
emit_op("m", d, "increment", 9, 3, checks=True)
em_get("m", d, 9)
em_len("m", d)
assert len(d) == 3 and d[9] == 3
emit_op("m", d, "increment", 9, 4, checks=True)
em_get("m", d, 9)
assert d[9] == 7
emit_op("m", d, "increment", 9, 0, checks=True)
em_get("m", d, 9)
assert d[9] == 7
emit_op("m", d, "increment", 11, 4294967295, checks=True)
em_get("m", d, 11)
assert d[11] == 4294967295
emit_op("m", d, "increment", 11, 2, checks=True)
em_get("m", d, 11)
assert d[11] == 1
emit_op("m", d, "set_if_absent", 5, 1, checks=False)
emit_op("m", d, "increment", 5, 4294967295, checks=True)
em_get("m", d, 5)
assert d[5] == 49
emit_op("m", d, "remove", 7, 0, checks=True)
em_len("m", d)
before = len(d)
emit_op("m", d, "get_or_insert", 7, 77, checks=77)
em_len("m", d)
assert len(d) == before + 1
stmts.append("    (call free m)")
global_stmts.extend(stmts)
global_expected.extend(expected)
stmts.clear()
expected.clear()

# Fixed-seed randomized operation sequence, split across functions so the
# backend SSA temporary table stays bounded.
rng = random.Random(20261220)
rd = {}
ops = ["set_if_absent", "get_or_insert", "increment", "remove"]
part_defs = []
part_names = []
for chunk in range(10):
    name = f"rand_part_{chunk}"
    part_names.append(name)
    for _ in range(30):
        op = ops[rng.randrange(4)]
        k = rng.randrange(64)
        val = rng.randrange(0, 1 << 32)
        emit_op("h", rd, op, k, val)
        em_len("h", rd)
        for sk in rng.sample(range(64), 4):
            em_get("h", rd, sk)
    part_defs.append(
        f"  (fn {name}\n"
        f"    (params (h i64)) (ret u32) (effects io alloc)\n"
        + "\n".join(stmts) + "\n"
        f"    (return (const u32 0)))\n")
    global_expected.extend(expected)
    stmts.clear()
    expected.clear()

main_call_lines = ["    (let r (call new (const u64 2)))"]
main_call_lines += [f"    (let p{i} (call {n} r))" for i, n in enumerate(part_names)]
main_call_lines.append("    (call free r)")

src_text = f'''(anl 1 (module maphelperstest)
  (import "{ROOT}/lib/std/map.anl" (only new set get_or contains remove len clear free keys values merge_into set_if_absent get_or_insert increment))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_u32 println_bool))
{"".join(part_defs)}  (fn main (params) (ret u32) (effects io alloc)
{chr(10).join(global_stmts)}
{chr(10).join(main_call_lines)}
    (return (const u32 0))))
'''
tmp = Path(tempfile.mkdtemp(prefix="anlmaphelpers-"))
src = tmp / "map_helpers.anl"
src.write_text(src_text)
expected_out = ("\n".join(global_expected) + "\n").encode()
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected_out + b"0\n":
    out = expected_out
exe = tmp / "map_helpers"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
env = dict(os.environ)
libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                            "/usr/lib/x86_64-linux-gnu/libasan.so.6"] if Path(p).exists()), None)
if libasan:
    env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
if rn.returncode != 0 or out != expected_out or rn.stdout != expected_out:
    print("interp:", out); print("native:", rn.stdout); print(rn.stderr.decode()); sys.exit(1)
print("map helpers smoke ok")
