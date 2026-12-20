#!/usr/bin/env python3
"""Verify std.vec binary_search / insert_sorted on interpreter and native backends."""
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


def ref_binary_search(arr, key):
    i = bisect.bisect_left(arr, key)
    if i < len(arr) and arr[i] == key:
        return i
    return -1


def first_absent(arr, candidates):
    present = set(arr)
    for c in candidates:
        if 0 <= c <= U32_MAX and c not in present:
            return c
    x = 0
    while x in present:
        x += 1
    return x


def build_keys(vec):
    keys = []

    def add(k):
        if 0 <= k <= U32_MAX and k not in keys:
            keys.append(k)

    if not vec:
        add(0)
        add(1)
        add(U32_MAX)
        return keys
    add(vec[0])
    add(vec[-1])
    add(vec[len(vec) // 2])
    if len(vec) <= 8:
        for value in vec:
            if len(keys) >= 10:
                break
            add(value)
    else:
        step = max(1, len(vec) // 5)
        for i in range(0, len(vec), step):
            if len(keys) >= 10:
                break
            add(vec[i])
    if vec[0] > 0:
        add(vec[0] - 1)
    if vec[-1] < U32_MAX:
        add(vec[-1] + 1)
    add(0)
    add(U32_MAX)
    add(first_absent(vec, [vec[0] // 2, 1, 2, 3, 123456789]))
    return keys


def build_vals(vec):
    vals = []

    def add(v):
        if 0 <= v <= U32_MAX and v not in vals:
            vals.append(v)

    add(0)
    add(U32_MAX)
    if vec:
        add(vec[len(vec) // 2])
        add(first_absent(vec, [1, 2, 3, 7, 12345, 123456789]))
        add(vec[0])
        add(vec[-1])
    else:
        add(1)
        add(first_absent(vec, [2, 3, 7]))
    return vals[:5]


def expected_for(vec):
    keys = build_keys(vec)
    vals = build_vals(vec)
    lines = []
    for key in keys:
        lines.append(str(ref_binary_search(vec, key)))
        lines.append(str(len(vec)))
        lines.append(str(sum(vec)))
    lines.append(str(len(vec)))
    lines.extend(str(value) for value in vec)
    cur = list(vec)
    for val in vals:
        bisect.insort_left(cur, val)
        lines.append("1")
        lines.append(str(ref_binary_search(cur, val)))
        lines.append(str(len(cur)))
        lines.extend(str(value) for value in cur)
    return lines


def header(module_name):
    return (
        f"(anl 1 (module {module_name})\n"
        f'  (import "{ROOT}/lib/std/vec.anl" '
        "(only new push len get_or free sum binary_search insert_sorted))\n"
        f'  (import "{ROOT}/lib/std/io.anl" '
        "(only println_u32 println_u64 println_i64))\n"
        "  (fn snap (params (h i64)) (ret unit) (effects io alloc)\n"
        "    (let n (call len h))\n"
        "    (call println_u64 n)\n"
        "    (for i (const u64 0) n (do\n"
        "      (call println_u32 (call get_or h i (const u32 0)))))\n"
        "    (return (const unit)))\n"
        "  (fn addv (params (h i64) (v u32)) (ret unit) (effects alloc)\n"
        "    (let p (call push h v))\n"
        "    (drop p)\n"
        "    (return (const unit)))\n"
    )


def emit_case_body(uid, vec):
    h = f"h{uid}"
    lines = [f"    (let {h} (call new (const u64 {max(4, len(vec))})))"]
    for value in vec:
        lines.append(f"    (call addv {h} (const u32 {value}))")
    for key in build_keys(vec):
        lines.append(
            f"    (call println_i64 (call binary_search {h} (const u32 {key})))"
        )
        lines.append(f"    (call println_u64 (call len {h}))")
        lines.append(f"    (call println_u64 (call sum {h}))")
    lines.append(f"    (call snap {h})")
    for vi, val in enumerate(build_vals(vec)):
        ok = f"ok{uid}_{vi}"
        lines.append(f"    (let {ok} (call insert_sorted {h} (const u32 {val})))")
        lines.append(
            f"    (if {ok} (do (call println_u32 (const u32 1))) "
            "(do (call println_u32 (const u32 0))))"
        )
        lines.append(f"    (drop {ok})")
        lines.append(
            f"    (call println_i64 (call binary_search {h} (const u32 {val})))"
        )
        lines.append(f"    (call snap {h})")
    lines.append(f"    (call free {h})")
    return lines


def build_program(module_name, cases, group_size):
    lines = [header(module_name)]
    group_names = []
    for start in range(0, len(cases), group_size):
        group = cases[start:start + group_size]
        gname = f"group{start}"
        group_names.append(gname)
        lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
        for uid, vec in group:
            lines.extend(emit_case_body(uid, vec))
        lines.append("    (return (const unit)))")
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gname in group_names:
        lines.append(f"    (call {gname})")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n"


def build_cases():
    fixed = [
        [],
        [1],
        [1, 2, 3],
        sorted([0, U32_MAX, U32_MAX // 2]),
        sorted([5] * 15 + [1] * 10 + [7] * 12 + [U32_MAX] * 8 + [0] * 6 + [3] * 5),
        sorted([(i * 37 + (i % 5) * 100) % 500 for i in range(240)]),
    ]
    assert len(fixed[4]) >= 50 and len(fixed[4]) > len(set(fixed[4]))
    assert len(fixed[5]) >= 200
    for vec in fixed:
        assert vec == sorted(vec)
    cases = [(idx, vec) for idx, vec in enumerate(fixed)]

    rng = random.Random(20261226)
    for gid in range(200):
        n = rng.randint(0, 64)
        mode = gid % 3
        if mode == 0:
            vec = sorted(rng.choice([0, 1, 2, 3, 7]) for _ in range(n))
        elif mode == 1:
            vec = [rng.getrandbits(32) for _ in range(n)]
            for j in range(1, n):
                if rng.random() < 0.25:
                    vec[j] = vec[rng.randrange(j)]
            vec.sort()
        else:
            vec = [rng.choice([0, 1, 2, 3, U32_MAX, U32_MAX - 1, rng.getrandbits(32)])
                   for _ in range(n)]
            for j in range(1, n):
                if rng.random() < 0.35:
                    vec[j] = vec[j - 1]
            vec.sort()
        assert vec == sorted(vec)
        cases.append((len(cases), vec))
    return cases


def first_diff(expected, got):
    a = expected.decode(errors="replace").splitlines()
    b = got.decode(errors="replace").splitlines()
    for n in range(max(len(a), len(b))):
        x = a[n] if n < len(a) else "<missing>"
        y = b[n] if n < len(b) else "<missing>"
        if x != y:
            return f"line {n + 1}: expected {x!r} got {y!r}"
    return f"byte length: expected {len(expected)} got {len(got)}"


def expected_bytes(cases):
    lines = []
    for _, vec in cases:
        lines.extend(expected_for(vec))
    return ("\n".join(lines) + "\n").encode()


def load_sanitizer_env():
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
    return env


def main():
    tmp = Path(tempfile.mkdtemp(prefix="vec-sorted-"))
    env = load_sanitizer_env()
    cases = build_cases()

    chunk_size = 16
    interp_all = bytearray()
    full_expected = expected_bytes(cases)
    for start in range(0, len(cases), chunk_size):
        chunk = cases[start:start + chunk_size]
        name = f"vecsortedchunk{start}"
        src = tmp / f"{name}.anl"
        src.write_text(build_program(name, chunk, 4))
        exp = expected_bytes(chunk)
        ri = subprocess.run(
            [str(ANLANG), "run", str(src)],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
        )
        if ri.returncode != 0:
            print(f"{name} interpreter failure")
            print("interp stderr:", ri.stderr.decode(errors="replace"))
            sys.exit(1)
        raw = ri.stdout
        out = raw[:-2] if raw == exp + b"0\n" else raw
        if out != exp:
            print(f"{name} interpreter mismatch")
            print("interp first diff:", first_diff(exp, out))
            sys.exit(1)
        interp_all.extend(out)

    native_name = "vecsortedall"
    native_src = tmp / f"{native_name}.anl"
    native_src.write_text(build_program(native_name, cases, 4))
    native_exe = tmp / native_name
    rb = subprocess.run(
        [str(ANLANG), "build", str(native_src), "-o", str(native_exe)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
    )
    if rb.returncode != 0:
        print(f"{native_name} build failure")
        print("build stderr:", rb.stderr.decode(errors="replace"))
        sys.exit(1)

    rn = subprocess.run(
        [str(native_exe)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        timeout=120,
    )
    native_err = rn.stderr.decode(errors="replace")
    interp_out = bytes(interp_all)
    if (
        rn.returncode != 0
        or interp_out != full_expected
        or rn.stdout != full_expected
        or "LeakSanitizer" in native_err
        or "AddressSanitizer" in native_err
    ):
        print("mismatch")
        print("return codes:", ri.returncode, rb.returncode, rn.returncode)
        print("native stderr:", native_err)
        if interp_out != full_expected:
            print("interp first diff:", first_diff(full_expected, interp_out))
        if rn.stdout != full_expected:
            print("native first diff:", first_diff(full_expected, rn.stdout))
        sys.exit(1)

    print("vec sorted smoke ok")


if __name__ == "__main__":
    main()
