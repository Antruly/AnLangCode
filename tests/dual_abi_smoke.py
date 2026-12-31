#!/usr/bin/env python3
"""Dual ABI smoke tests: native .anh interface metadata, .anlo emission and
static link consumption without library source, ABI/contract hash rejection,
dual-backend parity and negative diagnostics."""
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


def ok(args, label, cwd=None, stdout_contains=b"", stderr_contains=b""):
    p = run(args, cwd=cwd)
    if p.returncode != 0:
        fail(f"{label}: expected success", p)
    if stdout_contains and stdout_contains not in p.stdout:
        fail(f"{label}: missing stdout {stdout_contains!r}", p)
    if stderr_contains and stderr_contains not in p.stderr:
        fail(f"{label}: missing stderr {stderr_contains!r}", p)
    return p


def bad(args, label, needles=(), cwd=None, expect_rc=1):
    p = run(args, cwd=cwd)
    if p.returncode != expect_rc:
        fail(f"{label}: expected exit {expect_rc}", p)
    err = p.stderr.decode("utf-8", "replace")
    if not p.stderr:
        fail(f"{label}: expected stderr diagnostics", p)
    for needle in needles:
        if needle not in err:
            fail(f"{label}: missing stderr {needle!r}", p)
    return p


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def strip_abi_line(anh_text):
    lines = anh_text.splitlines(keepends=True)
    kept = [ln for ln in lines if "  (abi " not in ln]
    if len(kept) != len(lines) - 1:
        fail("cannot locate single (abi ...) line", extra=anh_text)
    return "".join(kept)


LIB_SRC = '''(anl 1
  (module demo.abi)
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
  (module demo.app)
  (import "libx.anh" (only add2 point_sum make_choice greet point choice
                            make_bytes append_len free_bytes risky version))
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
    (let r (unsafe (call risky (const u32 5))))
    (println r)
    (println (call version))
    (return (const u32 0))))
'''


def compile_and_run(cmd, label, env=None):
    p = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, env=env)
    if p.returncode != 0 or p.stderr:
        fail(f"{label} failed", p)
    return p.stdout


with tempfile.TemporaryDirectory(prefix="anl-dualabi-") as td_raw:
    tmp = Path(td_raw)
    libdir = tmp / "lib"
    libdir.mkdir()
    lib_src = tmp / "libx.anl"
    lib_src.write_text(LIB_SRC)

    # 1. Legacy .anh generation stays deterministic and unchanged in format.
    legacy1 = ok(["anh", "examples/hello/hello.anl"], "legacy hello anh")
    if b"(abi " in legacy1.stdout:
        fail("legacy .anh unexpectedly gained ABI metadata", legacy1)
    if sha256(legacy1.stdout) != (
            "4be4404fbee12633da1b4fd956ab0ebcb74e20d0c55f435da7ab87948917d9b5"):
        fail("legacy hello .anh bytes changed", legacy1)

    # 2. Native .anh generation with metadata/hashes and visibility filtering.
    anh_path = libdir / "libx.anh"
    anlo_path = libdir / "libx.anlo"
    ok(["anh", "--native", lib_src, "-o", anh_path], "native anh")
    anh_text = anh_path.read_text()
    for needle in ["(abi (version 1) (layout-version 1)",
                   '(target "x86_64-pc-linux-gnu")',
                   '(compiler-version "0.2.0")',
                   "(type struct point (repr c)",
                   "(type enum choice (variant none)",
                   "(fn point_sum",
                   "(safety unsafe)",
                   "(export c)"]:
        if needle not in anh_text:
            fail(f"native .anh missing {needle!r}", extra=anh_text)
    for forbidden in ("hidden", "secret", "main",
                      "type-params", "(private)"):
        if forbidden in anh_text:
            fail(f"native .anh leaked {forbidden!r}", extra=anh_text)
    if not re.search(r'\(contract-hash "[0-9a-f]{64}"\)', anh_text):
        fail("native .anh missing contract hash", extra=anh_text)
    if not re.search(r'\(codegen-hash "[0-9a-f]{64}"\)', anh_text):
        fail("native .anh missing codegen hash", extra=anh_text)
    ok(["anh", "--native", lib_src], "native anh stdout",
       stdout_contains=anh_path.read_bytes())
    ok(["anh", "--check", anh_path, lib_src], "native anh check",
       stdout_contains=b"anh check ok: demo.abi")

    # 3. .anlo emission with embedded .anlmeta metadata and companion .anh.
    ok(["anlo", lib_src, "-o", anlo_path], "anlo emit")
    if not anh_path.is_file() or anh_path.read_text() != anh_text:
        fail("anlo default companion .anh mismatch")
    anlo_bytes = anlo_path.read_bytes()
    ok(["anlo", lib_src, "-o", tmp / "again.anlo", "--anh", tmp / "again.anh"],
       "anlo emit #2")
    if anlo_bytes != (tmp / "again.anlo").read_bytes():
        fail("release .anlo output is not deterministic")
    if (tmp / "again.anh").read_text() != anh_text:
        fail("anlo .anh output is not deterministic")
    nm = subprocess.run(["nm", "-g", "--defined-only", str(anlo_path)],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if nm.returncode != 0:
        fail("nm failed on .anlo", nm)
    exported = {line.split()[-1] for line in
                nm.stdout.decode("utf-8", "replace").splitlines()
                if len(line.split()) >= 3 and line.split()[-2] == "T"}
    for sym in ("add2", "demo__abi__add2", "demo__abi__point_sum",
                "demo__abi__greet", "demo__abi__make_bytes"):
        if sym not in exported:
            fail(f"missing .anlo symbol {sym}", extra=str(sorted(exported)))
    for sym in ("secret", "demo__abi__secret"):
        if sym in exported:
            fail(f"private symbol {sym} exported from .anlo",
                 extra=str(sorted(exported)))
    if "main" in exported:
        fail(".anlo exported main", extra=str(sorted(exported)))
    readelf = subprocess.run(["readelf", "-S", str(anlo_path)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if readelf.returncode != 0 or b".anlmeta" not in readelf.stdout:
        fail(".anlo missing .anlmeta section", readelf)
    if b".debug_info" in readelf.stdout:
        fail("release .anlo unexpectedly carries debug info", readelf)

    # 4. Debug .anlo carries DWARF and is linkable.
    dbg_anlo = tmp / "libx_dbg.anlo"
    ok(["anlo", "--debug", lib_src, "-o", dbg_anlo, "--anh",
        tmp / "libx_dbg.anh"], "debug anlo")
    readelf_dbg = subprocess.run(["readelf", "-S", str(dbg_anlo)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if b".debug_info" not in readelf_dbg.stdout:
        fail("debug .anlo missing .debug_info", readelf_dbg)

    # 5. Interpreter vs whole-program native vs split .anlo consumer parity.
    lib_expected = b"42\n7\n9\nhi world\n6\n1\n"
    app_expected = b"42\n7\n9\nhi world\n6\n5\n1\n"
    interp = run(["run", lib_src])
    if interp.returncode != 0 or interp.stderr:
        fail("library interpreter parity failed", interp)
    if interp.stdout != lib_expected + b"0\n":
        fail("library interpreter output mismatch", interp,
             f"expected {lib_expected + b'0\\n'!r}")
    native_run = run(["native-run", lib_src])
    if native_run.returncode != 0 or native_run.stderr:
        fail("library native-run parity failed", native_run)
    if native_run.stdout != lib_expected:
        fail("library native-run output mismatch", native_run)

    app_src = libdir / "app.anl"
    app_src.write_text(APP_SRC)
    app = tmp / "app"
    asan_env = dict()
    if LIBASAN:
        asan_env["LD_PRELOAD"] = LIBASAN
        asan_env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    ok(["build", app_src, "-o", app], "consumer build")
    out = compile_and_run([str(app)], "consumer run", env=asan_env)
    if out != app_expected:
        fail("split native consumer output mismatch",
             extra=f"expected {app_expected!r}, got {out!r}")

    # Same consumer built against a debug .anlo also runs.
    dbg_dir = tmp / "dbg_link"
    dbg_dir.mkdir()
    shutil.copyfile(lib_src, dbg_dir / "libx.anl")
    ok(["anlo", "--debug", dbg_dir / "libx.anl", "-o",
        dbg_dir / "libx.anlo", "--anh", dbg_dir / "libx.anh"], "debug lib")
    shutil.copyfile(app_src, dbg_dir / "app.anl")
    dbg_app = dbg_dir / "app_dbg"
    ok(["build", "--debug", dbg_dir / "app.anl", "-o", dbg_app],
       "consumer debug build against debug .anlo")
    if compile_and_run([str(dbg_app)], "debug consumer run") != app_expected:
        fail("debug split native consumer output mismatch")

    # 6. Cache reuse and implementation-only change invalidation.
    again = ok(["build", app_src, "-o", app], "consumer rebuild")
    if b"up to date" not in again.stderr:
        fail("consumer rebuild did not hit cache", again)
    lib_v2 = tmp / "libx_v2.anl"
    lib_v2_src = LIB_SRC.replace("(return (const u32 1))",
                                 "(return (const u32 2))", 1)
    if lib_v2_src == LIB_SRC:
        fail("failed to construct implementation-only edit")
    lib_v2.write_text(lib_v2_src)
    ok(["anh", "--native", lib_v2, "-o", tmp / "v2.anh"], "v2 anh")
    if (tmp / "v2.anh").read_text() != anh_text:
        fail("implementation-only change changed .anh interface")
    ok(["anlo", lib_v2, "-o", libdir / "libx.anlo", "--anh", anh_path],
       "v2 anlo")
    rebuilt = ok(["build", app_src, "-o", app], "consumer relink")
    if b"up to date" in rebuilt.stderr:
        fail("changed .anlo did not invalidate consumer cache", rebuilt)
    expected_v2 = app_expected.replace(b"\n1\n", b"\n2\n")
    if compile_and_run([str(app)], "v2 consumer run") != expected_v2:
        fail("v2 consumer output mismatch")
    ok(["anlo", lib_src, "-o", anlo_path, "--anh", anh_path], "restore anlo")

    # 7. C ABI dual export still works alongside native ABI.
    shared = tmp / "libx.so"
    static_lib = tmp / "libx.anla"
    ok(["build", "--shared", lib_src, "-o", shared], "C ABI shared")
    ok(["build", "--static", lib_src, "-o", static_lib], "C ABI static")
    if not shared.is_file() or not static_lib.is_file():
        fail("C ABI outputs missing")
    import ctypes
    clib = ctypes.CDLL(str(shared))
    clib.add2.argtypes = [ctypes.c_int32, ctypes.c_int32]
    clib.add2.restype = ctypes.c_int32
    if clib.add2(2, 40) != 42:
        fail("C ABI shared add2 mismatch")
    ar = subprocess.run(["ar", "t", str(static_lib)], stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if ar.returncode != 0 or b"module.o" not in ar.stdout:
        fail("C ABI static archive missing module.o", ar)

    # 8. .anla archive consumption: header foo.anh + libfoo.anla.
    arch_dir = tmp / "arch"
    arch_dir.mkdir()
    arch_src = arch_dir / "math.anl"
    arch_src.write_text('''(anl 1 (module demo.math)
  (fn double (params (x u32)) (ret u32) (effects) (return (add x x))))
''')
    ok(["anlo", arch_src, "-o", arch_dir / "math.anlo", "--anh",
        arch_dir / "math.anh"], "archive member anlo")
    ar2 = subprocess.run(["ar", "rcs", str(arch_dir / "libmath.anla"),
                          str(arch_dir / "math.anlo")],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ar2.returncode != 0:
        fail("ar failed creating .anla", ar2)
    (arch_dir / "math.anlo").unlink()
    arch_app = arch_dir / "app.anl"
    arch_app.write_text('''(anl 1 (module demo.arch_app)
  (import "math.anh" (only double))
  (fn main (params) (ret u32) (effects io)
    (println (call double (const u32 21)))
    (return (const u32 0))))
''')
    ok(["check", arch_app], "archive consumer check without binary in path")
    arch_exe = arch_dir / "app"
    ok(["build", arch_app, "-o", arch_exe], "archive consumer build")
    if compile_and_run([str(arch_exe)], "archive consumer run") != b"42\n":
        fail("archive consumer output mismatch")

    # 9. Interface-only validation works without any binary module.
    only_dir = tmp / "only"
    only_dir.mkdir()
    shutil.copyfile(anh_path, only_dir / "libx.anh")
    shutil.copyfile(app_src, only_dir / "app.anl")
    ok(["check", only_dir / "app.anl"], "interface-only check")
    bad(["build", only_dir / "app.anl", "-o", only_dir / "app"],
        "missing binary build", ["native library not found"])

    # 10. Negative diagnostics: interpretation, effects, safety, imports.
    bad(["run", app_src], "interpreter rejects native import",
        ["imported native functions require the LLVM backend"])

    bad_eff = libdir / "bad_eff.anl"
    bad_eff.write_text('''(anl 1 (module demo.bad)
  (import "libx.anh" (only io_fn))
  (fn main (params) (ret u32) (effects) (return (call io_fn))))
''')
    bad(["check", bad_eff], "effect check", ["E_EFFECT_MISMATCH"])

    bad_unsafe = libdir / "bad_unsafe.anl"
    bad_unsafe.write_text('''(anl 1 (module demo.bad)
  (import "libx.anh" (only risky))
  (fn main (params) (ret u32) (effects) (return (call risky (const u32 1)))))
''')
    bad(["check", bad_unsafe], "unsafe check", ["E_UNSAFE_CONTEXT"])

    bad_type = libdir / "bad_type.anl"
    bad_type.write_text('''(anl 1 (module demo.bad)
  (import "libx.anh" (only point_sum))
  (fn main (params) (ret u32) (effects)
    (return (call point_sum (const u32 1)))))
''')
    bad(["check", bad_type], "type check", ["call argument type mismatch"])

    bad_priv = libdir / "bad_priv.anl"
    bad_priv.write_text('''(anl 1 (module demo.bad)
  (import "libx.anh" (only secret))
  (fn main (params) (ret u32) (effects) (return (call secret))))
''')
    bad(["check", bad_priv], "private import check",
        ["imported name is not exported"])

    # 11. Tampered .anh interface, ABI metadata and hashes.
    tamper_dir = tmp / "tamper"
    tamper_dir.mkdir()
    shutil.copyfile(anh_path, tamper_dir / "libx.anh")
    shutil.copyfile(anlo_path, tamper_dir / "libx.anlo")
    shutil.copyfile(app_src, tamper_dir / "app.anl")
    good_anh = (tamper_dir / "libx.anh").read_text()
    sig_anh = good_anh.replace("(params (p point))", "(params (p point) (z u32))")
    if sig_anh == good_anh:
        fail("failed to edit .anh signature")
    (tamper_dir / "libx.anh").write_text(sig_anh)
    bad(["check", tamper_dir / "app.anl"], "tampered .anh signature",
        ["contract hash mismatch"])

    abi2 = good_anh.replace("(version 1)", "(version 2)", 1)
    (tamper_dir / "libx.anh").write_text(abi2)
    bad(["check", tamper_dir / "app.anl"], "unsupported ABI version",
        ["unsupported native ABI version 2"])

    comp = good_anh.replace('(compiler-version "0.2.0")',
                            '(compiler-version "9.9.9")', 1)
    (tamper_dir / "libx.anh").write_text(comp)
    bad(["check", tamper_dir / "app.anl"], "compiler version mismatch",
        ["compiler version mismatch"])

    layout = good_anh.replace("(layout-version 1)", "(layout-version 2)", 1)
    (tamper_dir / "libx.anh").write_text(layout)
    bad(["check", tamper_dir / "app.anl"], "layout version mismatch",
        ["unsupported native layout version 2"])

    target = good_anh.replace('"x86_64-pc-linux-gnu"', '"aarch64-linux-gnu"', 1)
    (tamper_dir / "libx.anh").write_text(target)
    bad(["check", tamper_dir / "app.anl"], "target mismatch",
        ["target mismatch"])

    # Malformed / truncated / oversized interfaces fail cleanly.
    for idx, content in enumerate([
            b"{{{", b"(anh 1 (module demo.abi)", b"",
            b"\x00\x01\xfe\xff" * 32,
            ("(" * 4000 + ")" * 4000).encode()]):
        p = tamper_dir / f"bad{idx}.anh"
        p.write_bytes(content)
        bad(["anh", "--check", p, lib_src],
            f"malformed native .anh {idx}")
        # Import-side validation of the malformed header.
        imp = tamper_dir / f"imp{idx}.anl"
        imp.write_text('''(anl 1 (module demo.bad)
  (import "bad%d.anh" (only add2))
  (fn main (params) (ret u32) (effects) (return (call add2
    (const i32 1) (const i32 2)))))
''' % idx)
        bad(["check", imp], f"malformed .anh import {idx}")

    # Header edited with a *recomputed* contract hash still cannot whitewash
    # the binary: object metadata contract hash must match.
    tamper_anh = good_anh.replace("(ret u32)", "(ret i64)")
    body_hash = sha256(strip_abi_line(tamper_anh).encode())
    tamper_anh = re.sub(r'\(contract-hash "[0-9a-f]{64}"\)',
                        f'(contract-hash "{body_hash}")', tamper_anh, count=1)
    (tamper_dir / "libx.anh").write_text(tamper_anh)
    bad(["build", tamper_dir / "app.anl", "-o", tamper_dir / "app"],
        "rehashed .anh vs object", ["native library mismatch",
                                    "contract hash mismatch"])

    # 12. Object metadata tampering and mismatched object builds.
    shutil.copyfile(anh_path, tamper_dir / "libx.anh")
    shutil.copyfile(anlo_path, tamper_dir / "libx.anlo")
    patched = (tamper_dir / "libx.anlo").read_bytes()
    if b"compiler=0.2.0" not in patched:
        fail("cannot find compiler field in .anlmeta")
    (tamper_dir / "libx.anlo").write_bytes(
        patched.replace(b"compiler=0.2.0", b"compiler=9.9.9", 1))
    bad(["build", tamper_dir / "app.anl", "-o", tamper_dir / "app"],
        "patched object compiler", ["native library ABI mismatch",
                                    "compiler version mismatch"])
    shutil.copyfile(anlo_path, tamper_dir / "libx.anlo")

    # Mismatched object built from a different interface (changed signature).
    lib_sig = tmp / "libx_sig.anl"
    sig_src = LIB_SRC.replace(
        "(fn point_sum\n    (params (p point))\n    (ret u32)",
        "(fn point_sum\n    (params (p point) (extra u32))\n    (ret u32)", 1)
    sig_src = sig_src.replace("(call point_sum p)", "(call point_sum p (const u32 0))")
    if sig_src == LIB_SRC:
        fail("failed to construct signature change")
    lib_sig.write_text(sig_src)
    ok(["anlo", lib_sig, "-o", tamper_dir / "libx.anlo", "--anh",
        tamper_dir / "sig.anh"], "mismatched object build")
    bad(["build", tamper_dir / "app.anl", "-o", tamper_dir / "app"],
        "mismatched object", ["native library mismatch",
                              "contract hash mismatch"])

    # Truncated / garbage objects are rejected by the bounded metadata reader.
    (tamper_dir / "libx.anlo").write_bytes(b"\x7fELF" + b"\x00" * 20)
    bad(["build", tamper_dir / "app.anl", "-o", tamper_dir / "app"],
        "truncated object", ["native library check failed"])
    (tamper_dir / "libx.anlo").write_bytes(b"not an object")
    bad(["build", tamper_dir / "app.anl", "-o", tamper_dir / "app"],
        "garbage object", ["native library check failed"])

    # 13. anh --check native mismatch diagnostics.
    lib_native_changed = tmp / "libx_changed.anl"
    changed_src = LIB_SRC.replace("(return (const u32 1))",
                                  "(return (const u32 2))", 1)
    lib_native_changed.write_text(changed_src)
    ok(["anh", "--check", anh_path, lib_native_changed],
       "native anh check ignores body-only change")
    sig_check = LIB_SRC.replace(
        "(params (p point))\n    (ret u32)",
        "(params (p point) (z u32))\n    (ret u32)", 1)
    sig_check = sig_check.replace("(call point_sum p)",
                                  "(call point_sum p (const u32 0))")
    if sig_check == LIB_SRC:
        fail("failed to construct signature check source")
    (tmp / "libx_sigcheck.anl").write_text(sig_check)
    bad(["anh", "--check", anh_path, tmp / "libx_sigcheck.anl"],
        "native anh check signature diff",
        ["anh check failed:", "function point_sum:", "params"])

    # 14. Native ABI v1 rejects public generics and native .anh interface
    #     imports, while .anl source imports compile into the module.
    gen_src = tmp / "gen.anl"
    gen_src.write_text('''(anl 1 (module demo.gen)
  (type struct Box (type-params (T)) (field value T))
  (fn id (type-params (T)) (params (x T)) (ret T) (effects) (return x)))
''')
    bad(["anh", "--native", gen_src], "public generic anh",
        ["public generic"])
    bad(["anlo", gen_src, "-o", tmp / "gen.anlo"], "public generic anlo",
        ["public generic"])
    imp_src = tmp / "impmod.anl"
    imp_src.write_text(f'''(anl 1 (module demo.impmod)
  (import "{lib_src}" (only version))
  (fn f (params) (ret u32) (effects) (return (call version))))
''')
    imp_anh = tmp / "impmod.anh"
    ok(["anh", "--native", imp_src, "-o", imp_anh], "native source import anh")
    imp_text = imp_anh.read_text()
    if "(fn f" not in imp_text:
        fail("importing native .anh missing root export", extra=imp_text)
    for forbidden in ("demo__abi__", "(fn version"):
        if forbidden in imp_text:
            fail(f"importing native .anh leaked imported name {forbidden!r}",
                 extra=imp_text)
    ok(["anh", "--check", imp_anh, imp_src], "native source import anh check",
       stdout_contains=b"anh check ok: demo.impmod")
    ok(["anlo", imp_src, "-o", tmp / "imp.anlo", "--anh", imp_anh],
       "native source import anlo")
    missing_anh = tmp / "missingdep.anh"
    missing_anh.write_bytes(anh_path.read_bytes())
    bad_imp = tmp / "bad_anhim.anl"
    bad_imp.write_text(f'''(anl 1 (module demo.badim)
  (import "{missing_anh}" (only add2))
  (fn f (params) (ret i32) (effects)
    (return (call add2 (const i32 1) (const i32 2)))))
''')
    bad(["anh", "--native", bad_imp], "missing native .anh dependency anh",
        ["native library not found"])
    bad(["anlo", bad_imp, "-o", tmp / "badim.anlo"],
        "missing native .anh dependency anlo", ["native library not found"])

    # 15. Library source removed: consumer still compiles/runs from .anh + .anlo.
    gone_dir = tmp / "gone"
    gone_dir.mkdir()
    shutil.copyfile(anh_path, gone_dir / "libx.anh")
    shutil.copyfile(anlo_path, gone_dir / "libx.anlo")
    shutil.copyfile(app_src, gone_dir / "app.anl")
    gone_app = gone_dir / "app"
    ok(["build", gone_dir / "app.anl", "-o", gone_app], "source-less build")
    if compile_and_run([str(gone_app)], "source-less run", env=asan_env) != app_expected:
        fail("source-less consumer output mismatch")

    # 16. Native ABI v1 rejects public closure signatures without extending
    #     the .anh/.anlo metadata format.
    clos_src = tmp / "clos_src.anl"
    clos_src.write_text('''(anl 1
  (module demo.closabi)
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
    clos_needle = "closure types are not allowed in module interfaces in this version"
    p = bad(["anh", "--native", clos_src], "native closure anh", [clos_needle])
    if p.stdout:
        fail("native closure anh wrote output", p)
    clos_anlo = tmp / "clos.anlo"
    bad(["anlo", clos_src, "-o", clos_anlo], "native closure anlo",
        [clos_needle])
    if clos_anlo.exists():
        fail("native closure anlo wrote artifact")

print("dual ABI smoke ok")
