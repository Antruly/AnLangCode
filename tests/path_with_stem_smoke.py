#!/usr/bin/env python3
"""Verify std.path lexical with_stem_or helper on interpreter and native backends."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def ref_basename(path):
    if path == "":
        return ""
    i = path.rfind("/")
    if i == -1:
        return path
    if i == len(path) - 1:
        return ""
    return path[i + 1:]


def ref_extension(path):
    if path == "":
        return ""
    dot = path.rfind(".")
    if dot == -1:
        return ""
    slash = path.rfind("/")
    if slash != -1 and dot < slash:
        return ""
    return path[dot + 1:]


def ref_with_stem_or(path, stem, fallback):
    if path == "" or "\x00" in path:
        return fallback
    if stem == "" or "/" in stem or "\x00" in stem or stem in (".", ".."):
        return fallback
    base = ref_basename(path)
    if base == "":
        return fallback
    directory = path[:len(path) - len(base)]
    ext = ref_extension(path)
    if ext == "":
        return directory + stem
    return directory + stem + "." + ext


def anl_str(s):
    assert '"' not in s and "\\" not in s and "\n" not in s and "\r" not in s
    return '"' + s + '"'


tmp = Path(tempfile.mkdtemp(prefix="anlstem-"))
nul_path_file = tmp / "nul_path.bin"
nul_path_file.write_bytes(b"a\x00b/c.txt")
nul_stem_file = tmp / "nul_stem.bin"
nul_stem_file.write_bytes(b"a\x00b")
utf8_stem_file = tmp / "utf8_stem.bin"
utf8_stem_file.write_bytes("名前".encode("utf-8"))

fixed_cases = [
    ("/a/b/c.txt", "d", "FB"),
    ("a/b", "x", "FB"),
    ("a/b.tar.gz", "x", "FB"),
    ("a.txt", "b", "FB"),
    ("/.bashrc", "x", "FB"),
    ("a/.bashrc", "cfg", "FB"),
    ("file.", "x", "FB"),
    ("dir//sub/file.min.js", "app", "FB"),
    ("a.b/c", "x", "FB"),
    ("/a/b.txt", "c.d", "FB"),
    ("a..", "x", "FB"),
    ("a/", "x", "FB"),
    ("/", "x", "FB"),
    ("//", "x", "FB"),
    ("", "x", "FB"),
    ("a/b", "", "FB"),
    ("a/b", "x/y", "FB"),
    ("a/b", ".", "FB"),
    ("a/b", "..", "FB"),
    ("a/b", "x", ""),
    ("a/b", "名前", "FB"),
]

rng = random.Random(20261221)
path_chars = "abcXYZ019._-/ #"
stem_chars = "abZ09._- #"
random_cases = []
for _ in range(100):
    plen = rng.randrange(0, 21)
    path = "".join(rng.choice(path_chars) for _ in range(plen))
    slen = rng.randrange(0, 13)
    stem = "".join(rng.choice(stem_chars) for _ in range(slen))
    roll = rng.randrange(6)
    if roll == 0:
        stem = "."
    elif roll == 1:
        stem = ".."
    elif roll == 2:
        pos = rng.randrange(0, len(stem) + 1)
        stem = stem[:pos] + "/" + stem[pos:]
    fallback = "FB" if rng.randrange(2) == 0 else ""
    random_cases.append((path, stem, fallback))

lines = [
    '(anl 1 (module pathstemtest)',
    f'  (import "{ROOT}/lib/std/path.anl" (only with_stem_or))',
    f'  (import "{ROOT}/lib/std/fs.anl" (only read_file))',
    f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    '  (fn main (params) (ret u32) (effects io alloc)',
    f'    (let nulpath (call read_file "{nul_path_file}"))',
    f'    (let nulstem (call read_file "{nul_stem_file}"))',
    f'    (let utf8stem (call read_file "{utf8_stem_file}"))',
]
expected = bytearray()

for path, stem, fb in fixed_cases:
    lines.append(
        f'    (call println_string (call with_stem_or {anl_str(path)} {anl_str(stem)} {anl_str(fb)}))'
    )
    expected += ref_with_stem_or(path, stem, fb).encode("utf-8") + b"\n"

lines.append('    (call println_string (call with_stem_or nulpath "x" "FB"))')
expected += ref_with_stem_or("a\x00b/c.txt", "x", "FB").encode("utf-8") + b"\n"
lines.append('    (call println_string (call with_stem_or "a/b.txt" nulstem "FB"))')
expected += ref_with_stem_or("a/b.txt", "a\x00b", "FB").encode("utf-8") + b"\n"
lines.append('    (call println_string (call with_stem_or "a/b.txt" utf8stem "FB"))')
expected += ref_with_stem_or("a/b.txt", "名前", "FB").encode("utf-8") + b"\n"

for path, stem, fb in random_cases:
    lines.append(
        f'    (call println_string (call with_stem_or {anl_str(path)} {anl_str(stem)} {anl_str(fb)}))'
    )
    expected += ref_with_stem_or(path, stem, fb).encode("utf-8") + b"\n"

lines.append("    (return (const u32 0))))")

expected = bytes(expected)
src = tmp / "pathstem.anl"
src.write_text("\n".join(lines) + "\n")

ri = subprocess.run(
    [str(ANLANG), "run", str(src)], cwd=str(ROOT),
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "pathstem"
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
print("path with stem smoke ok")
