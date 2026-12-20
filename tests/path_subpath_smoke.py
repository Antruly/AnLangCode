#!/usr/bin/env python3
"""Verify std.path lexical paths_equal and is_subpath predicates on interpreter and native backends."""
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


def ref_paths_equal(a, b):
    na = ref_normalize(a)
    nb = ref_normalize(b)
    if na is None or nb is None:
        return False
    return na == nb


def ref_is_subpath(parent, child):
    np = ref_normalize(parent)
    nc = ref_normalize(child)
    if np is None or nc is None:
        return False
    if np == nc:
        return True
    pa = np.startswith("/")
    ca = nc.startswith("/")
    if pa != ca:
        return False
    if pa and np == "/":
        return True
    if (not pa) and np == ".":
        return not (nc == ".." or nc.startswith("../"))
    return len(nc) > len(np) and nc[:len(np)] == np and nc[len(np)] == "/"


def anl_str(s):
    assert '"' not in s and "\\" not in s and "\n" not in s and "\r" not in s
    return '"' + s + '"'


tmp = Path(tempfile.mkdtemp(prefix="anlsub-"))
nul_a_file = tmp / "nul_a.bin"
nul_a_file.write_bytes(b"a\x00b")
nul_parent_file = tmp / "nul_parent.bin"
nul_parent_file.write_bytes(b"/x\x00y")
nul_child_file = tmp / "nul_child.bin"
nul_child_file.write_bytes(b"/x\x00y/z")

equal_fixed = [
    ("/a/./b", "/a/b/"),
    ("/a/b", "/a/c"),
    ("", ""),
    ("a//b/./c", "a/b/c"),
    ("/a/../a", "/a"),
    ("a", "/a"),
    ("a/..", "."),
    ("", "/"),
]

subpath_fixed = [
    ("/a/b", "/a/b/c"),
    ("/a/b", "/a/bc"),
    ("/a/", "/a/b/"),
    ("/", "/x"),
    ("a", "a/b"),
    ("a", "ab"),
    ("a/b", "a"),
    ("/a", "a/b"),
    ("/a/../a", "/a/x"),
    (".", "a"),
    (".", "../a"),
    ("/a/b/", "/a/b/c/"),
    ("/", "/a/b/c"),
    ("/a", "/"),
    ("a/b", "a/b/.."),
    ("..", "../a"),
]

rng = random.Random(20261220)
seg_pool = ["a", "b", "c", "x", "y", "0", "abc", ".", "..", ""]


def random_path():
    count = rng.randrange(1, 7)
    segs = [rng.choice(seg_pool) for _ in range(count)]
    s = ("/" if rng.randrange(2) == 0 else "") + "/".join(segs)
    if rng.randrange(4) == 0:
        s += "/"
    return s


random_cases = []
for _ in range(100):
    random_cases.append((random_path(), random_path()))

lines = [
    "(anl 1 (module pathsubtest)",
    f'  (import "{ROOT}/lib/std/path.anl" (only paths_equal is_subpath))',
    f'  (import "{ROOT}/lib/std/fs.anl" (only read_file))',
    f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    "  (fn main (params) (ret u32) (effects io alloc)",
    f'    (let nul_a (call read_file "{nul_a_file}"))',
    f'    (let nul_parent (call read_file "{nul_parent_file}"))',
    f'    (let nul_child (call read_file "{nul_child_file}"))',
]
expected = bytearray()


def emit(fn, arg1, arg2, result):
    lines.append(
        f'    (call println_string (select (call {fn} {arg1} {arg2}) "1" "0"))'
    )
    expected.extend(b"1\n" if result else b"0\n")


for a, b in equal_fixed:
    emit("paths_equal", anl_str(a), anl_str(b), ref_paths_equal(a, b))

for parent, child in subpath_fixed:
    emit("is_subpath", anl_str(parent), anl_str(child), ref_is_subpath(parent, child))

emit("paths_equal", "nul_a", "nul_a", False)
emit("paths_equal", "nul_a", '"/a"', False)
emit("is_subpath", "nul_parent", "nul_child", False)
emit("is_subpath", '"/a"', "nul_a", False)

for a, b in random_cases:
    emit("paths_equal", anl_str(a), anl_str(b), ref_paths_equal(a, b))
    emit("is_subpath", anl_str(a), anl_str(b), ref_is_subpath(a, b))

lines.append("    (return (const u32 0)))")
lines.append(")")

expected = bytes(expected)
src = tmp / "pathsub.anl"
src.write_text("\n".join(lines) + "\n")

ri = subprocess.run(
    [str(ANLANG), "run", str(src)], cwd=str(ROOT),
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "pathsub"
rb = subprocess.run(
    [str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT),
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode())
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run(
    [str(exe)], cwd=str(ROOT),
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("expected:", expected)
    print("interp:", out)
    print("native:", rn.stdout)
    print(ri.stderr.decode())
    print(rn.stderr.decode())
    sys.exit(1)
print("path subpath smoke ok")
