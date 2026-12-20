#!/usr/bin/env python3
"""Verify std.path component_count and component_part on interpreter and native backends."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def ref_normalize(p):
    if p == "" or "\x00" in p:
        return None
    absolute = p.startswith("/")
    out = []
    for seg in p.split("/"):
        if seg == "" or seg == ".":
            continue
        if seg == "..":
            if out and out[-1] != "..":
                out.pop()
            elif not absolute:
                out.append("..")
        else:
            out.append(seg)
    if absolute:
        return "/" + "/".join(out) if out else "/"
    return "/".join(out) if out else "."


def ref_components(p):
    np = ref_normalize(p)
    if np is None or np == "/" or np == ".":
        return []
    parts = np.split("/")
    if np.startswith("/"):
        parts = parts[1:]
    assert all(part != "" for part in parts)
    return parts


def anl_str(s):
    assert '"' not in s and "\\" not in s and "\n" not in s and "\r" not in s
    return '"' + s + '"'


tmp = Path(tempfile.mkdtemp(prefix="anlcomp-"))
nul_file = tmp / "nul.bin"
nul_file.write_bytes(b"a\x00b")

fixed_cases = [
    "/",
    "/a/b/c",
    "a//b/./c",
    "a/../b",
    "../../x",
    "/../../x",
    ".",
    "..",
    "a/",
    "",
]

rng = random.Random(20261220)
seg_pool = [chr(ord("a") + i) for i in range(26)] + [".", "..", ""]


def random_path():
    count = rng.randrange(1, 7)
    segs = [rng.choice(seg_pool) for _ in range(count)]
    return ("/" if rng.randrange(2) == 0 else "") + "/".join(segs)


random_cases = [random_path() for _ in range(120)]


def build_program(cases):
    lines = [
        "(anl 1 (module pathcomptest)",
        f'  (import "{ROOT}/lib/std/path.anl" (only component_count component_part))',
        f'  (import "{ROOT}/lib/std/fs.anl" (only read_file))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    ]
    expected = bytearray()

    def emit_case(group_lines, expr, ref_input):
        comps = ref_components(ref_input)
        group_lines.append(
            f'    (call println_string (select (eq (call component_count {expr}) (const u64 {len(comps)})) "1" "0"))'
        )
        expected.extend(b"1\n")
        for i in range(len(comps) + 1):
            group_lines.append(
                f"    (call println_string (call component_part {expr} (const u64 {i})))"
            )
            expected.extend(
                (comps[i] if i < len(comps) else "").encode() + b"\n"
            )
        group_lines.append(
            f'    (call println_string (call component_part {expr} (const u64 100)))'
        )
        expected.extend(b"\n")

    case_list = [(anl_str(path), path) for path in fixed_cases]
    case_list.append(("nul_path", "a\x00b"))
    case_list.extend((anl_str(path), path) for path in cases)

    group_names = []
    for gi in range(0, len(case_list), 8):
        name = f"group{gi // 8}"
        group_names.append(name)
        lines.append(f"  (fn {name} (params) (ret unit) (effects io alloc)")
        lines.append(f'    (let nul_path (call read_file "{nul_file}"))')
        for expr, ref_input in case_list[gi:gi + 8]:
            emit_case(lines, expr, ref_input)
        lines.append("    (return (const unit)))")

    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for name in group_names:
        lines.append(f"    (call {name})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n", bytes(expected)


def run_interp(src, expected):
    ri = subprocess.run(
        [str(ANLANG), "run", str(src)], cwd=str(ROOT),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    out = ri.stdout
    if out == expected + b"0\n":
        out = expected
    if ri.returncode != 0 or out != expected:
        print("interpreter mismatch/exit")
        print("expected:", expected[:400])
        print("interp:", out[:400])
        print(ri.stderr.decode())
        sys.exit(1)
    return out


def run_native(src, expected, name):
    exe = tmp / name
    rb = subprocess.run(
        [str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if rb.returncode != 0:
        print(rb.stderr.decode())
        sys.exit(1)
    rn = subprocess.run(
        [str(exe)], cwd=str(ROOT),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if rn.returncode != 0 or rn.stdout != expected:
        print("native mismatch/exit")
        print("expected:", expected[:400])
        print("native:", rn.stdout[:400])
        print(rn.stderr.decode())
        sys.exit(1)
    return rn.stdout


interp_src_text, interp_expected = build_program(random_cases[:40])
interp_src = tmp / "pathcomp_interp.anl"
interp_src.write_text(interp_src_text)
interp_out = run_interp(interp_src, interp_expected)
native_out = run_native(interp_src, interp_expected, "pathcomp_interp")
if interp_out != native_out:
    print("interpreter/native stdout mismatch")
    sys.exit(1)

full_src_text, full_expected = build_program(random_cases)
full_src = tmp / "pathcomp_full.anl"
full_src.write_text(full_src_text)
run_native(full_src, full_expected, "pathcomp_full")

print("path components smoke ok")
