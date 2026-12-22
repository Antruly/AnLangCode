#!/usr/bin/env python3
"""BA-005 stage 8E trait object `.anh` contracts, ABI version gate and cache invalidation.

Covers:
- optional `(trait-objects (abi-version 1) (vtables ...))` emission only for
  modules exposing `(dyn Trait)`/`dyn.make`/`call.dyn`/method values, with
  supertrait depth-first slot order, slot indices, receiver/effect/return type
  canonical short SHA-256 digests, and no impl bodies or private symbols;
- byte-identical `.anh` output for trait-object-free and static-trait modules,
  deterministic two-run output, and `anh --check` round-trips;
- ABI version rejection (`unsupported trait object ABI version N (expected 1)`,
  `E_FFI_ABI [FFI]`) and malformed/tampered/missing/extra-field section
  rejection on `anh --check`, imports and build-time sibling `.anh` checks;
- contract changes triggering `anh --check` mismatch diagnostics and
  incremental build-cache invalidation (fingerprint change / recompilation);
- interpreter and LLVM native positive trait-object/method-value programs,
  deterministic LLVM IR, and synced docs/Makefile/CI/check_sync/STDLIB copies.
Prints TRAITS_OBJECT_ABI_OK on success.
"""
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
DOCS_OBJECTS = ROOT / "docs" / "TRAITS_OBJECTS.md"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
TRAITS_DOC = ROOT / "docs" / "TRAITS.md"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
MAKEFILE = ROOT / "Makefile"
CI = ROOT / ".github" / "workflows" / "ci.yml"
CHECK_SYNC = ROOT / "scripts" / "check_sync.py"
CHANGELOG = ROOT / "CHANGELOG.md"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-object-abi-"))
ABI_COUNT = 0
BYTE_COUNT = 0
FORMAT_COUNT = 0
NEG_COUNT = 0
CACHE_COUNT = 0
DUAL_COUNT = 0
DOC_COUNT = 0

PLAIN_SRC = '''(anl 1
  (module smoke.to_plain)
  (type struct Point (field x u64) (field y u64))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''

PLAIN_ANH = '''(anh 1
  (module smoke.to_plain)
  (types
    (type struct Point (field x u64) (field y u64)))
  (functions
    (fn main (params) (ret u32) (effects)))
)
'''

STATIC_SRC = '''(anl 1
  (module smoke.to_static)
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects)))
  (impl Container u64
    (assoc type Item u64)
    (fn first (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''

STATIC_ANH = '''(anh 1
  (module smoke.to_static)
  (types)
  (functions
    (fn main (params) (ret u32) (effects)))
  (traits
    (contract-hash "2f91138de2a7933878856a0d899581de3857506ce24d961cd8d64bcfbf4b69b6")
    (codegen-hash "2f91138de2a7933878856a0d899581de3857506ce24d961cd8d64bcfbf4b69b6")
    (trait Container (assoc type Item) (fn first (params (c Self)) (ret Item) (effects))))
  (impls
    (contract-hash "b4fba59bfabbd57b2f981791a9d0761ee41e758626c560081d8e0886ed7be8b4")
    (codegen-hash "b4fba59bfabbd57b2f981791a9d0761ee41e758626c560081d8e0886ed7be8b4")
    (impl Container u64 (assoc type Item u64) (fn first (params (c u64)) (ret u64) (effects))))
)
'''

TRAIT_OBJ_SRC = '''(anl 1
  (module smoke.to_contract)
  (trait Base
    (fn base (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (trait Mid
    (supertrait Base)
    (fn mid (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (trait Tr
    (supertrait Mid)
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects))
    (fn put (regions r) (params (x (ref-mut r Self)) (v u64)) (ret unit) (effects))
    (fn tag (params (k u32)) (ret u64) (effects)))
  (impl Base u64
    (fn base (regions r) (params (x (ref r u64))) (ret u64) (effects)
      (return (deref x))))
  (impl Mid u64
    (fn mid (regions r) (params (x (ref r u64))) (ret u64) (effects)
      (return (add (deref x) (const u64 1)))))
  (impl Tr u64
    (fn get (regions r) (params (x (ref r u64))) (ret u64) (effects)
      (return (deref x)))
    (fn put (regions r) (params (x (ref-mut r u64)) (v u64)) (ret unit) (effects)
      (return (const unit)))
    (fn tag (params (k u32)) (ret u64) (effects)
      (return (cast wrap u64 k))))
  (fn box (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x)))
  (fn use_dyn (params (x u64)) (ret u64) (effects alloc)
    (let d (dyn.make Tr x))
    (let v (with-borrow d b (call.dyn Tr get b)))
    (drop d)
    (return v))
  (fn main (params) (ret u32) (effects io alloc)
    (println (call use_dyn (const u64 7)))
    (return (const u32 0))))
'''

METHOD_VALUE_SRC = '''(anl 1
  (module smoke.to_method_value)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 41))
    (let g1 (method (Tr u64) get x))
    (let v1 (call.fn g1))
    (let v2 (with-borrow x b1 (call.fn (method Tr get b1))))
    (let v3 (with-borrow x b2 (call.fn (method (Tr u64) get b2))))
    (println v1)
    (println v2)
    (println v3)
    (drop g1)
    (return (const u32 0))))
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


def run(args, cwd=None):
    return subprocess.run([str(ANLANG)] + [str(a) for a in args],
                          cwd=str(cwd if cwd is not None else ROOT),
                          env=clean_env(), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=180)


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


def emit_anh(label, path):
    r = run(["anh", path])
    if r.returncode != 0 or r.stderr:
        fail(f"{label}: anh failed", r.stdout, r.stderr)
    return r.stdout


def expect_check_ok(label, iface, src):
    r = run(["anh", "--check", iface, src])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "anh check ok:" not in text:
        fail(f"{label}: anh --check failed", text)
    assert_no_crash(label, text)
    return text


def expect_check_reject(label, iface, src, needles):
    r = run(["anh", "--check", iface, src])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{label}: expected exit code 1, got {r.returncode}", text)
    for needle in needles:
        if needle not in text:
            fail(f"{label}: missing {needle!r}", text)
    assert_no_crash(label, text)
    return text


def slot_names(text):
    return re.findall(r"\(slot (\d+) ([A-Za-z0-9_.]+) (shared|mut|static) "
                      r"\(effects[^)]*\) [^ )]+ [0-9a-f]{16}\)", text)


def test_docs_and_sync():
    global DOC_COUNT
    objects = DOCS_OBJECTS.read_text(encoding="utf-8")
    for needle in ("阶段 8E", "trait-objects", "abi-version 1",
                   "make traits-object-abi-test",
                   "tests/traits_object_abi_smoke.py",
                   "TRAITS_OBJECT_ABI_OK",
                   "unsupported trait object ABI version",
                   "trait object contract mismatch"):
        if needle not in objects:
            fail(f"docs/TRAITS_OBJECTS.md missing {needle!r}")
    if "| 8E " not in objects or "| 已完成" not in objects.split("| 8E ", 1)[1].split("\n", 1)[0]:
        fail("docs/TRAITS_OBJECTS.md stage 8E row is not marked 已完成")
    fmt_doc = ANL_FORMAT.read_text(encoding="utf-8")
    for needle in ("trait-objects", "abi-version 1",
                   "unsupported trait object ABI version",
                   "make traits-object-abi-test"):
        if needle not in fmt_doc:
            fail(f"docs/ANL_FORMAT.md missing {needle!r}")
    traits = TRAITS_DOC.read_text(encoding="utf-8")
    for needle in ("阶段 8E", "traits-object-abi-test",
                   "tests/traits_object_abi_smoke.py",
                   "TRAITS_OBJECT_ABI_OK", "trait-objects",
                   "unsupported trait object ABI version"):
        if needle not in traits:
            fail(f"docs/TRAITS.md missing {needle!r}")
    ai = AI_DOC.read_text(encoding="utf-8")
    for needle in ("traits-object-abi-test",
                   "tests/traits_object_abi_smoke.py",
                   "TRAITS_OBJECT_ABI_OK", "trait-objects"):
        if needle not in ai:
            fail(f"docs/AI_TOOLING.md missing {needle!r}")
    makefile = MAKEFILE.read_text(encoding="utf-8")
    if "traits-object-abi-test" not in makefile or \
            "tests/traits_object_abi_smoke.py" not in makefile:
        fail("Makefile missing traits-object-abi-test target")
    if "traits-object-abi-test" not in makefile.split(".PHONY:", 1)[1].split("\n", 1)[0]:
        fail("Makefile .PHONY missing traits-object-abi-test")
    ci = CI.read_text(encoding="utf-8")
    if "make traits-object-abi-test" not in ci:
        fail(".github/workflows/ci.yml missing make traits-object-abi-test")
    sync = CHECK_SYNC.read_text(encoding="utf-8")
    for needle in ("traits-object-abi-test",
                   "tests/traits_object_abi_smoke.py",
                   "TRAITS_OBJECT_ABI_OK"):
        if needle not in sync:
            fail(f"scripts/check_sync.py missing {needle!r}")
    stdlib = STDLIB_DOC.read_bytes()
    if stdlib != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    st = stdlib.decode("utf-8")
    for needle in ("traits-object-abi-test",
                   "tests/traits_object_abi_smoke.py",
                   "TRAITS_OBJECT_ABI_OK", "阶段 8E"):
        if needle not in st:
            fail(f"docs/STDLIB.md missing {needle!r}")
    changelog = CHANGELOG.read_text(encoding="utf-8")
    for needle in ("traits-object-abi-test", "trait-objects"):
        if needle not in changelog:
            fail(f"CHANGELOG.md missing {needle!r}")
    DOC_COUNT += 1


def test_byte_compat_and_roundtrip():
    global BYTE_COUNT
    plain = write_case("plain_src", "main.anl", PLAIN_SRC)
    out = emit_anh("plain_anh", plain)
    out2 = emit_anh("plain_anh_2", plain)
    if out != PLAIN_ANH.encode("utf-8"):
        fail("trait-object-free .anh bytes changed",
             "got: " + repr(out), "expected: " + repr(PLAIN_ANH.encode()))
    if out != out2:
        fail("trait-object-free .anh not deterministic")
    for needle in (b"(trait-objects", b"trait-objects", b"abi-version"):
        if needle in out:
            fail("trait-object-free .anh gained trait-objects", needle, out)
    BYTE_COUNT += 1

    static = write_case("static_src", "main.anl", STATIC_SRC)
    sout = emit_anh("static_anh", static)
    if sout != STATIC_ANH.encode("utf-8"):
        fail("static-trait .anh bytes changed",
             "got: " + repr(sout),
             "expected: " + repr(STATIC_ANH.encode()))
    if b"trait-objects" in sout or b"abi-version" in sout:
        fail("static-trait .anh gained trait-objects", sout)
    BYTE_COUNT += 1

    src = write_case("contract_src", "main.anl", TRAIT_OBJ_SRC)
    a1 = emit_anh("contract_anh_1", src)
    a2 = emit_anh("contract_anh_2", src)
    if a1 != a2:
        fail("trait-object .anh not byte-deterministic across runs")
    text = a1.decode("utf-8", "replace")
    if "  (trait-objects\n    (abi-version 1)\n    (vtables " not in text:
        fail("trait-object .anh missing canonical section", text)
    if "(vtable Tr " not in text:
        fail("trait-object .anh missing Tr vtable", text)
    for needle in ("anl_vtable", "anl_impl_", "(impl Tr", "987654"):
        if needle in text and needle != "(impl Tr":
            fail(f".anh leaked internal symbol {needle!r}", text)
    iface = TMP / "contract.anh"
    iface.write_bytes(a1)
    expect_check_ok("contract_roundtrip", iface, src)
    BYTE_COUNT += 1


def test_slot_order_and_digests():
    global FORMAT_COUNT
    src = TMP / "contract_src" / "main.anl"
    out = (TMP / "contract.anh").read_bytes()
    text = out.decode("utf-8", "replace")
    slots = slot_names(text)
    expected = [
        ("0", "Base.base", "shared"),
        ("1", "Mid.mid", "shared"),
        ("2", "Tr.get", "shared"),
        ("3", "Tr.put", "mut"),
        ("4", "Tr.tag", "static"),
    ]
    if slots != expected:
        fail("vtable slot order/index/receiver mismatch",
             f"expected: {expected}", f"got: {slots}", text)
    # Digests must be deterministic short lowercase SHA-256 prefixes.
    if len(re.findall(r"\(slot \d+ [A-Za-z0-9_.]+ (?:shared|mut|static) "
                      r"\(effects[^)]*\) [^ )]+ [0-9a-f]{16}\)", text)) != 5:
        fail("slot digest format mismatch", text)
    # Only the erased trait gets a vtable entry; slot order includes its
    # supertrait closure before its own methods.
    if text.count("(vtable ") != 1 or "(vtable Tr " not in text:
        fail("vtable trait set/ordering is not canonical", text)
    # Receiver/effects/return signature change alters the digest and check detects it.
    changed = TRAIT_OBJ_SRC.replace(
        "(fn tag (params (k u32)) (ret u64) (effects)))",
        "(fn tag (params (k u32)) (ret u32) (effects)))").replace(
        "(fn tag (params (k u32)) (ret u64) (effects)\n      (return (cast wrap u64 k))))",
        "(fn tag (params (k u32)) (ret u32) (effects)\n      (return k)))")
    p = write_case("changed_ret", "main.anl", changed)
    changed_out = emit_anh("changed_ret_anh", p).decode("utf-8", "replace")
    old_digest = re.search(r"\(slot 4 Tr\.tag static \(effects\) u64 ([0-9a-f]{16})\)",
                           text)
    new_digest = re.search(r"\(slot 4 Tr\.tag static \(effects\) u32 ([0-9a-f]{16})\)",
                           changed_out)
    if not old_digest or not new_digest:
        fail("changed return type missing expected slot at same index",
             changed_out)
    if old_digest.group(1) == new_digest.group(1):
        fail("signature digest did not change with return type")
    expect_check_reject("changed_ret_check", TMP / "contract.anh", p,
                        ["trait object contract mismatch for Tr"])
    FORMAT_COUNT += 1


def test_abi_version_and_malformed():
    global NEG_COUNT, ABI_COUNT
    src = TMP / "contract_src" / "main.anl"
    base = (TMP / "contract.anh").read_text(encoding="utf-8")

    def check_bad(name, text, needles):
        p = write_case("bad_" + name, "bad.anh", text)
        out = expect_check_reject(name, p, src, needles)
        # Imports reject version/malformed trait-object contracts too.
        cdir = TMP / ("import_" + name)
        cdir.mkdir(parents=True, exist_ok=True)
        shutil.copy(p, cdir / "bad.anh")
        consumer = cdir / "use.anl"
        consumer.write_text('''(anl 1
  (module smoke.use_bad_anh)
  (import "bad.anh" (only use_dyn))
  (fn main (params) (ret u32) (effects io alloc)
    (return (const u32 0))))
''', encoding="utf-8")
        r = run(["check", consumer])
        itext = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1:
            fail(f"{name}: import accepted malformed interface", itext)
        if not (("E_FFI_ABI" in itext and "unsupported trait object ABI version"
                 in itext) or ("E_TYPE_INVALID" in itext and
                               "malformed trait-objects section" in itext)):
            fail(f"{name}: import diagnostic missing stable contract text",
                 itext)
        assert_no_crash(f"{name}: import", itext)
        return out

    check_bad("version_2", base.replace("(abi-version 1)", "(abi-version 2)"),
              ["E_FFI_ABI [FFI]",
               "unsupported trait object ABI version 2 (expected 1)"])
    NEG_COUNT += 1
    ABI_COUNT += 1
    check_bad("version_missing",
              base.replace("    (abi-version 1)\n", ""),
              ["E_TYPE_INVALID [INTERFACE]", "missing abi-version field"])
    NEG_COUNT += 1
    check_bad("version_duplicate",
              base.replace("    (abi-version 1)",
                           "    (abi-version 1)\n    (abi-version 1)"),
              ["E_TYPE_INVALID [INTERFACE]", "duplicate abi-version"])
    NEG_COUNT += 1
    check_bad("version_malformed",
              base.replace("(abi-version 1)", "(abi-version 0)"),
              ["E_TYPE_INVALID [INTERFACE]", "malformed abi-version"])
    NEG_COUNT += 1
    check_bad("vtables_missing",
              base.replace("    (vtables ", "    (extra "),
              ["E_TYPE_INVALID [INTERFACE]", "unexpected or extra field"])
    NEG_COUNT += 1
    check_bad("extra_field",
              base.replace("    (vtables ",
                           "    (unknown extra)\n    (vtables "),
              ["E_TYPE_INVALID [INTERFACE]", "unexpected or extra field"])
    NEG_COUNT += 1
    check_bad("duplicate_vtables",
              base.replace("    (vtables ", "    (vtables)\n    (vtables "),
              ["E_TYPE_INVALID [INTERFACE]", "duplicate vtables"])
    NEG_COUNT += 1
    check_bad("slot_missing_field",
              re.sub(r"\(slot 4 Tr\.tag static \(effects\) u64 [0-9a-f]{16}\)",
                     "(slot 4 Tr.tag static (effects) u64)", base),
              ["E_TYPE_INVALID [INTERFACE]", "malformed vtable slot"])
    NEG_COUNT += 1
    check_bad("slot_extra_field",
              base.replace("(slot 4 Tr.tag static (effects) u64",
                           "(slot 4 Tr.tag static (effects) u64 extra"),
              ["E_TYPE_INVALID [INTERFACE]", "malformed vtable slot"])
    NEG_COUNT += 1
    check_bad("slot_bad_index",
              base.replace("(slot 4 Tr.tag", "(slot 9 Tr.tag"),
              ["E_TYPE_INVALID [INTERFACE]", "malformed vtable slot index"])
    NEG_COUNT += 1
    check_bad("slot_bad_receiver",
              base.replace("Tr.tag static", "Tr.tag borrowed"),
              ["E_TYPE_INVALID [INTERFACE]",
               "malformed vtable slot receiver"])
    NEG_COUNT += 1
    check_bad("slot_bad_digest",
              re.sub(r"(\(slot 4 Tr\.tag static \(effects\) u64 )[0-9a-f]{16}",
                     r"\1XYZ", base),
              ["E_TYPE_INVALID [INTERFACE]",
               "malformed vtable slot signature digest"])
    NEG_COUNT += 1
    check_bad("duplicate_vtable",
              base.replace("(vtable Tr ", "(vtable Tr) (vtable Tr "),
              ["E_TYPE_INVALID [INTERFACE]",
               "duplicate vtable for trait Tr"])
    NEG_COUNT += 1
    # Tampered digest is structurally valid but must mismatch the source contract.
    tampered = re.sub(r"(\(slot 4 Tr\.tag static \(effects\) u64 )[0-9a-f]{16}",
                      r"\g<1>0000000000000000", base)
    tp = write_case("bad_tampered_digest", "bad.anh", tampered)
    expect_check_reject("tampered_digest", tp, src,
                        ["trait object contract mismatch for Tr"])
    NEG_COUNT += 1
    # Removing the section/contract must also fail interface comparison.
    no_to = re.sub(r"  \(trait-objects\n(?:    [^\n]*\n)+", "", base)
    np = write_case("bad_missing_section", "bad.anh", no_to)
    expect_check_reject("missing_section", np, src,
                        ["trait object contract mismatch"])
    NEG_COUNT += 1
    # Duplicate trait-objects section.
    dup = base.replace("  (trait-objects\n",
                       "  (trait-objects\n    (abi-version 1)\n    (vtables))\n"
                       "  (trait-objects\n", 1)
    dp = write_case("bad_duplicate_section", "bad.anh", dup)
    expect_check_reject("duplicate_section", dp, src,
                        ["E_TYPE_INVALID [INTERFACE]",
                         "duplicate trait-objects section"])
    NEG_COUNT += 1
    # Unparseable malformed syntax.
    mp = write_case("bad_syntax", "bad.anh", "(anh 1 (module smoke.to_contract) "
                    "(trait-objects (abi-version")
    expect_check_reject("malformed_syntax", mp, src, ["anh check failed"])
    NEG_COUNT += 1


def test_build_sibling_abi_gate():
    global NEG_COUNT
    d = TMP / "build_gate"
    d.mkdir()
    lib = d / "lib.anl"
    lib.write_text('''(anl 1
  (module smoke.abi_gate_lib)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn box (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x))))
''', encoding="utf-8")
    main = d / "main.anl"
    main.write_text('''(anl 1
  (module smoke.abi_gate_main)
  (import "lib.anl" (only Tr box))
  (fn main (params) (ret u32) (effects io alloc)
    (let d (call box (const u64 5)))
    (let v (with-borrow d b (call.dyn Tr get b)))
    (println v)
    (drop d)
    (return (const u32 0))))
''', encoding="utf-8")
    good = emit_anh("gate_lib_anh", lib)
    anh = d / "lib.anh"
    anh.write_bytes(good)
    out = d / "app.bin"
    r = run(["build", main, "-o", out], cwd=d)
    if r.returncode != 0:
        fail("sibling gate baseline build failed", r.stdout, r.stderr)
    out.unlink()
    (d / "app.bin.anlcache").unlink(missing_ok=True)
    bad = good.replace(b"(abi-version 1)", b"(abi-version 2)")
    anh.write_bytes(bad)
    r = run(["build", main, "-o", out], cwd=d)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "E_FFI_ABI [FFI]" not in text or \
            "unsupported trait object ABI version 2 (expected 1)" not in text:
        fail("build accepted incompatible trait object ABI version", text)
    if out.exists() or (d / "app.bin.anlcache").exists():
        fail("failed ABI version gate wrote artifacts/cache", text)
    assert_no_crash("build_abi_gate", text)
    # Malformed sibling section fails build with malformed diagnostic and no artifacts.
    anh.write_bytes(good.replace(b"    (abi-version 1)\n", b""))
    r = run(["build", main, "-o", out], cwd=d)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "E_TYPE_INVALID [INTERFACE]" not in text or \
            "malformed trait-objects section" not in text:
        fail("build accepted malformed trait object section", text)
    if out.exists() or (d / "app.bin.anlcache").exists():
        fail("failed malformed section gate wrote artifacts/cache", text)
    assert_no_crash("build_malformed_gate", text)
    NEG_COUNT += 1


def test_cache_invalidation():
    global CACHE_COUNT
    d = TMP / "cache_inv"
    d.mkdir()
    lib = d / "lib.anl"
    lib_v1 = '''(anl 1
  (module smoke.cache_inv_lib)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn box (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x))))
'''
    lib.write_text(lib_v1, encoding="utf-8")
    main = d / "main.anl"
    main.write_text('''(anl 1
  (module smoke.cache_inv_main)
  (import "lib.anl" (only Tr box))
  (fn main (params) (ret u32) (effects io alloc)
    (let d (call box (const u64 9)))
    (let v (with-borrow d b (call.dyn Tr get b)))
    (println v)
    (drop d)
    (return (const u32 0))))
''', encoding="utf-8")
    exe = d / "app"
    old_iface = d / "lib.anh"
    old_iface.write_bytes(emit_anh("cache_lib_v1", lib))
    r = run(["build", main, "-o", exe], cwd=d)
    if r.returncode != 0:
        fail("cache baseline build failed", r.stdout, r.stderr)
    cache = d / "app.anlcache"
    if not cache.exists():
        fail("build cache file missing after baseline build")
    fp1 = re.search(r"fingerprint=([0-9a-f]{64})",
                    cache.read_text(encoding="utf-8")).group(1)
    r = run(["build", main, "-o", exe], cwd=d)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "up to date" not in text:
        fail("second build not cached as up to date", text)
    # Contract change: trait method return type changes.
    lib_v2 = lib_v1.replace("(ret u64) (effects))", "(ret u32) (effects))").replace(
        "(fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)\n      (return (deref x))))",
        "(fn get (regions a) (params (x (ref a u64))) (ret u32) (effects)\n      (return (cast wrap u32 (deref x)))))")
    lib.write_text(lib_v2, encoding="utf-8")
    r = run(["anh", "--check", old_iface, lib])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "trait object contract mismatch for Tr" not in text:
        fail("stale .anh did not detect trait object contract change", text)
    # Stale sibling .anh fails build-time contract verification before cache reuse.
    r = run(["build", main, "-o", exe], cwd=d)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "up to date" in text or \
            "trait object contract mismatch for Tr" not in text:
        fail("stale sibling .anh did not fail build contract check", text)
    assert_no_crash("stale_sibling_anh_build", text)
    # Regenerated interface matches the updated source; build recompiles and
    # the incremental cache fingerprint changes.
    old_bytes = old_iface.read_bytes()
    new_iface = emit_anh("cache_lib_v2", lib)
    if old_bytes == new_iface:
        fail("trait object contract .anh bytes did not change")
    old_iface.write_bytes(new_iface)
    r = run(["anh", "--check", old_iface, lib])
    if r.returncode != 0:
        fail("regenerated .anh check failed", r.stdout, r.stderr)
    r = run(["build", main, "-o", exe], cwd=d)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0:
        fail("rebuild after trait contract change failed", text)
    if "up to date" in text:
        fail("incremental cache reused after trait contract change", text)
    fp2 = re.search(r"fingerprint=([0-9a-f]{64})",
                    cache.read_text(encoding="utf-8")).group(1)
    if fp1 == fp2:
        fail("build fingerprint did not change after trait contract change",
             fp1, fp2)
    r = run(["build", main, "-o", exe], cwd=d)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "up to date" not in text:
        fail("rebuilt cache did not recognize up to date", text)
    CACHE_COUNT += 1


def check_dual(label, path, expected_stdout, expected_ret=0):
    global DUAL_COUNT
    ri = run(["run", path])
    text = (ri.stdout + ri.stderr).decode("utf-8", "replace")
    expected_ri = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != expected_ret or ri.stdout != expected_ri or ri.stderr:
        fail(f"{label}: interpreter mismatch", text)
    assert_no_crash(f"{label}: interpreter", text)
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run(["build", path, "-o", exe, "--force"])
    if rb.returncode != 0 or rb.stderr:
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    if rn.returncode != expected_ret or rn.stdout != expected_stdout or rn.stderr:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode}", repr(rn.stdout), repr(rn.stderr))
    ll1 = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".1.ll")
    ll2 = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".2.ll")
    for ll in (ll1, ll2):
        rl = run(["emit-llvm", path, ll])
        if rl.returncode != 0 or rl.stderr:
            fail(f"{label}: emit-llvm failed", rl.stdout, rl.stderr)
    b1 = ll1.read_bytes()
    b2 = ll2.read_bytes()
    if b1 != b2 or hashlib.sha256(b1).hexdigest() != hashlib.sha256(b2).hexdigest():
        fail(f"{label}: emit-llvm SHA-256 not deterministic")
    DUAL_COUNT += 1


def test_dual_and_method_value():
    global DUAL_COUNT
    src = TMP / "contract_src" / "main.anl"
    check_dual("trait_object_contract_runtime", src, b"7\n", 0)
    mv = write_case("method_value_src", "main.anl", METHOD_VALUE_SRC)
    check_dual("method_value_contract_runtime", mv, b"41\n41\n41\n", 0)
    a1 = emit_anh("method_value_anh_1", mv)
    a2 = emit_anh("method_value_anh_2", mv)
    if a1 != a2:
        fail("method-value .anh not byte-deterministic")
    text = a1.decode("utf-8", "replace")
    if "  (trait-objects\n    (abi-version 1)\n    (vtables " not in text:
        fail("method-value .anh missing trait-objects section", text)
    for needle in ("anl_method_thunk", "anl_fnval", "method.make", "(method "):
        if needle in text:
            fail(f"method-value .anh leaked {needle!r}", text)
    iface = TMP / "method_value.anh"
    iface.write_bytes(a1)
    expect_check_ok("method_value_roundtrip", iface, mv)
    DUAL_COUNT += 1


def main():
    test_docs_and_sync()
    test_byte_compat_and_roundtrip()
    test_slot_order_and_digests()
    test_abi_version_and_malformed()
    test_build_sibling_abi_gate()
    test_cache_invalidation()
    test_dual_and_method_value()
    shutil.rmtree(TMP, ignore_errors=True)
    total = (ABI_COUNT + BYTE_COUNT + FORMAT_COUNT + NEG_COUNT + CACHE_COUNT +
             DUAL_COUNT + DOC_COUNT)
    print(f"TRAITS_OBJECT_ABI_OK: {ABI_COUNT} ABI version checks, "
          f"{BYTE_COUNT} byte-compat/roundtrip checks, "
          f"{FORMAT_COUNT} slot-order/digest checks, "
          f"{NEG_COUNT} malformed/version rejection checks, "
          f"{CACHE_COUNT} cache invalidation checks, "
          f"{DUAL_COUNT} dual-backend/IR checks, {DOC_COUNT} doc sync checks, "
          f"{total} assertions")
    print("traits object abi smoke ok")


if __name__ == "__main__":
    main()
