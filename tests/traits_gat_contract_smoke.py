#!/usr/bin/env python3
"""BA-005 stage 7C GAT `.anh` contract and byte-compatibility smoke test.

Covers:
- canonical `.anh` serialization of trait GAT declarations
  `(assoc type NAME (type-params (T ...)))` and impl GAT bindings
  `(assoc type NAME (type-params (U ...)) TYPE)` in `(traits ...)`/`(impls ...)`
  including generic impls, supertraits, multi-parameter order and determinism;
- `anh --check` change detection for GAT binding type changes, trait/binding
  GAT parameter renames and GAT arity changes, plus malformed GAT `.anh`
  structural rejection;
- byte-identical `.anh` and deterministic trait-erased LLVM IR for trait-free
  and non-GAT trait modules, with exact canonical golden `.anh` output;
- positive/negative/boundary GAT programs on both interpreter and LLVM native
  backends, two-run SHA-256 deterministic IR, and ASan/LSan checks for both
  the sanitized compiler and native binaries.
Prints TRAITS_GAT_CONTRACT_OK on success.
"""
import json
import os
import re
import shutil
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLANG_SAN = ROOT / "build-san" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make traits-gat-contract-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-gat-contract-"))
CONTRACT_COUNT = 0
CHANGE_COUNT = 0
BOUNDARY_COUNT = 0
DUAL_COUNT = 0
NEG_COUNT = 0
SAN_COUNT = 0

CONTRACT_SRC = '''(anl 1
  (module smoke.gat7c_contract)
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Base
    (assoc type Item (type-params (T)))
    (assoc const N u64 (const u64 1)))
  (trait Child
    (supertrait Base)
    (assoc type Extra (type-params (A B))))
  (impl (type-params (T)) Base (Pair T bool)
    (assoc type Item (type-params (U)) (Pair T U))
    (assoc const N 5))
  (impl (type-params (T)) Child (Pair T bool)
    (assoc type Extra (type-params (A B)) (Pair A B)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''

CONTRACT_RUNTIME = '''(anl 1
  (module smoke.gat7c_contract_runtime)
  (type struct Box (type-params (T)) (field value T))
  (trait Base
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects)))
  (trait Child
    (supertrait Base)
    (fn wrap (params (x Self)) (ret (assoc-type Base Item Self u64)) (effects)
      (return (call.trait (Base Self) make x))))
  (impl (type-params (T)) Base (Box T)
    (assoc type Item (type-params (U)) (Box U))
    (fn make (params (x (Box T))) (ret (Box u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (make (Box u64) (field value (const u64 31))))))
  (impl (type-params (T)) Child (Box T))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 5))))
    (let r (call.trait (Child (Box u64)) wrap b))
    (println (get r value))
    (drop r)
    (let c (make (Box u64) (field value (const u64 6))))
    (let q (call.trait (Base (Box u64)) make c))
    (println (get q value))
    (drop q)
    (return (const u32 0))))
'''

PLAIN_SRC = '''(anl 1
  (module smoke.gat7c_contract_plain)
  (type struct Point (field x u64) (field y u64))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''

PLAIN_ANH = '''(anh 1
  (module smoke.gat7c_contract_plain)
  (types
    (type struct Point (field x u64) (field y u64)))
  (functions
    (fn main (params) (ret u32) (effects)))
)
'''

NONGAT_SRC = '''(anl 1
  (module smoke.gat7c_contract_nongat)
  (trait Eq
    (assoc type Item)
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64
    (assoc type Item u64)
    (fn eq (params (a u64) (b u64)) (ret bool) (effects) (return (eq a b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''

NONGAT_ANH = '''(anh 1
  (module smoke.gat7c_contract_nongat)
  (types)
  (functions
    (fn main (params) (ret u32) (effects)))
  (traits
    (contract-hash "ea4843931d6177795c288553305c43fc631bac8c446b2bdc9a6c05cc46300757")
    (codegen-hash "ea4843931d6177795c288553305c43fc631bac8c446b2bdc9a6c05cc46300757")
    (trait Eq (assoc type Item) (fn eq (params (a Self) (b Self)) (ret bool) (effects))))
  (impls
    (contract-hash "118fd27c3af97454cf3bc89e1d3c692aaca3dd6983ea1dbd12294829a27aa71c")
    (codegen-hash "118fd27c3af97454cf3bc89e1d3c692aaca3dd6983ea1dbd12294829a27aa71c")
    (impl Eq u64 (assoc type Item u64) (fn eq (params (a u64) (b u64)) (ret bool) (effects))))
)
'''


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD", "ASAN_OPTIONS",
                "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    return env


def asan_env():
    env = clean_env()
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    return env


def san_env():
    env = clean_env()
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1:abort_on_error=1"
    env["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
    return env


def run(args, env=None, exe=ANLANG, timeout=180):
    return subprocess.run([str(exe)] + [str(a) for a in args], cwd=str(ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def check_no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "AddressSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "SUMMARY: "):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def assert_no_crash(label, text):
    for needle in ("Segmentation fault", "AddressSanitizer", "LeakSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "core dumped", "defined with type", "clang"):
        if needle in text:
            fail(f"{label}: crash/backend artifact leaked: {needle!r}", text)


def write_case(name, filename, source):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    path = d / filename
    path.write_text(source, encoding="utf-8")
    return path


def emit_anh(label, source_path):
    r1 = run(["anh", source_path])
    r2 = run(["anh", source_path])
    if r1.returncode != 0 or r1.stderr:
        fail(f"{label}: anh failed", r1.stdout, r1.stderr)
    if r2.returncode != 0 or r2.stderr or r1.stdout != r2.stdout:
        fail(f"{label}: anh not deterministic", r1.stdout, r2.stdout)
    if hashlib.sha256(r1.stdout).hexdigest() != \
            hashlib.sha256(r2.stdout).hexdigest():
        fail(f"{label}: anh SHA-256 not deterministic")
    assert_no_crash(f"{label}: anh", (r1.stdout + r1.stderr).decode(
        "utf-8", "replace"))
    return r1.stdout


def expect_anh_check_fail(label, iface_path, src_path, must_contain):
    r = run(["anh", "--check", iface_path, src_path])
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    text = out + err
    if r.returncode != 1:
        fail(f"{label}: expected anh --check exit 1, got {r.returncode}", text)
    if out.strip():
        fail(f"{label}: unexpected stdout on anh --check failure", out)
    for needle in must_contain:
        if needle not in text:
            fail(f"{label}: missing diff text {needle!r}", text)
    assert_no_crash(f"{label}", text)


def expect_check_ok(label, path):
    r = run(["check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "check ok:" not in text:
        fail(f"{label}: check failed", text)
    assert_no_crash(f"{label}: check", text)


def check_dual(label, path, expected_stdout, expected_ret=0):
    global DUAL_COUNT
    expect_check_ok(label, path)
    ri = run(["run", path])
    expected = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != 0 or ri.stderr or ri.stdout != expected:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}",
             "stdout: " + repr(ri.stdout),
             "expected: " + repr(expected),
             "stderr: " + ri.stderr.decode("utf-8", "replace"))
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run(["build", path, "-o", exe, "--force"])
    if rb.returncode != 0 or rb.stderr:
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    check_no_sanitizer(f"{label}: native run", rn.stderr)
    if rn.returncode != expected_ret or rn.stdout != expected_stdout or \
            rn.stderr:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode} expected={expected_ret}",
             "stdout: " + repr(rn.stdout),
             "expected_stdout: " + repr(expected_stdout),
             "stderr: " + repr(rn.stderr))
    ll1 = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".1.ll")
    ll2 = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".2.ll")
    for ll in (ll1, ll2):
        rl = run(["emit-llvm", path, ll])
        if rl.returncode != 0 or rl.stderr:
            fail(f"{label}: emit-llvm failed", rl.stdout, rl.stderr)
    b1 = ll1.read_bytes()
    b2 = ll2.read_bytes()
    if b1 != b2 or hashlib.sha256(b1).hexdigest() != \
            hashlib.sha256(b2).hexdigest():
        fail(f"{label}: emit-llvm SHA-256 not deterministic")
    t1 = b1.decode("utf-8", "replace")
    for needle in ("call.trait", "vtable", "assoc-type", "assoc-const",
                   "assoc type", "type-params"):
        if needle in t1:
            fail(f"{label}: trait metadata leaked into LLVM IR: {needle}")
    DUAL_COUNT += 1


def test_anh_gat_serialization():
    global CONTRACT_COUNT
    src = write_case("contract_src", "main.anl", CONTRACT_SRC)
    expect_check_ok("contract_source", src)
    out = emit_anh("contract_gat", src)
    text = out.decode("utf-8", "replace")
    for needle in (
        "  (traits\n",
        "    (trait Base (assoc type Item (type-params (T))) "
        "(assoc const N u64 (const u64 1)))\n",
        "    (trait Child (supertrait Base) "
        "(assoc type Extra (type-params (A B)))))\n",
        "  (impls\n",
        "    (impl (type-params (T)) Base (Pair T bool) "
        "(assoc type Item (type-params (U)) (Pair T U)) "
        "(assoc const N (const u64 5)))\n",
        "    (impl (type-params (T)) Child (Pair T bool) "
        "(assoc type Extra (type-params (A B)) (Pair A B))))\n",
    ):
        if needle not in text:
            fail(f"contract .anh missing {needle!r}", text)
    # Declaration/parameter order is preserved in the canonical interface.
    order = [
        text.index("(trait Base"),
        text.index("(trait Child"),
        text.index("(assoc type Extra (type-params (A B))"),
        text.index("(impl (type-params (T)) Base"),
        text.index("(impl (type-params (T)) Child"),
        text.index("(Pair A B)"),
    ]
    if order != sorted(order):
        fail("contract .anh declaration/parameter order changed", text)
    if "type-params (B A)" in text:
        fail("contract .anh reordered GAT parameters", text)
    iface = TMP / "contract.anh"
    iface.write_bytes(out)
    rc = run(["anh", "--check", iface, src])
    ctext = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    if rc.returncode != 0 or "anh check ok:" not in ctext:
        fail("contract .anh check failed", ctext)
    CONTRACT_COUNT += 1


def test_anh_change_detection():
    global CHANGE_COUNT
    iface = TMP / "contract.anh"
    if not iface.exists():
        fail("contract interface missing for change detection")

    # Binding type change in a generic impl GAT binding.
    changed = CONTRACT_SRC.replace("(Pair T U))", "(Pair U T))")
    p = write_case("change_binding_type", "main.anl", changed)
    expect_check_ok("change_binding_type_source", p)
    expect_anh_check_fail("change_binding_type", iface, p, [
        "impl", "assoc type Item (type-params (U))", "(Pair U T)"])
    CHANGE_COUNT += 1

    # Trait GAT declaration parameter rename.
    renamed_trait = CONTRACT_SRC.replace(
        "(trait Child\n    (supertrait Base)\n"
        "    (assoc type Extra (type-params (A B))))",
        "(trait Child\n    (supertrait Base)\n"
        "    (assoc type Extra (type-params (X Y))))")
    p = write_case("change_trait_param", "main.anl", renamed_trait)
    expect_check_ok("change_trait_param_source", p)
    expect_anh_check_fail("change_trait_param", iface, p, [
        "trait Child", "assoc type Extra", "(type-params (X Y))"])
    CHANGE_COUNT += 1

    # Impl GAT binding parameter rename / order change (alpha-renamed but
    # canonical interface preserves names and ordering).
    renamed_impl = CONTRACT_SRC.replace(
        "(assoc type Item (type-params (U)) (Pair T U))",
        "(assoc type Item (type-params (V)) (Pair T V))")
    p = write_case("change_impl_param", "main.anl", renamed_impl)
    expect_check_ok("change_impl_param_source", p)
    expect_anh_check_fail("change_impl_param", iface, p, [
        "assoc type Item (type-params (V))", "(Pair T V)"])
    CHANGE_COUNT += 1

    # Arity change for a trait GAT and its generic impl binding.
    arity_src = CONTRACT_SRC.replace(
        "(assoc type Item (type-params (T)))",
        "(assoc type Item (type-params (T U)))").replace(
        "(assoc type Item (type-params (U)) (Pair T U))",
        "(assoc type Item (type-params (U V)) (Pair T (Pair U V)))")
    p = write_case("change_arity", "main.anl", arity_src)
    expect_check_ok("change_arity_source", p)
    expect_anh_check_fail("change_arity", iface, p, [
        "trait Base", "assoc type Item (type-params (T U))",
        "assoc type Item (type-params (U V))"])
    CHANGE_COUNT += 1


def test_anh_negatives():
    global NEG_COUNT
    src = TMP / "contract_src" / "main.anl"
    base = TMP / "contract.anh"
    if not base.exists():
        fail("contract interface missing for .anh negatives")

    # Malformed GAT declaration (empty type-params) in an interface.
    bad_decl = base.read_text(encoding="utf-8").replace(
        "(assoc type Item (type-params (T)))",
        "(assoc type Item (type-params ()))")
    p = write_case("bad_iface_empty_decl", "bad.anh", bad_decl)
    r = run(["anh", "--check", p, src])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "invalid interface structure" not in text:
        fail("malformed GAT declaration interface accepted", text)
    assert_no_crash("bad_iface_empty_decl", text)
    NEG_COUNT += 1

    # Malformed GAT binding (empty type-params) in an interface.
    bad_bind = base.read_text(encoding="utf-8").replace(
        "(assoc type Item (type-params (U)) (Pair T U))",
        "(assoc type Item (type-params ()) (Pair T U))")
    p = write_case("bad_iface_empty_bind", "bad.anh", bad_bind)
    r = run(["anh", "--check", p, src])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "invalid interface structure" not in text:
        fail("malformed GAT binding interface accepted", text)
    assert_no_crash("bad_iface_empty_bind", text)
    NEG_COUNT += 1

    # Interface with a GAT binding shape that mismatches a non-GAT trait must
    # be rejected (either structurally or as a contract diff).
    non_gat_iface = write_case("bad_iface_gat_shape", "bad.anh", '''(anh 1
  (module smoke.gat7c_contract_nongat)
  (types)
  (functions
    (fn main (params) (ret u32) (effects)))
  (traits
    (trait Eq (assoc type Item) (fn eq (params (a Self) (b Self)) (ret bool) (effects))))
  (impls
    (impl Eq u64 (assoc type Item (type-params (U)) U) (fn eq (params (a u64) (b u64)) (ret bool) (effects))))
)
''')
    nongat_src = write_case("nongat_src_neg", "main.anl", NONGAT_SRC)
    r = run(["anh", "--check", non_gat_iface, nongat_src])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail("GAT-binding interface for non-GAT trait accepted", text)
    assert_no_crash("bad_iface_gat_shape", text)
    NEG_COUNT += 1


def test_byte_compatibility():
    global BOUNDARY_COUNT
    plain = write_case("plain_src", "main.anl", PLAIN_SRC)
    plain_out = emit_anh("plain_anh", plain)
    if plain_out != PLAIN_ANH.encode("utf-8"):
        fail("trait-free .anh bytes changed",
             "got: " + repr(plain_out),
             "expected: " + repr(PLAIN_ANH.encode("utf-8")))
    for needle in (b"(traits", b"(impls", b"assoc type", b"type-params"):
        if needle in plain_out:
            fail(f"trait-free .anh gained {needle!r}", plain_out)
    BOUNDARY_COUNT += 1

    nongat = write_case("nongat_src", "main.anl", NONGAT_SRC)
    nongat_out = emit_anh("nongat_anh", nongat)
    if nongat_out != NONGAT_ANH.encode("utf-8"):
        fail("non-GAT trait .anh bytes changed",
             "got: " + repr(nongat_out),
             "expected: " + repr(NONGAT_ANH.encode("utf-8")))
    if b"type-params" in nongat_out or b"gat7c" not in nongat_out:
        fail("non-GAT trait .anh gained GAT fields", nongat_out)
    BOUNDARY_COUNT += 1

    # Trait-free and non-GAT trait IR output stays deterministic and free of
    # trait/GAT metadata on both interpreters and native backends.
    check_dual("trait_free_ir_bytes", plain, b"")
    check_dual("non_gat_trait_ir_bytes", nongat, b"")
    BOUNDARY_COUNT += 1


def test_dual_backend_and_sanitized():
    global SAN_COUNT
    src = write_case("runtime_src", "main.anl", CONTRACT_RUNTIME)
    check_dual("contract_runtime_gat_supertrait", src, b"31\n31\n")
    emitted = emit_anh("runtime_anh", src)
    text = emitted.decode("utf-8", "replace")
    if "(trait Child (supertrait Base)" not in text or \
            "(assoc type Item (type-params (U)) (Box U))" not in text:
        fail("runtime GAT .anh missing traits/impls GAT forms", text)

    # Sanitized compiler: .anh emission, runtime, and .anh --check negative.
    r = run(["anh", src], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized anh GAT", r.stderr)
    if r.returncode != 0 or r.stderr or r.stdout != emitted:
        fail("sanitized anh GAT mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    r = run(["run", src], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized run GAT contract", r.stderr)
    if r.returncode != 0 or r.stdout != b"31\n31\n0\n" or r.stderr:
        fail("sanitized run GAT contract mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    iface = TMP / "runtime.anh"
    iface.write_bytes(emitted)
    r = run(["anh", "--check", iface, src], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized anh check GAT", r.stderr)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "anh check ok:" not in text:
        fail("sanitized anh --check GAT mismatch", text)
    SAN_COUNT += 1
    bad = TMP / "bad_iface_empty_decl" / "bad.anh"
    r = run(["anh", "--check", bad, TMP / "contract_src" / "main.anl"],
            exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized anh check negative", r.stderr)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "invalid interface structure" not in text:
        fail("sanitized anh check negative mismatch", text)
    SAN_COUNT += 1


def main():
    test_anh_gat_serialization()
    test_anh_change_detection()
    test_anh_negatives()
    test_byte_compatibility()
    test_dual_backend_and_sanitized()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_GAT_CONTRACT_OK: {CONTRACT_COUNT} GAT .anh contract checks, "
          f"{CHANGE_COUNT} GAT change-detection checks, "
          f"{BOUNDARY_COUNT} byte-compat boundary checks, "
          f"{NEG_COUNT} malformed interface negative checks, "
          f"{DUAL_COUNT} dual-backend parity/IR SHA-256 checks, "
          f"{SAN_COUNT} sanitized compiler checks, {asan_note}")
    print("traits gat contract smoke ok")


if __name__ == "__main__":
    main()
