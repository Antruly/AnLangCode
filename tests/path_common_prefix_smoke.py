#!/usr/bin/env python3
"""Verify std.path common_prefix_or and common_prefix_components on interpreter and native backends."""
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


def ref_common_prefix_components(a, b):
    if a == "" or b == "" or "\x00" in a or "\x00" in b:
        return 0
    if a.startswith("/") != b.startswith("/"):
        return 0
    ca = ref_components(a)
    cb = ref_components(b)
    k = 0
    while k < len(ca) and k < len(cb) and ca[k] == cb[k]:
        k += 1
    return k


def ref_common_prefix_or(a, b, fallback):
    if a == "" or b == "" or "\x00" in a or "\x00" in b:
        return fallback
    if a.startswith("/") != b.startswith("/"):
        return fallback
    ca = ref_components(a)
    k = ref_common_prefix_components(a, b)
    if a.startswith("/"):
        return "/" + "/".join(ca[:k]) if k > 0 else "/"
    return "/".join(ca[:k]) if k > 0 else "."


def anl_str(s):
    assert '"' not in s and "\\" not in s and "\n" not in s and "\r" not in s and "\x00" not in s
    return '"' + s + '"'


def to_cell(s):
    if "\x00" in s:
        if s == "a\x00b":
            return ("var", "nul_ab")
        if s == "/a\x00b":
            return ("var", "nul_path")
        raise AssertionError(f"unexpected NUL string {s!r}")
    return ("lit", s)


def cell_expr(cell):
    kind, value = cell
    if kind == "lit":
        return anl_str(value)
    return value


fixed_pairs = [
    ("/a/b/c", "/a/b/d", "BAD", "/a/b", 2),
    ("/a/b", "/a/b/c", "BAD", "/a/b", 2),
    ("/a/b/", "/a/b/c/", "BAD", "/a/b", 2),
    ("/a/b", "/a/bc", "BAD", "/a", 1),
    ("/a", "/b", "BAD", "/", 0),
    ("/", "/", "BAD", "/", 0),
    ("/", "/a/b", "BAD", "/", 0),
    ("/a/b", "/", "BAD", "/", 0),
    ("a/b/c", "a/b/d", "BAD", "a/b", 2),
    ("a/b", "a/b", "BAD", "a/b", 2),
    ("a/b", "a/bc", "BAD", "a", 1),
    ("a", "b", "BAD", ".", 0),
    ("a/../b/c", "b/d", "BAD", "b", 1),
    ("./a//b/./c", "a/b/d/e", "BAD", "a/b", 2),
    ("a/../../x", "a/y", "BAD", ".", 0),
    ("../a/b", "../a/c", "BAD", "../a", 2),
    ("/a/b", "a/b", "BAD", "BAD", 0),
    ("", "/a", "fx", "fx", 0),
    ("/a\x00b", "/a", "fx", "fx", 0),
    ("/a/b", "/a/b/", "BAD", "/a/b", 2),
]

for a, b, fb, want_or, want_k in fixed_pairs:
    got_or = ref_common_prefix_or(a, b, fb)
    got_k = ref_common_prefix_components(a, b)
    assert (got_or, got_k) == (want_or, want_k), (
        f"reference mismatch for {(a, b, fb)!r}: {(got_or, got_k)!r} != {(want_or, want_k)!r}"
    )

rng = random.Random(20261222)
seg_pool = ["a", "b", "c", "..", ".", ""]


def random_path():
    count = rng.randrange(0, 7)
    segs = [rng.choice(seg_pool) for _ in range(count)]
    return ("/" if rng.randrange(2) == 0 else "") + "/".join(segs)


random_pairs = []
for _ in range(130):
    a = random_path()
    b = random_path()
    ra = rng.randrange(12)
    if ra == 0:
        a = ""
    elif ra == 1:
        a = rng.choice(["a\x00b", "/a\x00b"])
    rb = rng.randrange(12)
    if rb == 0:
        b = ""
    elif rb == 1:
        b = rng.choice(["a\x00b", "/a\x00b"])
    random_pairs.append((a, b, "fb"))
random_pairs.extend([
    ("", random_path(), "fb"),
    (random_path(), "", "fb"),
    ("/a\x00b", random_path(), "fb"),
    (random_path(), "a\x00b", "fb"),
])
assert len(random_pairs) >= 120

all_cases = []
for a, b, fb, want_or, want_k in fixed_pairs:
    all_cases.append((a, b, fb, want_or, want_k))
for a, b, fb in random_pairs:
    all_cases.append((
        a, b, fb,
        ref_common_prefix_or(a, b, fb),
        ref_common_prefix_components(a, b),
    ))

tmp = Path(tempfile.mkdtemp(prefix="pathcommonprefix-"))
nul_ab_file = tmp / "nul_ab.bin"
nul_ab_file.write_bytes(b"a\x00b")
nul_path_file = tmp / "nul_path.bin"
nul_path_file.write_bytes(b"/a\x00b")


def build_program(cases):
    lines = [
        "(anl 1 (module pathprefixtest)",
        f'  (import "{ROOT}/lib/std/path.anl" (only common_prefix_or common_prefix_components))',
        f'  (import "{ROOT}/lib/std/fs.anl" (only read_file))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    ]
    expected = bytearray()
    group_names = []
    for gi in range(0, len(cases), 8):
        name = f"group{gi // 8}"
        group_names.append(name)
        lines.append(f"  (fn {name} (params) (ret unit) (effects io alloc)")
        lines.append(f'    (let nul_ab (call read_file "{nul_ab_file}"))')
        lines.append(f'    (let nul_path (call read_file "{nul_path_file}"))')
        for a, b, fb, want_or, want_k in cases[gi:gi + 8]:
            ae = cell_expr(to_cell(a))
            be = cell_expr(to_cell(b))
            fe = anl_str(fb)
            lines.append(
                f"    (call println_string (call common_prefix_or {ae} {be} {fe}))"
            )
            expected.extend(want_or.encode() + b"\n")
            lines.append(
                f'    (call println_string (select (eq (call common_prefix_components {ae} {be}) (const u64 {want_k})) "1" "0"))'
            )
            expected.extend(b"1\n")
        lines.append("    (return (const unit)))")
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for name in group_names:
        lines.append(f"    (call {name})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n", bytes(expected)


def first_diff(label, expected, actual, extra=""):
    n = min(len(expected), len(actual))
    idx = next((i for i in range(n) if expected[i] != actual[i]), n)
    print(f"{label}: first diff at byte {idx}")
    print("expected:", expected[max(0, idx - 40):idx + 120])
    print("actual:  ", actual[max(0, idx - 40):idx + 120])
    if extra:
        print(extra)
    sys.exit(1)


def run_chunk(cases, name):
    src_text, expected = build_program(cases)
    src = tmp / f"{name}.anl"
    src.write_text(src_text)
    ri = subprocess.run(
        [str(ANLANG), "run", str(src)], cwd=str(ROOT),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    interp_out = ri.stdout
    if ri.returncode != 0:
        print(f"{name}: interpreter exited {ri.returncode}")
        print(ri.stderr.decode(errors="replace"))
        sys.exit(1)
    if interp_out == expected + b"0\n":
        interp_out = expected
    if interp_out != expected:
        first_diff(f"{name} interpreter", expected, interp_out, ri.stderr.decode(errors="replace"))

    exe = tmp / name
    rb = subprocess.run(
        [str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if rb.returncode != 0:
        print(f"{name}: build exited {rb.returncode}")
        print(rb.stderr.decode(errors="replace"))
        sys.exit(1)
    rn = subprocess.run(
        [str(exe)], cwd=str(ROOT),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if rn.returncode != 0:
        print(f"{name}: native exited {rn.returncode}")
        print(rn.stderr.decode(errors="replace"))
        sys.exit(1)
    if rn.stdout != expected:
        first_diff(f"{name} native", expected, rn.stdout, rn.stderr.decode(errors="replace"))
    if interp_out != rn.stdout:
        first_diff(f"{name} interpreter/native", interp_out, rn.stdout)


mid = len(all_cases) // 2
run_chunk(all_cases[:mid], "prefixpart1")
run_chunk(all_cases[mid:], "prefixpart2")

print("path common prefix smoke ok")
