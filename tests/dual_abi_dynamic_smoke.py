#!/usr/bin/env python3
"""Dual ABI dynamic library smoke tests: native .anl.so emission with
embedded .anlmeta and companion .anh, DT_NEEDED consumption without library
source, compile/link-time metadata validation, load-time ABI guard symbols,
shared runtime state across .so boundaries, static/dynamic interop and
negative cases."""
import ctypes
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
RUNTIME_SO = ROOT / "build" / "libanlangrt.so.1"
if not RUNTIME_SO.is_file():
    raise SystemExit("libanlangrt.so.1 missing; run make runtime-shared first")


def install_runtime(directory):
    shutil.copyfile(RUNTIME_SO, Path(directory) / "libanlangrt.so.1")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)


def fail(label, proc=None, extra=""):
    print(label)
    if proc is not None:
        print("rc:", proc.returncode)
        print("stdout:", proc.stdout.decode("utf-8", "replace"))
        print("stderr:", proc.stderr.decode("utf-8", "replace"))
    if extra:
        print(extra)
    sys.exit(1)


def run(args, cwd=None, env=None):
    return subprocess.run([str(ANLANG)] + [str(a) for a in args],
                          cwd=str(cwd or ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env)


def ok(args, label, cwd=None, stdout_contains=b"", stderr_contains=b"", env=None):
    p = run(args, cwd=cwd, env=env)
    if p.returncode != 0:
        fail(f"{label}: expected success", p)
    if stdout_contains and stdout_contains not in p.stdout:
        fail(f"{label}: missing stdout {stdout_contains!r}", p)
    if stderr_contains and stderr_contains not in p.stderr:
        fail(f"{label}: missing stderr {stderr_contains!r}", p)
    return p


def bad(args, label, needles=(), cwd=None, expect_rc=1, env=None):
    p = run(args, cwd=cwd, env=env)
    if p.returncode != expect_rc:
        fail(f"{label}: expected exit {expect_rc}", p)
    err = p.stderr.decode("utf-8", "replace")
    if not p.stderr:
        fail(f"{label}: expected stderr diagnostics", p)
    for needle in needles:
        if needle not in err:
            fail(f"{label}: missing stderr {needle!r}", p)
    return p


def tool(args, label):
    p = subprocess.run([str(a) for a in args], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        fail(f"{label}: tool failed", p)
    return p


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def strip_abi_line(anh_text):
    lines = anh_text.splitlines(keepends=True)
    kept = [ln for ln in lines if "  (abi " not in ln]
    if len(kept) != len(lines) - 1:
        fail("cannot locate single (abi ...) line", extra=anh_text)
    return "".join(kept)


def compile_and_run(cmd, label, env=None, cwd=None):
    p = subprocess.run([str(a) for a in cmd], cwd=str(cwd or ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if p.returncode != 0 or p.stderr:
        fail(f"{label} failed", p)
    return p.stdout


def dyn_defined(path):
    nm = tool(["nm", "-D", "--defined-only", path], f"nm -D {path}")
    out = set()
    for line in nm.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[-2] in ("T", "B", "D", "V", "W"):
            out.add(parts[-1])
    return out


def dyn_undefined(path):
    nm = tool(["nm", "-D", "--undefined-only", path], f"nm -u -D {path}")
    out = set()
    for line in nm.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if parts:
            out.add(parts[-1])
    return out


LIB_SRC = '''(anl 1
  (module demo.dyn)
  (type struct point (repr c)
    (field x u32)
    (field y u32))
  (type enum choice
    (variant none)
    (variant some (field value u32)))
  (type struct hidden (private)
    (field z u8))
  (fn add2
    (params (a i32) (b i32))
    (ret i32)
    (effects)
    (export c)
    (return (add a b)))
  (fn point_sum
    (params (p point))
    (ret u32)
    (effects)
    (let x (get p x))
    (let y (get p y))
    (return (add x y)))
  (fn make_choice
    (params (v u32))
    (ret choice)
    (effects)
    (return (make choice some (field value v))))
  (fn greet
    (params (s string))
    (ret string)
    (effects alloc)
    (return (str.concat "hi " s)))
  (fn make_bytes
    (params) (ret i64) (effects alloc)
    (let h (bytes.new (const u64 8)))
    (let ok (bytes.append_str h "abc"))
    (drop ok)
    (return h))
  (fn append_len
    (params (h i64) (s string)) (ret u64) (effects alloc)
    (let ok (bytes.append_str h s))
    (drop ok)
    (return (bytes.len h)))
  (fn free_bytes
    (params (h i64)) (ret unit) (effects alloc)
    (bytes.free h)
    (return (const unit)))
  (fn risky
    (params (x u32)) (ret u32) (effects)
    (safety unsafe)
    (return x))
  (fn io_fn
    (params) (ret u32) (effects io)
    (println "io")
    (return (const u32 2)))
  (fn version
    (params) (ret u32) (effects)
    (return (const u32 1)))
  (fn secret
    (private)
    (params) (ret u32) (effects)
    (return (const u32 7)))
  (fn main
    (params) (ret u32) (effects io alloc)
    (println (call add2 (const i32 20) (const i32 22)))
    (let p (make point (field x (const u32 3)) (field y (const u32 4))))
    (println (call point_sum p))
    (let c (call make_choice (const u32 9)))
    (let v (match c (some x) x (none) (const u32 0)))
    (println v)
    (println (call greet "world"))
    (let h (call make_bytes))
    (let n (call append_len h "-de"))
    (println n)
    (call free_bytes h)
    (println (call version))
    (return (const u32 0))))
'''

APP_SRC = '''(anl 1
  (module demo.dynapp)
  (import "foo.anh" (only add2 point_sum make_choice greet point choice
                          make_bytes append_len free_bytes risky version))
  (fn main
    (params) (ret u32) (effects io alloc)
    (println (call add2 (const i32 20) (const i32 22)))
    (println (call add2 (const i32 -1) (const i32 1)))
    (let p (make point (field x (const u32 3)) (field y (const u32 4))))
    (println (call point_sum p))
    (println (call point_sum (make point (field x (const u32 0))
                                    (field y (const u32 0)))))
    (let c (call make_choice (const u32 9)))
    (let v (match c (some x) x (none) (const u32 0)))
    (println v)
    (println (call greet "world"))
    (println (call greet ""))
    (let h (call make_bytes))
    (let n (call append_len h "-de"))
    (println n)
    (call free_bytes h)
    (let r (unsafe (call risky (const u32 5))))
    (println r)
    (println (call version))
    (return (const u32 0))))
'''

LIB_EXPECTED = b"42\n7\n9\nhi world\n6\n1\n"
APP_EXPECTED = (b"42\n0\n7\n0\n9\nhi world\nhi \n6\n5\n1\n")


with tempfile.TemporaryDirectory(prefix="anl-dualabi-dyn-") as td_raw:
    tmp = Path(td_raw)
    install_runtime(tmp)

    # 1. Native .anl.so build with default companion header naming.
    lib_src = tmp / "foo.anl"
    lib_src.write_text(LIB_SRC)
    lib_so = tmp / "libfoo.anl.so"
    header = tmp / "foo.anh"
    ok(["build", "--anl-shared", lib_src, "-o", lib_so],
       "anl-shared build")
    if not lib_so.is_file() or not header.is_file():
        fail("anl-shared outputs missing", extra=str(list(tmp.iterdir())))
    ok(["anh", "--check", header, lib_src], "dynamic anh check",
       stdout_contains=b"anh check ok: demo.dyn")

    native_anh = ok(["anh", "--native", lib_src], "native anh")
    if header.read_bytes() != native_anh.stdout:
        fail("dynamic companion .anh differs from anh --native")
    header_text = header.read_text()
    if "(contract-hash" not in header_text or "(abi (version 1)" not in header_text:
        fail("dynamic .anh missing ABI metadata", extra=header_text)

    # Default output/header naming: foo.anl -> libfoo.anl.so + foo.anh.
    defdir = tmp / "defaults"
    defdir.mkdir()
    shutil.copyfile(lib_src, defdir / "foo.anl")
    ok(["build", "--anl-shared", "foo.anl"], "anl-shared default output",
       cwd=defdir)
    for name in ("libfoo.anl.so", "foo.anh"):
        if not (defdir / name).is_file():
            fail(f"anl-shared default output missing {name}",
                 extra=str(list(defdir.iterdir())))
    if (defdir / "libfoo.anl.so").read_bytes() != lib_so.read_bytes():
        fail("default-named .anl.so differs across output paths")

    # Deterministic release output (same basename in another directory).
    detdir = tmp / "det"
    detdir.mkdir()
    ok(["build", "--anl-shared", lib_src, "-o", detdir / "libfoo.anl.so",
        "--anh", detdir / "foo.anh"], "anl-shared deterministic build")
    if (detdir / "libfoo.anl.so").read_bytes() != lib_so.read_bytes():
        fail("release .anl.so output is not deterministic")
    if (detdir / "foo.anh").read_bytes() != header.read_bytes():
        fail("release .anl.so header is not deterministic")

    # Cache reuse.
    cached = ok(["build", "--anl-shared", lib_src, "-o", lib_so],
                "anl-shared cache hit")
    if b"up to date" not in cached.stderr:
        fail("anl-shared rebuild did not hit cache", cached)
    # Removing the companion header forces a rebuild that restores it.
    header.unlink()
    ok(["build", "--anl-shared", lib_src, "-o", lib_so],
       "anl-shared header restore")
    if not header.is_file():
        fail("cache hit did not restore missing companion .anh")
    if header.read_bytes() != native_anh.stdout:
        fail("restored companion .anh mismatch")

    # 2. Shared library layout: .anlmeta, SONAME, exports, debug gates.
    readelf = tool(["readelf", "-S", lib_so], "readelf -S .anl.so")
    if b".anlmeta" not in readelf.stdout:
        fail(".anl.so missing .anlmeta section", readelf)
    if b".debug_info" in readelf.stdout:
        fail("release .anl.so unexpectedly carries debug info", readelf)
    dyn = tool(["readelf", "-d", lib_so], "readelf -d .anl.so")
    dyn_text = dyn.stdout.decode("utf-8", "replace")
    if "SONAME" not in dyn_text or "libfoo.anl.so" not in dyn_text:
        fail(".anl.so missing SONAME libfoo.anl.so", dyn)
    so_bytes = lib_so.read_bytes()
    for needle in (b"anlmeta 1\n", b"module=demo.dyn\n", b"abi=1\n",
                   b"layout=1\n", b"target=x86_64-pc-linux-gnu\n",
                   b"compiler=0.2.0\n", b"export=point_sum\n",
                   b"export=add2\n"):
        if needle not in so_bytes:
            fail(f".anl.so missing metadata {needle!r}")
    if b"export=secret\n" in so_bytes:
        fail(".anl.so metadata leaked private export")

    exported = dyn_defined(lib_so)
    for sym in ("add2", "demo__dyn__add2", "demo__dyn__point_sum",
                "demo__dyn__make_choice", "demo__dyn__greet",
                "demo__dyn__make_bytes", "demo__dyn__append_len",
                "demo__dyn__free_bytes", "demo__dyn__risky",
                "demo__dyn__version"):
        if sym not in exported:
            fail(f"missing .anl.so export {sym}",
                 extra=str(sorted(exported)))
    for sym in ("secret", "demo__dyn__secret"):
        if sym in exported:
            fail(f"private symbol {sym} exported from .anl.so",
                 extra=str(sorted(exported)))
    if "main" in exported:
        fail(".anl.so exported main", extra=str(sorted(exported)))
    guard_syms = sorted(s for s in exported if s.startswith("anl_abi_v1_l1_"))
    if len(guard_syms) != 1:
        fail(".anl.so missing single ABI guard symbol",
             extra=str(sorted(exported)))
    guard_sym = guard_syms[0]
    if len(guard_sym) >= 200:
        fail("ABI guard symbol unexpectedly truncated")

    # Debug .anl.so carries DWARF.
    dbg_so = tmp / "libfoo_dbg.anl.so"
    ok(["build", "--anl-shared", "--debug", lib_src, "-o", dbg_so,
        "--anh", tmp / "foo_dbg.anh"], "debug anl-shared build")
    readelf_dbg = tool(["readelf", "-S", dbg_so], "readelf -S debug .anl.so")
    if b".debug_info" not in readelf_dbg.stdout:
        fail("debug .anl.so missing .debug_info", readelf_dbg)

    # 3. Interpreter / native-run parity of the library source itself.
    interp = run(["run", lib_src])
    if interp.returncode != 0 or interp.stderr:
        fail("library interpreter parity failed", interp)
    if interp.stdout != LIB_EXPECTED + b"0\n":
        fail("library interpreter output mismatch", interp,
             f"expected {LIB_EXPECTED + b'0\\n'!r}")
    native_run = run(["native-run", lib_src])
    if native_run.returncode != 0 or native_run.stderr:
        fail("library native-run parity failed", native_run)
    if native_run.stdout != LIB_EXPECTED:
        fail("library native-run output mismatch", native_run)

    # 4. Source-less dynamic consumer: header + .anl.so only.
    run_dir = tmp / "run"
    run_dir.mkdir()
    install_runtime(run_dir)
    shutil.copyfile(header, run_dir / "foo.anh")
    shutil.copyfile(lib_so, run_dir / "libfoo.anl.so")
    app_src = run_dir / "app.anl"
    app_src.write_text(APP_SRC)
    ok(["check", app_src], "dynamic consumer check")
    app_bin = run_dir / "app"
    ok(["build", app_src, "-o", app_bin], "dynamic consumer build")
    app_dyn = tool(["readelf", "-d", app_bin], "readelf -d app")
    app_dyn_text = app_dyn.stdout.decode("utf-8", "replace")
    for needle in ("libfoo.anl.so", "RUNPATH"):
        if needle not in app_dyn_text:
            fail(f"consumer missing {needle} in dynamic section", app_dyn)
    if "$ORIGIN" not in app_dyn_text:
        fail("consumer missing $ORIGIN runpath", app_dyn)
    undef = dyn_undefined(app_bin)
    if not any(s.startswith("demo__dyn__") for s in undef):
        fail("consumer has no undefined native symbols",
             extra=str(sorted(undef)))
    if guard_sym not in undef:
        fail("consumer does not reference ABI guard symbol",
             extra=str(sorted(undef)))

    asan_env = dict()
    if LIBASAN:
        asan_env["LD_PRELOAD"] = LIBASAN
        asan_env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    out = compile_and_run([app_bin], "dynamic consumer run", env=asan_env,
                          cwd=Path("/"))
    if out != APP_EXPECTED:
        fail("dynamic consumer output mismatch",
             extra=f"expected {APP_EXPECTED!r}, got {out!r}")

    # C ABI dual export in the same .anl.so remains callable.
    clib = ctypes.CDLL(str(lib_so))
    clib.add2.argtypes = [ctypes.c_int32, ctypes.c_int32]
    clib.add2.restype = ctypes.c_int32
    if clib.add2(2, 40) != 42:
        fail("C ABI alias in .anl.so returned wrong value")

    # Interpreter rejects native dynamic imports with the existing diagnostic.
    bad(["run", app_src], "interpreter rejects dynamic import",
        ["imported native functions require the LLVM backend"])

    # 5. Interface-only check and negative type/effect/unsafe/private checks.
    only_dir = tmp / "only"
    only_dir.mkdir()
    shutil.copyfile(header, only_dir / "foo.anh")
    only_app = only_dir / "app.anl"
    only_app.write_text(APP_SRC)
    ok(["check", only_app], "dynamic interface-only check")
    bad(["build", only_app, "-o", only_dir / "app"],
        "dynamic missing library build",
        ["native library not found", ".anl.so"])
    if (only_dir / "app.anlcache").exists():
        fail("failed dynamic build wrote cache file")

    bad_eff = run_dir / "bad_eff.anl"
    bad_eff.write_text('''(anl 1 (module demo.bad)
  (import "foo.anh" (only io_fn))
  (fn main (params) (ret u32) (effects) (return (call io_fn))))
''')
    bad(["check", bad_eff], "dynamic effect check", ["E_EFFECT_MISMATCH"])
    bad_unsafe = run_dir / "bad_unsafe.anl"
    bad_unsafe.write_text('''(anl 1 (module demo.bad)
  (import "foo.anh" (only risky))
  (fn main (params) (ret u32) (effects) (return (call risky (const u32 1)))))
''')
    bad(["check", bad_unsafe], "dynamic unsafe check", ["E_UNSAFE_CONTEXT"])
    bad_type = run_dir / "bad_type.anl"
    bad_type.write_text('''(anl 1 (module demo.bad)
  (import "foo.anh" (only point_sum))
  (fn main (params) (ret u32) (effects)
    (return (call point_sum (const u32 1)))))
''')
    bad(["check", bad_type], "dynamic type check",
        ["call argument type mismatch"])
    bad_priv = run_dir / "bad_priv.anl"
    bad_priv.write_text('''(anl 1 (module demo.bad)
  (import "foo.anh" (only secret))
  (fn main (params) (ret u32) (effects) (return (call secret))))
''')
    bad(["check", bad_priv], "dynamic private import check",
        ["imported name is not exported"])

    # 6. Runtime replacement: same interface updates behavior without relinking.
    v2_src = tmp / "foo_v2.anl"
    v2_src.write_text(LIB_SRC.replace("(return (const u32 1))",
                                      "(return (const u32 2))", 1))
    v2_dir = tmp / "v2"
    v2_dir.mkdir()
    ok(["build", "--anl-shared", v2_src, "-o", v2_dir / "libfoo.anl.so",
        "--anh", v2_dir / "foo.anh"], "v2 anl-shared")
    if (v2_dir / "foo.anh").read_text() != header_text:
        fail("implementation-only change altered dynamic .anh")
    saved_so = tmp / "libfoo.anl.so.v1"
    shutil.copyfile(lib_so, saved_so)
    shutil.copyfile(v2_dir / "libfoo.anl.so", run_dir / "libfoo.anl.so")
    out_v2 = compile_and_run([app_bin], "v2 swapped consumer run", env=asan_env)
    if out_v2 != APP_EXPECTED.replace(b"\n1\n", b"\n2\n"):
        fail("same-interface swap did not update behavior",
             extra=f"got {out_v2!r}")
    shutil.copyfile(saved_so, run_dir / "libfoo.anl.so")

    # 7. Runtime replacement with incompatible interface fails in loader
    #    (load-time ABI/layout/contract guard symbol).
    v3_src = tmp / "foo_v3.anl"
    v3_text = LIB_SRC.replace(
        "(fn version\n    (params) (ret u32) (effects)\n    (return (const u32 1)))",
        "(fn version\n    (params) (ret u64) (effects)\n    (return (const u64 1)))", 1)
    if v3_text == LIB_SRC:
        fail("failed to construct incompatible interface edit")
    v3_src.write_text(v3_text)
    v3_dir = tmp / "v3"
    v3_dir.mkdir()
    ok(["build", "--anl-shared", v3_src, "-o", v3_dir / "libfoo.anl.so",
        "--anh", v3_dir / "foo.anh"], "v3 anl-shared")
    shutil.copyfile(v3_dir / "libfoo.anl.so", run_dir / "libfoo.anl.so")
    swap = subprocess.run([str(app_bin)], cwd="/", stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    if swap.returncode == 0:
        fail("incompatible runtime swap unexpectedly ran", swap)
    swap_err = swap.stderr.decode("utf-8", "replace")
    if "anl_abi_v1_l1_" not in swap_err or "undefined symbol" not in swap_err:
        fail("incompatible runtime swap missing guard symbol error", swap)
    shutil.copyfile(saved_so, run_dir / "libfoo.anl.so")

    # Missing .so at runtime is reported by the loader.
    hidden = tmp / "libfoo.anl.so.hidden"
    shutil.move(run_dir / "libfoo.anl.so", hidden)
    missing_rt = subprocess.run([str(app_bin)], cwd="/",
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if missing_rt.returncode == 0:
        fail("consumer ran without shared library", missing_rt)
    if b"libfoo.anl.so" not in missing_rt.stderr:
        fail("missing runtime library error lacks soname", missing_rt)
    shutil.move(hidden, run_dir / "libfoo.anl.so")

    # 8. Build-time metadata/interface mismatch rejection.
    tamper = tmp / "tamper"
    tamper.mkdir()
    shutil.copyfile(header, tamper / "foo.anh")
    shutil.copyfile(lib_so, tamper / "libfoo.anl.so")
    shutil.copyfile(app_src, tamper / "app.anl")
    tamper_cases = [
        (b"compiler=0.2.0", b"compiler=9.9.9",
         ["native library ABI mismatch", "compiler version mismatch"]),
        (b"\nabi=1\n", b"\nabi=2\n",
         ["native library ABI mismatch", "unsupported native ABI version 2"]),
        (b"\nlayout=1\n", b"\nlayout=2\n",
         ["native library ABI mismatch",
          "unsupported native layout version 2"]),
    ]
    for old_b, new_b, needles in tamper_cases:
        shutil.copyfile(lib_so, tamper / "libfoo.anl.so")
        data = (tamper / "libfoo.anl.so").read_bytes()
        if old_b not in data:
            fail(f"cannot find metadata bytes {old_b!r} in .anl.so")
        (tamper / "libfoo.anl.so").write_bytes(
            data.replace(old_b, new_b, 1))
        bad(["build", tamper / "app.anl", "-o", tamper / "app"],
            f"tamper {old_b!r}", needles)

    # Contract hash tamper inside embedded metadata.
    shutil.copyfile(lib_so, tamper / "libfoo.anl.so")
    data = (tamper / "libfoo.anl.so").read_bytes()
    m = re.search(rb"\ncontract=([0-9a-f]{64})\n", data)
    if not m:
        fail("cannot locate contract hash in .anl.so metadata")
    orig_hash = m.group(1)
    bad_char = b"0" if orig_hash[0:1] != b"0" else b"1"
    tampered = data.replace(b"contract=" + orig_hash,
                            b"contract=" + bad_char + orig_hash[1:], 1)
    (tamper / "libfoo.anl.so").write_bytes(tampered)
    bad(["build", tamper / "app.anl", "-o", tamper / "app"],
        "tampered embedded contract hash",
        ["native library mismatch", "contract hash mismatch"])

    # Rehashed .anh with edited signature cannot whitewash the .so metadata.
    shutil.copyfile(lib_so, tamper / "libfoo.anl.so")
    good_anh = header.read_text()
    (tamper / "foo.anh").write_text(good_anh)
    sig_anh = good_anh.replace("(params (p point))", "(params (p point) (z u32))")
    if sig_anh == good_anh:
        fail("failed to edit dynamic header signature")
    body_hash = sha256(strip_abi_line(sig_anh).encode())
    sig_anh = re.sub(r'\(contract-hash "[0-9a-f]{64}"\)',
                     f'(contract-hash "{body_hash}")', sig_anh, count=1)
    (tamper / "foo.anh").write_text(sig_anh)
    bad(["build", tamper / "app.anl", "-o", tamper / "app"],
        "rehashed dynamic header vs .so",
        ["native library mismatch", "contract hash mismatch"])
    (tamper / "foo.anh").write_text(good_anh)

    # Binary built from a different interface is rejected against header.
    shutil.copyfile(v3_dir / "libfoo.anl.so", tamper / "libfoo.anl.so")
    bad(["build", tamper / "app.anl", "-o", tamper / "app"],
        "different-interface .anl.so",
        ["native library mismatch", "contract hash mismatch"])

    # Truncated / garbage / non-shared ELF objects fail the bounded reader.
    for idx, payload in enumerate([
            b"\x7fELF" + b"\x00" * 20,
            b"not an object",
            b""]):
        (tamper / "libfoo.anl.so").write_bytes(payload)
        bad(["build", tamper / "app.anl", "-o", tamper / "app"],
            f"invalid .anl.so payload {idx}",
            ["native library check failed"])
    # ET_EXEC executable masquerading as .anl.so is rejected.
    csrc = tmp / "exe.c"
    csrc.write_text("int main(void) { return 0; }\n")
    exe_path = tmp / "fake_exe"
    cc = subprocess.run(["clang", str(csrc), "-o", str(exe_path)],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if cc.returncode != 0:
        fail("clang failed building ET_EXEC fixture", cc)
    shutil.copyfile(exe_path, tamper / "libfoo.anl.so")
    bad(["build", tamper / "app.anl", "-o", tamper / "app"],
        "ET_EXEC as .anl.so",
        ["native library check failed"])

    # 9. Negative CLI/build restrictions.
    bad(["build", "--anl-shared", "--shared", lib_src, "-o",
         tmp / "x.anl.so"], "conflicting shared modes",
        ["--anl-shared cannot be combined"], expect_rc=2)
    bad(["build", "--anh", tmp / "x.anh", lib_src, "-o", tmp / "x"],
        "--anh without --anl-shared", ["--anh requires --anl-shared"],
        expect_rc=2)
    bad(["--target", "windows", "build", "--anl-shared", lib_src, "-o",
         tmp / "win.anl.so"], "anl-shared windows target",
        ["--anl-shared requires the Linux ELF target"], expect_rc=2)

    missing_header = tmp / "missingdep.anh"
    missing_header.write_bytes(header.read_bytes())
    imp_src = tmp / "impmod.anl"
    imp_src.write_text(f'''(anl 1 (module demo.impmod)
  (import "{missing_header}" (only version))
  (fn f (params) (ret u32) (effects) (return (call version))))
''')
    bad(["build", "--anl-shared", imp_src, "-o", tmp / "imp.anl.so"],
        "anl-shared missing native .anh dependency",
        ["native library not found"])
    gen_src = tmp / "gen.anl"
    gen_src.write_text('''(anl 1 (module demo.gen)
  (fn id (type-params (T)) (params (x T)) (ret T) (effects) (return x)))
''')
    bad(["build", "--anl-shared", gen_src, "-o", tmp / "gen.anl.so"],
        "anl-shared public generic", ["public generic"])

    # 10. Static-dynamic interop: two .anl.so libraries, one static .anlo,
    #     cross-boundary string/bytes handles and shared runtime state.
    mix = tmp / "mix"
    mix.mkdir()
    install_runtime(mix)
    a_src = mix / "a.anl"
    a_src.write_text('''(anl 1 (module lib.a)
  (fn greet (params (s string)) (ret string) (effects alloc)
    (return (str.concat "hi " s)))
  (fn make_bytes (params) (ret i64) (effects alloc)
    (let h (bytes.new (const u64 8)))
    (let ok (bytes.append_str h "abc"))
    (drop ok)
    (return h))
  (fn append_len (params (h i64) (s string)) (ret u64) (effects alloc)
    (let ok (bytes.append_str h s))
    (drop ok)
    (return (bytes.len h)))
  (fn free_bytes (params (h i64)) (ret unit) (effects alloc)
    (bytes.free h)
    (return (const unit))))
''')
    b_src = mix / "b.anl"
    b_src.write_text('''(anl 1 (module lib.b)
  (fn wrap (params (s string)) (ret string) (effects alloc)
    (return (str.concat "[" (str.concat s "]"))))
  (fn clear_handle (params (h i64)) (ret unit) (effects alloc)
    (bytes.free h)
    (return (const unit))))
''')
    c_src = mix / "c.anl"
    c_src.write_text('''(anl 1 (module lib.c)
  (fn triple (params (v u32)) (ret u32) (effects)
    (return (add v (add v v)))))
''')
    ok(["build", "--anl-shared", a_src, "-o", mix / "liba.anl.so",
        "--anh", mix / "a.anh"], "mix liba shared")
    ok(["build", "--anl-shared", b_src, "-o", mix / "libb.anl.so",
        "--anh", mix / "b.anh"], "mix libb shared")
    ok(["anlo", c_src, "-o", mix / "c.anlo", "--anh", mix / "c.anh"],
       "mix libc static")
    mix_app = mix / "app.anl"
    mix_app.write_text('''(anl 1 (module app.mix)
  (import "a.anh" (only greet make_bytes append_len free_bytes))
  (import "b.anh" (only wrap clear_handle))
  (import "c.anh" (only triple))
  (fn main (params) (ret u32) (effects io alloc)
    (println (call wrap (call greet "world")))
    (let h (call make_bytes))
    (let n (call append_len h "-de"))
    (println n)
    (call free_bytes h)
    (println (call triple (const u32 14)))
    (let h2 (bytes.new (const u64 4)))
    (let ok (bytes.append_str h2 "xy"))
    (drop ok)
    (let n2 (call append_len h2 ":"))
    (println n2)
    (call clear_handle h2)
    (return (const u32 0))))
''')
    mix_bin = mix / "app"
    ok(["build", mix_app, "-o", mix_bin], "mix consumer build")
    mix_dyn = tool(["readelf", "-d", mix_bin], "readelf -d mix app")
    mix_dyn_text = mix_dyn.stdout.decode("utf-8", "replace")
    for soname in ("liba.anl.so", "libb.anl.so"):
        if soname not in mix_dyn_text:
            fail(f"mix consumer missing NEEDED {soname}", mix_dyn)
    mix_out = compile_and_run([mix_bin], "mix consumer run", env=asan_env,
                              cwd=Path("/"))
    if mix_out != b"[hi world]\n6\n42\n3\n":
        fail("mix consumer output mismatch", extra=repr(mix_out))
    # native-run also resolves dynamic imports from library directories.
    ok(["native-run", mix_app], "mix native-run",
       stdout_contains=b"[hi world]\n6\n42\n3\n")

    # Native .anl.so rejects public closure signatures without ABI extension.
    clos_dir = tmp / "clos_dyn"
    clos_dir.mkdir()
    clos_src = clos_dir / "clos.anl"
    clos_src.write_text('''(anl 1
  (module demo.closdyn)
  (fn make
    (params (k u32))
    (ret (closure (params u32) (ret u32) (effects) (captures (copy u32))))
    (effects alloc)
    (return (closure (params (y u32)) (ret u32) (effects) (captures k)
              (return (add k y)))))
  (fn main (params) (ret u32) (effects alloc)
    (let f (call make (const u32 1)))
    (let r (call.fn f (const u32 2)))
    (drop f)
    (return r)))
''')
    clos_so = clos_dir / "libclos.anl.so"
    clos_anh = clos_dir / "clos.anh"
    bad(["build", "--anl-shared", clos_src, "-o", clos_so, "--anh", clos_anh],
        "anl-shared closure rejection",
        ["closure types are not allowed in module interfaces in this version"])
    for artifact in (clos_so, clos_anh):
        if artifact.exists():
            fail("anl-shared closure rejection wrote artifact",
                 extra=str(artifact))

print("dual ABI dynamic smoke ok")
