#!/usr/bin/env python3
"""Verify the std.anio thin adapter on interpreter and native backends."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ADAPTER = ROOT / "anlang" / "lib" / "std" / "anio.anl"


def fail(message, extra=b""):
    print(message, file=sys.stderr)
    if extra:
        sys.stderr.buffer.write(extra)
        if not extra.endswith(b"\n"):
            print(file=sys.stderr)
    sys.exit(1)


def check_clean(stage, proc):
    if proc.returncode != 0:
        fail(f"{stage} failed rc={proc.returncode}", proc.stdout + proc.stderr)
    combined = proc.stdout + proc.stderr
    text = combined.decode("utf-8", "replace")
    low = text.lower()
    if "warning" in low or "error" in low:
        fail(f"{stage} emitted diagnostics:\n{text}")


def make_source():
    adapter = str(ADAPTER)
    source = f'''(anl 1
  (module anio_adapter_smoke)
  (import "{adapter}"
    (only loop_new loop_free loop_stop loop_stopped
          timer_start timer_stop timer_count poll
          ready_count ready_token ready_events
          event_read event_write event_error event_timer))
  (import "{ROOT}/lib/std/time.anl" (only monotonic_ns))
  (import "{ROOT}/lib/std/io.anl" (only println_i64 println_u64 println_u32))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_i64 assert_eq_u64 assert_eq_u32))

  (fn main (params) (ret u32) (effects io alloc abort)
    (let loop (call loop_new))
    (assert_true (gt loop (const i64 0)))
    (let id (call timer_start loop (const u64 40) (const u64 0)))
    (assert_true (gt id (const i64 0)))
    (assert_eq_i64 (call timer_count loop) (const i64 1))
    (let t0 (call monotonic_ns))
    (let n (call poll loop (const i64 1000)))
    (let t1 (call monotonic_ns))
    (let elapsed (sub t1 t0))
    (assert_true (ge elapsed (const u64 20000000)))
    (assert_true (lt elapsed (const u64 2000000000)))
    (assert_true (ge n (const i64 1)))
    (assert_true (ge (call ready_count loop) (const i64 1)))
    (assert_eq_u64 (call ready_token loop (const u64 0)) (cast wrap u64 id))
    (assert_eq_u32
      (band (call ready_events loop (const u64 0)) (call event_timer))
      (const u32 8))
    (assert_eq_u32 (call event_read) (const u32 1))
    (assert_eq_u32 (call event_write) (const u32 2))
    (assert_eq_u32 (call event_error) (const u32 4))
    (assert_eq_u32 (call event_timer) (const u32 8))
    (call loop_stop loop)
    (assert_true (call loop_stopped loop))
    (assert_false (call timer_stop loop id))
    (assert_eq_i64 (call poll loop (const i64 0)) (const i64 0))
    (call loop_free loop)
    (call println_string "anio adapter smoke ok")
    (return (const u32 0))))
'''
    return source.replace('(assert_', '(call assert_')


def main():
    if not ANLANG.exists():
        fail(f"anlangc missing at {ANLANG}; run make first")
    if not ADAPTER.exists():
        fail(f"std.anio adapter missing at {ADAPTER}")

    env = os.environ.copy()
    old_inc = env.get("ANLANG_INCLUDE_PATH", "")
    env["ANLANG_INCLUDE_PATH"] = (
        f"{ROOT}/lib:{old_inc}" if old_inc else str(ROOT / "lib")
    )

    with tempfile.TemporaryDirectory(prefix="anio-adapter-") as td:
        src = Path(td) / "anio_adapter_smoke.anl"
        src.write_text(make_source(), encoding="utf-8")

        check = subprocess.run(
            [str(ANLANG), "check", str(src)],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        check_clean("check", check)

        interp = subprocess.run(
            [str(ANLANG), "run", str(src)],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        check_clean("interpreter", interp)
        if b"anio adapter smoke ok" not in interp.stdout:
            fail("interpreter output missing marker", interp.stdout + interp.stderr)

        exe = Path(td) / "anio_adapter_smoke"
        build = subprocess.run(
            [str(ANLANG), "build", str(src), "-o", str(exe)],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        check_clean("native build", build)
        if not exe.exists():
            fail("native build did not produce executable")

        native = subprocess.run(
            [str(exe)],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        check_clean("native run", native)
        if b"anio adapter smoke ok" not in native.stdout:
            fail("native output missing marker", native.stdout + native.stderr)

    print("anio adapter smoke ok (interpreter + native)")


if __name__ == "__main__":
    main()
