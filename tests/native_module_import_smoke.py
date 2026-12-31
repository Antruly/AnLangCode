#!/usr/bin/env python3
"""Native module import smoke tests.

Covers native ABI v1 source imports: a native module may import pure-AnLang
stdlib modules and ordinary `.anl` source modules, compiling imported code into
itself (self-contained, imported symbols internal/hidden) while public `.anh`
interfaces expose only the root module's declarations. Verifies positive
typed-loader consumption (`.anh` + `.anl.so`) with interpreter/native parity,
import-free `.anh` byte stability, `anh --check` contract hashes, effect/unsafe
enforcement across imports, rejection of unknown modules, missing native `.anh`
dependencies, coroutines and public generics (root and imported), missing
libanlangrt.so.1, ELF export/undefined symbol checks and ASan/LSan runs where
available."""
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
INCLUDE_DIR = ROOT / "anlang" / "lib"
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


def clean_env(extra=None):
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH",
                "ANLANG_ASYNC_BACKEND", "ANLANG_NET_BACKEND",
                "ANLANG_BACKENDS_FILE", "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE", "ANLANG_RUNTIME_SHARED",
                "LD_PRELOAD", "LD_LIBRARY_PATH", "ASAN_OPTIONS",
                "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["ANLANG_INCLUDE_PATH"] = str(INCLUDE_DIR)
    if extra:
        env.update(extra)
    return env


def run(args, cwd=None, env=None, exe=ANLANG):
    return subprocess.run([str(exe)] + [str(a) for a in args],
                          cwd=str(cwd or ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def tool(args, label):
    p = subprocess.run([str(a) for a in args], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        fail(f"{label}: tool failed", p)
    return p


def ok(args, label, cwd=None, env=None, exe=ANLANG, stdout_contains=b"",
       stderr_contains=b""):
    p = run(args, cwd=cwd, env=env, exe=exe)
    if p.returncode != 0:
        fail(f"{label}: expected success", p)
    if stdout_contains and stdout_contains not in p.stdout:
        fail(f"{label}: missing stdout {stdout_contains!r}", p)
    if stderr_contains and stderr_contains not in p.stderr:
        fail(f"{label}: missing stderr {stderr_contains!r}", p)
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


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


PLAIN_SRC = '''(anl 1 (module demo.plain)
  (type struct pt (repr c) (field x u32) (field y u32))
  (fn add (params (a u32) (b u32)) (ret u32) (effects) (return (add a b)))
  (fn sum (params (p pt)) (ret u32) (effects) (return (get p x))))
'''

# Byte-identical golden for an import-free native .anh interface.
PLAIN_ANH = '''(anh 1
  (module demo.plain)
  (abi (version 1) (layout-version 1) (target "x86_64-pc-linux-gnu") (compiler-version "0.2.0") (contract-hash "968e7580afaac1d9cad23fd9dda712639b3368a9e5368999e765aeb06f9687fe") (codegen-hash "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"))
  (types
    (type struct pt (repr c) (field x u32) (field y u32)))
  (functions
    (fn add (params (a u32) (b u32)) (ret u32) (effects))
    (fn sum (params (p pt)) (ret u32) (effects)))
)
'''

LOCAL_MATH_SRC = '''(anl 1
  (module demo.localmath)
  (import "std/string.anl" (only concat length))
  (type struct Pair (repr c) (field a u32) (field b u32))
  (fn make_pair (params (x u32) (y u32)) (ret Pair) (effects)
    (return (make Pair (field a x) (field b y))))
  (fn pair_sum (params (x u32) (y u32)) (ret u32) (effects)
    (let p (call make_pair x y))
    (return (add (get p a) (get p b))))
  (fn triple (params (x u32)) (ret u32) (effects)
    (return (add x (add x x))))
  (fn bump (params (x u32)) (ret u32) (effects) (export c)
    (return (add x (const u32 1))))
  (fn wrap_len (params (s string)) (ret u32) (effects alloc)
    (return (cast wrap u32 (call length (call concat s "!")))))
  (fn risky (params (x u32)) (ret u32) (effects) (safety unsafe)
    (return (add x (const u32 1))))
  (fn secret (private) (params (x u32)) (ret u32) (effects)
    (return (const u32 99))))
'''

LIMP_SRC = '''(anl 1
  (module demo.imp)
  (import "local_math.anl" (only triple bump risky pair_sum))
  (import "std/string.anl" (only equals index_of length))
  (import "std/io.anl" (only print_u32))
  (fn score (params (n u32)) (ret u32) (effects)
    (let s "ab")
    (let eq (call equals s "ab"))
    (let pos (cast wrap u32 (call index_of "xaby" s)))
    (let len (cast wrap u32 (call length s)))
    (let base (call triple (call bump n)))
    (if eq (return (add (add pos len) base)) (return base)))
  (fn announce (params (n u32)) (ret u32) (effects io)
    (call print_u32 n)
    (return n))
  (fn local_only (params) (ret u32) (effects)
    (let v (unsafe (call risky (const u32 4))))
    (return (call pair_sum v (const u32 0))))
  (fn internal_fn (private) (params) (ret u32) (effects)
    (return (const u32 6))))
'''

LOADER_TEMPLATE = '''(anl 1
  (module demo.loader)
  (fn main (params) (ret u32) (effects io alloc)
    (let h (unsafe (lib.open "{lib}")))
    (let score (unsafe (lib.symbol h "demo.imp.score"
      (fn (params u32) (ret u32) (effects)))))
    (let local_only (unsafe (lib.symbol h "local_only"
      (fn (params) (ret u32) (effects)))))
    (let announce (unsafe (lib.symbol h "announce"
      (fn (params u32) (ret u32) (effects)))))
    (println (unsafe (call.fnptr score (const u32 0))))
    (println (unsafe (call.fnptr score (const u32 3))))
    (println (unsafe (call.fnptr local_only)))
    (println (unsafe (call.fnptr announce (const u32 7))))
    (unsafe (lib.close h))
    (return (const u32 0))))
'''

CONSUMER_SRC = '''(anl 1
  (module demo.consumer)
  (import "libimp.anh" (only score announce))
  (fn main (params) (ret u32) (effects io alloc)
    (println (call score (const u32 1)))
    (println (call announce (const u32 2)))
    (return (const u32 0))))
'''

LOADER_EXPECTED = b"6\n15\n5\n77\n"
CONSUMER_EXPECTED = b"9\n22\n"


with tempfile.TemporaryDirectory(prefix="anl-native-import-") as td_raw:
    tmp = Path(td_raw)

    # 1. Import-free native .anh output stays byte-identical (hash-locked
    #    golden) and deterministic.
    plain_src = tmp / "plain.anl"
    plain_src.write_text(PLAIN_SRC)
    plain_a = tmp / "plain_a.anh"
    plain_b = tmp / "plain_b.anh"
    ok(["anh", "--native", plain_src, "-o", plain_a], "plain native anh")
    ok(["anh", "--native", plain_src, "-o", plain_b], "plain native anh #2")
    plain_stdout = ok(["anh", "--native", plain_src], "plain native anh stdout")
    if plain_stdout.stdout != PLAIN_ANH.encode():
        fail("import-free native .anh bytes changed",
             extra=repr(plain_stdout.stdout))
    if plain_a.read_bytes() != PLAIN_ANH.encode() or \
            plain_a.read_bytes() != plain_b.read_bytes():
        fail("import-free native .anh is not deterministic/byte-identical")
    ok(["anh", "--check", plain_a, plain_src], "plain native anh check",
       stdout_contains=b"anh check ok: demo.plain")
    if sha256_bytes(plain_a.read_bytes()) != sha256_bytes(PLAIN_ANH.encode()):
        fail("plain native .anh hash mismatch")

    # 2. Positive: native module importing stdlib and ordinary .anl modules.
    proj = tmp / "positive"
    proj.mkdir()
    helper_src = proj / "local_math.anl"
    helper_src.write_text(LOCAL_MATH_SRC)
    lib_src = proj / "libimp.anl"
    lib_src.write_text(LIMP_SRC)
    lib_anh = proj / "libimp.anh"
    lib_so = proj / "libimp.anl.so"
    ok(["anh", "--native", lib_src, "-o", lib_anh], "import native anh")
    anh_bytes = lib_anh.read_bytes()
    anh_text = lib_anh.read_text()
    for required in ("(module demo.imp)", "(fn score", "(fn announce",
                     "(fn local_only", "(contract-hash "):
        if required not in anh_text:
            fail(f"importing native .anh missing {required!r}", extra=anh_text)
    for forbidden in ("localmath", "local_math", "std__string", "std__io",
                      "Pair", "make_pair", "pair_sum", "triple", "bump",
                      "wrap_len", "risky", "secret", "internal_fn", "main"):
        if forbidden in anh_text:
            fail(f"importing native .anh leaked {forbidden!r}", extra=anh_text)
    ok(["anh", "--check", lib_anh, lib_src], "import native anh check",
       stdout_contains=b"anh check ok: demo.imp")
    ok(["check", lib_src], "import module check")

    ok(["build", "--anl-shared", lib_src, "-o", lib_so, "--anh", lib_anh],
       "import anl-shared build")
    if lib_anh.read_bytes() != anh_bytes:
        fail("anl-shared companion .anh differs from anh --native")
    # Static .anlo object path compiles the same imports with hidden internals.
    lib_obj = proj / "libimp.anlo"
    obj_anh = proj / "libimp_obj.anh"
    ok(["anlo", lib_src, "-o", lib_obj, "--anh", obj_anh],
       "import anlo build")
    if obj_anh.read_bytes() != anh_bytes:
        fail("anlo companion .anh differs from anh --native")
    obj_nm = tool(["nm", "-g", "--defined-only", lib_obj],
                  "nm -g importing .anlo")
    obj_syms = {line.split()[-1] for line in
                obj_nm.stdout.decode("utf-8", "replace").splitlines()
                if len(line.split()) >= 3 and line.split()[-2] == "T"}
    if "demo__imp__score" not in obj_syms:
        fail("importing .anlo missing root export",
             extra=str(sorted(obj_syms)))
    for leaked in sorted(s for s in obj_syms
                         if s.startswith(("demo__localmath__", "std__string__",
                                          "std__io__"))
                         or s in ("bump", "Pair", "main")):
        fail(f"importing .anlo leaked internal symbol {leaked}",
             extra=str(sorted(obj_syms)))
    # Release shared library output is deterministic across rebuilds.
    again_dir = tmp / "rebuild"
    again_dir.mkdir()
    again_anh = again_dir / "libimp.anh"
    again_so = again_dir / "libimp.anl.so"
    shutil.copyfile(helper_src, again_dir / "local_math.anl")
    shutil.copyfile(lib_src, again_dir / "libimp.anl")
    ok(["build", "--anl-shared", again_dir / "libimp.anl", "-o", again_so,
        "--anh", again_anh], "import anl-shared rebuild")
    if again_so.read_bytes() != lib_so.read_bytes():
        fail("release .anl.so build is not deterministic with imports")
    if again_anh.read_bytes() != anh_bytes:
        fail("rebuilt companion .anh differs")

    # 3. ELF metadata and exported/internal symbol visibility.
    dyn = tool(["readelf", "-d", lib_so], "readelf -d importing .anl.so")
    dyn_text = dyn.stdout.decode("utf-8", "replace")
    for needle in ("libimp.anl.so", "libanlangrt.so.1", "$ORIGIN"):
        if needle not in dyn_text:
            fail(f"importing .anl.so missing ELF metadata {needle!r}", dyn)
    defined = dyn_defined(lib_so)
    for sym in ("demo__imp__score", "demo__imp__announce",
                "demo__imp__local_only"):
        if sym not in defined:
            fail(f"importing .anl.so missing export {sym}",
                 extra=str(sorted(defined)))
    guards = [s for s in defined if s.startswith("anl_abi_v1_l1_")]
    if len(guards) != 1:
        fail("importing .anl.so missing single ABI guard symbol",
             extra=str(defined))
    leaked_defined = [
        s for s in defined
        if s.startswith(("demo__localmath__", "std__string__", "std__io__",
                         "demo__imp__internal"))
        or s in ("bump", "triple", "wrap_len", "secret", "internal_fn", "main",
                 "local_math", "std__string__trim", "std__io__print_u32")
    ]
    if leaked_defined:
        fail("importing .anl.so leaked imported/internal symbols",
             extra=str(sorted(leaked_defined)))
    for internal in ("mbedtls_sha256_init", "mt_sha256", "dprintf"):
        if internal in defined:
            fail(f"importing .anl.so leaked internal symbol {internal}")
    undef = dyn_undefined(lib_so)
    leaked_undef = sorted(
        s for s in undef
        if s.startswith(("demo__localmath__", "std__string__", "std__io__",
                         "demo__imp__"))
    )
    if leaked_undef:
        fail("importing .anl.so has unresolved imported symbols",
             extra=str(leaked_undef))
    for sym in ("std__string__length", "std__string__trim",
                "std__io__print_u32", "demo__localmath__triple",
                "demo__localmath__bump"):
        if sym in undef or sym in defined:
            fail(f"imported symbol {sym} is not self-contained/hidden")

    # 4. Typed loader positive on interpreter and native, plus .anh consumer.
    shutil.copyfile(RUNTIME_SO, proj / "libanlangrt.so.1")
    loader_src = proj / "loader.anl"
    loader_src.write_text(LOADER_TEMPLATE.format(lib=lib_so))
    ok(["check", loader_src], "loader check")
    interp = ok(["run", loader_src], "loader interpreter")
    if interp.stdout != LOADER_EXPECTED + b"0\n":
        fail("loader interpreter output mismatch", interp,
             f"expected {LOADER_EXPECTED + b'0\\n'!r}")
    if interp.stderr:
        fail("loader interpreter unexpected stderr", interp)
    native = ok(["native-run", loader_src], "loader native-run")
    if native.stdout != LOADER_EXPECTED:
        fail("loader native output mismatch", native,
             f"expected {LOADER_EXPECTED!r}")
    if native.stderr:
        fail("loader native unexpected stderr", native)
    ll = ok(["emit-llvm", loader_src], "loader emit-llvm")
    ll_text = ll.stdout.decode("utf-8", "replace")
    for needle in ("@anl_module_open_checked", "@anl_module_symbol_checked",
                   "@anl_module_close_checked", "@anl_module_require_active"):
        if needle not in ll_text:
            fail(f"loader IR missing {needle}")
    loader_bin = proj / "loader_bin"
    ok(["build", loader_src, "-o", loader_bin], "loader build")
    direct = subprocess.run([str(loader_bin)], cwd=str(ROOT),
                            env=clean_env(), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    if direct.returncode != 0 or direct.stdout != LOADER_EXPECTED:
        fail("built loader app output mismatch", direct)
    if direct.stderr:
        fail("built loader app unexpected stderr", direct)

    consumer_src = proj / "consumer.anl"
    consumer_src.write_text(CONSUMER_SRC)
    ok(["check", consumer_src], "consumer .anh check")
    consumer_bin = proj / "consumer_bin"
    ok(["build", consumer_src, "-o", consumer_bin], "consumer .anh build")
    cons = subprocess.run([str(consumer_bin)], cwd=str(ROOT),
                          env=clean_env(), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    if cons.returncode != 0 or cons.stdout != CONSUMER_EXPECTED:
        fail("consumer .anh executable output mismatch", cons)
    if cons.stderr:
        fail("consumer .anh executable unexpected stderr", cons)
    # Lifetime: ASan/LSan native build of the typed loader path.
    if LIBASAN:
        asan_run = subprocess.run(
            [str(loader_bin)], cwd=str(ROOT),
            env=clean_env({"LD_PRELOAD": LIBASAN,
                           "ASAN_OPTIONS":
                               "detect_leaks=1:halt_on_error=0"}),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if asan_run.returncode != 0 or asan_run.stdout != LOADER_EXPECTED:
            fail("loader native ASan/LSan run failed", asan_run)
        check_sanitizer("loader native ASan/LSan", asan_run.stderr)
    else:
        print("skip: libasan not found; native ASan/LSan run skipped")

    # 5. Boundary: body-only source edits keep the interface byte-identical;
    #    imported helper changes do not alter the root interface.
    bound = tmp / "boundary"
    bound.mkdir()
    bound_helper = bound / "local_math.anl"
    bound_src = bound / "libimp.anl"
    bound_helper.write_text(
        LOCAL_MATH_SRC.replace("(return (add x (add x x)))",
                               "(return (add (add x x) x))"))
    bound_src.write_text(
        LIMP_SRC.replace("(if eq (return (add (add pos len) base)) (return base))",
                         "(if eq (return (add (add (add pos len) base) (const u32 0))) (return base))"))
    bound_anh = bound / "libimp.anh"
    ok(["anh", "--native", bound_src, "-o", bound_anh],
       "boundary native anh")
    if bound_anh.read_bytes() != anh_bytes:
        fail("body-only/imported-body edit changed native .anh bytes")
    ok(["anh", "--check", lib_anh, bound_src], "boundary anh check",
       stdout_contains=b"anh check ok: demo.imp")

    # 6. Negative: unknown imported module (stable import diagnostic, no
    #    stale output artifacts).
    missing = tmp / "missing_import.anl"
    missing.write_text('''(anl 1 (module demo.missing)
  (import "does_not_exist.anl" (only nope))
  (fn f (params) (ret u32) (effects) (return (const u32 0))))
''')
    bad(["anh", "--native", missing], "missing import anh",
        ["ANL-IMPORT", "cannot read imported file"])
    missing_obj = tmp / "missing.anlo"
    bad(["anlo", missing, "-o", missing_obj], "missing import anlo",
        ["ANL-IMPORT", "cannot read imported file"])
    if missing_obj.exists():
        fail("missing import wrote an .anlo artifact")
    missing_so = tmp / "missing.anl.so"
    bad(["build", "--anl-shared", missing, "-o", missing_so],
        "missing import anl-shared", ["ANL-IMPORT", "cannot read imported file"])
    if missing_so.exists():
        fail("missing import wrote an .anl.so artifact")

    # 7. Negative: effects and unsafe checks across imported code.
    neg_eff = tmp / "neg_effect.anl"
    neg_eff.write_text('''(anl 1 (module demo.negeff)
  (import "std/io.anl" (only print_u32))
  (fn f (params) (ret u32) (effects)
    (call print_u32 (const u32 1))
    (return (const u32 0))))
''')
    bad(["build", "--anl-shared", neg_eff, "-o", tmp / "negeff.anl.so"],
        "effect violation across stdlib import", ["E_EFFECT_MISMATCH"])
    bad(["anh", "--native", neg_eff], "effect violation anh --native",
        ["E_EFFECT_MISMATCH"])
    neg_unsafe = tmp / "neg_unsafe.anl"
    neg_unsafe.write_text('''(anl 1 (module demo.negunsafe)
  (import "local_math.anl" (only risky))
  (fn f (params) (ret u32) (effects)
    (return (call risky (const u32 1)))))
''')
    # Resolve local_math.anl relative to this temp module directory.
    shutil.copyfile(helper_src, tmp / "local_math.anl")
    bad(["build", "--anl-shared", neg_unsafe, "-o", tmp / "negunsafe.anl.so"],
        "unsafe violation across import", ["E_UNSAFE_CONTEXT"])
    bad(["anh", "--native", neg_unsafe], "unsafe violation anh --native",
        ["E_UNSAFE_CONTEXT"])

    # 8. Negative: contract mismatch on anh --check and consumer build.
    v2_src = tmp / "libimp_v2.anl"
    v2_src.write_text(LIMP_SRC.replace(
        "(fn score (params (n u32)) (ret u32) (effects)",
        "(fn score (params (n u32) (m u32)) (ret u32) (effects)").replace(
        "(let base (call triple (call bump n)))",
        "(let base (call triple (call bump (add n m))))"))
    bad(["anh", "--check", lib_anh, v2_src], "contract signature mismatch",
        ["anh check failed:", "function score", "abi.contract-hash"])
    v2_dir = tmp / "v2"
    v2_dir.mkdir()
    shutil.copyfile(helper_src, v2_dir / "local_math.anl")
    shutil.copyfile(v2_src, v2_dir / "libimp.anl")
    v2_so = v2_dir / "libimp.anl.so"
    ok(["build", "--anl-shared", v2_dir / "libimp.anl", "-o", v2_so,
        "--anh", v2_dir / "libimp.anh"], "v2 import anl-shared")
    if (v2_dir / "libimp.anh").read_bytes() == anh_bytes:
        fail("signature change did not alter v2 native .anh")
    mismatch = tmp / "contract_mismatch"
    mismatch.mkdir()
    shutil.copyfile(lib_anh, mismatch / "libimp.anh")
    shutil.copyfile(v2_so, mismatch / "libimp.anl.so")
    mismatch_app = mismatch / "app.anl"
    mismatch_app.write_text(CONSUMER_SRC)
    bad(["build", mismatch_app, "-o", mismatch / "app"],
        "contract mismatch consumer build",
        ["native library mismatch", "contract hash mismatch"])
    # Tampered contract hash inside the header is likewise rejected.
    tampered_anh = mismatch / "tampered.anh"
    text = anh_text
    m = re.search(r'\(contract-hash "([0-9a-f]{64})"\)', text)
    if not m:
        fail("cannot locate contract hash in native .anh", extra=text)
    bad_hash = ("0" if m.group(1)[0] != "0" else "1") + m.group(1)[1:]
    tampered_anh.write_text(text.replace(m.group(0),
                                         f'(contract-hash "{bad_hash}")', 1))
    bad(["anh", "--check", tampered_anh, lib_src],
        "tampered native .anh contract hash",
        ["anh check failed:", "contract hash mismatch"])

    # 9. Negative: coroutines and public generics (root and imported) plus
    #    native .anh interface imports remain rejected.
    root_coro = tmp / "root_coro.anl"
    root_coro.write_text('''(anl 1 (module demo.rootcoro)
  (coro gen (params (n i64)) (ret i64) (yield i64) (effects)
    (yield n)
    (return n)))
''')
    bad(["anh", "--native", root_coro], "root coroutine anh",
        ["coroutines are not supported in native ABI v1"])
    bad(["build", "--anl-shared", root_coro, "-o", tmp / "rootcoro.anl.so"],
        "root coroutine anl-shared",
        ["coroutines are not supported in native ABI v1"])
    root_gen = tmp / "root_generic.anl"
    root_gen.write_text('''(anl 1 (module demo.rootgen)
  (type struct Box (type-params (T)) (field value T))
  (fn id (type-params (T)) (params (x T)) (ret T) (effects) (return x)))
''')
    bad(["anh", "--native", root_gen], "root public generic anh",
        ["public generic"])
    bad(["build", "--anl-shared", root_gen, "-o", tmp / "rootgen.anl.so"],
        "root public generic anl-shared", ["public generic"])
    imp_coro_lib = tmp / "coro_lib.anl"
    imp_coro_lib.write_text('''(anl 1 (module demo.corolib)
  (coro gen (params (n i64)) (ret i64) (yield i64) (effects)
    (yield n)
    (return n)))
''')
    imp_coro = tmp / "imp_coro.anl"
    imp_coro.write_text('''(anl 1 (module demo.impcoro)
  (import "coro_lib.anl" (only gen_new gen_next gen_done gen_free))
  (fn f (params) (ret u32) (effects) (return (const u32 0))))
''')
    bad(["anh", "--native", imp_coro], "imported coroutine anh",
        ["coroutines are not supported in native ABI v1"])
    bad(["build", "--anl-shared", imp_coro, "-o", tmp / "impcoro.anl.so"],
        "imported coroutine anl-shared",
        ["coroutines are not supported in native ABI v1"])
    imp_gen_lib = tmp / "gen_lib.anl"
    imp_gen_lib.write_text('''(anl 1 (module demo.genlib)
  (fn id (type-params (T)) (params (x T)) (ret T) (effects) (return x)))
''')
    imp_gen = tmp / "imp_gen.anl"
    imp_gen.write_text('''(anl 1 (module demo.impgen)
  (import "gen_lib.anl" (only id))
  (fn f (params) (ret u32) (effects)
    (return (call (inst id u32) (const u32 1)))))
''')
    bad(["anh", "--native", imp_gen], "imported public generic anh",
        ["public generic function id"])
    bad(["build", "--anl-shared", imp_gen, "-o", tmp / "impgen.anl.so"],
        "imported public generic anl-shared",
        ["public generic function id"])
    missing_anh = tmp / "missingdep.anh"
    missing_anh.write_bytes(lib_anh.read_bytes())
    anh_import = tmp / "import_anh.anl"
    anh_import.write_text(f'''(anl 1 (module demo.importanh)
  (import "{missing_anh}" (only score))
  (fn f (params) (ret u32) (effects)
    (return (call score (const u32 1)))))
''')
    bad(["anh", "--native", anh_import], "missing native .anh dependency anh",
        ["native library not found"])
    bad(["build", "--anl-shared", anh_import, "-o", tmp / "importanh.anl.so"],
        "missing native .anh dependency anl-shared",
        ["native library not found"])

    # 10. Negative: missing libanlangrt.so.1 at typed-loader runtime.
    no_rt = tmp / "no_runtime"
    no_rt.mkdir()
    no_rt_so = no_rt / "libimp.anl.so"
    shutil.copyfile(lib_so, no_rt_so)
    no_rt_loader = no_rt / "loader.anl"
    no_rt_loader.write_text(LOADER_TEMPLATE.format(lib=no_rt_so))
    no_rt_env = clean_env()
    no_rt_env.pop("LD_LIBRARY_PATH", None)
    bad(["run", no_rt_loader], "missing runtime interpreter",
        ["E_FFI_ABI", "libanlangrt.so.1"], env=no_rt_env)
    no_rt_bin = no_rt / "loader_bin"
    ok(["build", no_rt_loader, "-o", no_rt_bin], "missing runtime loader build")
    no_rt_proc = subprocess.run(
        [str(no_rt_bin)], cwd="/", env=no_rt_env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if no_rt_proc.returncode == 0:
        fail("loader ran without libanlangrt.so.1", no_rt_proc)
    no_rt_err = no_rt_proc.stderr.decode("utf-8", "replace")
    for needle in ("anlang native module error", "libanlangrt.so.1"):
        if needle not in no_rt_err:
            fail(f"missing runtime native error missing {needle!r}",
                 no_rt_proc)

    # 11. ASan/LSan with the sanitized compiler for the new import paths.
    if ANLANG_SAN.is_file():
        san_env = clean_env({
            "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=0",
            "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1",
        })
        san_anh = tmp / "san.anh"
        p = run(["anh", "--native", lib_src, "-o", san_anh], env=san_env,
                exe=ANLANG_SAN)
        if p.returncode != 0 or san_anh.read_bytes() != anh_bytes:
            fail("sanitized compiler anh --native failed", p)
        check_sanitizer("sanitized anh --native", p.stderr)
        p = run(["check", lib_src], env=san_env, exe=ANLANG_SAN)
        if p.returncode != 0 or b"check ok: demo.imp" not in p.stdout:
            fail("sanitized compiler check failed", p)
        check_sanitizer("sanitized check", p.stderr)
        p = run(["run", loader_src], env=san_env, exe=ANLANG_SAN)
        if p.returncode != 0 or p.stdout != LOADER_EXPECTED + b"0\n":
            fail("sanitized compiler loader run failed", p)
        check_sanitizer("sanitized loader run", p.stderr)
    else:
        print("skip: sanitized compiler not built")

print("NATIVE_MODULE_IMPORT_OK")
