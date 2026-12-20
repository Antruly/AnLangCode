#!/usr/bin/env python3
"""Verify std.vec index_of / last_or / remove_first on interpreter and native backends."""
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

# Task table rows: (initial vector, op, arg, expected return, expected vector).
FIXED_ROWS = [
    ([], "index_of", 5, 0, []),
    ([], "last_or", 7, 7, []),
    ([], "remove_first", 1, False, []),
    ([10, 20, 30], "index_of", 20, 1, [10, 20, 30]),
    ([10, 20, 30], "index_of", 99, 3, [10, 20, 30]),
    ([10, 20, 30], "last_or", 7, 30, [10, 20, 30]),
    ([5, 6, 5, 7], "index_of", 5, 0, [5, 6, 5, 7]),
    ([5, 6, 5, 7], "remove_first", 5, True, [6, 5, 7]),
    ([6, 5, 7], "index_of", 5, 1, [6, 5, 7]),
    ([6, 5, 7], "remove_first", 5, True, [6, 7]),
    ([6, 7], "remove_first", 5, False, [6, 7]),
    ([42], "last_or", 7, 42, [42]),
    ([42], "remove_first", 42, True, []),
    # Continuation of the previous row: the vector is now empty.
    ([], "remove_first", 42, False, []),
]


def ref_index_of(arr, val):
    return arr.index(val) if val in arr else len(arr)


def ref_last_or(arr, fallback):
    return arr[-1] if arr else fallback


def ref_remove_first(arr, val):
    if val in arr:
        idx = arr.index(val)
        arr.pop(idx)
        return True
    return False


def ref_apply(arr, op, arg):
    if op == "index_of":
        return ref_index_of(arr, arg)
    if op == "last_or":
        return ref_last_or(arr, arg)
    if op == "remove_first":
        return ref_remove_first(arr, arg)
    if op == "push":
        arr.append(arg)
        return True
    raise ValueError(op)


def ret_printer(op):
    if op == "index_of":
        return "println_u64"
    if op == "last_or":
        return "println_u32"
    return "println_bool"


def ret_text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def imports(line):
    return (
        f'  (import "{ROOT}/lib/std/vec.anl" '
        f"(only new push len get_or free index_of last_or remove_first))\n"
        f'  (import "{ROOT}/lib/std/io.anl" '
        f"(only println_bool println_u32 println_u64))\n"
    )


def header(module_name):
    return (
        f"(anl 1 (module {module_name})\n"
        + imports("")
        + "  (fn snap (params (h i64)) (ret unit) (effects io alloc)\n"
        "    (let n (call len h))\n"
        "    (call println_u64 n)\n"
        "    (for i (const u64 0) n (do\n"
        "      (call println_u32 (call get_or h i (const u32 0)))))\n"
        "    (return (const unit)))\n"
    )


def build_fixed_source():
    lines = [header("vecremovefixed")]
    expected = []
    for uid, (vec, op, arg, want, want_vec) in enumerate(FIXED_ROWS):
        # Validate the hardcoded table against the independent Python reference.
        arr = list(vec)
        got = ref_apply(arr, op, arg)
        if got != want or arr != want_vec:
            raise SystemExit(
                f"fixed table mismatch row {uid}: got {got} {arr}, want {want} {want_vec}"
            )

        lines.append(f"  (fn case{uid} (params) (ret unit) (effects io alloc)")
        lines.append(f"    (let h (call new (const u64 {max(1, len(vec))})))")
        for j, value in enumerate(vec):
            p = f"v{uid}p{j}"
            lines.append(f"    (let {p} (call push h (const u32 {value})))")
            lines.append(f"    (drop {p})")
        lines.append(
            f"    (call {ret_printer(op)} (call {op} h (const u32 {arg})))"
        )
        lines.append("    (call snap h)")
        lines.append("    (call free h)")
        lines.append("    (return (const unit)))")

        expected.append(ret_text(want))
        expected.append(str(len(want_vec)))
        expected.extend(str(value) for value in want_vec)

    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for uid in range(len(FIXED_ROWS)):
        lines.append(f"    (call case{uid})")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", ("\n".join(expected) + "\n").encode()


def build_random_source():
    rng = random.Random(20261220)
    n = rng.randint(0, 20)
    arr = [rng.randint(0, 9) for _ in range(n)]
    initial = list(arr)
    ops = ["index_of", "last_or", "remove_first", "push"]

    lines = [header("vecremoverandom")]
    expected = [str(len(arr))]
    expected.extend(str(v) for v in arr)

    groups = [initial[i : i + 24] for i in range(0, len(initial), 24)]
    for b, group in enumerate(groups):
        lines.append(
            f"  (fn init{b} (params (h i64)) (ret unit) (effects alloc)"
        )
        for j, value in enumerate(group):
            p = f"init{b}p{j}"
            lines.append(f"    (let {p} (call push h (const u32 {value})))")
            lines.append(f"    (drop {p})")
        lines.append("    (return (const unit)))")

    step_bodies = []
    for step in range(200):
        op = rng.choice(ops)
        arg = rng.randint(0, 9)
        got = ref_apply(arr, op, arg)

        step_bodies.append(
            f"    (call {ret_printer(op)} (call {op} h (const u32 {arg})))\n"
            "    (call snap h)"
        )

        expected.append(ret_text(got))
        expected.append(str(len(arr)))
        expected.extend(str(v) for v in arr)

    # Keep the module's function count small by grouping operations per function.
    body_groups = [step_bodies[i : i + 10] for i in range(0, len(step_bodies), 10)]
    for g, body in enumerate(body_groups):
        lines.append(
            f"  (fn ops{g} (params (h i64)) (ret unit) (effects io alloc)"
        )
        lines.extend(body)
        lines.append("    (return (const unit)))")

    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    lines.append(f"    (let h (call new (const u64 {max(4, len(initial) + 32)})))")
    for b in range(len(groups)):
        lines.append(f"    (call init{b} h)")
    lines.append("    (call snap h)")
    for g in range(len(body_groups)):
        lines.append(f"    (call ops{g} h)")
    lines.append("    (call free h)")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", ("\n".join(expected) + "\n").encode()


def run_program(src, expected, tmp, name, env):
    exe = tmp / name
    ri = subprocess.run(
        [str(ANLANG), "run", str(src)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
    )
    rb = subprocess.run(
        [str(ANLANG), "build", str(src), "-o", str(exe)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
    )
    if ri.returncode != 0 or rb.returncode != 0:
        print(f"{name} compile/run failure")
        print("interp stderr:", ri.stderr.decode(errors="replace"))
        print("build stderr:", rb.stderr.decode(errors="replace"))
        sys.exit(1)

    interp_raw = ri.stdout
    if interp_raw == expected + b"0\n":
        interp_out = expected
    else:
        interp_out = interp_raw

    rn = subprocess.run(
        [str(exe)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        timeout=120,
    )
    native_err = rn.stderr.decode(errors="replace")
    if (
        rn.returncode != 0
        or interp_out != expected
        or rn.stdout != expected
        or "LeakSanitizer" in native_err
        or "AddressSanitizer" in native_err
    ):
        print(f"{name} mismatch")
        print("return codes:", ri.returncode, rb.returncode, rn.returncode)
        print("interp stderr:", ri.stderr.decode(errors="replace"))
        print("native stderr:", native_err)
        ie = expected.decode().splitlines()
        io_ = interp_out.decode().splitlines()
        no = rn.stdout.decode().splitlines()
        for n, (a, b) in enumerate(zip(ie, io_)):
            if a != b:
                print(f"interp line {n + 1}: expected {a!r} got {b!r}")
                break
        for n, (a, b) in enumerate(zip(ie, no)):
            if a != b:
                print(f"native line {n + 1}: expected {a!r} got {b!r}")
                break
        if len(io_) != len(ie):
            print(f"interp lines: expected {len(ie)} got {len(io_)}")
        if len(no) != len(ie):
            print(f"native lines: expected {len(ie)} got {len(no)}")
        sys.exit(1)

    if interp_out != rn.stdout:
        print(f"{name}: interpreter and native stdout differ")
        sys.exit(1)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="vec-remove-"))
    env = dict(os.environ)
    libasan = next(
        (
            p
            for p in [
                "/usr/lib/x86_64-linux-gnu/libasan.so.8",
                "/usr/lib/x86_64-linux-gnu/libasan.so.6",
            ]
            if Path(p).exists()
        ),
        None,
    )
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"

    fixed_src, fixed_exp = build_fixed_source()
    fixed_path = tmp / "vec_remove_fixed.anl"
    fixed_path.write_text(fixed_src)
    run_program(fixed_path, fixed_exp, tmp, "vec_remove_fixed", env)

    rand_src, rand_exp = build_random_source()
    rand_path = tmp / "vec_remove_random.anl"
    rand_path.write_text(rand_src)
    run_program(rand_path, rand_exp, tmp, "vec_remove_random", env)

    print("vec remove smoke ok")


if __name__ == "__main__":
    main()
