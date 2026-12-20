#!/usr/bin/env python3
"""Verify std.path lexical stem_or and with_extension_or helpers on interpreter and native backends."""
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


def ref_stem_or(path, fallback):
    if path == "" or "\x00" in path:
        return fallback
    base = ref_basename(path)
    ext = ref_extension(path)
    if ext == "":
        return base
    return base[:len(base) - len(ext) - 1]


def valid_ext(ext):
    if ext == "":
        return True
    if not (1 <= len(ext) <= 16):
        return False
    for byte in ext.encode("utf-8"):
        if not (48 <= byte <= 57 or 65 <= byte <= 90 or 97 <= byte <= 122):
            return False
    return True


def ref_with_extension_or(path, ext, fallback):
    if path == "" or "\x00" in path:
        return fallback
    if not valid_ext(ext):
        return fallback
    base = ref_basename(path)
    if base == "":
        return fallback
    directory = path[:len(path) - len(base)]
    pext = ref_extension(path)
    stem = base if pext == "" else base[:len(base) - len(pext) - 1]
    if ext == "":
        newbase = stem
    elif stem == "":
        newbase = "." + ext
    else:
        newbase = stem + "." + ext
    return directory + newbase


def anl_str(s):
    assert '"' not in s and "\\" not in s and "\n" not in s and "\r" not in s
    return '"' + s + '"'


tmp = Path(tempfile.mkdtemp(prefix="anlext-"))
nul_file = tmp / "nul.bin"
nul_file.write_bytes(b"a\x00b")
utf8_file = tmp / "utf8.bin"
utf8_file.write_bytes("é".encode("utf-8"))

stem_cases = [
    ("/a/b.tar.gz", "FB"),
    ("a/b", "FB"),
    ("a/b/", "FB"),
    ("foo.", "FB"),
    (".bashrc", "FB"),
    ("/a/.b.c", "FB"),
    ("", "FB"),
    ("file.txt", "FB"),
    ("a.b/c", "FB"),
    ("a/b/c.tar.gz", "FB"),
    ("a..", "FB"),
    (".", "FB"),
    ("..", "FB"),
    ("/", "FB"),
    ("a/b/.bashrc", "FB"),
    ("x", "FB"),
    ("a.b/c.d", "FB"),
    ("dir//sub/file.min.js", "FB"),
]

ext_cases = [
    ("/a/b/c.txt", "md", "FB"),
    ("a/b", "txt", "FB"),
    ("a/b.txt", "", "FB"),
    ("/a/b.tar.gz", "xz", "FB"),
    ("/a/b/", "txt", "FB"),
    (".bashrc", "txt", "FB"),
    ("a.txt", "", "FB"),
    ("a.txt", "TXT", "FB"),
    ("a", "x", "FB"),
    ("a.b", "b", "FB"),
    ("a.b", "B", "FB"),
    ("a.b", "", "FB"),
    ("a//b.txt", "md", "FB"),
    ("file.", "txt", "FB"),
    ("a/.bashrc", "", "FB"),
    (".bashrc", "", "FB"),
    ("/", "txt", "FB"),
    ("//", "txt", "FB"),
    ("dir/README", "MD", "FB"),
    ("dir/README", "", "FB"),
    ("/a/b/c", "a", "FB"),
    ("/a/b/c", "A" * 16, "FB"),
    ("/a/b/c", "A" * 17, "FB"),
    ("/a/b/c", ".", "FB"),
    ("/a/b/c", "/", "FB"),
    ("/a/b/c", " ", "FB"),
    ("/a/b/c", "#", "FB"),
    ("/a/b/c", "a_b", "FB"),
    ("/a/b/c", "a-b", "FB"),
    ("", "txt", "FB"),
    ("a.txt", "md", ""),
]

rng = random.Random(20261220)
path_chars = "abcXYZ019._-/ #"
ext_chars = "abZ09._-/ #"
random_cases = []
for _ in range(70):
    plen = rng.randrange(0, 18)
    path = "".join(rng.choice(path_chars) for _ in range(plen))
    if rng.randrange(6) == 0:
        ext = ""
    else:
        elen = rng.randrange(1, 19)
        ext = "".join(rng.choice(ext_chars) for _ in range(elen))
    random_cases.append((path, ext))

lines = [
    f'(anl 1 (module pathexttest)',
    f'  (import "{ROOT}/lib/std/path.anl" (only stem_or with_extension_or))',
    f'  (import "{ROOT}/lib/std/fs.anl" (only read_file))',
    f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    f'  (fn main (params) (ret u32) (effects io alloc)',
    f'    (let nul (call read_file "{nul_file}"))',
    f'    (let nonascii (call read_file "{utf8_file}"))',
]
expected = bytearray()

for path, fb in stem_cases:
    lines.append(f'    (call println_string (call stem_or {anl_str(path)} {anl_str(fb)}))')
    expected += ref_stem_or(path, fb).encode("utf-8") + b"\n"

lines.append('    (call println_string (call stem_or nul "FB"))')
expected += b"FB\n"

for path, ext, fb in ext_cases:
    lines.append(
        f'    (call println_string (call with_extension_or {anl_str(path)} {anl_str(ext)} {anl_str(fb)}))'
    )
    expected += ref_with_extension_or(path, ext, fb).encode("utf-8") + b"\n"

lines.append('    (call println_string (call with_extension_or nul "txt" "FB"))')
expected += b"FB\n"
lines.append('    (call println_string (call with_extension_or "a.txt" nul "FB"))')
expected += b"FB\n"

for path, ext in random_cases:
    lines.append(
        f'    (call println_string (call stem_or {anl_str(path)} "FB"))'
    )
    expected += ref_stem_or(path, "FB").encode("utf-8") + b"\n"
    lines.append(
        f'    (call println_string (call with_extension_or {anl_str(path)} {anl_str(ext)} "FB"))'
    )
    expected += ref_with_extension_or(path, ext, "FB").encode("utf-8") + b"\n"

lines.append(
    '    (call println_string (call with_extension_or "/a/b.txt" nonascii "FB"))'
)
expected += b"FB\n"
lines.append("    (return (const u32 0))))")

expected = bytes(expected)
src = tmp / "pathext.anl"
src.write_text("\n".join(lines) + "\n")

ri = subprocess.run(
    [str(ANLANG), "run", str(src)], cwd=str(ROOT),
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "pathext"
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
print("path extension smoke ok")
