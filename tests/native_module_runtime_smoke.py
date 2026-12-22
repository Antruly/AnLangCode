#!/usr/bin/env python3
"""Native module runtime smoke tests.

Covers the standalone libanlangrt.so shared runtime (SONAME, reproducible
output, hidden internal symbols, public anl_* exports), .anl.so DT_NEEDED
dependency instead of host-provided runtime symbols, the explicit typed
lib.open/lib.symbol/lib.close loader lifecycle (metadata and ABI guard
validation, exported symbol resolution, multi-handle reuse), negative cases
(missing symbol, metadata/version mismatch, forged/stale/duplicate-closed
handles, load-after-unload rejection), interpreter/native parity and
ASan/LSan native runs."""
import ctypes
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLANG_SAN = ROOT / "build-san" / "anlangc"
RUNTIME_SO = ROOT / "build" / "libanlangrt.so.1"
RUNTIME_LINK = ROOT / "build" / "libanlangrt.so"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not RUNTIME_SO.is_file():
    raise SystemExit("libanlangrt.so.1 missing; run make runtime-shared first")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)


def fail(label, proc=None, extra=""):
    print("FAIL:", label)
    if proc is not None:
        print("rc:", proc.returncode)
        print("stdout:", proc.stdout.decode("utf-8", "replace"))
        print("stderr:", proc.stderr.decode("utf-8", "replace"))
    if extra:
        print(extra)
    sys.exit(1)


def run(args, cwd=None, env=None, exe=ANLANG):
    return subprocess.run([str(exe)] + [str(a) for a in args],
                          cwd=str(cwd or ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env)


def tool(args, label):
    p = subprocess.run([str(a) for a in args], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        fail(f"{label}: tool failed", p)
    return p


def ok(args, label, cwd=None, env=None, exe=ANLANG):
    p = run(args, cwd=cwd, env=env, exe=exe)
    if p.returncode != 0:
        fail(f"{label}: expected success", p)
    return p


def bad(args, label, needles=(), cwd=None, env=None, exe=ANLANG):
    p = run(args, cwd=cwd, env=env, exe=exe)
    if p.returncode == 0:
        fail(f"{label}: expected failure", p)
    err = p.stderr.decode("utf-8", "replace")
    if not p.stderr:
        fail(f"{label}: expected stderr diagnostics", p)
    for needle in needles:
        if needle not in err:
            fail(f"{label}: missing stderr {needle!r}", p)
    return p


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def dyn_defined(path):
    nm = tool(["nm", "-D", "--defined-only", path], f"nm -D {path}")
    out = []
    for line in nm.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[-2] in ("T", "B", "D", "V", "W"):
            out.append(parts[-1])
    return out


def dyn_undefined(path):
    nm = tool(["nm", "-D", "--undefined-only", path], f"nm -u -D {path}")
    out = set()
    for line in nm.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if parts:
            out.add(parts[-1])
    return out


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", extra=text)


LIB_SRC = '''(anl 1
  (module demo.rt)
  (fn add2 (params (a i32) (b i32)) (ret i32) (effects)
    (return (add a b)))
  (fn version (params) (ret u32) (effects)
    (return (const u32 11)))
  (fn payload_ok (params) (ret bool) (effects)
    (return (crypto.ct_equal "abc" "abc"))))
'''

ZLIB_SRC = '''(anl 1
  (module demo.runtimeprov)
  (fn payload_ok (params) (ret bool) (effects)
    (return (crypto.ct_equal "abc" "abc"))))
'''

APP_TEMPLATE = '''(anl 1
  (module demo.loaderapp)
  (fn main (params) (ret u32) (effects io alloc)
    (let h1 (unsafe (lib.open "{lib}")))
    (let add1 (unsafe (lib.symbol h1 "demo.rt.add2"
      (fn (params i32 i32) (ret i32) (effects)))))
    (let ver1 (unsafe (lib.symbol h1 "version"
      (fn (params) (ret u32) (effects)))))
    (let pad1 (unsafe (lib.symbol h1 "payload_ok"
      (fn (params) (ret bool) (effects)))))
    (println (unsafe (call.fnptr add1 (const i32 20) (const i32 22))))
    (println (unsafe (call.fnptr ver1)))
    (println (unsafe (call.fnptr pad1)))
    (let h2 (unsafe (lib.open "{lib}")))
    (let add2 (unsafe (lib.symbol h2 "add2"
      (fn (params i32 i32) (ret i32) (effects)))))
    (println (unsafe (call.fnptr add2 (const i32 -5) (const i32 8))))
    (unsafe (lib.close h1))
    (println (unsafe (call.fnptr add2 (const i32 100) (const i32 1))))
    (unsafe (lib.close h2))
    (let h3 (unsafe (lib.open "{lib}")))
    (let ver3 (unsafe (lib.symbol h3 "demo.rt.version"
      (fn (params) (ret u32) (effects)))))
    (println (unsafe (call.fnptr ver3)))
    (unsafe (lib.close h3))
    (return (const u32 0))))
'''

APP_EXPECTED = b"42\n11\ntrue\n3\n101\n11\n"


def app_source(lib_path):
    return APP_TEMPLATE.format(lib=lib_path)


def run_pair(src_path, expected, label, asan=False):
    """Run interpreter (returns main return value printed last) and native."""
    interp = ok(["run", src_path], f"{label} interpreter")
    if interp.stdout != expected + b"0\n":
        fail(f"{label} interpreter output mismatch", interp,
             f"expected {expected + b'0\\n'!r}")
    if interp.stderr:
        fail(f"{label} interpreter unexpected stderr", interp)
    native = ok(["native-run", src_path], f"{label} native-run")
    if native.stdout != expected:
        fail(f"{label} native output mismatch", native,
             f"expected {expected!r}")
    if native.stderr:
        fail(f"{label} native unexpected stderr", native)
    if asan:
        app = src_path.parent / "app_san"
        ok(["build", src_path, "-o", app], f"{label} build")
        env = dict(os.environ)
        if LIBASAN:
            env["LD_PRELOAD"] = LIBASAN
            env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        p = subprocess.run([str(app)], cwd=str(ROOT), env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if p.returncode != 0 or p.stdout != expected:
            fail(f"{label} ASan/LSan native run", p)
        if LIBASAN:
            check_sanitizer(f"{label} native ASan/LSan", p.stderr)
    return interp, native


with tempfile.TemporaryDirectory(prefix="anl-native-module-") as td_raw:
    tmp = Path(td_raw)

    # 1. Standalone runtime: SONAME, hidden internal symbols, public exports
    #    and byte-identical reproducible rebuild.
    rt_bytes = RUNTIME_SO.read_bytes()
    rt_dyn = tool(["readelf", "-d", RUNTIME_SO], "readelf -d libanlangrt")
    rt_dyn_text = rt_dyn.stdout.decode("utf-8", "replace")
    if "SONAME" not in rt_dyn_text or "libanlangrt.so.1" not in rt_dyn_text:
        fail("libanlangrt.so.1 missing SONAME", rt_dyn)
    rt_exports = dyn_defined(RUNTIME_SO)
    if not rt_exports:
        fail("libanlangrt.so.1 has no dynamic exports")
    non_public = [s for s in rt_exports if not s.startswith("anl_")]
    if non_public:
        fail("libanlangrt.so.1 exports non-public/internal symbols",
             extra=str(sorted(non_public)[:20]))
    for internal in ("mbedtls_sha256_init", "mt_sha256", "dprintf",
                     "anl_abi_v1_l1_", "main"):
        if internal in rt_exports:
            fail(f"libanlangrt.so.1 leaked internal symbol {internal}")
    for required in ("anl_module_open", "anl_module_symbol",
                     "anl_module_close", "anl_module_is_active",
                     "anl_module_require_active", "anl_crypto_sha256_hex",
                     "anl_zlib_compress"):
        if required not in rt_exports:
            fail(f"libanlangrt.so.1 missing public export {required}")
    if not RUNTIME_LINK.exists() or not RUNTIME_LINK.is_symlink():
        fail("build/libanlangrt.so symlink missing")
    # Force a full rebuild of the runtime objects and compare bytes.
    shutil.rmtree(ROOT / "build" / "rtobj", ignore_errors=True)
    RUNTIME_SO.unlink(missing_ok=True)
    RUNTIME_LINK.unlink(missing_ok=True)
    p = subprocess.run(["make", "-s", "runtime-shared"], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        fail("runtime-shared reproducible rebuild failed", p)
    if not RUNTIME_SO.is_file() or RUNTIME_LINK.is_symlink() is False:
        fail("runtime-shared rebuild did not recreate shared runtime")
    rebuilt = RUNTIME_SO.read_bytes()
    if sha256_bytes(rebuilt) != sha256_bytes(rt_bytes):
        fail("libanlangrt.so.1 output is not reproducible",
             extra=f"{sha256_bytes(rt_bytes)} != {sha256_bytes(rebuilt)}")

    # 2. Build native modules with --anl-shared and inspect ELF metadata.
    lib_src = tmp / "libdemo.anl"
    lib_src.write_text(LIB_SRC)
    lib_so = tmp / "libdemo.anl.so"
    lib_anh = tmp / "demo.anh"
    ok(["build", "--anl-shared", lib_src, "-o", lib_so, "--anh", lib_anh],
       "demo anl-shared build")
    crypt_src = tmp / "libcrypt.anl"
    crypt_src.write_text(ZLIB_SRC)
    crypt_so = tmp / "libcrypt.anl.so"
    ok(["build", "--anl-shared", crypt_src, "-o", crypt_so,
        "--anh", tmp / "crypt.anh"], "crypt anl-shared build")
    # Runtime shared library beside the modules for $ORIGIN resolution.
    shutil.copyfile(RUNTIME_SO, tmp / "libanlangrt.so.1")

    lib_dyn = tool(["readelf", "-d", lib_so], "readelf -d demo .anl.so")
    lib_dyn_text = lib_dyn.stdout.decode("utf-8", "replace")
    if "SONAME" not in lib_dyn_text or "libdemo.anl.so" not in lib_dyn_text:
        fail("demo .anl.so missing SONAME", lib_dyn)
    if "NEEDED" not in lib_dyn_text or "libanlangrt.so.1" not in lib_dyn_text:
        fail(".anl.so does not DT_NEEDED libanlangrt.so.1", lib_dyn)
    if "$ORIGIN" not in lib_dyn_text:
        fail(".anl.so missing $ORIGIN RUNPATH", lib_dyn)
    lib_exports = dyn_defined(lib_so)
    for sym in ("demo__rt__add2", "demo__rt__version",
                "demo__rt__payload_ok"):
        if sym not in lib_exports:
            fail(f"demo .anl.so missing export {sym}")
    for internal in ("mbedtls_sha256_init", "mt_sha256", "dprintf"):
        if internal in lib_exports:
            fail(f"demo .anl.so leaked internal symbol {internal}")
    guards = [s for s in lib_exports if s.startswith("anl_abi_v1_l1_")]
    if len(guards) != 1:
        fail("demo .anl.so missing single ABI guard symbol")
    crypt_undef = dyn_undefined(crypt_so)
    if "anl_crypto_ct_equal" not in crypt_undef:
        fail("libcrypt.anl.so does not leave runtime provider symbol "
             "undefined for libanlangrt.so.1",
             extra=str(sorted(crypt_undef)))
    crypt_def = set(dyn_defined(crypt_so))
    if "anl_crypto_ct_equal" in crypt_def:
        fail("libcrypt.anl.so statically embedded runtime provider symbol")
    crypt_dyn = tool(["readelf", "-d", crypt_so], "readelf -d crypt .anl.so")
    if "libanlangrt.so.1" not in crypt_dyn.stdout.decode("utf-8", "replace"):
        fail("libcrypt.anl.so missing libanlangrt.so.1 NEEDED", crypt_dyn)

    # 3. Positive: typed loader lifecycle, cross-handle reuse, parity.
    app_src = tmp / "app.anl"
    app_src.write_text(app_source(str(lib_so)))
    ok(["check", app_src], "positive loader check")
    interp, native = run_pair(app_src, APP_EXPECTED, "positive loader",
                              asan=True)
    ll = ok(["emit-llvm", app_src], "loader emit-llvm")
    ll_text = ll.stdout.decode("utf-8", "replace")
    for needle in ("@anl_module_open_checked", "@anl_module_symbol_checked",
                   "@anl_module_close_checked",
                   "@anl_module_require_active"):
        if needle not in ll_text:
            fail(f"loader IR missing {needle}")
    app_bin = tmp / "app_bin"
    ok(["build", app_src, "-o", app_bin], "positive loader build")
    direct = subprocess.run([str(app_bin)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if direct.returncode != 0 or direct.stdout != APP_EXPECTED:
        fail("direct built loader app output mismatch", direct)

    # Ensure interpreter also runs the provider-dependent module path.
    crypt_app = tmp / "crypt_app.anl"
    crypt_app.write_text('''(anl 1
  (module demo.cryptapp)
  (fn main (params) (ret u32) (effects io alloc)
    (let h (unsafe (lib.open "%s")))
    (let f (unsafe (lib.symbol h "payload_ok"
      (fn (params) (ret bool) (effects)))))
    (println (unsafe (call.fnptr f)))
    (unsafe (lib.close h))
    (return (const u32 0))))
''' % crypt_so)
    run_pair(crypt_app, b"true\n", "provider module")

    # 4. Negative: missing exported symbol (runtime resolution error).
    missing_src = tmp / "missing.anl"
    missing_src.write_text('''(anl 1
  (module demo.missing)
  (fn main (params) (ret u32) (effects io alloc)
    (let h (unsafe (lib.open "%s")))
    (let f (unsafe (lib.symbol h "does_not_exist"
      (fn (params) (ret i32) (effects)))))
    (println (unsafe (call.fnptr f)))
    (unsafe (lib.close h))
    (return (const u32 0))))
''' % lib_so)
    ok(["check", missing_src], "missing symbol check")
    bad(["run", missing_src], "missing symbol interpreter",
        ["not exported", "does_not_exist"])
    missing_bin = tmp / "missing_bin"
    ok(["build", missing_src, "-o", missing_bin], "missing symbol build")
    p = subprocess.run([str(missing_bin)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode == 0 or b"not exported" not in p.stderr or \
            b"does_not_exist" not in p.stderr:
        fail("missing symbol native rejection", p)

    # 5. Negative: metadata/version/guard mismatches on both backends.
    good_bytes = lib_so.read_bytes()
    tamper_dir = tmp / "tamper"
    tamper_dir.mkdir()
    shutil.copyfile(RUNTIME_SO, tamper_dir / "libanlangrt.so.1")
    tamper_cases = []
    for name, old, new, needle in [
        ("abi", b"\nabi=1\n", b"\nabi=2\n",
         "unsupported native ABI version 2"),
        ("layout", b"\nlayout=1\n", b"\nlayout=2\n",
         "unsupported native layout version 2"),
        ("compiler", b"compiler=0.2.0\n", b"compiler=9.9.9\n",
         "compiler version mismatch"),
        ("target", b"target=x86_64-pc-linux-gnu\n",
         b"target=x86_64-pc-linux-gnx\n", "target mismatch"),
    ]:
        if old not in good_bytes:
            fail(f"cannot locate metadata bytes {old!r} in .anl.so")
        data = good_bytes.replace(old, new, 1)
        path = tamper_dir / f"bad_{name}.anl.so"
        path.write_bytes(data)
        tamper_cases.append((name, path, needle))
    if b"contract=" not in good_bytes:
        fail("cannot locate contract metadata in .anl.so")
    m = re.search(rb"\ncontract=([0-9a-f]{64})\n", good_bytes)
    if not m:
        fail("cannot locate contract hash in .anl.so")
    oh = m.group(1)
    bad_char = b"0" if oh[:1] != b"0" else b"1"
    guard_path = tamper_dir / "bad_guard.anl.so"
    guard_path.write_bytes(good_bytes.replace(
        b"contract=" + oh, b"contract=" + bad_char + oh[1:], 1))
    tamper_cases.append(("guard", guard_path, "ABI guard symbol mismatch"))

    # Non-ELF / truncated payloads and an ELF without .anlmeta.
    trunc_path = tamper_dir / "truncated.anl.so"
    trunc_path.write_bytes(b"\x7fELF" + b"\x00" * 20)
    tamper_cases.append(("truncated", trunc_path, "invalid native module"))
    junk_path = tamper_dir / "junk.anl.so"
    junk_path.write_bytes(b"not an ELF shared library")
    tamper_cases.append(("junk", junk_path, "invalid native module"))
    plain_c = tamper_dir / "plain.c"
    plain_c.write_text("int plain_symbol(void) { return 1; }\n")
    plain_so = tamper_dir / "plain.anl.so"
    cc = subprocess.run(["clang", "-shared", "-fPIC", str(plain_c), "-o",
                         str(plain_so)], stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if cc.returncode != 0:
        fail("clang failed building plain .anl.so fixture", cc)
    tamper_cases.append(("no_meta", plain_so,
                         "missing embedded .anlmeta metadata"))

    for name, path, needle in tamper_cases:
        src = tamper_dir / f"open_{name}.anl"
        src.write_text('''(anl 1
  (module demo.badopen)
  (fn main (params) (ret u32) (effects io alloc)
    (let h (unsafe (lib.open "%s")))
    (unsafe (lib.close h))
    (return (const u32 0))))
''' % path)
        ok(["check", src], f"tamper {name} check")
        bad(["run", src], f"tamper {name} interpreter", [needle])
        bad(["native-run", src], f"tamper {name} native", [needle])
    missing_path_app = tamper_dir / "open_missing_file.anl"
    missing_path_app.write_text('''(anl 1
  (module demo.nofile)
  (fn main (params) (ret u32) (effects io alloc)
    (let h (unsafe (lib.open "%s")))
    (unsafe (lib.close h))
    (return (const u32 0))))
''' % (tamper_dir / "nope.anl.so"))
    bad(["run", missing_path_app], "missing module file interpreter",
        ["cannot read native module"])
    bad(["native-run", missing_path_app], "missing module file native",
        ["cannot read native module"])

    # 6. Forged/stale/duplicate-closed handles through the runtime C API.
    rt = ctypes.CDLL(str(RUNTIME_SO))
    rt.anl_module_open.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                   ctypes.c_int64]
    rt.anl_module_open.restype = ctypes.c_int64
    rt.anl_module_symbol.argtypes = [ctypes.c_int64, ctypes.c_char_p,
                                     ctypes.c_char_p, ctypes.c_int64]
    rt.anl_module_symbol.restype = ctypes.c_void_p
    rt.anl_module_close.argtypes = [ctypes.c_int64, ctypes.c_char_p,
                                    ctypes.c_int64]
    rt.anl_module_close.restype = ctypes.c_int64
    rt.anl_module_is_active.argtypes = [ctypes.c_int64]
    rt.anl_module_is_active.restype = ctypes.c_int64
    rt.anl_module_export_count.argtypes = [ctypes.c_int64]
    rt.anl_module_export_count.restype = ctypes.c_int64
    rt.anl_module_export_name.argtypes = [ctypes.c_int64, ctypes.c_int64,
                                          ctypes.c_char_p, ctypes.c_int64]
    rt.anl_module_export_name.restype = ctypes.c_int64
    errbuf = ctypes.create_string_buffer(512)

    def rt_open(path):
        errbuf.value = b""
        h = rt.anl_module_open(str(path).encode(), errbuf, 512)
        return h, errbuf.value.decode("utf-8", "replace")

    h, err = rt_open(lib_so)
    if h <= 0:
        fail(f"ctypes anl_module_open failed: {err}")
    if rt.anl_module_is_active(h) != 1:
        fail("opened handle is not active")
    count = rt.anl_module_export_count(h)
    if count != 3:
        fail(f"unexpected export count {count}")
    names = []
    for i in range(count):
        nb = ctypes.create_string_buffer(128)
        if rt.anl_module_export_name(h, i, nb, 128) < 0:
            fail("anl_module_export_name failed")
        names.append(nb.value.decode())
    for required in ("add2", "version", "payload_ok"):
        if required not in names:
            fail(f"export list missing {required}: {names}")
    errbuf.value = b""
    sym = rt.anl_module_symbol(h, b"demo.rt.add2", errbuf, 512)
    if not sym:
        fail("ctypes anl_module_symbol failed")
    errbuf.value = b""
    if rt.anl_module_symbol(h, b"missing", errbuf, 512):
        fail("missing symbol unexpectedly resolved")
    if b"not exported" not in errbuf.value:
        fail("missing symbol error text unexpected", extra=errbuf.value.decode())
    errbuf.value = b""
    if rt.anl_module_close(h, errbuf, 512) != 0:
        fail("first anl_module_close failed")
    if rt.anl_module_is_active(h) != 0:
        fail("closed handle still active")
    if rt.anl_module_export_count(h) != -1:
        fail("closed handle export count accepted")
    errbuf.value = b""
    if rt.anl_module_symbol(h, b"add2", errbuf, 512) is not None:
        fail("stale handle symbol lookup succeeded")
    if b"stale" not in errbuf.value:
        fail("stale handle diagnostic missing", extra=errbuf.value.decode())
    errbuf.value = b""
    if rt.anl_module_close(h, errbuf, 512) != -1:
        fail("duplicate close succeeded")
    if b"already closed" not in errbuf.value:
        fail("duplicate close diagnostic missing", extra=errbuf.value.decode())
    for forged in (0, -1, h + 1, h + 999, 0x7FFFFFFF):
        if rt.anl_module_is_active(forged) != 0:
            fail(f"forged handle {forged} reported active")
        errbuf.value = b""
        if rt.anl_module_symbol(forged, b"add2", errbuf, 512) is not None:
            fail(f"forged handle {forged} resolved a symbol")
        if b"invalid" not in errbuf.value:
            fail(f"forged handle {forged} diagnostic missing",
                 extra=errbuf.value.decode())
        errbuf.value = b""
        if rt.anl_module_close(forged, errbuf, 512) != -1:
            fail(f"forged handle {forged} close succeeded")
    # Metadata tamper through the C API.
    h_bad, err_bad = rt_open(tamper_dir / "bad_abi.anl.so")
    if h_bad != 0 or "unsupported native ABI version 2" not in err_bad:
        fail(f"runtime API metadata tamper accepted: {h_bad} {err_bad!r}")

    # 7. Post-unload call rejection.
    # 7a. Static ownership validator rejects calls through a function pointer
    #     after lib.close on both backends.
    post_src = tmp / "post_close.anl"
    post_src.write_text('''(anl 1
  (module demo.postclose)
  (fn main (params) (ret u32) (effects io alloc)
    (let h (unsafe (lib.open "%s")))
    (let f (unsafe (lib.symbol h "add2"
      (fn (params i32 i32) (ret i32) (effects)))))
    (unsafe (lib.close h))
    (println (unsafe (call.fnptr f (const i32 1) (const i32 2))))
    (return (const u32 0))))
''' % lib_so)
    bad(["check", post_src], "post-close check rejection",
        ["E_LIBRARY_CLOSE_LIVE", "function pointer is still live"])
    bad(["run", post_src], "post-close interpreter rejection",
        ["E_LIBRARY_CLOSE_LIVE"])
    bad(["build", post_src, "-o", tmp / "post_close_bin"],
        "post-close native build rejection", ["E_LIBRARY_CLOSE_LIVE"])
    # 7b. Runtime guard used by generated native calls rejects a stale handle.
    guard_script = tmp / "guard_stale.py"
    guard_script.write_text(f'''import ctypes, sys
rt = ctypes.CDLL(sys.argv[1])
rt.anl_module_open.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int64]
rt.anl_module_open.restype = ctypes.c_int64
rt.anl_module_close.argtypes = [ctypes.c_int64, ctypes.c_char_p, ctypes.c_int64]
rt.anl_module_close.restype = ctypes.c_int64
rt.anl_module_require_active.argtypes = [ctypes.c_int64]
rt.anl_module_require_active.restype = None
err = ctypes.create_string_buffer(256)
h = rt.anl_module_open(sys.argv[2].encode(), err, 256)
if h <= 0:
    sys.stderr.write(err.value.decode() + "\\n")
    sys.exit(2)
if rt.anl_module_close(h, err, 256) != 0:
    sys.exit(3)
rt.anl_module_require_active(h)
''')
    guard_proc = subprocess.run(
        [sys.executable, str(guard_script), str(RUNTIME_SO), str(lib_so)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if guard_proc.returncode == 0:
        fail("runtime post-unload guard unexpectedly succeeded", guard_proc)
    if b"module is unloaded" not in guard_proc.stderr:
        fail("runtime post-unload guard diagnostic missing", guard_proc)

    # 8. ASan/LSan interpreter run with the sanitized compiler build, if built.
    if ANLANG_SAN.is_file():
        san_env = dict(os.environ)
        san_env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        san_env["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
        san_env.pop("LD_PRELOAD", None)
        p = run(["run", app_src], env=san_env, exe=ANLANG_SAN)
        if p.returncode != 0 or p.stdout != APP_EXPECTED + b"0\n":
            fail("ASan/LSan interpreter run failed", p)
        check_sanitizer("interpreter ASan/LSan", p.stderr)
    else:
        print("skip: sanitized interpreter not built")

    if not LIBASAN:
        print("skip: libasan not found; native ASan/LSan run skipped")

print("native module runtime smoke ok")
