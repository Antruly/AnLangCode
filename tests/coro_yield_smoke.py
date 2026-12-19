#!/usr/bin/env python3
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anloroy-"))
(tmp / "genmod.anl").write_text('''(anl 1 (module genmod)
  (coro gen
    (params (n i64))
    (ret i64)
    (yield i64)
    (effects alloc)
    (let base (mul n (const i64 10)))
    (yield (add base (const i64 1)))
    (set base (add base (const i64 1)))
    (yield base)
    (return (add base (const i64 5))))
  (coro count
    (params (n i64))
    (ret i64)
    (yield i64)
    (effects alloc)
    (let i (const i64 0))
    (while (lt i n) (do
      (if (lt i (const i64 2))
        (do (yield i))
        (do (yield (add i (const i64 10)))))
      (set i (add i (const i64 1)))))
    (return (const i64 99)))
  (coro ranges
    (params (n i64))
    (ret i64)
    (yield i64)
    (effects alloc)
    (let i (const i64 0))
    (while (lt i n) (do
      (set i (add i (const i64 1)))
      (if (eq i (const i64 2)) (do (continue)) (do))
      (if (gt i (const i64 4)) (do (break)) (do))
      (yield i)))
    (return (const i64 0))))
''')
src = tmp / "main.anl"
src.write_text(f'''(anl 1 (module coroyield)
  (import "{ROOT}/lib/std/io.anl" (only println_i64 println_bool))
  (import "genmod.anl" (only gen_new gen_next gen_done gen_free count_new count_next count_done count_free ranges_new ranges_next ranges_done ranges_free))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call gen_new (const i64 2)))
    (call println_i64 (call gen_next h))
    (call println_i64 (call gen_next h))
    (call println_i64 (call gen_next h))
    (call println_bool (call gen_done h))
    (call gen_free h)
    (let h2 (call gen_new (const i64 5)))
    (call println_i64 (call gen_next h2))
    (call println_i64 (call gen_next h2))
    (call gen_free h2)
    (let hc (call count_new (const i64 4)))
    (while (not (call count_done hc)) (do
      (call println_i64 (call count_next hc))))
    (call count_free hc)
    (let hr (call ranges_new (const i64 8)))
    (while (not (call ranges_done hr)) (do
      (call println_i64 (call ranges_next hr))))
    (call ranges_free hr)
    (return (const u32 0))))
''')
expected = b"21\n21\n26\ntrue\n51\n51\n0\n1\n12\n13\n99\n1\n3\n4\n0\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "genbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("coro yield smoke ok")
