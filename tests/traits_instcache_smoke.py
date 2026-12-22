#!/usr/bin/env python3
"""BA-005 stage 2C trait/impl `.anh` contract hashes and instance-cache reuse.

Covers:
- optional `.anh` `(traits ...)`/`(impls ...)` sections carry deterministic
  `(contract-hash "<sha256>")` / `(codegen-hash "<sha256>")` fields; two runs
  produce byte-identical `.anh` files and SHA-256 digests;
- `anh --check` detects trait method signature, trait default body, impl method
  signature and generic impl header changes, rejects tampered/missing hash
  fields, and ignores impl-method-body-only edits;
- trait/impl fingerprints fold into native instance cache keys and `.anlcache`
  build fingerprints: impl method body edits reuse instance cache keys and
  manifests byte-identically, while trait default body / impl signature /
  generic impl header changes invalidate instance keys and build fingerprints;
- imported module sibling `.anh` contract comparison at build time rejects stale
  trait contracts after trait default/signature changes but accepts impl-only
  body edits;
- trait-free modules keep byte-identical `.anh` output and non-trait cache
  formats (no trait hash fields, no `.anlinstcache`);
- interpreter and LLVM native backend parity, deterministic two-run emit-llvm
  SHA-256 with trait metadata erased, sanitized compiler checks (ASan/LSan) and
  native ASan/LSan preload runs;
- docs/Makefile/CI/check_sync/AI_TOOLING/STDLIB sync for the new gate.
Prints TRAITS_INSTCACHE_OK on success.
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
ANLANG_SAN = ROOT / "build-san" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make traits-instcache-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-instcache-"))
HASH_COUNT = 0
CHANGE_COUNT = 0
CACHE_COUNT = 0
IMPORT_COUNT = 0
DUAL_COUNT = 0
SAN_COUNT = 0
DOC_COUNT = 0

PROG_SRC = '''(anl 1
  (module smoke.ti_prog)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr
    (fn dflt (params (x Self)) (ret bool) (effects)
      (return (const bool true)))
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects))
    (fn pick (params (a Self) (k u64)) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x)))
    (fn pick (params (x u64) (k u64)) (ret u64) (effects)
      (return (add x k))))
  (impl (type-params (T)) (bounds (Tr T)) Tr (Box T)
    (fn get (regions a) (params (x (ref a (Box T)))) (ret u64) (effects)
      (return (const u64 0)))
    (fn pick (params (a (Box T)) (k u64)) (ret u64) (effects)
      (drop a)
      (return k)))
  (fn id (type-params (T)) (params (x T)) (ret T) (effects) (return x))
  (fn main (params) (ret u32) (effects io)
    (println (call (inst id u64) (const u64 7)))
    (let v (const u64 2))
    (println (with-borrow v b (call.trait (Tr u64) get b)))
    (println (call.trait (Tr u64) pick (const u64 4) (const u64 5)))
    (if (call.trait (Tr u64) dflt (const u64 1)) (println "yes") (println "no"))
    (let w (make (Box u64) (field value (const u64 8))))
    (println (call.trait (Tr (Box u64)) pick w (const u64 2)))
    (return (const u32 0))))
'''

PROG_STDOUT = b"7\n2\n9\nyes\n2\n"

MUT_DEFAULT = PROG_SRC.replace("(const bool true)", "(const bool false)", 1)

MUT_IMPL_BODY = PROG_SRC.replace(
    """(fn pick (params (x u64) (k u64)) (ret u64) (effects)
      (return (add x k))))""",
    """(fn pick (params (x u64) (k u64)) (ret u64) (effects)
      (return (add x (add k (const u64 0))))))""",
    1,
)

MUT_IMPL_SIG = PROG_SRC.replace(
    """(fn pick (params (x u64) (k u64)) (ret u64) (effects)
      (return (add x k))))""",
    """(fn pick (params (x u64) (j u64)) (ret u64) (effects)
      (return (add x j))))""",
    1,
)

MUT_GENERIC_HEADER = PROG_SRC.replace(
    """(impl (type-params (T)) (bounds (Tr T)) Tr (Box T)
    (fn get (regions a) (params (x (ref a (Box T)))) (ret u64) (effects)
      (return (const u64 0)))
    (fn pick (params (a (Box T)) (k u64)) (ret u64) (effects)
      (drop a)
      (return k)))""",
    """(impl (type-params (U)) (bounds (Tr U)) Tr (Box U)
    (fn get (regions a) (params (x (ref a (Box U)))) (ret u64) (effects)
      (return (const u64 0)))
    (fn pick (params (a (Box U)) (k u64)) (ret u64) (effects)
      (drop a)
      (return k)))""",
    1,
)

MUT_TRAIT_SIG = PROG_SRC.replace(
    """(fn dflt (params (x Self)) (ret bool) (effects)
      (return (const bool true)))""",
    """(fn dflt (params (x u64)) (ret bool) (effects)
      (return (const bool true)))""",
    1,
)

LIB_SRC = '''(anl 1
  (module smoke.ti_lib)
  (trait Tr
    (fn dflt (params (x Self)) (ret bool) (effects)
      (return (const bool true)))
    (fn get (params (x Self)) (ret u64) (effects)))
  (impl Tr u64
    (fn get (params (x u64)) (ret u64) (effects)
      (return (add x (const u64 1)))))
  (fn helper (params (x u64)) (ret u64) (effects) (return x)))
'''

MAIN_SRC = '''(anl 1
  (module smoke.ti_main)
  (import "lib.anl" (only Tr helper))
  (fn id (type-params (T)) (params (x T)) (ret T) (effects) (return x))
  (fn main (params) (ret u32) (effects io)
    (println (call (inst id u64) (const u64 7)))
    (if (call.trait (Tr u64) dflt (const u64 2)) (println "yes") (println "no"))
    (println (call.trait (Tr u64) get (const u64 3)))
    (println (call helper (const u64 4)))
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
                "UBSAN_OPTIONS", "ANLANG_COUNT_LOG", "ANLANG_REAL_CLANG"):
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


def run(args, env=None, exe=ANLANG, cwd=ROOT, timeout=180):
    return subprocess.run([str(exe)] + [str(a) for a in args],
                          cwd=str(cwd),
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
                   "core dumped", "defined with type"):
        if needle in text:
            fail(f"{label}: crash/backend artifact leaked: {needle!r}", text)


def write_case(name, source, filename="main.anl"):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    p = d / filename
    p.write_text(source, encoding="utf-8")
    return p


def emit_anh(label, src_path):
    r1 = run(["anh", src_path])
    r2 = run(["anh", src_path])
    if r1.returncode != 0 or r1.stderr:
        fail(f"{label}: anh failed", r1.stdout, r1.stderr)
    if (r2.returncode != 0 or r2.stderr or r1.stdout != r2.stdout or
            hashlib.sha256(r1.stdout).hexdigest() !=
            hashlib.sha256(r2.stdout).hexdigest()):
        fail(f"{label}: anh not byte/SHA-256 deterministic", r1.stdout,
             r2.stdout)
    assert_no_crash(f"{label}: anh", (r1.stdout + r1.stderr).decode(
        "utf-8", "replace"))
    return r1.stdout


def parse_anh_hashes(text):
    vals = re.findall(r'(contract-hash|codegen-hash) "([0-9a-f]{64})"', text)
    if len(vals) != 4:
        fail("expected four trait/impl hash fields in .anh", text)
    if vals[0][0] != "contract-hash" or vals[1][0] != "codegen-hash" or \
            vals[2][0] != "contract-hash" or vals[3][0] != "codegen-hash":
        fail("hash fields are not in canonical contract/codegen order", text)
    return {
        "trait_contract": vals[0][1],
        "trait_codegen": vals[1][1],
        "impl_contract": vals[2][1],
        "impl_codegen": vals[3][1],
    }


def expect_anh_check_fail(label, iface_path, src_path, must_contain):
    r = run(["anh", "--check", iface_path, src_path])
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    text = out + err
    if r.returncode != 1:
        fail(f"{label}: expected anh --check exit 1, got {r.returncode}",
             text)
    if out.strip():
        fail(f"{label}: unexpected stdout on anh --check failure", out)
    for needle in must_contain:
        if needle not in text:
            fail(f"{label}: missing diff text {needle!r}", text)
    assert_no_crash(f"{label}", text)
    return text


def parse_manifest(path):
    if not path.exists():
        fail("missing instance cache manifest", str(path))
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        fail("manifest is not UTF-8", str(path), str(exc))
    lines = text.splitlines()
    if len(lines) < 2 or lines[0] != "anlangc-instance-cache 1" or \
            not lines[1].startswith("version="):
        fail("manifest header mismatch", text)
    entries = []
    for line in lines[2:]:
        m = re.fullmatch(r"instance=(\S+) key=([0-9a-f]{64})", line)
        if not m:
            fail("malformed manifest instance line", line)
        entries.append((m.group(1), m.group(2)))
    if not entries:
        fail("trait/generic build produced empty manifest", text)
    symbols = [s for s, _ in entries]
    if symbols != sorted(symbols) or len(set(symbols)) != len(symbols):
        fail("manifest entries are not sorted/unique", symbols)
    if "/" in text or "\\" in text:
        fail("manifest must not contain paths", text)
    return entries, raw


def test_anh_hashes_and_determinism():
    global HASH_COUNT
    src = write_case("hash_src", PROG_SRC)
    out = emit_anh("hash_prog", src)
    text = out.decode("utf-8", "replace")
    for needle in ("  (traits\n", "  (impls\n", "(contract-hash \"",
                   "(codegen-hash \"", "(trait Tr", "(impl Tr u64",
                   "(impl (type-params (T)) (bounds (Tr T)) Tr (Box T)"):
        if needle not in text:
            fail(f"deterministic .anh missing {needle!r}", text)
    hashes = parse_anh_hashes(text)
    if hashes["trait_contract"] == hashes["trait_codegen"]:
        fail("trait with default body should have distinct contract/codegen "
             "hashes", hashes)
    iface = TMP / "hash_prog.anh"
    iface.write_bytes(out)
    r = run(["anh", "--check", iface, src])
    if r.returncode != 0 or b"anh check ok: smoke.ti_prog" not in r.stdout:
        fail("matching .anh check failed", r.stdout, r.stderr)
    HASH_COUNT += 1

    # Trait-free module keeps byte-identical output with no hash fields.
    hello = ROOT / "examples" / "hello" / "hello.anl"
    h1 = run(["anh", hello])
    h2 = run(["anh", hello])
    if h1.returncode != 0 or h1.stderr or h1.stdout != h2.stdout:
        fail("trait-free anh output not deterministic", h1.stderr)
    for needle in (b"(traits", b"(impls", b"(contract-hash", b"(codegen-hash"):
        if needle in h1.stdout:
            fail(f"trait-free .anh gained {needle!r}", h1.stdout)
    hcache = TMP / "hello_trait_free"
    rb = run(["build", hello, "-o", hcache])
    if rb.returncode != 0:
        fail("trait-free build failed", rb.stdout, rb.stderr)
    cache_lines = Path(str(hcache) + ".anlcache").read_text().splitlines()
    if len(cache_lines) != 3 or cache_lines[0] != "anlangc-build-cache 1":
        fail("trait-free cache format changed", cache_lines)
    if Path(str(hcache) + ".anlinstcache").exists():
        fail("trait-free build created instance manifest")
    HASH_COUNT += 1


def test_anh_change_detection():
    global CHANGE_COUNT
    src = write_case("change_base", PROG_SRC)
    old = emit_anh("change_base_anh", src)
    iface = TMP / "change_base.anh"
    iface.write_bytes(old)
    base_hashes = parse_anh_hashes(old.decode("utf-8", "replace"))

    # Impl-only method body edit changes neither contract nor codegen hashes
    # and keeps anh --check green.
    body_src = write_case("change_body", MUT_IMPL_BODY)
    if run(["check", body_src]).returncode != 0:
        fail("impl body mutation source invalid")
    body_out = emit_anh("change_body_anh", body_src)
    if body_out != old:
        fail("impl-only body change altered .anh output", body_out, old)
    r = run(["anh", "--check", iface, body_src])
    if r.returncode != 0:
        fail("anh --check reacted to impl-only body change", r.stdout, r.stderr)
    CHANGE_COUNT += 1

    # Trait default body edit changes codegen hash only and is rejected.
    dflt_src = write_case("change_dflt", MUT_DEFAULT)
    if run(["check", dflt_src]).returncode != 0:
        fail("trait default body mutation source invalid")
    dflt_out = emit_anh("change_dflt_anh", dflt_src)
    dflt_hashes = parse_anh_hashes(dflt_out.decode("utf-8", "replace"))
    if dflt_hashes["trait_contract"] != base_hashes["trait_contract"]:
        fail("trait default body changed contract hash", base_hashes,
             dflt_hashes)
    if dflt_hashes["trait_codegen"] == base_hashes["trait_codegen"]:
        fail("trait default body did not change codegen hash", base_hashes,
             dflt_hashes)
    for key in ("impl_contract", "impl_codegen"):
        if dflt_hashes[key] != base_hashes[key]:
            fail("trait default body changed impl hash", key, base_hashes,
                 dflt_hashes)
    expect_anh_check_fail("change_dflt", iface, dflt_src,
                          ["anh check failed", "trait Tr", "codegen-hash"])
    CHANGE_COUNT += 1

    # Trait method signature edit changes trait hashes and is rejected.
    tsig_src = write_case("change_traitsig", MUT_TRAIT_SIG)
    if run(["check", tsig_src]).returncode != 0:
        fail("trait signature mutation source invalid")
    tsig_out = emit_anh("change_traitsig_anh", tsig_src)
    tsig_hashes = parse_anh_hashes(tsig_out.decode("utf-8", "replace"))
    for key in ("trait_contract", "trait_codegen"):
        if tsig_hashes[key] == base_hashes[key]:
            fail("trait signature did not change trait hash", key)
    for key in ("impl_contract", "impl_codegen"):
        if tsig_hashes[key] != base_hashes[key]:
            fail("trait signature changed impl hash", key)
    expect_anh_check_fail("change_traitsig", iface, tsig_src,
                          ["anh check failed", "trait Tr"])
    CHANGE_COUNT += 1

    # Impl method signature edit (parameter name canonicalized in contract)
    # changes impl hashes and is rejected.
    isig_src = write_case("change_implsig", MUT_IMPL_SIG)
    if run(["check", isig_src]).returncode != 0:
        fail("impl signature mutation source invalid")
    isig_out = emit_anh("change_implsig_anh", isig_src)
    isig_hashes = parse_anh_hashes(isig_out.decode("utf-8", "replace"))
    for key in ("impl_contract", "impl_codegen"):
        if isig_hashes[key] == base_hashes[key]:
            fail("impl signature did not change impl hash", key)
    for key in ("trait_contract", "trait_codegen"):
        if isig_hashes[key] != base_hashes[key]:
            fail("impl signature changed trait hash", key)
    expect_anh_check_fail("change_implsig", iface, isig_src,
                          ["anh check failed", "impl Tr u64"])
    CHANGE_COUNT += 1

    # Generic impl header edit changes impl hashes and is rejected.
    gen_src = write_case("change_genhdr", MUT_GENERIC_HEADER)
    if run(["check", gen_src]).returncode != 0:
        fail("generic impl header mutation source invalid")
    gen_out = emit_anh("change_genhdr_anh", gen_src)
    gen_hashes = parse_anh_hashes(gen_out.decode("utf-8", "replace"))
    for key in ("impl_contract", "impl_codegen"):
        if gen_hashes[key] == base_hashes[key]:
            fail("generic impl header did not change impl hash", key)
    for key in ("trait_contract", "trait_codegen"):
        if gen_hashes[key] != base_hashes[key]:
            fail("generic impl header changed trait hash", key)
    expect_anh_check_fail("change_genhdr", iface, gen_src,
                          ["anh check failed", "impl (type-params (U))"])
    CHANGE_COUNT += 1

    # Tampered hash field and missing hash fields are rejected.
    text = old.decode("utf-8", "replace")
    base_contract = base_hashes["trait_contract"]
    tampered_val = ("0" if base_contract[0] != "0" else "1") + base_contract[1:]
    tampered = text.replace(f'(contract-hash "{base_contract}")',
                            f'(contract-hash "{tampered_val}")', 1)
    if tampered == text:
        fail("failed to construct tampered hash interface")
    tamp_path = write_case("tampered", tampered, "tampered.anh")
    expect_anh_check_fail("tampered_hash", tamp_path, src,
                          ["anh check failed", "contract-hash"])
    missing = re.sub(r'\n    \((?:contract|codegen)-hash "[0-9a-f]{64}"\)', "",
                     text)
    if missing == text:
        fail("failed to construct missing-hash interface")
    miss_path = write_case("missing_hash", missing, "missing.anh")
    expect_anh_check_fail("missing_hash", miss_path, src,
                          ["anh check failed", "contract-hash"])
    malformed = text.replace('(contract-hash "', '(contract-hash "nothex', 1)
    malformed_path = write_case("malformed_hash", malformed, "malformed.anh")
    r = run(["anh", "--check", malformed_path, src])
    mtext = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "invalid interface structure" not in mtext:
        fail("malformed hash field was accepted", mtext)
    assert_no_crash("malformed_hash", mtext)
    CHANGE_COUNT += 1


def test_instance_cache_and_incremental():
    global CACHE_COUNT
    d = TMP / "instcache"
    d.mkdir()
    real_clang = shutil.which("clang")
    if real_clang is None:
        fail("clang not found")
    wrapper = d / "clang-wrap.sh"
    log = d / "clang-count.log"
    wrapper.write_text(
        "#!/bin/sh\n"
        'echo call >> "$ANLANG_COUNT_LOG"\n'
        'exec "$ANLANG_REAL_CLANG" "$@"\n'
    )
    wrapper.chmod(0o755)
    log.write_text("")
    build_env = clean_env()
    build_env["ANLANG_CLANG"] = str(wrapper)
    build_env["ANLANG_REAL_CLANG"] = real_clang
    build_env["ANLANG_COUNT_LOG"] = str(log)

    def clang_calls():
        return len(log.read_text().splitlines())

    def build(label, source_path, out_path, uptodate=False):
        before = clang_calls()
        r = run(["build", source_path, "-o", out_path], env=build_env)
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 0:
            fail(f"{label}: build failed", text)
        if uptodate:
            if "up to date" not in text or clang_calls() != before:
                fail(f"{label}: expected cache hit", text)
        else:
            if "up to date" in text or clang_calls() != before + 1:
                fail(f"{label}: expected one clang call",
                     f"calls before={before} after={clang_calls()}", text)
        return r

    base_src = d / "prog.anl"
    base_src.write_text(PROG_SRC, encoding="utf-8")
    base_out = d / "p_base"
    build("baseline first", base_src, base_out)
    entries_base, raw_base = parse_manifest(
        Path(str(base_out) + ".anlinstcache"))
    base_anh = emit_anh("instcache_base_anh", base_src)
    iface = d / "prog.anh"
    iface.write_bytes(base_anh)
    base_fp = re.search(
        r"fingerprint=([0-9a-f]{64})",
        Path(str(base_out) + ".anlcache").read_text(),
    ).group(1)
    build("baseline cache hit", base_src, base_out, uptodate=True)

    # Determinism across independent outputs.
    other_out = d / "p_other"
    build("second output", base_src, other_out)
    entries_other, raw_other = parse_manifest(
        Path(str(other_out) + ".anlinstcache"))
    if raw_other != raw_base or entries_other != entries_base:
        fail("instance manifest not deterministic across outputs", raw_base,
             raw_other)
    if hashlib.sha256(raw_other).hexdigest() != \
            hashlib.sha256(raw_base).hexdigest():
        fail("instance manifest SHA-256 not deterministic")
    CACHE_COUNT += 1

    # Impl body change: rebuilds contents but reuses instance cache keys and
    # keeps .anh byte-identical.
    body_src = d / "prog_body.anl"
    body_src.write_text(MUT_IMPL_BODY, encoding="utf-8")
    body_out = d / "p_body"
    build("impl body edit", body_src, body_out)
    _, raw_body = parse_manifest(Path(str(body_out) + ".anlinstcache"))
    if raw_body != raw_base:
        fail("impl body edit changed instance cache manifest", raw_base,
             raw_body)
    if emit_anh("instcache_body_anh", body_src) != base_anh:
        fail("impl body edit changed .anh output")
    r = run(["anh", "--check", iface, body_src])
    if r.returncode != 0:
        fail("anh --check rejected impl-only body edit", r.stdout, r.stderr)
    CACHE_COUNT += 1

    # Trait default body change: new .anh hash, new instance keys, rebuild.
    dflt_src = d / "prog_dflt.anl"
    dflt_src.write_text(MUT_DEFAULT, encoding="utf-8")
    dflt_out = d / "p_dflt"
    build("trait default edit", dflt_src, dflt_out)
    entries_dflt, _ = parse_manifest(
        Path(str(dflt_out) + ".anlinstcache"))
    if entries_dflt == entries_base:
        fail("trait default body edit reused stale instance keys",
             entries_base, entries_dflt)
    if emit_anh("instcache_dflt_anh", dflt_src) == base_anh:
        fail("trait default body edit did not change .anh")
    dflt_fp = re.search(
        r"fingerprint=([0-9a-f]{64})",
        Path(str(dflt_out) + ".anlcache").read_text(),
    ).group(1)
    if dflt_fp == base_fp:
        fail("trait default body edit did not change .anlcache fingerprint")
    expect_anh_check_fail("instcache_dflt", iface, dflt_src,
                          ["anh check failed", "trait Tr", "codegen-hash"])
    CACHE_COUNT += 1

    # Impl signature and generic impl header edits invalidate instance keys.
    for label, source, needle in (
        ("implsig", MUT_IMPL_SIG, "impl Tr u64"),
        ("genhdr", MUT_GENERIC_HEADER, "impl (type-params (U))"),
    ):
        msrc = d / f"prog_{label}.anl"
        msrc.write_text(source, encoding="utf-8")
        mout = d / f"p_{label}"
        build(label, msrc, mout)
        entries_m, _ = parse_manifest(Path(str(mout) + ".anlinstcache"))
        if entries_m == entries_base:
            fail(f"{label}: instance keys did not change", entries_base,
                 entries_m)
        if emit_anh(f"instcache_{label}_anh", msrc) == base_anh:
            fail(f"{label}: .anh did not change")
        expect_anh_check_fail(label, iface, msrc,
                              ["anh check failed", needle])
    CACHE_COUNT += 1

    # In-place incremental rebuild: same output path, edited source invalidates
    # .anlcache and rewrites the fingerprint; unchanged rebuild hits cache.
    work_src = d / "work.anl"
    work_src.write_text(PROG_SRC, encoding="utf-8")
    work_out = d / "p_work"
    build("incremental base", work_src, work_out)
    build("incremental hit", work_src, work_out, uptodate=True)
    fp1 = re.search(
        r"fingerprint=([0-9a-f]{64})",
        Path(str(work_out) + ".anlcache").read_text(),
    ).group(1)
    work_src.write_text(MUT_DEFAULT, encoding="utf-8")
    build("incremental invalidated", work_src, work_out)
    fp2 = re.search(
        r"fingerprint=([0-9a-f]{64})",
        Path(str(work_out) + ".anlcache").read_text(),
    ).group(1)
    if fp1 == fp2:
        fail("trait default edit did not invalidate .anlcache", fp1, fp2)
    build("incremental hit after edit", work_src, work_out, uptodate=True)
    CACHE_COUNT += 1


def test_import_contract_comparison():
    global IMPORT_COUNT
    d = TMP / "import_contract"
    d.mkdir()
    lib = d / "lib.anl"
    lib.write_text(LIB_SRC, encoding="utf-8")
    main = d / "main.anl"
    main.write_text(MAIN_SRC, encoding="utf-8")
    lib_anh = d / "lib.anh"
    r = run(["anh", lib, "-o", lib_anh])
    if r.returncode != 0:
        fail("import lib anh failed", r.stdout, r.stderr)
    old_anh = lib_anh.read_bytes()
    app = d / "app"
    r = run(["build", main, "-o", app], cwd=d)
    if r.returncode != 0:
        fail("import baseline build failed", r.stdout, r.stderr)
    manifest = Path(str(app) + ".anlinstcache")
    _, raw_base = parse_manifest(manifest)
    base_fp = re.search(
        r"fingerprint=([0-9a-f]{64})",
        Path(str(app) + ".anlcache").read_text(),
    ).group(1)
    r = run(["build", main, "-o", app], cwd=d)
    if r.returncode != 0 or b"up to date" not in r.stderr:
        fail("import build did not hit cache", r.stdout, r.stderr)

    # Impl-only body edit passes stale sibling .anh verification and leaves
    # the instance manifest keys untouched.
    lib.write_text(LIB_SRC.replace("(add x (const u64 1))",
                                   "(add x (const u64 2))", 1),
                   encoding="utf-8")
    r = run(["anh", "--check", lib_anh, lib], cwd=d)
    if r.returncode != 0:
        fail("sibling .anh rejected impl-only body edit", r.stdout, r.stderr)
    app_body = d / "app_body"
    r = run(["build", main, "-o", app_body], cwd=d)
    if r.returncode != 0:
        fail("build with impl-only lib edit failed", r.stdout, r.stderr)
    _, raw_body = parse_manifest(Path(str(app_body) + ".anlinstcache"))
    if raw_body != raw_base:
        fail("imported impl body edit changed instance keys", raw_base,
             raw_body)
    IMPORT_COUNT += 1

    # Trait default body edit with stale lib.anh is rejected by both
    # `anh --check` and build-time import contract comparison.
    lib.write_text(LIB_SRC.replace("(const bool true)",
                                   "(const bool false)", 1),
                   encoding="utf-8")
    expect_anh_check_fail("import_lib_dflt", lib_anh, lib,
                          ["anh check failed", "trait Tr", "codegen-hash"])
    app_stale = d / "app_stale"
    r = run(["build", main, "-o", app_stale], cwd=d)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "interface mismatch" not in text or \
            "trait Tr" not in text:
        fail("build accepted stale imported trait .anh", text)
    if app_stale.exists() or Path(str(app_stale) + ".anlcache").exists():
        fail("failed import contract check wrote artifacts/cache", text)
    assert_no_crash("import_lib_dflt_build", text)
    IMPORT_COUNT += 1

    # Regenerated contract succeeds and invalidates the consumer cache and
    # trait/impl instance keys.
    r = run(["anh", lib, "-o", lib_anh], cwd=d)
    if r.returncode != 0:
        fail("regenerate lib .anh failed", r.stdout, r.stderr)
    if lib_anh.read_bytes() == old_anh:
        fail("trait default edit did not change lib.anh")
    r = run(["anh", "--check", lib_anh, lib], cwd=d)
    if r.returncode != 0:
        fail("regenerated lib .anh check failed", r.stdout, r.stderr)
    app_new = d / "app_new"
    r = run(["build", main, "-o", app_new], cwd=d)
    if r.returncode != 0:
        fail("rebuild after lib contract update failed", r.stdout, r.stderr)
    _, raw_new = parse_manifest(Path(str(app_new) + ".anlinstcache"))
    if raw_new == raw_base:
        fail("imported trait default change did not invalidate instance keys")
    new_fp = re.search(
        r"fingerprint=([0-9a-f]{64})",
        Path(str(app_new) + ".anlcache").read_text(),
    ).group(1)
    if new_fp == base_fp:
        fail("imported trait default change did not invalidate .anlcache")
    IMPORT_COUNT += 1


def check_dual(label, path, expected_stdout):
    global DUAL_COUNT
    r = run(["check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "check ok:" not in text:
        fail(f"{label}: check failed", text)
    ri = run(["run", path])
    expected = expected_stdout + b"0\n"
    if ri.returncode != 0 or ri.stderr or ri.stdout != expected:
        fail(f"{label}: interpreter mismatch", f"rc={ri.returncode}",
             "stdout: " + repr(ri.stdout),
             "stderr: " + ri.stderr.decode("utf-8", "replace"))
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run(["build", path, "-o", exe, "--force"])
    if rb.returncode != 0 or rb.stderr:
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    check_no_sanitizer(f"{label}: native run", rn.stderr)
    if rn.returncode != 0 or rn.stdout != expected_stdout or rn.stderr:
        fail(f"{label}: native mismatch", f"rc={rn.returncode}",
             "stdout: " + repr(rn.stdout),
             "stderr: " + rn.stderr.decode("utf-8", "replace"))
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
    ir = b1.decode("utf-8", "replace")
    for needle in ("call.trait", "type-params", "vtable", "assoc-type",
                   "assoc-const", "Self"):
        if needle in ir:
            fail(f"{label}: trait metadata leaked into LLVM IR: {needle}")
    DUAL_COUNT += 1


def test_dual_backend_and_sanitized():
    global DUAL_COUNT, SAN_COUNT
    src = write_case("dual_src", PROG_SRC)
    check_dual("trait_instcache_runtime", src, PROG_STDOUT)
    # Negative signature mismatch still rejected before both backends.
    neg = write_case("neg_impl_sig", PROG_SRC.replace(
        "(fn pick (params (x u64) (k u64)) (ret u64) (effects)\n"
        "      (return (add x k))))",
        "(fn pick (params (x u32) (k u32)) (ret u32) (effects)\n"
        "      (return (add x k))))",
        1,
    ))
    rn = run(["check", neg])
    ntext = (rn.stdout + rn.stderr).decode("utf-8", "replace")
    if rn.returncode != 1 or "E_TRAIT_METHOD" not in ntext:
        fail("signature mismatch negative not rejected", ntext)
    DUAL_COUNT += 1

    # Sanitized compiler exercises new fingerprint/hash paths in build, anh,
    # check, run, and the negative anh --check path.
    san_anh = run(["anh", src], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized anh", san_anh.stderr)
    if san_anh.returncode != 0 or san_anh.stderr or \
            san_anh.stdout != emit_anh("san_dual", src):
        fail("sanitized anh mismatch", san_anh.stdout, san_anh.stderr)
    SAN_COUNT += 1

    iface = TMP / "san.anh"
    iface.write_bytes(san_anh.stdout)
    r = run(["anh", "--check", iface, src], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized anh check", r.stderr)
    if r.returncode != 0:
        fail("sanitized anh --check failed", r.stdout, r.stderr)
    dflt = TMP / "dual_src" / "dflt.anl"
    dflt.write_text(MUT_DEFAULT, encoding="utf-8")
    r = run(["anh", "--check", iface, dflt], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized anh check negative", r.stderr)
    if r.returncode != 1:
        fail("sanitized anh --check accepted changed contract", r.stdout,
             r.stderr)
    SAN_COUNT += 1

    r = run(["check", src], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized check", r.stderr)
    if r.returncode != 0:
        fail("sanitized check failed", r.stdout, r.stderr)
    r = run(["run", src], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized run", r.stderr)
    if r.returncode != 0 or r.stdout != PROG_STDOUT + b"0\n":
        fail("sanitized run mismatch", r.stdout, r.stderr)
    san_exe = TMP / "san_build_out"
    r = run(["build", src, "-o", san_exe], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized build", r.stderr)
    if r.returncode != 0 or not san_exe.exists():
        fail("sanitized build failed", r.stdout, r.stderr)
    if not Path(str(san_exe) + ".anlinstcache").exists():
        fail("sanitized build missing instance manifest")
    SAN_COUNT += 2


def test_docs_and_sync():
    global DOC_COUNT
    files = {
        "traits": ROOT / "docs" / "TRAITS.md",
        "format": ROOT / "docs" / "ANL_FORMAT.md",
        "completion": ROOT / "docs" / "LANGUAGE_COMPLETION.md",
        "changelog": ROOT / "CHANGELOG.md",
        "ai": ROOT / "docs" / "AI_TOOLING.md",
        "stdlib": ROOT / "docs" / "STDLIB.md",
        "sub_stdlib": ROOT / "anlang" / "docs" / "STDLIB.md",
        "makefile": ROOT / "Makefile",
        "ci": ROOT / ".github" / "workflows" / "ci.yml",
        "sync": ROOT / "scripts" / "check_sync.py",
    }
    for key, path in files.items():
        if not path.is_file():
            fail(f"missing synced file {key}: {path}")
    traits = files["traits"].read_text(encoding="utf-8")
    for needle in ("2C", "traits-instcache-test",
                   "tests/traits_instcache_smoke.py", "contract-hash",
                   "codegen-hash", "已实现"):
        if needle not in traits:
            fail(f"docs/TRAITS.md missing {needle!r}")
    fmt = files["format"].read_text(encoding="utf-8")
    for needle in ("(contract-hash", "(codegen-hash",
                   "traits-instcache-test"):
        if needle not in fmt:
            fail(f"docs/ANL_FORMAT.md missing {needle!r}")
    completion = files["completion"].read_text(encoding="utf-8")
    for needle in ("traits-instcache-test", "tests/traits_instcache_smoke.py"):
        if needle not in completion:
            fail(f"docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    changelog = files["changelog"].read_text(encoding="utf-8")
    for needle in ("traits-instcache-test", "tests/traits_instcache_smoke.py",
                   "contract-hash", "codegen-hash"):
        if needle not in changelog:
            fail(f"CHANGELOG.md missing {needle!r}")
    ai = files["ai"].read_text(encoding="utf-8")
    if "make traits-instcache-test" not in ai or \
            "tests/traits_instcache_smoke.py" not in ai:
        fail("docs/AI_TOOLING.md missing traits-instcache-test entry")
    makefile = files["makefile"].read_text(encoding="utf-8")
    if not re.search(r"^traits-instcache-test\s*:\s*all\s*$", makefile, re.M):
        fail("Makefile missing traits-instcache-test target")
    if "python3 tests/traits_instcache_smoke.py" not in makefile:
        fail("Makefile target does not run traits_instcache_smoke.py")
    ci = files["ci"].read_text(encoding="utf-8")
    if "make traits-instcache-test" not in ci:
        fail("CI workflow missing make traits-instcache-test step")
    sync = files["sync"].read_text(encoding="utf-8")
    for needle in ("traits-instcache-test", "tests/traits_instcache_smoke.py"):
        if needle not in sync:
            fail(f"scripts/check_sync.py missing {needle!r}")
    if files["stdlib"].read_bytes() != files["sub_stdlib"].read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    stdlib = files["stdlib"].read_text(encoding="utf-8")
    if "traits-instcache-test" not in stdlib:
        fail("docs/STDLIB.md missing traits-instcache-test reference")
    mods = 0
    for f in sorted((ROOT / "lib" / "std").glob("*.anl")):
        if re.search(r"\(module\s+([^\s\)]+)", f.read_text(encoding="utf-8")):
            mods += 1
    mcp_text = (ROOT / "mcp" / "anlang_mcp.py").read_text(encoding="utf-8")
    if f"List {mods} standard library modules" not in mcp_text:
        fail("MCP stdlib module count mismatch", mods)
    DOC_COUNT += 1


def main():
    test_anh_hashes_and_determinism()
    test_anh_change_detection()
    test_instance_cache_and_incremental()
    test_import_contract_comparison()
    test_dual_backend_and_sanitized()
    test_docs_and_sync()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_INSTCACHE_OK: {HASH_COUNT} hash/determinism checks, "
          f"{CHANGE_COUNT} contract change checks, {CACHE_COUNT} cache "
          f"reuse/invalidation checks, {IMPORT_COUNT} import contract checks, "
          f"{DUAL_COUNT} dual-backend/IR SHA-256 checks, {SAN_COUNT} sanitized "
          f"compiler checks, {DOC_COUNT} docs/sync checks, {asan_note}")
    print("traits instcache smoke ok")


if __name__ == "__main__":
    main()
