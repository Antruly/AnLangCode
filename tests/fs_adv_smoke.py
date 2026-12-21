#!/usr/bin/env python3
"""Verify std.fs traversal, glob, metadata, temp and cleanup helpers on both backends."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

tmp = Path(tempfile.mkdtemp(prefix="anlfsadv-"))
fx = tmp / "fx"
root = fx / "tree"
nul_file = fx / "nul.bin"
outside = fx / "outside.txt"
rt = fx / "rt"
rt_file = fx / "single.txt"
perm = fx / "perm"
bytesdir = fx / "bytesdir"
perm_test = os.geteuid() != 0

def reset_fixtures():
    if (perm / "locked").exists():
        try:
            os.chmod(perm / "locked", 0o755)
        except OSError:
            pass
    shutil.rmtree(fx, ignore_errors=True)
    root.mkdir(parents=True)
    (root / "A.txt").write_text("alpha")
    (root / "a.txt").write_text("aa")
    (root / "b.bin").write_bytes(b"\x00\x01\x02")
    (root / "sub").mkdir()
    (root / "sub" / "x.txt").write_text("xx")
    (root / "sub" / "deep").mkdir()
    (root / "sub" / "deep" / "y.txt").write_text("yyy")
    os.symlink("A.txt", root / "link_ok")
    os.symlink("missing-target", root / "link_bad")
    os.symlink(".", root / "loop")
    os.symlink("selfloop", root / "selfloop")
    os.symlink("sub", root / "dirlink")
    nul_file.write_bytes(b"no\x00pe")
    outside.write_text("keep")
    (rt / "sub").mkdir(parents=True)
    (rt / "f.txt").write_text("f")
    (rt / "sub" / "g.txt").write_text("g")
    os.symlink(outside, rt / "outlink")
    os.symlink("missing", rt / "dangling")
    os.symlink(".", rt / "loop")
    (perm / "locked").mkdir(parents=True)
    (perm / "ok.txt").write_text("ok")
    (perm / "z.txt").write_text("z")
    (perm / "locked" / "secret.txt").write_text("secret")
    if perm_test:
        os.chmod(perm / "locked", 0)
    bytesdir.mkdir()
    fd = os.open(os.path.join(os.fsencode(bytesdir), b"bad\xff.txt"),
                 os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    os.close(fd)
    rt_file.write_text("single")

reset_fixtures()

expected = bytearray()
labels = []
curr_label = ""
sections = []
current = []

def start_section(name):
    global current
    current = []
    sections.append((name, current))

def out(s):
    current.append(s)

def expect(s):
    global curr_label
    if isinstance(s, bytes):
        expected.extend(s)
        cnt = s.count(b"\n") + 1
    else:
        expected.extend(s.encode("utf-8"))
        cnt = s.count("\n") + 1
    expected.extend(b"\n")
    for _ in range(cnt):
        labels.append(curr_label)

def emit_string(expr, want):
    global curr_label
    curr_label = expr
    out(f"    (call println_string {expr})")
    expect(want)

def emit_bool(expr, want):
    global curr_label
    curr_label = expr
    out(f"    (call println_bool {expr})")
    expect("true" if want else "false")

def emit_i64(expr, want):
    global curr_label
    curr_label = expr
    out(f"    (call println_i64 {expr})")
    expect(str(want))

def emit_err(expr, want_name):
    emit_string(
        f"(match {expr} (ok v) \"OK\" (err e) (call error_name e))",
        want_name,
    )

header = f'''(anl 1 (module fsadvtest)
  (import "{ROOT}/lib/std/fs.anl"
    (only list_dir_result readdir_result readdir_or readdir
          readdir_entries_result readdir_entries_or readdir_entries
          kind_result kind_name lexists target_kind realpath_result canonical_result
          size_result size_or mtime_result mtime_or mode_result mode_or
          chmod_result mkdir_mode_result rmdir_result rename_result symlink_result
          walk_entries_result walk_entries_skip_result walk_entries_policy_result
          walk_entries_or walk_entries walk_entries_skip_or
          walk_error_abort walk_error_skip
          glob_result glob_or glob
          temp_dir_result temp_dir_or temp_file_result temp_file_or
          temp_file_write_result temp_file_write_or
          remove_tree_result remove_tree
          error_name write_file read_file write_file_result read_file_result
          remove_result is_dir is_file mode kind))
  (import "{ROOT}/lib/std/path.anl"
    (only glob_match_path join_confined_or join_normalized_or is_confined_relative
          normalize_or join))
  (import "{ROOT}/lib/std/string.anl" (only println_string equals repeat))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
'''
sections = []
current = []
def start_section(name):
    global current
    current = []
    sections.append((name, current))
def out(s):
    current.append(s)
start_section("t_readdir_walk")
# --- readdir / list_dir ---
emit_string(f'(call readdir "{root}")', "A.txt\na.txt\nb.bin\ndirlink\nlink_bad\nlink_ok\nloop\nselfloop\nsub")
emit_string(
    f'(match (call readdir_result "{root}") (ok v) v (err e) (call error_name e))',
    "A.txt\na.txt\nb.bin\ndirlink\nlink_bad\nlink_ok\nloop\nselfloop\nsub")
emit_string(f'(call readdir_or "{root}/missing" "FB")', "FB")
emit_string(
    f'(match (call list_dir_result "{root}/A.txt") (ok v) v (err e) (call error_name e))',
    "ENOTDIR")
emit_err(f'(call list_dir_result "{root}/missing")', "ENOENT")
root_entries = ("1\tA.txt\n1\ta.txt\n1\tb.bin\n3\tdirlink\n3\tlink_bad\n"
                "3\tlink_ok\n3\tloop\n3\tselfloop\n2\tsub")
emit_string(f'(call readdir_entries "{root}")', root_entries)
emit_string(
    f'(match (call readdir_entries_result "{root}") (ok v) v (err e) (call error_name e))',
    root_entries)
emit_string(f'(call readdir_entries_or "{root}/missing" "FB")', "FB")
emit_err(f'(call readdir_entries_result "{root}/missing")', "ENOENT")
emit_err(f'(call readdir_entries_result "{root}/A.txt")', "ENOTDIR")
emit_string(f'(call readdir "{bytesdir}")', b"bad\xff.txt")
emit_string(f'(call readdir_entries "{bytesdir}")', b"1\tbad\xff.txt")

# --- walk depth, deterministic order, symlink cycles ---
emit_string(f'(call walk_entries "{root}" (const u32 0) (const u32 100))',
            "1\tA.txt\n1\ta.txt\n1\tb.bin\n3\tdirlink\n3\tlink_bad\n"
            "3\tlink_ok\n3\tloop\n3\tselfloop\n2\tsub")
walk1 = ("1\tA.txt\n1\ta.txt\n1\tb.bin\n3\tdirlink\n3\tlink_bad\n"
         "3\tlink_ok\n3\tloop\n3\tselfloop\n2\tsub\n2\tsub/deep\n1\tsub/x.txt")
emit_string(f'(call walk_entries "{root}" (const u32 1) (const u32 100))', walk1)
walk2 = ("1\tA.txt\n1\ta.txt\n1\tb.bin\n3\tdirlink\n3\tlink_bad\n"
         "3\tlink_ok\n3\tloop\n3\tselfloop\n2\tsub\n2\tsub/deep\n1\tsub/deep/y.txt\n1\tsub/x.txt")
emit_string(
    f'(match (call walk_entries_result "{root}" (const u32 2) (const u32 100)) (ok v) v (err e) (call error_name e))',
    walk2)
emit_string(
    f'(match (call walk_entries_result "{root}" (const u32 64) (const u32 100)) (ok v) v (err e) (call error_name e))',
    walk2)
emit_string(f'(call walk_entries_or "{root}" (const u32 0) (const u32 100) "FB")',
            "1\tA.txt\n1\ta.txt\n1\tb.bin\n3\tdirlink\n3\tlink_bad\n"
            "3\tlink_ok\n3\tloop\n3\tselfloop\n2\tsub")
emit_err(f'(call walk_entries_result "{root}" (const u32 65) (const u32 100))', "EINVAL")
emit_err(f'(call walk_entries_result "{root}" (const u32 0) (const u32 0))', "EINVAL")
emit_err(f'(call walk_entries_result "{root}" (const u32 0) (const u32 100001))', "EINVAL")
emit_err(f'(call walk_entries_result "{root}" (const u32 5) (const u32 3))', "EOVERFLOW")
emit_err(f'(call walk_entries_result "{root}/missing" (const u32 2) (const u32 100))', "ENOENT")
emit_err(f'(call walk_entries_result "{root}/A.txt" (const u32 2) (const u32 100))', "ENOTDIR")
emit_i64("(cast wrap i64 (call walk_error_abort))", 0)
emit_i64("(cast wrap i64 (call walk_error_skip))", 1)

if perm_test:
    emit_err(f'(call walk_entries_result "{perm}" (const u32 3) (const u32 100))', "EACCES")
    perm_lines = "2\tlocked\n1\tok.txt\n1\tz.txt"
    emit_string(f'(call walk_entries_skip_or "{perm}" (const u32 3) (const u32 100) "FB")', perm_lines)
    emit_string(
        f'(match (call walk_entries_policy_result "{perm}" (const u32 3) (const u32 100) (const u32 1)) (ok v) v (err e) (call error_name e))',
        perm_lines)
    emit_err(f'(call readdir_entries_result "{perm}/locked")', "EACCES")
    emit_err(f'(call walk_entries_policy_result "{perm}" (const u32 3) (const u32 100) (const u32 2))', "EINVAL")

start_section("t_glob_path")
# --- glob matching ---
glob_cases = [
    ('"*.txt"', '"a.txt"', True),
    ('"*.txt"', '"sub/a.txt"', False),
    ('"**/*.txt"', '"a.txt"', True),
    ('"**/*.txt"', '"sub/deep/y.txt"', True),
    ('"a/**/b"', '"a/b"', True),
    ('"a/**/b"', '"a/x/y/b"', True),
    ('"a/**/b"', '"a/x/y/c"', False),
    ('"sub/**"', '"sub"', True),
    ('"sub/**"', '"sub/x.txt"', True),
    ('"**"', '""', True),
    ('""', '""', True),
    ('""', '"a"', False),
    ('"[ab].txt"', '"a.txt"', True),
    ('"[!ab].txt"', '"c.txt"', True),
    ('"[!ab].txt"', '"a.txt"', False),
    ('"[a-z]*"', '"hello"', True),
    ('"[a-z]*"', '"Hello"', False),
    ('"[!a-c]x"', '"dx"', True),
    ('"[!a-c]x"', '"bx"', False),
    (r'"a\\*b"', '"a*b"', True),
    (r'"a\\*b"', '"axb"', False),
    ('"[abc"', '"[abc"', True),
    ('"[abc"', '"abc"', False),
    ('"?"', '"x"', True),
    ('"?"', '"xy"', False),
    ('"?/?"', '"a/b"', True),
]
for pat, name, want in glob_cases:
    emit_bool(f"(call glob_match_path {pat} {name})", want)
emit_bool('(call glob_match_path (call read_file "' + str(nul_file) + '") "abc")', False)
emit_bool('(call glob_match_path "*" (call read_file "' + str(nul_file) + '"))', False)

emit_string(
    f'(match (call glob_result "{root}" "**/*.txt" (const u32 8) (const u32 100)) (ok v) v (err e) (call error_name e))',
    "A.txt\na.txt\nsub/deep/y.txt\nsub/x.txt")
emit_string(
    f'(match (call glob_result "{root}" "*.txt" (const u32 8) (const u32 100)) (ok v) v (err e) (call error_name e))',
    "A.txt\na.txt")
emit_string(f'(call glob "{root}" "**/x.*" (const u32 8) (const u32 100))',
            "sub/x.txt")
emit_string(f'(call glob_or "{root}" "*.bin" (const u32 8) (const u32 100) "FB")', "b.bin")
emit_string(
    f'(match (call glob_result "{root}" "sub/**" (const u32 8) (const u32 100)) (ok v) v (err e) (call error_name e))',
    "sub\nsub/deep\nsub/deep/y.txt\nsub/x.txt")
emit_string(f'(call glob "{root}" "*.nope" (const u32 8) (const u32 100))', "")
emit_err(f'(call glob_result "{root}/missing" "*.txt" (const u32 8) (const u32 100))', "ENOENT")
emit_err(f'(call glob_result "{root}" (call read_file "{nul_file}") (const u32 8) (const u32 100))', "EINVAL")

# --- safe path joins ---
emit_string(f'(call join_confined_or "/root" "a/../b" "FB")', "/root/b")
emit_string(f'(call join_confined_or "/root" "../etc" "FB")', "FB")
emit_string(f'(call join_confined_or "/root" "a/../../etc" "FB")', "FB")
emit_string(f'(call join_confined_or "/root" "/abs" "FB")', "FB")
emit_string(f'(call join_confined_or "/root" "..x" "FB")', "/root/..x")
emit_string(f'(call join_confined_or "/root/" "sub" "FB")', "/root/sub")
emit_string(f'(call join_confined_or "rel" "sub" "FB")', "rel/sub")
emit_string(f'(call join_confined_or "rel" "../rel2" "FB")', "FB")
emit_string(f'(call join_confined_or "" "a" "FB")', "FB")
emit_string(f'(call join_confined_or "/root" (call read_file "{nul_file}") "FB")', "FB")
emit_string(f'(call join_normalized_or "/root" "sub/../b" "FB")', "/root/b")
emit_string(f'(call join_normalized_or "/root" "/abs" "FB")', "FB")
emit_string(f'(call join_normalized_or "/root" "" "FB")', "FB")
for p, want in [("a/b", True), (".", True), ("a/../b", True), ("../a", False),
                ("..", False), ("/a", False), ("", False), ("a/../../b", False)]:
    emit_bool(f'(call is_confined_relative "{p}")', want)
emit_string(f'(call normalize_or "/root/../etc" "FB")', "/etc")
emit_string(f'(call join "/root" "sub")', "/root/sub")

start_section("t_meta")
# --- metadata and result helpers ---
emit_i64(f'(match (call kind_result "{root}/A.txt") (ok v) v (err e) e)', 1)
emit_i64(f'(match (call kind_result "{root}/sub") (ok v) v (err e) e)', 2)
emit_i64(f'(match (call kind_result "{root}/link_ok") (ok v) v (err e) e)', 3)
emit_i64(f'(match (call kind_result "{root}/link_bad") (ok v) v (err e) e)', 3)
emit_err(f'(call kind_result "{root}/missing")', "ENOENT")
for k, name in [(0, "missing"), (1, "file"), (2, "dir"), (3, "symlink"), (4, "other"), (9, "unknown")]:
    emit_string(f'(call kind_name (const i64 {k}))', name)
emit_bool(f'(call lexists "{root}")', True)
emit_bool(f'(call lexists "{root}/missing")', False)
emit_bool(f'(call lexists "{root}/link_bad")', True)
emit_i64(f'(call target_kind "{root}/A.txt")', 1)
emit_i64(f'(call target_kind "{root}/link_ok")', 1)
emit_i64(f'(call target_kind "{root}/link_bad")', 0)
emit_i64(f'(call target_kind "{root}/loop")', 2)
emit_i64(f'(call target_kind "{root}/selfloop")', 0)
emit_i64(f'(call target_kind "{root}/dirlink")', 2)
emit_i64(f'(call target_kind "{root}/missing")', 0)
emit_i64(f'(match (call size_result "{root}/A.txt") (ok v) v (err e) e)', 5)
emit_err(f'(call size_result "{root}/missing")', "ENOENT")
emit_err(f'(call size_result "{root}/link_bad")', "ENOENT")
emit_i64(f'(call size_or "{root}/missing" (const i64 99))', 99)
emit_i64(f'(call size_or "{root}/A.txt" (const i64 -1))', 5)
emit_bool(f'(match (call mtime_result "{root}/A.txt") (ok v) (gt v (const i64 0)) (err e) (const bool false))', True)
emit_err(f'(call mtime_result "{root}/missing")', "ENOENT")
emit_i64(f'(call mtime_or "{root}/missing" (const i64 -7))', -7)
emit_bool(f'(match (call chmod_result "{root}/A.txt" (const u32 384)) (ok v) v (err e) (const bool false))', True)
emit_i64(f'(match (call mode_result "{root}/A.txt") (ok v) (band v (const i64 511)) (err e) e)', 384)
emit_err(f'(call mode_result "{root}/missing")', "ENOENT")
emit_i64(f'(call mode_or "{root}/missing" (const i64 -1))', -1)
emit_err(f'(call chmod_result "{root}/missing" (const u32 384))', "ENOENT")

resolved_root = os.path.realpath(root)
emit_string(
    f'(match (call realpath_result "{root}/sub/..") (ok v) v (err e) (call error_name e))',
    resolved_root)
emit_string(
    f'(match (call canonical_result "{root}/link_ok") (ok v) v (err e) (call error_name e))',
    os.path.realpath(root / "A.txt"))
emit_err(f'(call realpath_result "{root}/link_bad")', "ENOENT")
emit_err(f'(call realpath_result "{root}/selfloop")', "ELOOP")
emit_err(f'(call realpath_result "{root}/missing")', "ENOENT")

start_section("t_ops")
ops = fx / "ops"
ops_s = str(ops)
emit_bool(f'(match (call mkdir_mode_result "{ops_s}" (const u32 448)) (ok v) v (err e) (const bool false))', True)
emit_i64(f'(band (call mode "{ops_s}") (const i64 511))', 448)
emit_err(f'(call mkdir_mode_result "{ops_s}" (const u32 448))', "EEXIST")
emit_bool(f'(match (call write_file_result "{ops_s}/a" "data") (ok v) v (err e) (const bool false))', True)
emit_bool(f'(match (call rename_result "{ops_s}/a" "{ops_s}/b") (ok v) v (err e) (const bool false))', True)
emit_bool(f'(call lexists "{ops_s}/a")', False)
emit_bool(f'(call lexists "{ops_s}/b")', True)
emit_bool(f'(match (call rename_result "{ops_s}/b" "{ops_s}/a") (ok v) v (err e) (const bool false))', True)
emit_err(f'(call rename_result "{ops_s}/missing" "{ops_s}/x")', "ENOENT")
emit_bool(f'(match (call symlink_result "a" "{ops_s}/link") (ok v) v (err e) (const bool false))', True)
emit_i64(f'(call kind (str.concat "{ops_s}" "/link"))', 3)
emit_err(f'(call symlink_result "a" "{ops_s}/link")', "EEXIST")
emit_err(f'(call symlink_result (call read_file "{nul_file}") "{ops_s}/nlink")', "EINVAL")
emit_err(f'(call symlink_result "a" (call read_file "{nul_file}"))', "EINVAL")
emit_bool(f'(match (call rmdir_result "{ops_s}") (ok v) (const bool false) (err e) (const bool true))', True)
emit_err(f'(call rmdir_result "{tmp}/no-such-dir")', "ENOENT")
emit_bool(f'(match (call remove_tree_result "{ops_s}") (ok v) v (err e) (const bool false))', True)
emit_bool(f'(call lexists "{ops_s}")', False)

newdir = fx / "newdir"
newdir_s = str(newdir)
emit_bool(f'(match (call mkdir_mode_result "{newdir_s}" (const u32 448)) (ok v) v (err e) (const bool false))', True)
emit_i64(f'(match (call mode_result "{newdir_s}") (ok v) (band v (const i64 511)) (err e) e)', 448)
emit_bool(f'(match (call rmdir_result "{newdir_s}") (ok v) v (err e) (const bool false))', True)
emit_bool(f'(call lexists "{newdir_s}")', False)
emit_err(f'(call rmdir_result "{newdir_s}")', "ENOENT")

start_section("t_invalid")
# --- invalid inputs: NUL and oversized paths ---
out("    (let nul (call read_file \"" + str(nul_file) + "\"))")
out('    (let long (call repeat "a" (const u64 4097)))')
emit_err('(call list_dir_result nul)', "EINVAL")
emit_err('(call readdir_entries_result nul)', "EINVAL")
emit_err('(call walk_entries_result nul (const u32 1) (const u32 10))', "EINVAL")
emit_err('(call walk_entries_result long (const u32 1) (const u32 10))', "ENAMETOOLONG")
emit_err('(call kind_result nul)', "EINVAL")
emit_err('(call kind_result long)', "ENAMETOOLONG")
emit_err('(call size_result nul)', "EINVAL")
emit_err('(call size_result long)', "ENAMETOOLONG")
emit_err('(call realpath_result nul)', "EINVAL")
emit_err('(call chmod_result long (const u32 384))', "ENAMETOOLONG")
emit_bool('(call lexists nul)', False)
emit_bool('(call lexists long)', False)
emit_i64('(call target_kind nul)', 0)
emit_i64('(call target_kind long)', 0)

start_section("t_temp")
# --- secure temp dirs/files and cleanup ---
out('    (let nul (call read_file "' + str(nul_file) + '"))')
out(f'    (let td1 (match (call temp_dir_result "{tmp}" "adv-") (ok v) v (err e) ""))')
emit_bool('(call is_dir td1)', True)
emit_i64('(band (call mode td1) (const i64 511))', 448)
out('    (let td1f (str.concat td1 "/inside.txt"))')
emit_bool('(match (call write_file_result td1f "data") (ok v) v (err e) (const bool false))', True)
out('    (let td1s (str.concat td1 "/sub"))')
emit_bool(f'(match (call mkdir_mode_result td1s (const u32 448)) (ok v) v (err e) (const bool false))', True)
out('    (let td1sf (str.concat td1s "/f"))')
emit_bool('(match (call write_file_result td1sf "nested") (ok v) v (err e) (const bool false))', True)
emit_string('(call walk_entries td1 (const u32 2) (const u32 100))',
            "1\tinside.txt\n2\tsub\n1\tsub/f")
emit_bool('(match (call remove_tree_result td1) (ok v) v (err e) (const bool false))', True)
emit_bool('(call lexists td1)', False)
emit_err('(call remove_tree_result td1)', "ENOENT")

out(f'    (let td2 (match (call temp_dir_result "{tmp}" "adv-") (ok v) v (err e) ""))')
emit_bool('(and (call is_dir td2) (not (str.eq td1 td2)))', True)
emit_bool('(call remove_tree td2)', True)
emit_bool('(call lexists td2)', False)
out(f'    (let td3 (call temp_dir_or "{tmp}" "adv-" "FB"))')
emit_bool('(not (str.eq td3 ""))', True)
emit_bool('(call remove_tree td3)', True)
emit_err(f'(call temp_dir_result "{tmp}/missing-base" "adv-")', "ENOENT")
emit_err(f'(call temp_dir_result "{tmp}" "bad/prefix")', "EINVAL")
emit_err(f'(call temp_dir_result "{tmp}" "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")', "EINVAL")
emit_err('(call temp_dir_result nul "adv-")', "EINVAL")

out(f'    (let tf1 (match (call temp_file_result "{tmp}" "f-") (ok v) v (err e) ""))')
emit_bool('(call lexists tf1)', True)
emit_i64('(call target_kind tf1)', 1)
emit_i64('(band (call mode tf1) (const i64 511))', 384)
emit_i64('(call size_or tf1 (const i64 -1))', 0)
emit_bool('(match (call remove_result tf1) (ok v) v (err e) (const bool false))', True)
emit_bool('(call lexists tf1)', False)

out(f'    (let tw1 (match (call temp_file_write_result "{tmp}" "w-" "hello-temp") (ok v) v (err e) ""))')
emit_string('(call read_file tw1)', "hello-temp")
emit_i64('(band (call mode tw1) (const i64 511))', 384)
emit_i64('(call size_or tw1 (const i64 -1))', 10)
emit_bool('(match (call remove_result tw1) (ok v) v (err e) (const bool false))', True)
emit_bool('(call lexists tw1)', False)
out(f'    (let tw2 (match (call temp_file_write_result "{tmp}" "w-" "") (ok v) v (err e) ""))')
emit_i64('(call size_or tw2 (const i64 -1))', 0)
emit_bool('(call remove_tree tw2)', True)
out(f'    (let tw3 (call temp_file_write_or "{tmp}" "wo-" "xyz" "FB"))')
emit_string('(call read_file tw3)', "xyz")
emit_bool('(call remove_tree tw3)', True)
emit_err(f'(call temp_file_result "{tmp}/missing-base" "f-")', "ENOENT")
emit_err(f'(call temp_file_result "{tmp}" "bad/prefix")', "EINVAL")
emit_err(f'(call temp_file_result "{root}/A.txt" "f-")', "ENOTDIR")
emit_err('(call temp_file_result nul "f-")', "EINVAL")
out(f'    (let tfo (call temp_file_or "{tmp}" "or-" "FB"))')
emit_bool('(not (str.eq tfo ""))', True)
emit_bool('(call remove_tree tfo)', True)

start_section("t_cleanup")
# --- remove_tree symlink safety ---
out('    (let nul (call read_file "' + str(nul_file) + '"))')
out('    (let long (call repeat "a" (const u64 4097)))')
rt_s = str(rt)
emit_bool(f'(match (call remove_tree_result "{rt_s}") (ok v) v (err e) (const bool false))', True)
emit_bool(f'(call lexists "{rt_s}")', False)
emit_string(f'(call read_file "{outside}")', "keep")
emit_bool(f'(call lexists "{outside}")', True)
emit_err('(call remove_tree_result "/")', "EINVAL")
emit_err('(call remove_tree_result ".")', "EINVAL")
emit_err('(call remove_tree_result "..")', "EINVAL")
emit_err('(call remove_tree_result "a/../../etc")', "EINVAL")
emit_bool(f'(match (call remove_tree_result "{rt_file}") (ok v) v (err e) (const bool false))', True)
emit_bool(f'(call lexists "{rt_file}")', False)
emit_err(f'(call remove_tree_result "{tmp}/missing-rt")', "ENOENT")
emit_err('(call remove_tree_result nul)', "EINVAL")
emit_err('(call remove_tree_result long)', "ENAMETOOLONG")

# policy wrappers on skip result already covered; abort wrapper error
emit_err(f'(call walk_entries_policy_result "{root}/missing" (const u32 1) (const u32 10) (call walk_error_abort))', "ENOENT")

expected = bytes(expected)

program = [header]
for name, body in sections:
    program.append(f"  (fn {name}\n    (params) (ret unit) (effects io alloc)")
    program.extend(body)
    program.append("    (return (const unit)))")
program.append("  (fn main (params) (ret u32) (effects io alloc)")
for name, _ in sections:
    program.append(f"    (call {name})")
program.append("    (return (const u32 0)))\n)")
source = "\n".join(program) + "\n"
src = tmp / "fsadv.anl"
src.write_text(source)

def run_interp():
    reset_fixtures()
    return subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)

def run_native():
    reset_fixtures()
    exe = tmp / "fsadv"
    rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print(rb.stderr.decode("utf-8", "replace"))
        return None, rb
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=env)
    return rn, rb

ok = True
try:
    ri = run_interp()
    iout = ri.stdout
    if iout == expected + b"0\n":
        iout = expected
    rn, rb = run_native()
    if ri.returncode != 0 or rb.returncode != 0 or rn is None:
        print("interp stderr:", ri.stderr.decode("utf-8", "replace"))
        print("build stderr:", rb.stderr.decode("utf-8", "replace"))
        ok = False
    else:
        nout = rn.stdout
        if nout == expected + b"0\n":
            nout = expected
        if "AddressSanitizer" in rn.stderr.decode("utf-8", "replace") or "LeakSanitizer" in rn.stderr.decode("utf-8", "replace"):
            print("native sanitizer error:", rn.stderr.decode("utf-8", "replace"))
            ok = False
        if iout != expected or nout != expected or rn.returncode != 0:
            print("expected bytes:", len(expected), "interp:", len(iout), "native:", len(nout))
            # show first differing line
            el = expected.split(b"\n")
            il = iout.split(b"\n")
            nl = nout.split(b"\n")
            for idx in range(max(len(el), len(il), len(nl))):
                e = el[idx] if idx < len(el) else b"<missing>"
                i = il[idx] if idx < len(il) else b"<missing>"
                n = nl[idx] if idx < len(nl) else b"<missing>"
                if e != i or e != n:
                    print("first diff line", idx + 1)
                    print(" label   :", labels[idx] if idx < len(labels) else "?")
                    print(" expected:", e)
                    print(" interp  :", i)
                    print(" native  :", n)
                    for k in range(max(0, idx - 3), min(len(el), idx + 3)):
                        print("  ctx", k + 1, "exp", el[k] if k < len(el) else b"<missing>",
                              "int", il[k] if k < len(il) else b"<missing>",
                              "nat", nl[k] if k < len(nl) else b"<missing>")
                    break
            print("interp stderr:", ri.stderr.decode("utf-8", "replace"))
            print("native stderr:", rn.stderr.decode("utf-8", "replace"))
            ok = False
    if ok:
        print("fs adv smoke ok")
finally:
    if perm_test:
        try:
            os.chmod(perm / "locked", 0o755)
        except OSError:
            pass
    shutil.rmtree(tmp, ignore_errors=True)
if not ok:
    sys.exit(1)
