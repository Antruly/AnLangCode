#!/usr/bin/env python3
"""Verify std.vec dedup / is_deduped on interpreter and native backends."""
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

FIXED_ROWS = [
    ([], []),
    ([1], [1]),
    ([1, 1, 1], [1]),
    ([1, 1, 2, 2, 2, 3, 1, 1], [1, 2, 3, 1]),
    ([1, 2, 3], [1, 2, 3]),
    ([5, 5, 5, 5], [5]),
    ([7, 8, 7, 8], [7, 8, 7, 8]),
    ([U32_MAX, U32_MAX, 0, 0, U32_MAX], [U32_MAX, 0, U32_MAX]),
]


def ref_is_deduped(arr):
    for i in range(1, len(arr)):
        if arr[i] == arr[i - 1]:
            return False
    return True


def ref_dedup(arr):
    out = []
    removed = 0
    for i, value in enumerate(arr):
        if i == 0 or value != arr[i - 1]:
            out.append(value)
        else:
            removed += 1
    return removed, out


def expected_for(vec):
    removed, deduped = ref_dedup(vec)
    pre = ref_is_deduped(vec)
    post = ref_is_deduped(deduped)
    lines = [str(int(pre)), str(len(vec))]
    lines.extend(str(value) for value in vec)
    lines.append(str(removed))
    lines.append(str(len(deduped)))
    lines.extend(str(value) for value in deduped)
    lines.append(str(int(post)))
    lines.append("0")
    lines.append(str(len(deduped)))
    lines.extend(str(value) for value in deduped)
    return lines


def header(module_name):
    return (
        f"(anl 1 (module {module_name})\n"
        f'  (import "{ROOT}/lib/std/vec.anl" '
        "(only new push len get_or free dedup is_deduped))\n"
        f'  (import "{ROOT}/lib/std/io.anl" '
        "(only println_u32 println_u64))\n"
        "  (fn snap (params (h i64)) (ret unit) (effects io alloc)\n"
        "    (let n (call len h))\n"
        "    (call println_u64 n)\n"
        "    (for i (const u64 0) n (do\n"
        "      (call println_u32 (call get_or h i (const u32 0)))))\n"
        "    (return (const unit)))\n"
    )


def emit_case_body(uid, vec):
    h = f"h{uid}"
    flag = f"flag{uid}"
    flag32 = f"flag32_{uid}"
    removed = f"removed{uid}"
    removed2 = f"removed2_{uid}"
    lines = [f"    (let {h} (call new (const u64 {max(4, len(vec))})))"]
    for j, value in enumerate(vec):
        p = f"p{uid}_{j}"
        lines.append(f"    (let {p} (call push {h} (const u32 {value})))")
        lines.append(f"    (drop {p})")
    lines.append(f"    (let {flag} (const bool false))")
    lines.append(f"    (let {flag32} (const u32 0))")
    lines.append(f"    (set {flag} (call is_deduped {h}))")
    lines.append(f"    (if {flag} (do (set {flag32} (const u32 1))) (do))")
    lines.append(f"    (call println_u32 {flag32})")
    lines.append(f"    (call snap {h})")
    lines.append(f"    (let {removed} (call dedup {h}))")
    lines.append(f"    (call println_u64 {removed})")
    lines.append(f"    (call snap {h})")
    lines.append(f"    (set {flag} (call is_deduped {h}))")
    lines.append(f"    (set {flag32} (const u32 0))")
    lines.append(f"    (if {flag} (do (set {flag32} (const u32 1))) (do))")
    lines.append(f"    (call println_u32 {flag32})")
    lines.append(f"    (let {removed2} (call dedup {h}))")
    lines.append(f"    (call println_u64 {removed2})")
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
    cases = []
    for vec, want in FIXED_ROWS:
        removed, deduped = ref_dedup(vec)
        if deduped != want:
            raise SystemExit(
                f"fixed table reference mismatch for {vec}: got {deduped}, want {want}"
            )
        cases.append((len(cases), vec))

    rng = random.Random(20261225)
    for gid in range(200):
        n = rng.randint(0, 40)
        if gid % 2 == 0:
            vec = [rng.choice([0, 1, 2, 3]) for _ in range(n)]
        else:
            vec = [rng.getrandbits(32) for _ in range(n)]
            for j in range(1, n):
                if rng.random() < 0.25:
                    vec[j] = vec[j - 1]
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
    tmp = Path(tempfile.mkdtemp(prefix="vec-dedup-"))
    env = load_sanitizer_env()
    cases = build_cases()

    chunk_size = 16
    interp_all = bytearray()
    full_expected = expected_bytes(cases)
    for start in range(0, len(cases), chunk_size):
        chunk = cases[start:start + chunk_size]
        name = f"vecdedupchunk{start}"
        src = tmp / f"{name}.anl"
        src.write_text(build_program(name, chunk, 2))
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

    native_name = "vecdedupall"
    native_src = tmp / f"{native_name}.anl"
    native_src.write_text(build_program(native_name, cases, 2))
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

    print("vec dedup smoke ok")


if __name__ == "__main__":
    main()
