#!/usr/bin/env python3
"""Smoke-test `anlangc build --shared` C ABI shared libraries and the
bytes <-> raw pointer bridge exported to C."""
import ctypes
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(msg, proc=None, extra=b""):
    print(msg)
    if proc is not None:
        print("rc:", proc.returncode)
        print("stdout:", proc.stdout.decode("utf-8", "replace"))
        print("stderr:", proc.stderr.decode("utf-8", "replace"))
    if extra:
        sys.stdout.buffer.write(extra)
    sys.exit(1)


def run(cmd, cwd=None):
    return subprocess.run(cmd, cwd=str(cwd or ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)


def run_ok(cmd, label, cwd=None):
    p = run(cmd, cwd=cwd)
    if p.returncode != 0:
        fail(f"{label} failed", p)
    return p


tmp = Path(tempfile.mkdtemp(prefix="anlcabi-"))
try:
    data_dir = tmp / "data"
    data_dir.mkdir()
    (data_dir / "x.txt").write_text("x")

    src = tmp / "sample.anl"
    src.write_text(f'''(anl 1
  (module cabi.sample)
  (import "{ROOT}/lib/std/fs.anl" (only list_dir_or))
  (fn add2
    (params (a i32) (b i32))
    (ret i32)
    (effects)
    (export c)
    (return (add a b)))
  (fn dot
    (params (p (rawptr i32)) (n i64))
    (ret i64)
    (effects)
    (safety unsafe)
    (export c)
    (let i (const i64 0))
    (let acc (const i64 0))
    (while (lt i n) (do
      (let q (ptr.offset p (mul i (const i64 4))))
      (let v (ptr.load q))
      (set acc (add acc (cast wrap i64 v)))
      (set i (add i (const i64 1)))))
    (return acc))
  (fn scale
    (params (x f64))
    (ret f64)
    (effects)
    (export c)
    (return (fmul x (const f64 2.0))))
  (fn fs_probe
    (params)
    (ret i32)
    (effects io alloc)
    (export c)
    (let s (call list_dir_or "{data_dir}" ""))
    (let ok (str.eq s "x.txt"))
    (drop s)
    (if ok (do (return (const i32 1))) (do))
    (return (const i32 0)))
  (fn raw_bytes_eq
    (params (p (rawptr u8)) (n u64))
    (ret i32)
    (effects alloc)
    (safety unsafe)
    (export c)
    (let h (bytes.new_from_raw p n))
    (if (eq h (const i64 0)) (do (return (const i32 -1))) (do))
    (let s (bytes.as_string h (const u64 0) n))
    (let ok (str.eq s "hello"))
    (bytes.free h)
    (if ok (do (return (const i32 1))) (do))
    (return (const i32 0))))
''')

    run_ok([str(ANLANG), "check", str(src)], "check sample")

    # --shared with explicit output
    lib_path = tmp / "libsample.so"
    run_ok([str(ANLANG), "build", "--shared", str(src), "-o", str(lib_path)],
           "shared build")
    if not lib_path.is_file():
        fail(f"shared output missing: {lib_path}")

    nm = run(["nm", "-D", "--defined-only", str(lib_path)])
    if nm.returncode != 0:
        fail("nm failed on shared library", nm)
    exported = set()
    for line in nm.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[-2] == "T":
            exported.add(parts[-1])
    for sym in ("add2", "dot", "scale", "fs_probe", "raw_bytes_eq"):
        if sym not in exported:
            fail(f"nm missing exported symbol {sym}: {sorted(exported)}")

    lib = ctypes.CDLL(str(lib_path))
    lib.add2.argtypes = [ctypes.c_int32, ctypes.c_int32]
    lib.add2.restype = ctypes.c_int32
    if lib.add2(2, 40) != 42:
        fail(f"add2(2,40) != 42: {lib.add2(2, 40)}")

    lib.dot.argtypes = [ctypes.POINTER(ctypes.c_int32), ctypes.c_int64]
    lib.dot.restype = ctypes.c_int64
    vals = (ctypes.c_int32 * 4)(1, 2, 3, 4)
    got = lib.dot(vals, 4)
    if got != 10:
        fail(f"dot([1,2,3,4],4) != 10: {got}")

    lib.scale.argtypes = [ctypes.c_double]
    lib.scale.restype = ctypes.c_double
    gotf = lib.scale(2.5)
    if abs(gotf - 5.0) > 1e-9:
        fail(f"scale(2.5) != 5.0: {gotf}")

    lib.fs_probe.argtypes = []
    lib.fs_probe.restype = ctypes.c_int32
    fsp = lib.fs_probe()
    if fsp != 1:
        fail(f"fs_probe() != 1 (runtime link): {fsp}")

    lib.raw_bytes_eq.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
    lib.raw_bytes_eq.restype = ctypes.c_int32
    hello = ctypes.create_string_buffer(b"hello", 5)
    world = ctypes.create_string_buffer(b"world", 5)
    if lib.raw_bytes_eq(ctypes.cast(hello, ctypes.c_void_p), 5) != 1:
        fail("raw_bytes_eq(hello) != 1")
    if lib.raw_bytes_eq(ctypes.cast(world, ctypes.c_void_p), 5) != 0:
        fail("raw_bytes_eq(world) != 0")
    if lib.raw_bytes_eq(None, 3) != -1:
        fail("raw_bytes_eq(NULL, 3) != -1")
    if lib.raw_bytes_eq(None, 0) != 0:
        fail("raw_bytes_eq(NULL, 0) != 0")

    # Repeated build hits the cache.
    again = run_ok([str(ANLANG), "build", "--shared", str(src),
                    "-o", str(lib_path)], "shared rebuild")
    if b"up to date" not in again.stderr:
        fail("shared rebuild did not report up to date", again)

    # --cpu native works for shared builds too.
    native_path = tmp / "libsample_native.so"
    run_ok([str(ANLANG), "build", "--shared", str(src), "-o", str(native_path),
            "--cpu", "native"], "shared build --cpu native")
    nlib = ctypes.CDLL(str(native_path))
    nlib.add2.argtypes = [ctypes.c_int32, ctypes.c_int32]
    nlib.add2.restype = ctypes.c_int32
    if nlib.add2(2, 40) != 42:
        fail(f"--cpu native add2(2,40) != 42: {nlib.add2(2, 40)}")

    # Default output name: lib<stem>.so in the current directory.
    default_dir = tmp / "default_out"
    default_dir.mkdir()
    run_ok([str(ANLANG), "build", "--shared", str(src)],
           "shared build default output", cwd=default_dir)
    default_lib = default_dir / "libsample.so"
    if not default_lib.is_file():
        fail(f"default output missing: {default_lib}")
    dlib = ctypes.CDLL(str(default_lib))
    dlib.add2.argtypes = [ctypes.c_int32, ctypes.c_int32]
    dlib.add2.restype = ctypes.c_int32
    if dlib.add2(2, 40) != 42:
        fail("default-output library add2 mismatch")

    # A file without `(export c)` still builds an (empty) shared library.
    empty_src = tmp / "empty.anl"
    empty_src.write_text('''(anl 1
  (module cabi.empty)
  (fn helper
    (params (a i32))
    (ret i32)
    (effects)
    (return (add a (const i32 1)))))
''')
    empty_lib = tmp / "libempty.so"
    run_ok([str(ANLANG), "build", "--shared", str(empty_src),
            "-o", str(empty_lib)], "shared build without export c")
    ctypes.CDLL(str(empty_lib))

    # The cache key includes the shared flag: executable and shared builds
    # targeting the same output path must not reuse each other.
    mix_src = tmp / "mix.anl"
    mix_src.write_text('''(anl 1
  (module cabi.mix)
  (fn add2
    (params (a i32) (b i32))
    (ret i32)
    (effects)
    (export c)
    (return (add a b)))
  (fn main
    (params)
    (ret i32)
    (effects)
    (return (const i32 0))))
''')
    mix_out = tmp / "mixout"
    run_ok([str(ANLANG), "build", str(mix_src), "-o", str(mix_out)],
           "executable build for cache separation")
    exe_run = run([str(mix_out)])
    if exe_run.returncode != 0:
        fail("mix executable failed to run", exe_run)
    run_ok([str(ANLANG), "build", "--shared", str(mix_src),
            "-o", str(mix_out)], "shared rebuild over executable path")
    mix_lib = ctypes.CDLL(str(mix_out))
    mix_lib.add2.argtypes = [ctypes.c_int32, ctypes.c_int32]
    mix_lib.add2.restype = ctypes.c_int32
    if mix_lib.add2(20, 22) != 42:
        fail("shared rebuild over executable path lacks add2")

    print("c abi smoke ok")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
