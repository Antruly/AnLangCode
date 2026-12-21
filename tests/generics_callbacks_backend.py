#!/usr/bin/env python3
"""Verify callback backend, DWARF, .anh interface and cache integration
(phase 12(f2b2)-4c).

Monomorphized function-value instances (`(fnref (inst ...))` rewritten to
`(fnref anl_mono_...)`) must execute identically on the interpreter and LLVM
native backends, keep exact instance signatures on indirect calls, suppress
`alwaysinline` only when the instance address is taken, persist function types
and `(fnref (inst ...))` in `.anh` templates with deterministic bytes, record
fnref-triggered instances in sorted `.anlinstcache` manifests with stable
per-template keys, and carry readable DWARF display names with template line
mapping in debug builds (and no `.debug_*` sections in release builds).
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
CASES = ROOT / "tests" / "cases"
HELLO = ROOT / "examples" / "hello" / "hello.anl"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(*args, cwd=ROOT, env=None):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(cwd),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env)


def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env, libasan is not None


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def encode_component(text):
    raw = text.encode("utf-8")
    out = []
    for byte in raw:
        char = chr(byte)
        if char.isascii() and char.isalnum():
            out.append(char)
        else:
            out.append("_%02X" % byte)
    return "%d_%s" % (len(raw), "".join(out))


def instance_symbol(module, name, args, regions=None):
    symbol = ("anl_mono_" + encode_component(module) + "__" +
              encode_component(name) + "__" + str(len(args)))
    for arg in args:
        symbol += "_" + encode_component(arg)
    if regions is not None:
        symbol += "__r" + encode_component(regions)
    return symbol


def count_defines(ir, symbol):
    if isinstance(ir, bytes):
        needle = ("@" + symbol + "(").encode()
        return sum(1 for line in ir.splitlines()
                   if line.startswith(b"define ") and needle in line)
    needle = "@" + symbol + "("
    return sum(1 for line in ir.splitlines()
               if line.startswith("define ") and needle in line)


def ir_definitions(ir):
    """Return {symbol: {define, body, alwaysinline}} for IR definitions."""
    if isinstance(ir, bytes):
        ir = ir.decode("utf-8", "replace")
    lines = ir.splitlines()
    defs = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("define "):
            match = re.search(r"@([^\s(]+)\(", line)
            if match is not None:
                sym = match.group(1)
                j = i + 1
                while j < len(lines) and lines[j] != "}":
                    j += 1
                body = "\n".join(lines[i:j + 1])
                sig = line.split("{", 1)[0]
                defs[sym] = {
                    "define": line,
                    "body": body,
                    "alwaysinline": " alwaysinline" in sig,
                }
        i += 1
    return defs


def ir_address_taken(ir, symbol):
    """True when @symbol is referenced as a value (fnref), not only called."""
    if isinstance(ir, bytes):
        ir = ir.decode("utf-8", "replace")
    pat = re.compile(r"@" + re.escape(symbol) + r"(?![A-Za-z0-9_])")
    for line in ir.splitlines():
        for match in pat.finditer(line):
            if line[match.end():match.end() + 1] != "(":
                return True
    return False


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse_manifest(path):
    if not path.exists():
        fail("missing instance cache manifest", str(path))
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        fail("manifest is not UTF-8", str(path), str(exc))
    lines = text.splitlines()
    if len(lines) < 2 or lines[0] != "anlangc-instance-cache 1":
        fail("manifest header mismatch", text)
    entries = []
    for line in lines[2:]:
        match = re.fullmatch(r"instance=(\S+) key=([0-9a-f]{64})", line)
        if not match:
            fail("malformed manifest instance line", line)
        entries.append((match.group(1), match.group(2)))
    if not entries:
        fail("generic manifest has no instance entries", text)
    symbols = [symbol for symbol, _ in entries]
    if symbols != sorted(symbols):
        fail("manifest entries are not sorted by symbol", symbols)
    if len(set(symbols)) != len(symbols):
        fail("manifest has duplicate symbols", symbols)
    if "/" in text or "\\" in text:
        fail("manifest must not contain paths", text)
    return entries, raw


def fn_template_line(path, fn_name, needle):
    text = path.read_text().splitlines()
    start = None
    for i, line in enumerate(text):
        if re.search(rf"\(fn\s+{re.escape(fn_name)}\b", line):
            start = i
            break
    if start is None:
        fail(f"template function {fn_name} missing", str(path))
    end = len(text)
    for j in range(start + 1, len(text)):
        if re.match(r"^  \((?:fn|type)\b", text[j]):
            end = j
            break
    for i in range(start, end):
        if needle in text[i]:
            return i + 1
    fail(f"template line {needle!r} missing in {fn_name}", str(path))
    return 0


# ---------------------------------------------------------------------------
# 1. Native LLVM execution parity with the interpreter plus sanitizer check.
# ---------------------------------------------------------------------------
parity_fixtures = [
    ("basic_callbacks", "generics_callbacks_interp_basic.anl",
     "example.generics_callbacks_interp_basic"),
    ("typed_callbacks", "generics_callbacks_interp_types.anl",
     "example.generics_callbacks_interp_types"),
    ("import_callbacks", "generics_callbacks_interp_import_main.anl",
     "example.generics_callbacks_interp_import_main"),
    ("inline_callbacks", "generics_callbacks_backend_inline.anl",
     "example.generics_callbacks_backend_inline"),
    ("iface_callbacks", "generics_callbacks_backend_iface.anl",
     "example.generics_callbacks_backend_iface"),
]

with tempfile.TemporaryDirectory(prefix="anl-callbacks-backend-") as td:
    tmp = Path(td)
    anasan_env, have_preload = asan_env()

    for label, filename, module in parity_fixtures:
        path = CASES / filename
        expected = (CASES / (path.stem + ".stdout")).read_bytes()
        checked = run("check", path)
        if checked.returncode != 0 or checked.stderr:
            fail(f"positive {label}: check failed", checked.stdout,
                 checked.stderr)
        if checked.stdout != f"check ok: {module}\n".encode():
            fail(f"positive {label}: unexpected check output", checked.stdout)
        interp = run("run", path)
        if interp.returncode != 0 or interp.stderr:
            fail(f"positive {label}: interpreter failed",
                 f"rc={interp.returncode}", interp.stderr)
        want = expected + b"0\n"
        if interp.stdout != want:
            fail(f"positive {label}: interpreter stdout mismatch",
                 f"expected: {want!r}", f"got: {interp.stdout!r}")
        interp_lines = interp.stdout.splitlines()[:-1]

        exe = tmp / f"{path.stem}-native"
        built = run("build", path, "-o", exe)
        if built.returncode != 0 or built.stderr:
            fail(f"positive {label}: native build failed",
                 built.stdout, built.stderr)
        if not exe.exists():
            fail(f"positive {label}: native build produced no executable")
        native = subprocess.run([str(exe)], cwd=str(ROOT),
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=anasan_env)
        if native.returncode != 0:
            fail(f"positive {label}: native executable failed",
                 f"exit {native.returncode}", native.stderr)
        check_sanitizer(label, native.stderr)
        if native.stderr:
            fail(f"positive {label}: native executable wrote stderr",
                 native.stderr)
        if native.stdout != expected:
            fail(f"positive {label}: native stdout mismatch",
                 f"expected: {expected!r}", f"got: {native.stdout!r}")
        native_lines = native.stdout.splitlines()
        if native_lines != interp_lines:
            fail(f"positive {label}: native/interpreter lines differ",
                 interp_lines, native_lines)
        print(f"native parity {label}: {len(native_lines)} lines exact "
              f"(interpreter == native), "
              f"ASan/LSan preload "
              f"{'clean' if have_preload else 'unavailable'}")

    # Bounds signatures with generic type applications through fnref.
    types_src = CASES / "generics_callbacks_interp_types.anl"
    types_ll = run("emit-llvm", types_src)
    if types_ll.returncode != 0 or types_ll.stderr:
        fail("types emit-llvm failed", types_ll.stderr)
    types_ir = types_ll.stdout.decode("utf-8", "replace")
    types_module = "example.generics_callbacks_interp_types"
    box_symbol = instance_symbol(types_module, "box_value", ["u64"])
    apply_box_symbol = instance_symbol(types_module, "apply_box", ["u64"])
    box_defs = ir_definitions(types_ll.stdout)
    if box_symbol not in box_defs or apply_box_symbol not in box_defs:
        fail("types IR missing box callback definitions",
             box_symbol, apply_box_symbol)
    box_structs = sorted(set(re.findall(
        r"%struct\.(anl_mono_t_[^\s]+) = type \{ i64, i64 \}", types_ir)))
    box_structs = [name for name in box_structs if "Box" in name]
    if len(box_structs) != 1:
        fail("expected one Box<u64> struct type in IR", box_structs)
    box_struct = box_structs[0]
    box_sig = box_defs[box_symbol]["define"]
    want_param = f"%struct.{box_struct} %arg0, i64 %arg1"
    if want_param not in box_sig or " i64 @" not in box_sig:
        fail("box_value<u64> instance signature mismatch", box_sig)
    if not ir_address_taken(types_ll.stdout, box_symbol):
        fail("box_value<u64> address not taken through fnref",
             box_defs[box_symbol]["define"])
    if not re.search(
            rf"call i64 %\w+\(%struct\.{re.escape(box_struct)} %\w+, "
            rf"i64 %\w+\)", box_defs[apply_box_symbol]["body"]):
        fail("apply_box<u64> indirect call does not use exact instance "
             "signature", box_defs[apply_box_symbol]["body"])
    if not re.search(rf"ptr @{re.escape(box_symbol)}\b", types_ir):
        fail("missing fnref pointer operand for box_value<u64>")
    print("fnref Box<u64> callback signature: "
          f"box_value<u64>{want_param}) -> i64, "
          "address taken, indirect call exact")

    # -----------------------------------------------------------------------
    # 2. emit-llvm determinism, symbols, dedup and indirect-call signatures.
    # -----------------------------------------------------------------------
    ll_ir = {}
    for label, filename, module in parity_fixtures:
        path = CASES / filename
        ll1 = run("emit-llvm", path)
        ll2 = run("emit-llvm", path)
        if ll1.returncode != 0 or ll1.stderr:
            fail(f"{label}: emit-llvm failed", ll1.stderr)
        if ll2.returncode != 0 or ll2.stderr:
            fail(f"{label}: second emit-llvm failed", ll2.stderr)
        if not ll1.stdout or ll1.stdout != ll2.stdout:
            fail(f"{label}: emit-llvm is not deterministic")
        for forbidden in (b"(type-params", b"(inst ", b"(fnref (inst "):
            if forbidden in ll1.stdout:
                fail(f"{label}: template form {forbidden!r} leaked into IR")
        if b"anl_mono_" not in ll1.stdout:
            fail(f"{label}: generic IR missing anl_mono_ symbols")
        ll_ir[label] = ll1.stdout
        print(f"emit-llvm {label}: deterministic, "
              f"{ll1.stdout.count(b'anl_mono_')} anl_mono_ mentions")

    basic_ir = ll_ir["basic_callbacks"]
    basic_module = "example.generics_callbacks_interp_basic"
    shared_symbol = instance_symbol(basic_module, "id_generic", ["u64"])
    if count_defines(basic_ir, shared_symbol) != 1:
        fail("shared call/fnref instance should have one definition",
             shared_symbol, basic_ir.decode("utf-8", "replace"))
    if not ir_address_taken(basic_ir, shared_symbol):
        fail("shared instance missing fnref address use", shared_symbol)
    if not re.search(
            rf"call i64 @{re.escape(shared_symbol)}\(i64 ",
            basic_ir.decode("utf-8", "replace")):
        fail("shared instance missing direct call use", shared_symbol)
    apply_cb_symbol = instance_symbol(basic_module, "apply_cb", ["u64"])
    apply_cb_defs = ir_definitions(basic_ir)
    if apply_cb_symbol not in apply_cb_defs:
        fail("missing apply_cb<u64> definition")
    if not re.search(r"call i64 %\w+\(i64 %\w+\)",
                     apply_cb_defs[apply_cb_symbol]["body"]):
        fail("apply_cb<u64> indirect call does not use i64->i64 signature",
             apply_cb_defs[apply_cb_symbol]["body"])
    print(f"shared call+fnref instance defined once: {shared_symbol}; "
          "apply_cb<u64> indirect call uses (i64) -> i64")

    # -----------------------------------------------------------------------
    # 3. alwaysinline suppression on address-taken instances.
    # -----------------------------------------------------------------------
    inline_ir = ll_ir["inline_callbacks"]
    inline_defs = ir_definitions(inline_ir)
    inline_module = "example.generics_callbacks_backend_inline"
    id_u32 = instance_symbol(inline_module, "id_inline", ["u32"])
    id_u64 = instance_symbol(inline_module, "id_inline", ["u64"])
    for sym in (id_u32, id_u64):
        if sym not in inline_defs or count_defines(inline_ir, sym) != 1:
            fail(f"inline instance missing or duplicated: {sym}")
    is_addr_u32 = ir_address_taken(inline_ir, id_u32)
    is_addr_u64 = ir_address_taken(inline_ir, id_u64)
    inline_u32 = inline_defs[id_u32]["alwaysinline"]
    inline_u64 = inline_defs[id_u64]["alwaysinline"]
    if is_addr_u32:
        fail("id_inline<u32> unexpectedly address-taken", id_u32)
    if not inline_u32:
        fail("non-address-taken inline instance lacks alwaysinline", id_u32,
             inline_defs[id_u32]["define"])
    if not is_addr_u64:
        fail("id_inline<u64> missing fnref address use", id_u64)
    if inline_u64:
        fail("address-taken inline instance still has alwaysinline", id_u64,
             inline_defs[id_u64]["define"])
    # shared call+fnref inline instance is defined once
    if count_defines(inline_ir, id_u64) != 1:
        fail("shared inline instance duplicated", id_u64)
    plain_defs = [d for s, d in inline_defs.items() if s == "plain_inline"]
    if len(plain_defs) != 1 or not plain_defs[0]["alwaysinline"]:
        fail("plain inline helper missing alwaysinline",
             [d["define"] for d in plain_defs])
    if ir_address_taken(inline_ir, "plain_inline"):
        fail("plain inline helper unexpectedly address-taken")
    # Every inline template instance follows the address-taken rule; the
    # non-inline use_direct/use_fnref instances never carry alwaysinline.
    for sym, info in inline_defs.items():
        if sym.startswith("anl_mono_"):
            if ir_address_taken(inline_ir, sym) and info["alwaysinline"]:
                fail("address-taken instance carries alwaysinline", sym,
                     info["define"])
            if sym not in (id_u32, id_u64) and info["alwaysinline"]:
                fail("non-inline callback instance carries alwaysinline", sym,
                     info["define"])
    print("alwaysinline rule: "
          f"id_inline<u32>={inline_u32} (no fnref), "
          f"id_inline<u64>={inline_u64} (fnref), "
          f"plain_inline={plain_defs[0]['alwaysinline']}")
    print("alwaysinline raw lines: "
          f"{inline_defs[id_u32]['define'].split(' nounwind')[0]} | "
          f"{inline_defs[id_u64]['define'].split(' nounwind')[0]} | "
          f"{plain_defs[0]['define'].split(' nounwind')[0]}")

    # -----------------------------------------------------------------------
    # 4. .anh interface persistence and mismatch detection.
    # -----------------------------------------------------------------------
    iface_src = CASES / "generics_callbacks_backend_iface.anl"
    a1 = run("anh", iface_src)
    a2 = run("anh", iface_src)
    if a1.returncode != 0 or a1.stderr or a2.returncode != 0 or a2.stderr:
        fail("callback .anh emission failed", a1.stderr, a2.stderr)
    if a1.stdout != a2.stdout or sha256(a1.stdout) != sha256(a2.stdout):
        fail("callback .anh is not deterministic")
    iface_text = a1.stdout.decode("utf-8")
    for needle in [
        "(templates",
        "(fn apply_cb (type-params (T)) (params (x T) "
        "(f (fn (params T) (ret T) (effects)))) (ret T) (effects)",
        "(fn use_cb (type-params (T)) (params (x T)) (ret T) (effects)",
        "(fnref (inst id_a T))",
    ]:
        if needle not in iface_text:
            fail(f"callback .anh missing {needle!r}", iface_text)
    iface_anh = tmp / "callbacks_iface.anh"
    iface_anh.write_bytes(a1.stdout)
    check_iface = run("anh", "--check", iface_anh, iface_src)
    if check_iface.returncode != 0 or check_iface.stderr or \
            b"anh check ok: example.generics_callbacks_backend_iface" not in \
            check_iface.stdout:
        fail("callback .anh --check failed",
             check_iface.stdout, check_iface.stderr)
    print(f"callback .anh: deterministic sha256={sha256(a1.stdout)[:16]}..., "
          "--check ok (function type + fnref inst preserved)")

    # Other callback modules also persist templates cleanly.
    for label, filename, _module in parity_fixtures[:4]:
        path = CASES / filename
        e1 = run("anh", path)
        e2 = run("anh", path)
        if e1.returncode != 0 or e1.stderr or e1.stdout != e2.stdout:
            fail(f"{label}: callback .anh emission failed/nondeterministic",
                 e1.stderr)
        anh_path = tmp / f"{path.stem}.anh"
        anh_path.write_bytes(e1.stdout)
        cc = run("anh", "--check", anh_path, path)
        if cc.returncode != 0 or cc.stderr:
            fail(f"{label}: callback .anh --check failed", cc.stderr)
    print("callback .anh emission: basic/types/import/inline deterministic "
          "and --check clean")

    iface_source = iface_src.read_text()

    # Template body edit (valid program, interface mismatch).
    body_text = iface_source.replace(
        "(return (call.fn f x))",
        "(let y x)\n    (return (call.fn f y))", 1)
    if body_text == iface_source:
        fail("failed to construct callback template body edit")
    body_src = tmp / "iface_body.anl"
    body_src.write_text(body_text)
    bc = run("check", body_src)
    if bc.returncode != 0 or bc.stderr:
        fail("callback template body edit does not check", bc.stderr)
    br = run("anh", "--check", iface_anh, body_src)
    if br.returncode != 1 or not br.stderr:
        fail("template body edit not detected", br.stdout, br.stderr)
    berr = br.stderr.decode("utf-8", "replace")
    for needle in ["anh check failed:", "template function apply_cb:",
                   "expected (fn apply_cb", "got (fn apply_cb"]:
        if needle not in berr:
            fail(f"template body edit missing {needle!r}", berr)
    print("anh mismatch: template body edit detected "
          "(template function apply_cb)")

    # Template type parameter list edit (valid program, interface mismatch).
    old_id = """(fn id_a
    (type-params (T))
    (params (x T))
    (ret T)
    (effects)
    (return x))"""
    new_id = """(fn id_a
    (type-params (U))
    (params (x U))
    (ret U)
    (effects)
    (return x))"""
    if old_id not in iface_source:
        fail("failed to locate id_a template for type-params edit")
    tparam_src = tmp / "iface_tparam.anl"
    tparam_src.write_text(iface_source.replace(old_id, new_id, 1))
    tc = run("check", tparam_src)
    if tc.returncode != 0 or tc.stderr:
        fail("callback type-params edit does not check", tc.stderr)
    tr = run("anh", "--check", iface_anh, tparam_src)
    if tr.returncode != 1 or not tr.stderr:
        fail("type-params edit not detected", tr.stdout, tr.stderr)
    terr = tr.stderr.decode("utf-8", "replace")
    for needle in ["anh check failed:", "template function id_a:",
                   "(type-params (U))"]:
        if needle not in terr:
            fail(f"type-params edit missing {needle!r}", terr)
    print("anh mismatch: template type-params edit detected "
          "(template function id_a)")

    # fnref target edit (valid program, interface mismatch).
    fnref_source = iface_source.replace(
        "(fnref (inst id_a T))", "(fnref (inst id_b T))", 1)
    if fnref_source == iface_source:
        fail("failed to construct callback fnref target edit")
    fnref_src = tmp / "iface_fnref.anl"
    fnref_src.write_text(fnref_source)
    fc = run("check", fnref_src)
    if fc.returncode != 0 or fc.stderr:
        fail("callback fnref target edit does not check", fc.stderr)
    fr = run("anh", "--check", iface_anh, fnref_src)
    if fr.returncode != 1 or not fr.stderr:
        fail("fnref target edit not detected", fr.stdout, fr.stderr)
    ferr = fr.stderr.decode("utf-8", "replace")
    for needle in ["anh check failed:", "template function use_cb:",
                   "(fnref (inst id_b T))"]:
        if needle not in ferr:
            fail(f"fnref target edit missing {needle!r}", ferr)
    print("anh mismatch: template fnref target edit detected "
          "(template function use_cb)")

    # Non-callback template and non-generic hello .anh bytes stay unchanged.
    expected_anh_hashes = [
        ("option_pair", CASES / "generics_interp_option_pair.anl",
         "5764b521332dbefc6fe129f526ade21d949d0a226782abab6d5e4cd3dd19ee39"),
        ("public_interface", CASES / "generics_interface_public.anl",
         "1abbf9fc4d76dcfc036eb0c6b70454f6919ddd5f6cf394c546c082643750962f"),
        ("hello", HELLO,
         "4be4404fbee12633da1b4fd956ab0ebcb74e20d0c55f435da7ab87948917d9b5"),
    ]
    for label, src, want_hash in expected_anh_hashes:
        emitted = run("anh", src)
        if emitted.returncode != 0 or emitted.stderr:
            fail(f"{label}: anh emission failed", emitted.stderr)
        got_hash = sha256(emitted.stdout)
        if got_hash != want_hash:
            fail(f"{label}: .anh bytes changed",
                 f"expected sha256 {want_hash}", f"got sha256 {got_hash}",
                 emitted.stdout.decode("utf-8", "replace"))
        print(f"unchanged .anh bytes {label}: sha256={got_hash}")

    # Cross-module callback templates through a persisted dependency .anh.
    cross = tmp / "cross"
    cross.mkdir()
    lib_name = "generics_callbacks_interp_import_lib.anl"
    main_name = "generics_callbacks_interp_import_main.anl"
    shutil.copyfile(CASES / lib_name, cross / lib_name)
    shutil.copyfile(CASES / main_name, cross / main_name)
    lib_anh = cross / "generics_callbacks_interp_import_lib.anh"
    emit_lib = run("anh", cross / lib_name, "-o", lib_anh)
    if emit_lib.returncode != 0 or emit_lib.stderr or not lib_anh.exists():
        fail("cross callback lib .anh emission failed", emit_lib.stderr)
    lib_check = run("anh", "--check", lib_anh, cross / lib_name)
    if lib_check.returncode != 0 or lib_check.stderr:
        fail("cross callback lib .anh --check failed", lib_check.stderr)
    cross_exe = cross / "import_app"
    cb = run("build", cross / main_name, "-o", cross_exe)
    if cb.returncode != 0 or cb.stderr:
        fail("cross callback build with .anh failed", cb.stdout, cb.stderr)
    cross_run = subprocess.run([str(cross_exe)], cwd=str(ROOT),
                               stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env=anasan_env)
    cross_expected = (CASES / "generics_callbacks_interp_import_main.stdout"
                      ).read_bytes()
    if cross_run.returncode != 0 or cross_run.stderr or \
            cross_run.stdout != cross_expected:
        fail("cross callback .anh executable mismatch",
             f"rc={cross_run.returncode}", repr(cross_run.stdout),
             cross_run.stderr)
    print("cross-module callback .anh: check/build/native output exact")

    # -----------------------------------------------------------------------
    # 5. Instance cache manifest for callback programs.
    # -----------------------------------------------------------------------
    types_module = "example.generics_callbacks_interp_types"
    fnref_only_symbols = [
        instance_symbol(types_module, "box_value", ["u64"]),
        instance_symbol(types_module, "id_generic", ["u32"]),
        instance_symbol(types_module, "id_generic", ["u64"]),
    ]
    m1_exe = tmp / "cache_types_1"
    m2_exe = tmp / "cache_types_2"
    b1 = run("build", types_src, "-o", m1_exe)
    if b1.returncode != 0 or b1.stderr:
        fail("callback cache build #1 failed", b1.stdout, b1.stderr)
    b2 = run("build", types_src, "-o", m2_exe)
    if b2.returncode != 0 or b2.stderr:
        fail("callback cache build #2 failed", b2.stdout, b2.stderr)
    entries1, raw1 = parse_manifest(Path(str(m1_exe) + ".anlinstcache"))
    entries2, raw2 = parse_manifest(Path(str(m2_exe) + ".anlinstcache"))
    if raw1 != raw2 or sha256(raw1) != sha256(raw2):
        fail("callback manifest is not deterministic across builds",
             raw1.decode("utf-8", "replace"), raw2.decode("utf-8", "replace"))
    keys1 = dict(entries1)
    for sym in fnref_only_symbols:
        if sym not in keys1:
            fail("fnref-triggered callback instance missing from manifest",
                 sym, entries1)
    print(f"callback manifest: {len(entries1)} entries sorted, "
          f"fnref-triggered present, deterministic "
          f"sha256={sha256(raw1)[:16]}...")
    for sym in fnref_only_symbols:
        print(f"  fnref-only instance: {sym} key={keys1[sym]}")

    # Edit only the callback template body: its instances' keys change and
    # unrelated template keys stay stable.
    edit_old = """(fn id_generic
    (type-params (T))
    (params (x T))
    (ret T)
    (effects)
    (return x))"""
    edit_new = """(fn id_generic
    (type-params (T))
    (params (x T))
    (ret T)
    (effects)
    (let y x)
    (return y))"""
    types_source = types_src.read_text()
    if edit_old not in types_source:
        fail("failed to locate id_generic template for cache edit")
    edited_src = tmp / "types_body_edit.anl"
    edited_src.write_text(types_source.replace(edit_old, edit_new, 1))
    m3_exe = tmp / "cache_types_3"
    b3 = run("build", edited_src, "-o", m3_exe)
    if b3.returncode != 0 or b3.stderr:
        fail("callback cache edited build failed", b3.stdout, b3.stderr)
    entries3, _raw3 = parse_manifest(Path(str(m3_exe) + ".anlinstcache"))
    keys3 = dict(entries3)
    if set(keys3) != set(keys1):
        fail("callback template edit changed instance symbols",
             sorted(keys3), sorted(keys1))
    changed = [sym for sym in keys1 if keys1[sym] != keys3[sym]]
    expected_changed = {
        instance_symbol(types_module, "id_generic", ["u32"]),
        instance_symbol(types_module, "id_generic", ["u64"]),
    }
    if set(changed) != expected_changed:
        fail("callback template edit changed wrong instance keys",
             changed, sorted(expected_changed))
    for sym in expected_changed:
        if keys3[sym] == keys1[sym]:
            fail("callback instance key did not change", sym)
    print("callback key invalidation: id_generic<u32>/<u64> keys changed, "
          f"{len(keys1) - len(expected_changed)} unrelated keys stable")
    for sym in sorted(expected_changed):
        print(f"  {sym}: {keys1[sym][:16]}... -> {keys3[sym][:16]}...")

    hello_exe = tmp / "hello_native"
    hb = run("build", HELLO, "-o", hello_exe)
    if hb.returncode != 0 or hb.stderr:
        fail("hello build failed", hb.stdout, hb.stderr)
    if Path(str(hello_exe) + ".anlinstcache").exists():
        fail("non-generic hello build created .anlinstcache")
    hello_run = subprocess.run([str(hello_exe)], cwd=str(ROOT),
                               stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    if hello_run.returncode != 0 or hello_run.stderr or \
            hello_run.stdout != b"Hello, World!\n":
        fail("hello executable output mismatch", hello_run.stdout)
    print("hello non-generic: no .anlinstcache manifest created")

    # -----------------------------------------------------------------------
    # 6. DWARF debug names, template line mapping and release sections.
    # -----------------------------------------------------------------------
    def run_cmd(cmd, cwd=ROOT, env=None):
        return subprocess.run([str(c) for c in cmd], cwd=str(cwd), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def readelf(exe, flag, label):
        p = run_cmd(["readelf", flag, exe])
        if p.returncode != 0:
            fail(f"{label}: readelf {flag} failed", p.stdout, p.stderr)
        return p.stdout.decode("utf-8", "replace")

    die_re = re.compile(
        r"^\s*<(\d+)><[0-9a-fA-F]+>.*?\((DW_TAG_[A-Za-z0-9_]+)\)\s*$")
    attr_re = re.compile(
        r"^\s*<[0-9a-fA-F]+>\s+(DW_AT_[A-Za-z0-9_]+)\s*:\s*(.*)$")

    def strip_indices(value):
        value = value.strip()
        match = re.match(r"^\([^)]*\):\s*(.*)$", value)
        return match.group(1).strip() if match else value

    def hex_value(value):
        match = re.search(r"0x[0-9a-fA-F]+", value)
        return int(match.group(0), 16) if match else None

    def parse_subprograms(info_text):
        subs = []
        cur = None
        sub_depth = None
        last_depth = None
        for line in info_text.splitlines():
            match = die_re.match(line)
            if match:
                depth = int(match.group(1))
                tag = match.group(2)
                if tag == "DW_TAG_subprogram":
                    if cur is not None:
                        subs.append(cur)
                    cur = {"_tag": tag, "_depth": depth}
                    sub_depth = depth
                elif cur is not None and depth <= sub_depth:
                    subs.append(cur)
                    cur = None
                    sub_depth = None
                last_depth = depth
                continue
            am = attr_re.match(line)
            if am and cur is not None and last_depth == sub_depth:
                cur[am.group(1)] = strip_indices(am.group(2))
        if cur is not None:
            subs.append(cur)
        for sub in subs:
            low = hex_value(sub.get("DW_AT_low_pc", ""))
            high_raw = hex_value(sub.get("DW_AT_high_pc", ""))
            if low is None or high_raw is None:
                fail("subprogram missing low/high pc",
                     sub.get("DW_AT_name", "?"), str(sub))
            end = low + high_raw if high_raw < low else high_raw
            sub["_low"] = low
            sub["_end"] = end
        return subs

    def sub_linkage(sub):
        return (sub.get("DW_AT_linkage_name")
                or sub.get("DW_AT_MIPS_linkage_name"))

    def parse_decodedlines(text):
        rows = []
        row_re = re.compile(r"^\s*(\S+)\s+(-|\d+)\s+0x([0-9a-fA-F]+)\s*(.*)$")
        for line in text.splitlines():
            match = row_re.match(line)
            if not match:
                continue
            fname = match.group(1)
            if fname.endswith(":"):
                continue
            line_no = None if match.group(2) == "-" else int(match.group(2))
            addr = int(match.group(3), 16)
            rest = match.group(4).split()
            rows.append({
                "file": Path(fname).name,
                "line": line_no,
                "addr": addr,
                "stmt": "x" in rest,
            })
        return rows

    basic_src = CASES / "generics_callbacks_interp_basic.anl"
    basic_expected = (CASES / "generics_callbacks_interp_basic.stdout"
                      ).read_bytes()
    debug_exe = tmp / "basic_debug"
    db = run("build", basic_src, "-o", debug_exe, "--debug", "--force")
    if db.returncode != 0 or db.stderr:
        fail("debug callback build failed", db.stdout, db.stderr)
    debug_run = run_cmd([debug_exe])
    if debug_run.returncode != 0 or debug_run.stderr or \
            debug_run.stdout != basic_expected:
        fail("debug callback executable output mismatch",
             f"rc={debug_run.returncode}", debug_run.stdout, debug_run.stderr)

    info_text = readelf(debug_exe, "--debug-dump=info", "callback debug")
    line_text = readelf(debug_exe, "--debug-dump=decodedline",
                        "callback debug")
    subs = parse_subprograms(info_text)
    rows = parse_decodedlines(line_text)
    for sub in subs:
        name = sub.get("DW_AT_name", "")
        if name.startswith("anl_mono_"):
            fail("DWARF exposes mangled subprogram name", name)

    dwarf_expected = [
        ("id_generic", "u64",
         fn_template_line(basic_src, "id_generic", "(return x)")),
        ("apply_cb", "u64",
         fn_template_line(basic_src, "apply_cb",
                          "(return (call.fn f x))")),
        ("use_cb", "u64",
         fn_template_line(basic_src, "use_cb",
                          "(fnref (inst id_generic T))")),
    ]
    for tpl_name, arg, want_line in dwarf_expected:
        display = f"{basic_module}.{tpl_name}<{arg}>"
        linkage = instance_symbol(basic_module, tpl_name, [arg])
        matches = [s for s in subs if s.get("DW_AT_name") == display]
        if len(matches) != 1:
            fail(f"expected one subprogram named {display!r}",
                 [s.get("DW_AT_name") for s in subs])
        sub = matches[0]
        if sub_linkage(sub) != linkage:
            fail(f"{display}: linkage mismatch",
                 f"expected {linkage}", f"got {sub_linkage(sub)}")
        instance_rows = [r for r in rows
                         if sub["_low"] <= r["addr"] < sub["_end"]]
        if not instance_rows:
            fail(f"{display}: no decoded line rows", str(sub))
        stmt_rows = [r for r in instance_rows if r["stmt"]]
        if not stmt_rows:
            fail(f"{display}: no statement line rows")
        for row in stmt_rows:
            if row["line"] is None or row["line"] <= 0:
                fail(f"{display}: statement mapped to line 0", str(row))
            if row["file"] != basic_src.name:
                fail(f"{display}: mapped to wrong file", str(row))
        seen = sorted({r["line"] for r in instance_rows
                       if r["line"] is not None and r["line"] > 0})
        if want_line not in seen:
            fail(f"{display}: missing template line {want_line}",
                 f"rows={seen}")
        raw_name = f"DW_AT_name={display}"
        raw_link = f"DW_AT_linkage_name={linkage}"
        print(f"DWARF {display}: {raw_name}, {raw_link}, "
              f"decl_line={sub.get('DW_AT_decl_line')}, "
              f"stmt_lines={sorted({r['line'] for r in stmt_rows})}"
              f" (template line {want_line} present)")

    # raw readelf evidence lines for the callback instances
    for line in info_text.splitlines():
        if "DW_AT_name" in line and "generics_callbacks_interp_basic." in line:
            print("raw readelf --debug-dump=info:" + line)
        elif "DW_AT_linkage_name" in line and "callbacks_5Finterp" in line:
            print("raw readelf --debug-dump=info:" + line)

    # Release build: no .debug_* sections and no debug metadata in IR.
    rel_exe = tmp / "basic_release"
    rb = run("build", basic_src, "-o", rel_exe, "--force")
    if rb.returncode != 0 or rb.stderr:
        fail("release callback build failed", rb.stdout, rb.stderr)
    rel_run = run_cmd([rel_exe])
    if rel_run.returncode != 0 or rel_run.stderr or \
            rel_run.stdout != basic_expected:
        fail("release callback executable output mismatch",
             f"rc={rel_run.returncode}", rel_run.stdout, rel_run.stderr)
    sections = readelf(rel_exe, "-S", "callback release")
    debug_lines = [line for line in sections.splitlines()
                   if ".debug_" in line or ".zdebug_" in line]
    if debug_lines:
        fail("release binary contains debug sections", sections)
    rel_ll = run("emit-llvm", basic_src)
    if rel_ll.returncode != 0 or rel_ll.stderr:
        fail("release emit-llvm failed", rel_ll.stderr)
    for needle in (b"!dbg", b"!DISubprogram", b"linkageName"):
        if needle in rel_ll.stdout:
            fail(f"release emit-llvm contains debug metadata {needle!r}")
    print("release callback build: 0 .debug_* sections in readelf -S, "
          "output exact")

print("generics callbacks backend ok")
