#!/usr/bin/env python3
"""Verify std.os io_uring syscall and ring-mapping primitives on interpreter and native."""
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


SENTINEL = 0x1122334455667788
PARAM_ZEROS = " ".join(["(const u64 0)"] * 32)

FIXTURE = f'''(anl 1 (module io_uring_nop)
  (import "{ROOT}/lib/std/os.anl" (only io_uring_setup io_uring_enter io_uring_register mmap_shared munmap fd_close errno))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))

  (fn ld_u32
    (params (base u64) (off u64)) (ret u32) (effects)
    (let p (unsafe (ptr.from_u64 u32 (add base off))))
    (return (unsafe (ptr.load p))))

  (fn ld_i32
    (params (base u64) (off u64)) (ret i32) (effects)
    (let p (unsafe (ptr.from_u64 i32 (add base off))))
    (return (unsafe (ptr.load p))))

  (fn ld_u64
    (params (base u64) (off u64)) (ret u64) (effects)
    (let p (unsafe (ptr.from_u64 u64 (add base off))))
    (return (unsafe (ptr.load p))))

  (fn st_u8
    (params (base u64) (off u64) (val u8)) (ret unit) (effects)
    (let p (unsafe (ptr.from_u64 u8 (add base off))))
    (unsafe (ptr.store p val))
    (return (const unit)))

  (fn st_u32
    (params (base u64) (off u64) (val u32)) (ret unit) (effects)
    (let p (unsafe (ptr.from_u64 u32 (add base off))))
    (unsafe (ptr.store p val))
    (return (const unit)))

  (fn st_i32
    (params (base u64) (off u64) (val i32)) (ret unit) (effects)
    (let p (unsafe (ptr.from_u64 i32 (add base off))))
    (unsafe (ptr.store p val))
    (return (const unit)))

  (fn st_u64
    (params (base u64) (off u64) (val u64)) (ret unit) (effects)
    (let p (unsafe (ptr.from_u64 u64 (add base off))))
    (unsafe (ptr.store p val))
    (return (const unit)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let params (array u64 {PARAM_ZEROS}))
    (let pptr (unsafe (addr params)))
    (let paddr (unsafe (ptr.to_u64 pptr)))

    ;; io_uring_setup with zeroed 256-byte params buffer.
    (let fd (call io_uring_setup (const u32 8) paddr))
    (if (lt fd (const i64 0))
      (do
        (call println_string "io_uring setup failed")
        (return (const u32 2)))
      (do))
    (let sq_entries (call ld_u32 paddr (const u64 0)))
    (let cq_entries (call ld_u32 paddr (const u64 4)))
    (if (ne sq_entries (const u32 8))
      (do (call println_string "sq_entries mismatch") (return (const u32 3))) (do))
    (if (lt cq_entries sq_entries)
      (do (call println_string "cq_entries mismatch") (return (const u32 4))) (do))

    ;; io_uring_params sibling offsets (uapi struct: sq_off at 40, cq_off at 80).
    (let sq_head_off (call ld_u32 paddr (const u64 40)))
    (let sq_tail_off (call ld_u32 paddr (const u64 44)))
    (let sq_mask_off (call ld_u32 paddr (const u64 48)))
    (let sq_entries_off (call ld_u32 paddr (const u64 52)))
    (let sq_flags_off (call ld_u32 paddr (const u64 56)))
    (let sq_dropped_off (call ld_u32 paddr (const u64 60)))
    (let sq_array_off (call ld_u32 paddr (const u64 64)))
    (let cq_head_off (call ld_u32 paddr (const u64 80)))
    (let cq_tail_off (call ld_u32 paddr (const u64 84)))
    (let cq_mask_off (call ld_u32 paddr (const u64 88)))
    (let cq_entries_off (call ld_u32 paddr (const u64 92)))
    (let cq_overflow_off (call ld_u32 paddr (const u64 96)))
    (let cqes_off (call ld_u32 paddr (const u64 100)))

    (let sq_len (add (cast wrap u64 sq_array_off)
                     (mul (cast wrap u64 sq_entries) (const u64 4))))
    (let sqes_len (mul (cast wrap u64 sq_entries) (const u64 64)))
    (let cq_len (add (cast wrap u64 cqes_off)
                     (mul (cast wrap u64 cq_entries) (const u64 16))))

    (let sq_ring (call mmap_shared fd (const u64 0) sq_len))
    (if (eq sq_ring (const u64 0))
      (do (call println_string "mmap sq ring failed") (return (const u32 5))) (do))
    (let sqes (call mmap_shared fd (const u64 268435456) sqes_len))
    (if (eq sqes (const u64 0))
      (do (call println_string "mmap sqes failed") (return (const u32 6))) (do))
    (let cq_ring (call mmap_shared fd (const u64 134217728) cq_len))
    (if (eq cq_ring (const u64 0))
      (do (call println_string "mmap cq ring failed") (return (const u32 7))) (do))

    (let sq_ring_entries (call ld_u32 sq_ring (cast wrap u64 sq_entries_off)))
    (if (ne sq_ring_entries sq_entries)
      (do (call println_string "sq ring_entries mismatch") (return (const u32 8))) (do))
    (call println_string "setup ok")
    (call println_string "mmap ok")

    ;; Fill one SQE: IORING_OP_NOP (0), fd = -1, user_data = sentinel.
    (let sq_mask (call ld_u32 sq_ring (cast wrap u64 sq_mask_off)))
    (let tail (call ld_u32 sq_ring (cast wrap u64 sq_tail_off)))
    (let idx (band tail sq_mask))
    (let idx64 (cast wrap u64 idx))
    (let sqe_off (mul idx64 (const u64 64)))
    (call st_u8 sqes sqe_off (const u8 0))
    (call st_i32 sqes (add sqe_off (const u64 4)) (cast wrap i32 (const i64 -1)))
    (call st_u64 sqes (add sqe_off (const u64 32)) (const u64 {SENTINEL}))
    (let arr_off (add (cast wrap u64 sq_array_off)
                      (mul idx64 (const u64 4))))
    (call st_u32 sq_ring arr_off idx)
    (call st_u32 sq_ring (cast wrap u64 sq_tail_off) (add tail (const u32 1)))

    ;; Submit and observe completion.
    (let entered (call io_uring_enter fd (const u32 1) (const u32 1) (const u32 0)))
    (if (lt entered (const i64 1))
      (do (call println_string "io_uring_enter failed") (return (const u32 9))) (do))
    (let cq_tail (call ld_u32 cq_ring (cast wrap u64 cq_tail_off)))
    (let cq_head (call ld_u32 cq_ring (cast wrap u64 cq_head_off)))
    (if (eq cq_tail cq_head)
      (do (call println_string "no completion queued") (return (const u32 10))) (do))
    (call println_string "submit ok")

    (let cq_mask (call ld_u32 cq_ring (cast wrap u64 cq_mask_off)))
    (let cidx (band cq_head cq_mask))
    (let cidx64 (cast wrap u64 cidx))
    (let cqe_off (mul cidx64 (const u64 16)))
    (let cqes_base (add (cast wrap u64 cqes_off) cqe_off))
    (let got_user (call ld_u64 cq_ring cqes_base))
    (let got_res (call ld_i32 cq_ring (add cqes_base (const u64 8))))
    (if (ne got_user (const u64 {SENTINEL}))
      (do (call println_string "user_data mismatch") (return (const u32 11))) (do))
    (if (ne got_res (const i32 0))
      (do (call println_string "nop res mismatch") (return (const u32 12))) (do))
    (call st_u32 cq_ring (cast wrap u64 cq_head_off) (add cq_head (const u32 1)))
    (call println_string "nop ok")

    ;; Negative paths and cleanup.
    (let bad_fd (call io_uring_setup (const u32 8) (const u64 0)))
    (if (ne bad_fd (const i64 -1))
      (do (call println_string "setup null params unexpected") (return (const u32 13))) (do))
    (if (not (gt (call errno) (const i64 0)))
      (do (call println_string "setup null params errno missing") (return (const u32 14))) (do))
    (let bad_enter (call io_uring_enter (const i64 -1) (const u32 0) (const u32 0) (const u32 0)))
    (if (ne bad_enter (const i64 -1))
      (do (call println_string "enter bad fd unexpected") (return (const u32 15))) (do))
    (let bad_reg (call io_uring_register (const i64 -1) (const u32 0) (const u64 0) (const u32 0)))
    (if (ne bad_reg (const i64 -1))
      (do (call println_string "register bad fd unexpected") (return (const u32 16))) (do))
    (let bad_len (call mmap_shared fd (const u64 0) (const u64 0)))
    (if (ne bad_len (const u64 0))
      (do (call println_string "mmap zero len unexpected") (return (const u32 17))) (do))

    (if (not (call fd_close fd))
      (do (call println_string "fd_close failed") (return (const u32 18))) (do))
    (if (not (call munmap sq_ring sq_len))
      (do (call println_string "munmap sq ring failed") (return (const u32 19))) (do))
    (if (not (call munmap sqes sqes_len))
      (do (call println_string "munmap sqes failed") (return (const u32 20))) (do))
    (if (not (call munmap cq_ring cq_len))
      (do (call println_string "munmap cq ring failed") (return (const u32 21))) (do))
    (let bad_unmap (call munmap (const u64 0) (const u64 16)))
    (if bad_unmap
      (do (call println_string "munmap null unexpected") (return (const u32 22))) (do))
    (if (not (gt (call errno) (const i64 0)))
      (do (call println_string "munmap null errno missing") (return (const u32 23))) (do))
    (call println_string "cleanup ok")
    (call println_string "io uring smoke ok")
    (return (const u32 0))))
'''

tmp = Path(tempfile.mkdtemp(prefix="anliouring-"))
try:
    src = tmp / "io_uring_nop.anl"
    src.write_text(FIXTURE)
    expected = b"\n".join([
        b"setup ok",
        b"mmap ok",
        b"submit ok",
        b"nop ok",
        b"cleanup ok",
        b"io uring smoke ok",
    ]) + b"\n"
    check_backends("io_uring_nop", src, expected)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("io uring smoke ok")
