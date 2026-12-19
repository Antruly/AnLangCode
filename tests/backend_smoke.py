#!/usr/bin/env python3
"""Native LLVM backend smoke tests for own/shared/region/reborrow/check.cond."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlangc-backend-"))
cases = {
"own_shared_region": ('''\
(anlir 1 (module test.own)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io abort)
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (own.new %0))
          (let %2 (own.take %1))
          (print %2)
          (print " ")
          (let %3 (const u32 9))
          (let %4 (shared.new %3))
          (let %5 (shared.clone %4))
          (let %6 (shared.borrow !a frame %4))
          (let %7 (copy (deref %6)))
          (print %7)
          (loan.end !a)
          (shared.drop %5)
          (shared.drop %4)
          (print " ")
          (let %8 (region.open d0))
          (let %9 (const u32 11))
          (let %10 (region.alloc d0 %9))
          (let %11 (copy (deref %10)))
          (print %11)
          (region.close %8)
          (let %12 (const bool true))
          (check.cond %12)
          (let %13 (const i32 0))
          (return %13))))))
''', "7 9 11"),
"reborrow": ('''\
(anlir 1 (module test.reborrow)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects io)
      (locals (x u32))
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (store $x %0)
          (let %1 (borrow.mut !a frame $x))
          (let %2 (reborrow.mut !b frame %1))
          (let %3 (copy (deref %2)))
          (print %3)
          (loan.end !b)
          (loan.end !a)
          (let %4 (const i32 0))
          (return %4))))))
''', "5"),
"cross_function": (r"""(anlir 1 (module test.cross)
  (functions
    (fn take_own
      (params (h (own u32)))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (move $h))
          (let %1 (own.take %0))
          (return %1))))
    (fn read_shared
      (params (h (shared u32)))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (move $h))
          (let %1 (shared.borrow !a frame %0))
          (let %2 (copy (deref %1)))
          (loan.end !a)
          (shared.drop %0)
          (return %2))))
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u32 21))
          (let %1 (own.new %0))
          (let %2 (call take_own %1))
          (print %2)
          (print " ")
          (let %3 (const u32 34))
          (let %4 (shared.new %3))
          (let %5 (call read_shared %4))
          (print %5)
          (let %6 (const i32 0))
          (return %6))))))
""", "21 34"),
}
for name, (src, expected) in cases.items():
    core = tmp / (name + ".anlir")
    ll = tmp / (name + ".ll")
    exe = tmp / name
    core.write_text(src)
    for cmd in ([str(ANLANG), "check", str(core)],
                [str(ANLANG), "emit-llvm", str(core), str(ll)],
                ["clang", "-O2", str(ll), "-o", str(exe)]):
        r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            print(r.stdout.decode("utf-8", "replace")); print(r.stderr.decode("utf-8", "replace")); sys.exit(1)
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"] if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    r = subprocess.run([str(exe)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 0 or out != expected or "LeakSanitizer" in err or "ERROR: AddressSanitizer" in err:
        print(name, "got", repr(out), "expected", repr(expected), "rc", r.returncode); print(err); sys.exit(1)
    print("backend smoke ok:", name)
