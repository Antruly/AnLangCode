#!/usr/bin/env python3
"""Verify std.os stat metadata and filesystem path primitives on interpreter and native."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, **kwargs):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **kwargs)


def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def check_asan_stderr(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def check_backends(name, src, expected):
    checked = run([str(ANLANG), "check", str(src)])
    if checked.returncode != 0 or checked.stderr.strip():
        fail(f"{name}: check failed", checked.stdout, checked.stderr)
    interp = run([str(ANLANG), "run", str(src)])
    out = interp.stdout
    if out == expected + b"0\n":
        out = expected
    if interp.returncode != 0 or out != expected or interp.stderr.strip():
        fail(f"{name}: interpreter mismatch",
             f"rc={interp.returncode}",
             f"stdout={out!r}",
             f"stderr={interp.stderr!r}")
    exe = tmp / name
    built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail(f"{name}: native build failed", built.stdout, built.stderr)
    native = run([str(exe)], env=asan_env())
    check_asan_stderr(name, native.stderr)
    if native.returncode != 0 or native.stdout != expected or native.stderr.strip():
        fail(f"{name}: native mismatch",
             f"rc={native.returncode}",
             f"stdout={native.stdout!r}",
             f"stderr={native.stderr!r}")


tmp = Path(tempfile.mkdtemp(prefix="anlosmeta-"))
try:
    base = tmp / "sandbox"
    base.mkdir()
    p_file = base / "file"
    p_dir = base / "dir"
    p_link = base / "link"
    p_missing = base / "missing"
    p_rold = base / "r_old"
    p_rnew = base / "r_new"
    p_m1 = base / "m1"
    p_u1 = base / "u1"
    p_nr = base / "nr_old"
    p_badnew = base / "no_parent" / "nr_new"
    p_ne = base / "ne"
    p_nechild = p_ne / "child"

    main_src = tmp / "os_meta.anl"
    main_src.write_text(f'''(anl 1 (module osmetatest)
  (import "{ROOT}/lib/std/os.anl" (only stat_size stat_mode stat_mtime stat_kind fstat_size fstat_mode fstat_mtime fstat_kind rename unlink mkdir rmdir symlink file_open_read file_open_write write fd_close errno))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn cleanup
    (params)
    (ret unit)
    (effects io)
    (let c0 (call unlink "{p_file}"))
    (let c1 (call unlink "{p_link}"))
    (let c2 (call unlink "{p_rold}"))
    (let c3 (call unlink "{p_rnew}"))
    (let c4 (call unlink "{p_u1}"))
    (let c5 (call unlink "{p_nr}"))
    (let c6 (call unlink "{p_nechild}"))
    (let c7 (call rmdir "{p_ne}"))
    (let c8 (call rmdir "{p_m1}"))
    (let c9 (call rmdir "{p_dir}"))
    (return (const unit)))
  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call println_string "os-meta-sentinel-start")
    (call cleanup)
    (call println_bool (call mkdir "{p_dir}" (const u32 493)))
    (call println_bool (eq (call stat_kind "{p_dir}") (const u32 2)))
    (let fd (call file_open_write "{p_file}"))
    (call println_bool (gt fd (const i64 0)))
    (let wr (call write fd "hello-metadata"))
    (let cl0 (call fd_close fd))
    (call println_bool (eq (call stat_size "{p_file}") (const i64 14)))
    (call println_bool (eq (call stat_kind "{p_file}") (const u32 1)))
    (call println_bool (ne (band (call stat_mode "{p_file}") (const i64 511)) (const i64 0)))
    (call println_bool (gt (call stat_mtime "{p_file}") (const i64 0)))
    (call println_bool (call symlink "{p_file}" "{p_link}"))
    (call println_bool (eq (call stat_kind "{p_link}") (const u32 3)))
    (let rfd (call file_open_read "{p_file}"))
    (call println_bool (gt rfd (const i64 0)))
    (call println_bool (eq (call fstat_kind rfd) (const u32 1)))
    (call println_bool (eq (call fstat_size rfd) (call stat_size "{p_file}")))
    (call println_bool (eq (call fstat_mode rfd) (call stat_mode "{p_file}")))
    (call println_bool (eq (call fstat_mtime rfd) (call stat_mtime "{p_file}")))
    (let cl1 (call fd_close rfd))
    (let lfd (call file_open_read "{p_link}"))
    (call println_bool (gt lfd (const i64 0)))
    (call println_bool (eq (call fstat_kind lfd) (const u32 1)))
    (let cl2 (call fd_close lfd))
    (call println_bool (eq (call stat_size "{p_missing}") (const i64 -1)))
    (call println_bool (eq (call stat_kind "{p_missing}") (const u32 0)))
    (call println_bool (gt (call errno) (const i64 0)))
    (let rfd2 (call file_open_write "{p_rold}"))
    (let cl3 (call fd_close rfd2))
    (call println_bool (call rename "{p_rold}" "{p_rnew}"))
    (call println_bool (eq (call stat_kind "{p_rold}") (const u32 0)))
    (call println_bool (eq (call stat_kind "{p_rnew}") (const u32 1)))
    (call println_bool (call mkdir "{p_m1}" (const u32 493)))
    (call println_bool (eq (call stat_kind "{p_m1}") (const u32 2)))
    (call println_bool (call rmdir "{p_m1}"))
    (call println_bool (eq (call stat_kind "{p_m1}") (const u32 0)))
    (let ufd (call file_open_write "{p_u1}"))
    (let clu (call fd_close ufd))
    (call println_bool (call unlink "{p_u1}"))
    (call println_bool (eq (call stat_kind "{p_u1}") (const u32 0)))
    (call println_bool (call unlink "{p_link}"))
    (call println_bool (eq (call stat_kind "{p_link}") (const u32 0)))
    (let nrfd (call file_open_write "{p_nr}"))
    (let cl4 (call fd_close nrfd))
    (call println_bool (call rename "{p_nr}" "{p_badnew}"))
    (call println_bool (gt (call errno) (const i64 0)))
    (call println_bool (call mkdir "{p_ne}" (const u32 493)))
    (let nefd (call file_open_write "{p_nechild}"))
    (let cl5 (call fd_close nefd))
    (call println_bool (call rmdir "{p_ne}"))
    (call println_bool (eq (call fstat_size (const i64 -1)) (const i64 -1)))
    (call println_bool (gt (call errno) (const i64 0)))
    (call cleanup)
    (call println_string "os-meta-sentinel-end")
    (call println_string "os meta smoke ok")
    (return (const u32 0))))
''')
    expected = b"\n".join([
        b"os-meta-sentinel-start",
        b"true",  # mkdir dir
        b"true",  # stat_kind dir == 2
        b"true",  # open file
        b"true",  # stat_size == 14
        b"true",  # stat_kind file == 1
        b"true",  # stat_mode & 0777 nonzero
        b"true",  # stat_mtime > 0
        b"true",  # symlink created
        b"true",  # stat_kind link == 3
        b"true",  # open file fd
        b"true",  # fstat_kind == 1
        b"true",  # fstat_size matches stat
        b"true",  # fstat_mode matches stat
        b"true",  # fstat_mtime matches stat
        b"true",  # open link fd
        b"true",  # fstat_kind follows symlink == 1
        b"true",  # missing stat_size == -1
        b"true",  # missing stat_kind == 0
        b"true",  # errno > 0
        b"true",  # rename succeeds
        b"true",  # old missing
        b"true",  # new exists
        b"true",  # mkdir m1
        b"true",  # m1 kind 2
        b"true",  # rmdir m1
        b"true",  # m1 gone
        b"true",  # unlink u1
        b"true",  # u1 gone
        b"true",  # unlink link
        b"true",  # link gone
        b"false", # rename onto missing parent fails
        b"true",  # errno > 0
        b"true",  # mkdir ne
        b"false", # rmdir non-empty fails
        b"true",  # fstat_size(-1) == -1
        b"true",  # errno > 0
        b"os-meta-sentinel-end",
        b"os meta smoke ok",
    ]) + b"\n"
    check_backends("os_meta", main_src, expected)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("os meta smoke ok")
