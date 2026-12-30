#!/usr/bin/env python3
"""Shared helpers for provider conformance, security and performance gates."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"

ANLANG_ENV_KEYS = (
    "ANLANG_ASYNC_BACKEND",
    "ANLANG_NET_BACKEND",
    "ANLANG_JSON_BACKEND",
    "ANLANG_CRYPTO_BACKEND",
    "ANLANG_REGEX_BACKEND",
    "ANLANG_ZLIB_BACKEND",
    "ANLANG_TLS_BACKEND",
    "ANLANG_MAP_BACKEND",
    "ANLANG_SET_BACKEND",
    "ANLANG_VEC_BACKEND",
    "ANLANG_CORO_BACKEND",
    "ANLANG_FS_ASYNC_BACKEND",
    "ANLANG_BACKENDS_FILE",
)


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    print("provider conformance failed: " + str(label), file=sys.stderr)
    sys.exit(1)


def require_anlangc():
    if not ANLANG.exists():
        fail("anlangc missing; run make first", str(ANLANG))


def clean_env(extra=None, strip_asan=True):
    env = dict(os.environ)
    if strip_asan:
        env.pop("LD_PRELOAD", None)
        env.pop("ASAN_OPTIONS", None)
        env.pop("LSAN_OPTIONS", None)
        env.pop("UBSAN_OPTIONS", None)
    for key in ANLANG_ENV_KEYS:
        env.pop(key, None)
    include = str(ROOT / "lib")
    old_inc = env.get("ANLANG_INCLUDE_PATH", "")
    env["ANLANG_INCLUDE_PATH"] = f"{include}:{old_inc}" if old_inc else include
    if extra:
        env.update(extra)
    return env


def asan_env(extra=None):
    env = clean_env(extra)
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
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def run(cmd, env=None, timeout=60, cwd=None):
    try:
        return subprocess.run([str(x) for x in cmd],
                              cwd=str(cwd or ROOT),
                              env=env,
                              stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,
                              timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        fail("command timed out",
             f"cmd={cmd!r} timeout={timeout}s",
             f"stdout={exc.stdout!r}",
             f"stderr={exc.stderr!r}")


def make_tmp(prefix):
    return Path(tempfile.mkdtemp(prefix=prefix))


def write_source(tmp, name, source):
    src = Path(tmp) / name
    src.write_text(source.replace("ROOT", str(ROOT)), encoding="utf-8")
    return src


def check_source(src, env=None, label=None):
    result = run([ANLANG, "check", src], env=env)
    if result.returncode != 0 or result.stderr.strip():
        fail((label or str(src)) + ": check failed",
             f"rc={result.returncode}",
             f"stdout={result.stdout!r}",
             f"stderr={result.stderr!r}")
    if result.stdout.strip() and not result.stdout.strip().startswith(b"check ok:"):
        fail((label or str(src)) + ": check diagnostics", result.stdout, result.stderr)
    return result


def normalize_interp_output(out, expected):
    if out == expected + b"0\n":
        return expected
    return out


def run_interp(src, env_extra=None, label=None):
    env = clean_env(env_extra)
    result = run([ANLANG, "run", src], env=env)
    if result.returncode != 0 or result.stderr.strip():
        fail((label or str(src)) + ": interpreter failed",
             f"rc={result.returncode}",
             f"stdout={result.stdout!r}",
             f"stderr={result.stderr!r}")
    return result


def build_native(src, exe, env=None, label=None):
    env = env or clean_env()
    result = run([ANLANG, "build", src, "-o", exe], env=env)
    if result.returncode != 0 or result.stderr.strip():
        fail((label or str(src)) + ": native build failed",
             f"rc={result.returncode}",
             f"stdout={result.stdout!r}",
             f"stderr={result.stderr!r}")
    if not Path(exe).exists():
        fail((label or str(src)) + ": native build produced no executable", result.stdout, result.stderr)
    return Path(exe)


def run_native(exe, env_extra=None, label=None, asan=True, timeout=60,
               expect_rc=0):
    env = asan_env(env_extra) if asan else clean_env(env_extra)
    result = run([exe], env=env, timeout=timeout)
    if asan:
        check_asan_stderr(label or str(exe), result.stderr)
    if result.returncode != expect_rc:
        fail((label or str(exe)) + ": native failed",
             f"rc={result.returncode}",
             f"stdout={result.stdout!r}",
             f"stderr={result.stderr!r}")
    if result.stderr.strip():
        fail((label or str(exe)) + ": native stderr not empty", result.stderr)
    return result


def run_pair(label, src, expected, env_extra=None, tmp=None, asan=True,
             check=True, timeout=60, exe_name=None, interp_extra=None,
             native_extra=None):
    """Check, run interpreter and native release binary, compare expected."""
    require_anlangc()
    if check:
        check_source(src, env=clean_env(env_extra), label=label)
    interp = run_interp(src, env_extra=interp_extra if interp_extra is not None else env_extra,
                        label=label + " interp")
    iout = normalize_interp_output(interp.stdout, expected)
    if iout != expected:
        fail(f"{label}: interpreter mismatch",
             f"stdout={iout!r}", f"expected={expected!r}", interp.stderr)
    exe_dir = Path(tmp) if tmp else src.parent
    exe = exe_dir / (exe_name or ("bin_" + src.stem))
    if not exe.exists():
        build_native(src, exe, label=label)
    nenv = native_extra if native_extra is not None else env_extra
    native = run_native(exe, env_extra=nenv, label=label + " native",
                        asan=asan, timeout=timeout)
    if native.stdout != expected:
        fail(f"{label}: native mismatch",
             f"stdout={native.stdout!r}", f"expected={expected!r}", native.stderr)
    return iout, native.stdout


def run_pair_dynamic(label, src, tmp=None, env_extra=None, asan=True,
                     check=True, timeout=60, exe_name=None,
                     interp_extra=None, native_extra=None, asan_env_extra=None):
    """Run interpreter then native, requiring identical deterministic output.

    The interpreter's trailing main-return line ("0\n") is stripped before
    comparing with the native binary stdout.
    """
    require_anlangc()
    if check:
        check_source(src, env=clean_env(env_extra), label=label)
    interp = run_interp(
        src,
        env_extra=interp_extra if interp_extra is not None else env_extra,
        label=label + " interp")
    iout = interp.stdout
    if not iout.endswith(b"0\n"):
        fail(f"{label}: interpreter output missing final return line",
             f"stdout={iout!r}")
    iout = iout[:-2]
    exe_dir = Path(tmp) if tmp else src.parent
    exe = exe_dir / (exe_name or ("bin_" + src.stem))
    if not exe.exists():
        build_native(src, exe, label=label)
    nenv = native_extra if native_extra is not None else env_extra
    native = run_native(exe, env_extra=nenv, label=label + " native",
                        asan=asan, timeout=timeout)
    if native.stdout != iout:
        fail(f"{label}: interpreter/native mismatch",
             f"interp_len={len(iout)} native_len={len(native.stdout)}",
             f"interp_tail={iout[-400:]!r}",
             f"native_tail={native.stdout[-400:]!r}")
    return iout


def detect_io_uring(tmp):
    """Probe whether the host kernel supports io_uring.

    Returns (available, errno_value, skip_line_or_None). An explicit skip is
    printed by callers so logs distinguish unavailable kernels from passes.
    """
    src = write_source(tmp, "probe_uring.anl", '''
(anl 1 (module probeuring)
  (import "ROOT/lib/std/os.anl" (only io_uring_init io_uring_destroy errno))
  (import "ROOT/lib/std/io.anl" (only println_bool println_i64))
  (import "ROOT/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call io_uring_init (const u32 8)))
    (let e (call errno))
    (if (gt h (const i64 0))
      (do
        (let d (call io_uring_destroy h))
        (call println_string "AVAILABLE")
        (call println_i64 (const i64 0)))
      (do
        (call println_string "UNAVAILABLE")
        (call println_i64 e)))
    (return (const u32 0))))
''')
    interp = run_interp(src, label="io_uring probe")
    lines = interp.stdout.decode("utf-8", "replace").splitlines()
    if len(lines) >= 4 and lines[-1] == "0":
        lines = lines[:-1]
    if len(lines) < 2:
        fail("io_uring probe: malformed output", interp.stdout)
    status, errno_text = lines[0], lines[1]
    try:
        errno_value = int(errno_text)
    except ValueError:
        fail("io_uring probe: malformed errno", interp.stdout)
    if status == "AVAILABLE":
        return True, 0, None
    if status != "UNAVAILABLE":
        fail("io_uring probe: unknown status", interp.stdout)
    if errno_value in (38, 1):
        line = f"SKIP io_uring unavailable errno={errno_value}"
        print(line)
        return False, errno_value, line
    fail(f"io_uring probe: unexpected errno={errno_value}", interp.stdout, interp.stderr)


def parse_provider_output(label, raw, trim_return=True):
    lines = raw.decode("utf-8", "replace").splitlines()
    if trim_return and len(lines) == 4 and lines[-1] == "0":
        lines = lines[:3]
    if len(lines) < 3:
        fail(f"{label}: malformed provider output", raw)
    sel = lines[0]
    if lines[1] not in ("true", "false"):
        fail(f"{label}: malformed bool in provider output", raw)
    ok = lines[1] == "true"
    try:
        err = int(lines[2])
    except ValueError:
        fail(f"{label}: malformed errno in provider output", raw)
    return sel, ok, err
