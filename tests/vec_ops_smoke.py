#!/usr/bin/env python3
"""Verify std.vec swap / extend / is_sorted on interpreter and native backends."""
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

U32_MAX = 4294967295

# Fixed table: (initial vector, op, args, expected return, expected vector).
FIXED_ROWS = [
    ([], "swap", (0, 0), False, []),
    ([7], "swap", (0, 0), True, [7]),
    ([7], "swap", (0, 1), False, [7]),
    ([1, 2, 3, 4], "swap", (0, 3), True, [4, 2, 3, 1]),
    ([4, 2, 3, 1], "swap", (1, 2), True, [4, 3, 2, 1]),
    ([4, 3, 2, 1], "swap", (2, 2), True, [4, 3, 2, 1]),
    ([4, 3, 2, 1], "swap", (4, 0), False, [4, 3, 2, 1]),
    ([], "extend", ("other", []), True, []),
    ([1, 2], "extend", ("other", [3, 4, 5]), True, [1, 2, 3, 4, 5]),
    ([9], "extend", ("other", []), True, [9]),
    ([], "extend", ("other", [8, 9]), True, [8, 9]),
    ([1, 2], "extend", ("self",), True, [1, 2, 1, 2]),
    ([], "is_sorted", (), True, []),
    ([5], "is_sorted", (), True, [5]),
    ([1, 2, 2, 3], "is_sorted", (), True, [1, 2, 2, 3]),
    ([1, 3, 2], "is_sorted", (), False, [1, 3, 2]),
    ([3, 2, 1], "is_sorted", (), False, [3, 2, 1]),
    ([0, U32_MAX], "is_sorted", (), True, [0, U32_MAX]),
    ([U32_MAX, 0], "is_sorted", (), False, [U32_MAX, 0]),
]


def ref_swap(arr, i, j):
    if i >= len(arr) or j >= len(arr):
        return False
    if i != j:
        arr[i], arr[j] = arr[j], arr[i]
    return True


def ref_extend(arr, other, same):
    src = list(arr) if same else list(other)
    arr.extend(src)
    return True


def ref_is_sorted(arr):
    return all(arr[i] <= arr[i + 1] for i in range(len(arr) - 1))


def ref_push(arr, value):
    arr.append(value)
    return True


def imports():
    return (
        f'  (import "{ROOT}/lib/std/vec.anl" '
        "(only new push len get_or free swap extend is_sorted))\n"
        f'  (import "{ROOT}/lib/std/io.anl" '
        "(only println_bool println_u32 println_u64))\n"
    )


def header(module_name):
    return (
        f"(anl 1 (module {module_name})\n"
        + imports()
        + "  (fn snap (params (h i64)) (ret unit) (effects io alloc)\n"
        "    (let n (call len h))\n"
        "    (call println_u64 n)\n"
        "    (for i (const u64 0) n (do\n"
        "      (call println_u32 (call get_or h i (const u32 0)))))\n"
        "    (return (const unit)))\n"
    )


def emit_initial(lines, uid, vec, other):
    lines.append(f"    (let h (call new (const u64 {max(4, len(vec))})))")
    for j, value in enumerate(vec):
        p = f"v{uid}p{j}"
        lines.append(f"    (let {p} (call push h (const u32 {value})))")
        lines.append(f"    (drop {p})")
    if other is not None:
        lines.append(f"    (let o (call new (const u64 {max(4, len(other))})))")
        for j, value in enumerate(other):
            p = f"o{uid}p{j}"
            lines.append(f"    (let {p} (call push o (const u32 {value})))")
            lines.append(f"    (drop {p})")


def build_fixed_source():
    lines = [header("vecopsfixed")]
    expected = []
    for uid, (vec, op, args, want, want_vec) in enumerate(FIXED_ROWS):
        arr = list(vec)
        if op == "swap":
            got = ref_swap(arr, args[0], args[1])
        elif op == "extend":
            if args[0] == "self":
                got = ref_extend(arr, arr, True)
            else:
                got = ref_extend(arr, args[1], False)
        elif op == "is_sorted":
            got = ref_is_sorted(arr)
        else:
            raise ValueError(op)
        if got != want or arr != want_vec:
            raise SystemExit(
                f"fixed table mismatch row {uid}: got {got} {arr}, want {want} {want_vec}"
            )

        lines.append(f"  (fn case{uid} (params) (ret unit) (effects io alloc)")
        other = args[1] if op == "extend" and args[0] == "other" else None
        emit_initial(lines, uid, vec, other)
        if op == "swap":
            call = f"(call swap h (const u64 {args[0]}) (const u64 {args[1]}))"
        elif op == "extend":
            call = "(call extend h h)" if args[0] == "self" else "(call extend h o)"
        else:
            call = "(call is_sorted h)"
        lines.append(f"    (call println_bool {call})")
        lines.append("    (call snap h)")
        if other is not None:
            lines.append("    (call free o)")
        lines.append("    (call free h)")
        lines.append("    (return (const unit)))")

        expected.append("true" if want else "false")
        expected.append(str(len(want_vec)))
        expected.extend(str(value) for value in want_vec)

    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for uid in range(len(FIXED_ROWS)):
        lines.append(f"    (call case{uid})")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", ("\n".join(expected) + "\n").encode()


def build_random_chunks():
    """Split random groups into interpreter-safe chunks."""
    rng = random.Random(20261221)
    groups = 64
    chunk_size = 8
    chunks = []

    for chunk_start in range(0, groups, chunk_size):
        group_ids = list(range(chunk_start, min(chunk_start + chunk_size, groups)))
        lines = [header(f"vecopsrandom{chunk_start}")]
        expected = []

        for gid in group_ids:
            n = rng.randint(0, 24)
            arr = [rng.getrandbits(32) for _ in range(n)]
            on = rng.randint(0, 8)
            other = [rng.getrandbits(32) for _ in range(on)]
            other_ref = list(other)

            lines.append(f"  (fn group{gid} (params) (ret unit) (effects io alloc)")
            emit_initial(lines, f"g{gid}", arr, other)

            def emit_op(kind, args):
                if kind == "push":
                    value = args[0]
                    got = ref_push(arr, value)
                    lines.append(
                        f"    (call println_bool (call push h (const u32 {value})))"
                    )
                    lines.append("    (call snap h)")
                elif kind == "swap":
                    i, j = args
                    got = ref_swap(arr, i, j)
                    lines.append(
                        f"    (call println_bool (call swap h (const u64 {i}) (const u64 {j})))"
                    )
                    lines.append("    (call snap h)")
                elif kind == "extend":
                    mode = args[0]
                    if mode == "self":
                        got = ref_extend(arr, arr, True)
                        lines.append("    (call println_bool (call extend h h))")
                    else:
                        got = ref_extend(arr, other_ref, False)
                        lines.append("    (call println_bool (call extend h o))")
                    lines.append("    (call snap h)")
                    lines.append("    (call snap o)")
                elif kind == "is_sorted":
                    got = ref_is_sorted(arr)
                    lines.append(
                        "    (call println_bool (call is_sorted h))"
                    )
                    lines.append("    (call snap h)")
                else:
                    raise ValueError(kind)

                expected.append("true" if got else "false")
                expected.append(str(len(arr)))
                expected.extend(str(value) for value in arr)
                if kind == "extend":
                    expected.append(str(len(other_ref)))
                    expected.extend(str(value) for value in other_ref)

            def rand_idx():
                # Include out-of-bounds indices (len and len + 1) deliberately.
                return rng.randint(0, len(arr) + 1)

            emit_op("push", (rng.getrandbits(32),))
            emit_op("swap", (rand_idx(), rand_idx()))
            emit_op("swap", (len(arr), 0))
            emit_op("is_sorted", ())
            emit_op("extend", ("other",))
            emit_op("swap", (rand_idx(), rand_idx()))
            emit_op("extend", ("self",))
            emit_op("is_sorted", ())
            emit_op("push", (rng.getrandbits(32),))
            emit_op("swap", (0, rand_idx()))
            emit_op("extend", ("other",))
            emit_op("extend", ("self",))
            emit_op("is_sorted", ())
            emit_op("swap", (rand_idx(), rand_idx()))
            emit_op("extend", ("other",))
            emit_op("is_sorted", ())

            lines.append("    (call free o)")
            lines.append("    (call free h)")
            lines.append("    (return (const unit)))")

        lines.append("  (fn main (params) (ret u32) (effects io alloc)")
        for gid in group_ids:
            lines.append(f"    (call group{gid})")
        lines.append("    (return (const u32 0))))")
        chunks.append(
            (
                f"vec_ops_random_{chunk_start}",
                "\n".join(lines) + "\n",
                ("\n".join(expected) + "\n").encode(),
            )
        )

    return chunks


def first_diff(expected, got):
    a = expected.decode(errors="replace").splitlines()
    b = got.decode(errors="replace").splitlines()
    for n in range(max(len(a), len(b))):
        x = a[n] if n < len(a) else "<missing>"
        y = b[n] if n < len(b) else "<missing>"
        if x != y:
            return f"line {n + 1}: expected {x!r} got {y!r}"
    return f"byte length: expected {len(expected)} got {len(got)}"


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
        if interp_out != expected:
            print("interp first diff:", first_diff(expected, interp_out))
        if rn.stdout != expected:
            print("native first diff:", first_diff(expected, rn.stdout))
        sys.exit(1)

    if interp_out != rn.stdout:
        print(f"{name}: interpreter and native stdout differ")
        print("first diff:", first_diff(interp_out, rn.stdout))
        sys.exit(1)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="vec-ops-"))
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
    fixed_path = tmp / "vec_ops_fixed.anl"
    fixed_path.write_text(fixed_src)
    run_program(fixed_path, fixed_exp, tmp, "vec_ops_fixed", env)

    for name, rand_src, rand_exp in build_random_chunks():
        rand_path = tmp / f"{name}.anl"
        rand_path.write_text(rand_src)
        run_program(rand_path, rand_exp, tmp, name, env)

    print("vec ops smoke ok")


if __name__ == "__main__":
    main()
