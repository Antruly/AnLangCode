#!/usr/bin/env python3
"""Verify std.os epoll/eventfd syscall primitives on interpreter and native."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlos-"))
src = tmp / "os.anl"
TOKEN1 = 0x1122334455667788
TOKEN2 = 987654321
src.write_text(f'''(anl 1 (module ostest)
  (import "{ROOT}/lib/std/os.anl" (only epoll_create epoll_add epoll_mod epoll_del epoll_wait epoll_event_token epoll_event_events eventfd_create eventfd_signal eventfd_drain fd_close fd_set_nonblock errno read_event write_event error_event))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64 println_u64 println_u32))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/time.anl" (only monotonic_ms))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_string "os-sentinel-start")
    (let epfd (call epoll_create))
    (call println_bool (gt epfd (const i64 0)))
    (let efd (call eventfd_create))
    (call println_bool (gt efd (const i64 0)))
    (call println_bool (call fd_set_nonblock efd))
    (call println_bool (call epoll_add epfd efd (call read_event) (const u64 {TOKEN1})))
    (call println_bool (call eventfd_signal efd (const u64 3)))
    (call println_i64 (call epoll_wait epfd (const i64 0)))
    (call println_bool (eq (band (call epoll_event_events (const u64 0)) (call read_event)) (call read_event)))
    (call println_bool (eq (call epoll_event_token (const u64 0)) (const u64 {TOKEN1})))
    (call println_u64 (call eventfd_drain efd))
    (let t0 (call monotonic_ms))
    (call println_i64 (call epoll_wait epfd (const i64 40)))
    (let t1 (call monotonic_ms))
    (call println_bool (ge (sub t1 t0) (const u64 25)))
    (call println_bool (call epoll_add epfd (const i64 -1) (call read_event) (const u64 7)))
    (call println_bool (gt (call errno) (const i64 0)))
    (call println_bool (call epoll_mod epfd efd (bor (call read_event) (call write_event)) (const u64 {TOKEN2})))
    (call println_bool (call eventfd_signal efd (const u64 5)))
    (call println_i64 (call epoll_wait epfd (const i64 0)))
    (call println_bool (eq (call epoll_event_token (const u64 0)) (const u64 {TOKEN2})))
    (call println_u64 (call eventfd_drain efd))
    (call println_bool (call epoll_del epfd efd))
    (call println_bool (call eventfd_signal efd (const u64 1)))
    (call println_i64 (call epoll_wait epfd (const i64 0)))
    (call println_u64 (call epoll_event_token (const u64 64)))
    (call println_u32 (call epoll_event_events (const u64 999)))
    (call println_bool (call fd_close epfd))
    (call println_bool (call fd_close efd))
    (call println_bool (call fd_close (const i64 -1)))
    (call println_string "os-sentinel-end")
    (call println_string "os smoke ok")
    (return (const u32 0))))
''')
expected = b"\n".join([
    b"os-sentinel-start",
    b"true",
    b"true",
    b"true",
    b"true",
    b"true",
    b"1",
    b"true",
    b"true",
    b"3",
    b"0",
    b"true",
    b"false",
    b"true",
    b"true",
    b"true",
    b"1",
    b"true",
    b"5",
    b"true",
    b"true",
    b"0",
    b"0",
    b"0",
    b"true",
    b"true",
    b"false",
    b"os-sentinel-end",
    b"os smoke ok",
]) + b"\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "osbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print("interp rc:", ri.returncode, ri.stdout, ri.stderr.decode())
    print("build rc:", rb.returncode, rb.stderr.decode())
    sys.exit(1)
if out != expected:
    print("interp output mismatch:")
    print("got:", out)
    print("want:", expected)
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or rn.stdout != expected:
    print("native rc:", rn.returncode, rn.stdout, rn.stderr.decode())
    sys.exit(1)

bad = tmp / "os_bad_effect.anl"
bad.write_text('''(anl 1 (module osbadeffect)
  (fn bad (params) (ret i64) (effects)
    (return (os.epoll_create))))
''')
rc = subprocess.run([str(ANLANG), "check", str(bad)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rc.returncode == 0 or b"effect" not in (rc.stdout + rc.stderr).lower():
    print("effect check mismatch rc:", rc.returncode)
    print(rc.stdout.decode())
    print(rc.stderr.decode())
    sys.exit(1)
print("os smoke ok")
