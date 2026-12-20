#!/usr/bin/env python3
"""Verify std.vec lower_bound / upper_bound / count_equal on interpreter and native backends."""
import bisect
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

# Fixed cases from the task table: (sorted vector, keys).
FIXED_CASES = [
    ([], [5]),
    ([7], [7, 6, 8]),
    ([1, 2, 2, 2, 3, 5], [2, 0, 6, 3]),
    ([0, U32_MAX], [U32_MAX, 0]),
]

# Hardcoded expected (lower_bound, upper_bound, count_equal) for the fixed table.
FIXED_EXPECTED = {
    ((), 5): (0, 0, 0),
    ((7,), 7): (0, 1, 1),
    ((7,), 6): (0, 0, 0),
    ((7,), 8): (1, 1, 0),
    ((1, 2, 2, 2, 3, 5), 2): (1, 4, 3),
    ((1, 2, 2, 2, 3, 5), 0): (0, 0, 0),
    ((1, 2, 2, 2, 3, 5), 6): (6, 6, 0),
    ((1, 2, 2, 2, 3, 5), 3): (4, 5, 1),
    ((0, U32_MAX), U32_MAX): (1, 2, 1),
    ((0, U32_MAX), 0): (0, 1, 1),
}


def ref_result(vec, key):
    return (bisect.bisect_left(vec, key), bisect.bisect_right(vec, key), vec.count(key))


def random_cases():
    rng = random.Random(20261231)
    cases = []
    for idx in range(120):
        if idx == 0:
            n = 0
        elif idx in (1, 2):
            n = 1
        else:
            n = rng.randint(1, 200)

        mode = idx % 4
        if mode in (0, 1):
            vec = sorted(rng.randint(0, 4) for _ in range(n))
        elif mode == 2:
            vec = [rng.randint(0, U32_MAX) for _ in range(n)]
            if n >= 1:
                vec[0] = 0
            if n >= 2:
                vec[-1] = U32_MAX
            vec.sort()
        else:
            pool = [0, U32_MAX, rng.randint(0, 4), rng.randint(0, U32_MAX)]
            vec = sorted(rng.choice(pool) for _ in range(n))

        if n == 0:
            keys = [0]
        elif n == 1:
            keys = [0, U32_MAX]
        else:
            keys = [0, U32_MAX]
            pool = list(vec)
            pool.extend(rng.randint(0, 4) for _ in range(n))
            pool.extend(rng.randint(0, U32_MAX) for _ in range(n))
            pos = 0
            while len(keys) < n + 1:
                if pos < len(pool):
                    keys.append(pool[pos])
                else:
                    keys.append(rng.randint(0, U32_MAX))
                pos += 1
        cases.append((vec, keys))
    return cases


def build_chunk_source(chunk_index, cases):
    lines = [
        f"(anl 1 (module vecbound{chr(97 + chunk_index % 26)})",
        f'  (import "{ROOT}/lib/std/vec.anl" (only new push len get_or lower_bound upper_bound count_equal free))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_u32))',
        "  (fn snap (params (h i64)) (ret unit) (effects io alloc)",
        "    (let n (call len h))",
        "    (call println_u64 n)",
        "    (for i (const u64 0) n (do",
        "      (call println_u32 (call get_or h i (const u32 0)))))",
        "    (return (const unit)))",
        "  (fn query (params (h i64) (key u32)) (ret unit) (effects io alloc)",
        "    (call println_u64 (call lower_bound h key))",
        "    (call println_u64 (call upper_bound h key))",
        "    (call println_u64 (call count_equal h key))",
        "    (return (const unit)))",
    ]
    expected = []
    case_names = []

    for uid, (vec, keys) in enumerate(cases):
        case_fn = f"case{uid}"
        case_names.append(case_fn)
        h = f"v{uid}"

        # Helpers for pushing values keep each function under the frontend variable cap.
        push_groups = [vec[i : i + 24] for i in range(0, len(vec), 24)]
        for b, group in enumerate(push_groups):
            lines.append(
                f"  (fn push{uid}b{b} (params (h i64)) (ret unit) (effects alloc)"
            )
            for j, value in enumerate(group):
                p = f"p{uid}b{b}i{j}"
                lines.append(f"    (let {p} (call push h (const u32 {value})))")
                lines.append(f"    (drop {p})")
            lines.append("    (return (const unit)))")

        key_groups = [keys[i : i + 24] for i in range(0, len(keys), 24)]
        for b, group in enumerate(key_groups):
            lines.append(
                f"  (fn keys{uid}b{b} (params (h i64)) (ret unit) (effects io alloc)"
            )
            for key in group:
                lines.append(f"    (call query h (const u32 {key}))")
            lines.append("    (return (const unit)))")

        lines.append(
            f"  (fn {case_fn} (params) (ret unit) (effects io alloc)"
        )
        lines.append(f"    (let {h} (call new (const u64 {max(1, len(vec))})))")
        for b in range(len(push_groups)):
            lines.append(f"    (call push{uid}b{b} {h})")
        lines.append(f"    (call snap {h})")
        for b in range(len(key_groups)):
            lines.append(f"    (call keys{uid}b{b} {h})")
        lines.append(f"    (call snap {h})")
        lines.append(f"    (call free {h})")
        lines.append("    (return (const unit)))")

        expected.append(str(len(vec)))
        expected.extend(str(value) for value in vec)
        for key in keys:
            expected.extend(str(x) for x in ref_result(vec, key))
        expected.append(str(len(vec)))
        expected.extend(str(value) for value in vec)

    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for case_fn in case_names:
        lines.append(f"    (call {case_fn})")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", ("\n".join(expected) + "\n").encode()


def main():
    # Validate the Python reference against the fixed table first.
    for vec, keys in FIXED_CASES:
        for key in keys:
            got = ref_result(vec, key)
            want = FIXED_EXPECTED[(tuple(vec), key)]
            if got != want:
                raise SystemExit(f"reference mismatch for {vec} key {key}: {got} != {want}")

    all_cases = FIXED_CASES + random_cases()
    # Split into chunks so each interpreter run stays well below the 1M step limit.
    chunks = []
    current = []
    current_cost = 0
    current_funcs = 0
    for vec, keys in all_cases:
        cost = 100 + len(vec) + len(keys) * 80
        fn_count = 1 + (len(vec) + 23) // 24 + (len(keys) + 23) // 24
        if current and (
            current_cost + cost > 30000 or current_funcs + fn_count > 110
        ):
            chunks.append(current)
            current = []
            current_cost = 0
            current_funcs = 0
        current.append((vec, keys))
        current_cost += cost
        current_funcs += fn_count
    if current:
        chunks.append(current)

    tmp = Path(tempfile.mkdtemp(prefix="anlvecbound-"))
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

    for idx, cases in enumerate(chunks):
        source, expected = build_chunk_source(idx, cases)
        src = tmp / f"vec_bound_{idx}.anl"
        src.write_text(source)
        exe = tmp / f"vec_bound_{idx}"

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
            print(f"chunk {idx} compile/run failure")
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
        if rn.returncode != 0 or interp_out != expected or rn.stdout != expected:
            print(f"chunk {idx} mismatch")
            print("return codes:", ri.returncode, rb.returncode, rn.returncode)
            print("interp stderr:", ri.stderr.decode(errors="replace"))
            print("native stderr:", rn.stderr.decode(errors="replace"))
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
            print(f"chunk {idx}: interpreter and native stdout differ")
            sys.exit(1)

    print("vec bound smoke ok")


if __name__ == "__main__":
    main()
