#!/usr/bin/env python3
"""Verify std.vec rotate_left / rotate_right on interpreter and native backends."""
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
U64_MAX = (1 << 64) - 1

# Fixed table: (initial vector, op, k, expected vector).
FIXED_ROWS = [
    ([], "left", 3, []),
    ([1], "left", 7, [1]),
    ([1, 2, 3, 4, 5], "left", 2, [3, 4, 5, 1, 2]),
    ([1, 2, 3, 4, 5], "left", 0, [1, 2, 3, 4, 5]),
    ([1, 2, 3, 4, 5], "left", 5, [1, 2, 3, 4, 5]),
    ([1, 2, 3, 4, 5], "left", 7, [3, 4, 5, 1, 2]),
    ([1, 2, 3, 4, 5], "right", 2, [4, 5, 1, 2, 3]),
    ([1, 2, 3, 4, 5], "right", 6, [5, 1, 2, 3, 4]),
    ([1, 2, 3, 4, 5], "right", 5, [1, 2, 3, 4, 5]),
    ([10, 20, 30, 40, 50, 60, 70], "left", U64_MAX, [20, 30, 40, 50, 60, 70, 10]),
    ([10, 20, 30, 40, 50, 60, 70], "right", U64_MAX, [70, 10, 20, 30, 40, 50, 60]),
    ([U32_MAX, 0, 42], "left", 1, [0, 42, U32_MAX]),
    ([U32_MAX, 0, 42], "right", 1, [42, U32_MAX, 0]),
]


def ref_rotate_left(arr, k):
    n = len(arr)
    if n <= 1:
        return list(arr)
    r = k % n
    return list(arr[r:]) + list(arr[:r])


def ref_rotate_right(arr, k):
    n = len(arr)
    if n <= 1:
        return list(arr)
    r = k % n
    if r == 0:
        return list(arr)
    return list(arr[n - r:]) + list(arr[:n - r])


def imports():
    return (
        f'  (import "{ROOT}/lib/std/vec.anl" '
        "(only new push len get_or free rotate_left rotate_right))\n"
        f'  (import "{ROOT}/lib/std/io.anl" '
        "(only println_u32 println_u64))\n"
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


def emit_initial(lines, uid, vec):
    lines.append(f"    (let h (call new (const u64 {max(4, len(vec))})))")
    for j, value in enumerate(vec):
        p = f"v{uid}p{j}"
        lines.append(f"    (let {p} (call push h (const u32 {value})))")
        lines.append(f"    (drop {p})")


def build_fixed_source():
    lines = [header("vecrotatefixed")]
    expected = []
    for uid, (vec, op, k, want) in enumerate(FIXED_ROWS):
        if op == "left":
            got = ref_rotate_left(vec, k)
        elif op == "right":
            got = ref_rotate_right(vec, k)
        else:
            raise ValueError(op)
        if got != want:
            raise SystemExit(
                f"fixed table reference mismatch row {uid}: got {got}, want {want}"
            )

        lines.append(f"  (fn case{uid} (params) (ret unit) (effects io alloc)")
        emit_initial(lines, uid, vec)
        lines.append(f"    (call rotate_{op} h (const u64 {k}))")
        lines.append("    (call snap h)")
        lines.append("    (call free h)")
        lines.append("    (return (const unit)))")

        expected.append(str(len(want)))
        expected.extend(str(value) for value in want)

    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for uid in range(len(FIXED_ROWS)):
        lines.append(f"    (call case{uid})")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", ("\n".join(expected) + "\n").encode()


def build_random_chunks():
    """Split random groups into interpreter-safe chunks."""
    rng = random.Random(20261224)
    groups = 104
    chunk_size = 8
    chunks = []
    specials = [0, 1, 1 << 31, U32_MAX]

    for chunk_start in range(0, groups, chunk_size):
        group_ids = list(range(chunk_start, min(chunk_start + chunk_size, groups)))
        lines = [header(f"vecrotaterandom{chunk_start}")]
        expected = []

        for gid in group_ids:
            n = rng.randint(0, 17)
            vec = [rng.getrandbits(32) for _ in range(n)]
            if n >= len(specials):
                positions = rng.sample(range(n), len(specials))
                for pos, sp in zip(positions, specials):
                    vec[pos] = sp
            elif n > 0:
                vec[rng.randrange(n)] = rng.choice(specials)
            orig = list(vec)
            left_ref = list(vec)
            right_ref = list(vec)

            k_values = [
                0,
                1,
                n - 1 if n >= 1 else 0,
                n,
                n + 1,
                U64_MAX,
                rng.getrandbits(64),
                (rng.getrandbits(64) % 13) * n + rng.randrange(max(n, 1)),
            ]

            lines.append(f"  (fn group{gid} (params) (ret unit) (effects io alloc)")
            emit_initial(lines, gid, orig)
            for k in k_values:
                left_ref = ref_rotate_left(left_ref, k)
                lines.append(f"    (call rotate_left h (const u64 {k}))")
                lines.append("    (call snap h)")
                expected.append(str(len(left_ref)))
                expected.extend(str(value) for value in left_ref)
            lines.append("    (call free h)")

            lines.append(
                f"    (let g (call new (const u64 {max(4, len(orig))})))"
            )
            for j, value in enumerate(orig):
                p = f"g{gid}p{j}"
                lines.append(f"    (let {p} (call push g (const u32 {value})))")
                lines.append(f"    (drop {p})")
            for k in k_values:
                right_ref = ref_rotate_right(right_ref, k)
                lines.append(f"    (call rotate_right g (const u64 {k}))")
                lines.append("    (call snap g)")
                expected.append(str(len(right_ref)))
                expected.extend(str(value) for value in right_ref)
            lines.append("    (call free g)")
            lines.append("    (return (const unit)))")

        lines.append("  (fn main (params) (ret u32) (effects io alloc)")
        for gid in group_ids:
            lines.append(f"    (call group{gid})")
        lines.append("    (return (const u32 0))))")
        chunks.append(
            (
                f"vec_rotate_random_{chunk_start}",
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
    tmp = Path(tempfile.mkdtemp(prefix="vec-rotate-"))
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
    fixed_path = tmp / "vec_rotate_fixed.anl"
    fixed_path.write_text(fixed_src)
    run_program(fixed_path, fixed_exp, tmp, "vec_rotate_fixed", env)

    for name, rand_src, rand_exp in build_random_chunks():
        rand_path = tmp / f"{name}.anl"
        rand_path.write_text(rand_src)
        run_program(rand_path, rand_exp, tmp, name, env)

    print("vec rotate smoke ok")


if __name__ == "__main__":
    main()
