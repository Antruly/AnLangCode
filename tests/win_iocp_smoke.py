#!/usr/bin/env python3
"""Verify std.os IOCP post/cancel builtins: Linux ENOSYS stubs, diagnostics, LLVM lowering."""
import os, re, shutil, subprocess, sys, tempfile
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


def check_backends(name, src, expected, skip_expected, tmpdir):
    checked = run([str(ANLANG), "check", str(src)])
    if checked.returncode != 0 or checked.stderr.strip():
        fail(f"{name}: check failed", checked.stdout, checked.stderr)
    interp = run([str(ANLANG), "run", str(src)])
    iout = interp.stdout
    if iout == expected + b"0\n":
        iout = expected
    if interp.returncode != 0 or interp.stderr.strip():
        fail(f"{name}: interpreter failed",
             f"rc={interp.returncode}",
             f"stdout={iout!r}",
             f"stderr={interp.stderr!r}")
    skipped = iout == skip_expected
    if not skipped and iout != expected:
        fail(f"{name}: interpreter mismatch",
             f"rc={interp.returncode}",
             f"stdout={iout!r}",
             f"stderr={interp.stderr!r}")
    if skipped and sys.platform.startswith("linux"):
        fail(f"{name}: expected ENOSYS iocp post/cancel stubs on Linux", iout)
    exe = tmpdir / name
    built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail(f"{name}: native build failed", built.stdout, built.stderr)
    native = run([str(exe)], env=asan_env())
    check_asan_stderr(name, native.stderr)
    nout = native.stdout
    if native.returncode != 0 or native.stderr.strip():
        fail(f"{name}: native failed",
             f"rc={native.returncode}",
             f"stdout={nout!r}",
             f"stderr={native.stderr!r}")
    if nout != iout:
        fail(f"{name}: interpreter/native stdout mismatch",
             f"interpreter={iout!r}",
             f"native={nout!r}")
    if not skipped and nout != expected:
        fail(f"{name}: native mismatch", f"stdout={nout!r}")
    if skipped:
        print(f"{name}: {iout.decode('utf-8', 'replace').strip()}")
    return iout, nout, skipped


FIXTURE = f'''(anl 1 (module win_iocp_smoke)
  (import "{ROOT}/lib/std/os.anl" (only iocp_create iocp_post iocp_cancel errno))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/errno.anl" (only enosys))

  (fn main
    (params)
    (ret u32)
    (effects io abort)
    ;; On Windows the real implementation is active; skip explicitly there.
    (let h (call iocp_create (const u32 0)))
    (if (ne h (const i64 -1))
      (do
        (call println_string "SKIP win iocp stub smoke (real platform)")
        (return (const u32 0)))
      (do))
    (if (ne (call errno) (call enosys))
      (do
        (call println_string "SKIP win iocp stub smoke (real platform)")
        (return (const u32 0)))
      (do))
    (call println_string "iocp_create stub errno=38")

    ;; iocp_post returns false with ENOSYS for valid and edge-case arguments.
    (if (call iocp_post (const i64 1) (const u64 7) (const u64 9))
      (do (call println_string "iocp_post stub returned true") (return (const u32 20))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_post stub errno mismatch") (return (const u32 21))) (do))
    (call println_string "iocp_post stub errno=38")

    (if (call iocp_post (const i64 -1) (const u64 0) (const u64 0))
      (do (call println_string "iocp_post bad iocp returned true") (return (const u32 22))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_post bad iocp errno mismatch") (return (const u32 23))) (do))

    (if (call iocp_post (const i64 1) (const u64 0) (const u64 4294967296))
      (do (call println_string "iocp_post huge bytes returned true") (return (const u32 24))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_post huge bytes errno mismatch") (return (const u32 25))) (do))
    (call println_string "iocp_post edge stubs errno=38")

    ;; iocp_cancel returns false with ENOSYS for valid and invalid handles.
    (if (call iocp_cancel (const i64 1))
      (do (call println_string "iocp_cancel stub returned true") (return (const u32 26))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_cancel stub errno mismatch") (return (const u32 27))) (do))
    (call println_string "iocp_cancel stub errno=38")

    (if (call iocp_cancel (const i64 -1))
      (do (call println_string "iocp_cancel bad handle returned true") (return (const u32 28))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_cancel bad handle errno mismatch") (return (const u32 29))) (do))

    (if (call iocp_cancel (const i64 0))
      (do (call println_string "iocp_cancel zero handle returned true") (return (const u32 30))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_cancel zero handle errno mismatch") (return (const u32 31))) (do))
    (call println_string "iocp_cancel edge stubs errno=38")

    (call println_string "win iocp stub smoke ok")
    (return (const u32 0))))
'''


def expect_error(tmp, name, src_text, code, message):
    path = tmp / f"{name}.anl"
    path.write_text(src_text)
    for cmd in ("check", "run"):
        r = run([str(ANLANG), cmd, str(path)])
        combined = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or code not in combined or message not in combined:
            fail(f"{name}: {cmd} expected {code} + {message!r}",
                 f"rc={r.returncode}", combined)


tmp = Path(tempfile.mkdtemp(prefix="anlwinocp-"))
try:
    src = tmp / "win_iocp.anl"
    src.write_text(FIXTURE)
    expected = b"\n".join([
        b"iocp_create stub errno=38",
        b"iocp_post stub errno=38",
        b"iocp_post edge stubs errno=38",
        b"iocp_cancel stub errno=38",
        b"iocp_cancel edge stubs errno=38",
        b"win iocp stub smoke ok",
    ]) + b"\n"
    skip_expected = b"SKIP win iocp stub smoke (real platform)\n"
    iout, nout, skipped = check_backends("win_iocp", src, expected,
                                         skip_expected, tmp)
    if not skipped:
        print("interpreter stdout:")
        sys.stdout.write(iout.decode("utf-8", "replace"))
        print("native stdout:")
        sys.stdout.write(nout.decode("utf-8", "replace"))

    # The AnLang frontend/checker/validator must reject wrong types, effect
    # and arity cases instead of accepting them silently.
    expect_error(tmp, "bad_effect_post", '''(anl 1 (module win_iocp_bad_effect_post)
  (fn bad (params) (ret bool) (effects)
    (return (os.iocp_post (const i64 1) (const u64 2) (const u64 3)))))
''', "E_EFFECT_MISMATCH", "operation effect is not allowed")
    expect_error(tmp, "bad_effect_cancel", '''(anl 1 (module win_iocp_bad_effect_cancel)
  (fn bad (params) (ret bool) (effects)
    (return (os.iocp_cancel (const i64 1)))))
''', "E_EFFECT_MISMATCH", "operation effect is not allowed")
    expect_error(tmp, "bad_type_post", '''(anl 1 (module win_iocp_bad_type_post)
  (fn bad (params) (ret bool) (effects io)
    (return (os.iocp_post (const i64 1) (const i64 2) (const u64 3)))))
''', "E_TYPE_MISMATCH", "os.iocp_post requires i64 iocp, u64 key, u64 bytes")
    expect_error(tmp, "bad_type_post_iocp", '''(anl 1 (module win_iocp_bad_type_post_iocp)
  (fn bad (params) (ret bool) (effects io)
    (return (os.iocp_post (const i32 1) (const u64 2) (const u64 3)))))
''', "E_TYPE_MISMATCH", "os.iocp_post requires i64 iocp, u64 key, u64 bytes")
    expect_error(tmp, "bad_type_cancel", '''(anl 1 (module win_iocp_bad_type_cancel)
  (fn bad (params) (ret bool) (effects io)
    (return (os.iocp_cancel (const u64 1)))))
''', "E_TYPE_MISMATCH", "os.iocp_cancel requires i64 handle")
    expect_error(tmp, "bad_arity_post", '''(anl 1 (module win_iocp_bad_arity_post)
  (fn bad (params) (ret bool) (effects io)
    (return (os.iocp_post (const i64 1) (const u64 2)))))
''', "E_TYPE_INVALID", "os.iocp_post takes iocp, key and bytes")
    expect_error(tmp, "bad_arity_cancel", '''(anl 1 (module win_iocp_bad_arity_cancel)
  (fn bad (params) (ret bool) (effects io)
    (return (os.iocp_cancel (const i64 1) (const i64 2)))))
''', "E_TYPE_INVALID", "os.iocp_cancel takes handle")

    # LLVM lowering and runtime declarations must reference the new symbols.
    ll = run([str(ANLANG), "emit-llvm", str(src)])
    if ll.returncode != 0 or ll.stderr.strip():
        fail("emit-llvm failed", ll.stdout, ll.stderr)
    ll_text = ll.stdout.decode("utf-8", "replace")
    for needle in ("call i32 @anl_os_iocp_post(i64",
                   "call i32 @anl_os_iocp_cancel(i64",
                   "declare i32 @anl_os_iocp_post(i64, i64, i64)",
                   "declare i32 @anl_os_iocp_cancel(i64)"):
        if needle not in ll_text:
            fail(f"emit-llvm missing {needle!r}")

    # Wrappers stay inside the safe surface (no unsafe/ptr.* escapes).
    os_src = (ROOT / "lib" / "std" / "os.anl").read_text()
    if "ptr." in os_src or "(unsafe" in os_src:
        fail("std.os contains escaping primitive (unsafe/ptr.)")
    for fname, sig in (("iocp_post", "(iocp i64) (key u64) (bytes u64)"),
                       ("iocp_cancel", "(handle i64)")):
        m = re.search(rf"\(fn {fname}\b.*?\n\n", os_src, re.S)
        if m is None:
            fail(f"std.os wrapper missing: {fname}")
        body = m.group(0)
        if sig not in body or "unsafe" in body or "ptr." in body:
            fail(f"std.os wrapper {fname} has unexpected signature/surface", body)
    print("win iocp smoke ok")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
