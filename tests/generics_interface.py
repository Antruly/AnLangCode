#!/usr/bin/env python3
"""Verify persisted public generic templates in .anh interfaces (phase 12(e2a)).

Covers canonical template emission and validation, private template exclusion,
non-generic .anh stability, --check/interface-verification detection of template
body/type-params/signature changes, old-format missing-template diagnostics, and
cross-module generic check/run/build/emit-llvm/native-run parity.
"""
import hashlib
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


def run(*args, cwd=ROOT):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(cwd),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def expect_ok(label, *args, stdout_contains=b"", stderr_contains=b""):
    r = run(*args)
    if r.returncode != 0:
        fail(f"{label}: expected success",
             f"rc={r.returncode}",
             "stdout: " + repr(r.stdout),
             "stderr: " + r.stderr.decode("utf-8", "replace"))
    if stdout_contains and stdout_contains not in r.stdout:
        fail(f"{label}: missing stdout substring {stdout_contains!r}",
             r.stdout.decode("utf-8", "replace"))
    if stderr_contains and stderr_contains not in r.stderr:
        fail(f"{label}: missing stderr substring {stderr_contains!r}",
             r.stderr.decode("utf-8", "replace"))
    return r


def expect_fail(label, *args, stderr_contains=()):
    r = run(*args)
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{label}: expected exit 1, got {r.returncode}",
             "stdout: " + repr(r.stdout), "stderr: " + err)
    if not r.stderr:
        fail(f"{label}: expected diagnostics on stderr", repr(r.stdout))
    if isinstance(stderr_contains, (bytes, str)):
        stderr_contains = [stderr_contains]
    for needle in stderr_contains:
        if isinstance(needle, bytes):
            needle = needle.decode("utf-8", "replace")
        if needle not in err:
            fail(f"{label}: expected stderr substring {needle!r}", err)
    return r


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def strip_templates(anh_text):
    marker = "  (templates"
    idx = anh_text.find(marker)
    if idx < 0:
        fail("cannot strip templates: marker missing", anh_text)
    return anh_text[:idx] + ")\n"


with tempfile.TemporaryDirectory(prefix="anl-generics-interface-") as td:
    tmp = Path(td)

    # 1. Non-generic .anh output is deterministic and has no templates section.
    h1 = expect_ok("hello anh #1", "anh", HELLO)
    h2 = expect_ok("hello anh #2", "anh", HELLO)
    if h1.stderr or h2.stderr:
        fail("hello anh wrote stderr", h1.stderr, h2.stderr)
    if h1.stdout != h2.stdout or sha256(h1.stdout) != sha256(h2.stdout):
        fail("hello .anh is not deterministic")
    if not h1.stdout.startswith(b"(anh 1"):
        fail("hello .anh header mismatch", h1.stdout[:40])
    if b"(templates" in h1.stdout:
        fail("non-generic hello .anh must not have templates", h1.stdout)
    for needle in (b"(module example.hello)", b"(fn main",
                   b"(effects io)",
                   b'(doc "print Hello, World! using built-in println")'):
        if needle not in h1.stdout:
            fail(f"hello .anh missing {needle!r}", h1.stdout)
    hello_anh = tmp / "hello.anh"
    hello_anh.write_bytes(h1.stdout)
    expect_ok("hello anh --check", "anh", "--check", hello_anh, HELLO,
              stdout_contains=b"anh check ok: example.hello")

    # 2. Generic fixture: templates carry type-params and normalized Core body.
    opt_src = CASES / "generics_interp_option_pair.anl"
    o1 = expect_ok("option_pair anh #1", "anh", opt_src)
    o2 = expect_ok("option_pair anh #2", "anh", opt_src)
    if o1.stdout != o2.stdout or sha256(o1.stdout) != sha256(o2.stdout):
        fail("option_pair .anh is not deterministic")
    if strip_templates(o1.stdout.decode()) == o1.stdout.decode():
        fail("option_pair .anh did not strip templates")
    opt_text = o1.stdout.decode("utf-8")
    for needle in [
        "(templates",
        "(type enum Option (type-params (T)) (variant none) "
        "(variant some (field value T)))",
        "(type struct Pair (type-params (T U)) (field left T) (field right U))",
        "(fn opt_unwrap_or (type-params (T)) (params (o (Option T)) (d T)) "
        "(ret T) (effects)",
        "(fn opt_identity (type-params (T))",
        "(blocks (block @entry",
    ]:
        if needle not in opt_text:
            fail(f"option_pair .anh missing {needle!r}", opt_text)
    opt_anh = tmp / "option_pair.anh"
    opt_anh.write_text(opt_text)
    expect_ok("option_pair anh --check", "anh", "--check", opt_anh, opt_src,
              stdout_contains=b"anh check ok: example.generics_interp_option_pair")

    # 3. Public/private interface fixture.
    pub_src = CASES / "generics_interface_public.anl"
    pub_text_src = pub_src.read_text()
    p1 = expect_ok("public anh #1", "anh", pub_src)
    p2 = expect_ok("public anh #2", "anh", pub_src)
    if p1.stdout != p2.stdout or sha256(p1.stdout) != sha256(p2.stdout):
        fail("public .anh is not deterministic")
    pub_text = p1.stdout.decode("utf-8")
    for needle in [
        "(module example.generics_interface_public)",
        "(type struct Box (type-params (T)) (field value T))",
        "(type enum Option (type-params (T)) (variant none) "
        "(variant some (field value T)))",
        "(fn id (type-params (T)) (params (x T)) (ret T) (effects) (blocks",
        "(fn opt_or (type-params (T)) (params (o (Option T)) (d T)) "
        "(ret T) (effects) (doc \"return payload or fallback\")",
        "(blocks (block @entry",
        "(fn main (params) (ret u32) (effects io))",
    ]:
        if needle not in pub_text:
            fail(f"public .anh missing {needle!r}", pub_text)
    for forbidden in ("Hidden", "secret_id"):
        if forbidden in pub_text:
            fail(f"private generic {forbidden} leaked into .anh", pub_text)
    pub_anh = tmp / "public.anh"
    pub_anh.write_text(pub_text)
    expect_ok("public anh --check", "anh", "--check", pub_anh, pub_src,
              stdout_contains=b"anh check ok: example.generics_interface_public")

    # Public fixture runtime parity and native build.
    pub_expected = (CASES / "generics_interface_public.stdout").read_bytes()
    pr = expect_ok("public run", "run", pub_src)
    if pr.stderr:
        fail("public run wrote stderr", pr.stderr)
    if pr.stdout != pub_expected + b"0\n":
        fail("public run stdout mismatch", f"expected {pub_expected + b'0\\n'!r}",
             f"got {pr.stdout!r}")
    pub_native = tmp / "public-native"
    nb = expect_ok("public build", "build", pub_src, "-o", pub_native)
    if nb.stderr:
        fail("public build wrote stderr", nb.stderr)
    nbr = subprocess.run([str(pub_native)], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE)
    if nbr.returncode != 0 or nbr.stderr or nbr.stdout != pub_expected:
        fail("public native mismatch", f"rc={nbr.returncode}",
             repr(nbr.stdout), repr(nbr.stderr))
    native_run = expect_ok("public native-run", "native-run", pub_src)
    if native_run.stderr or native_run.stdout != pub_expected:
        fail("public native-run mismatch", repr(native_run.stdout),
             repr(native_run.stderr))

    # Template body change is reported by anh --check.
    body_src = tmp / "public_body.anl"
    body_text = pub_text_src.replace(
        "(fn id\n    (type-params (T))\n    (params (x T))\n    (ret T)\n"
        "    (effects)\n    (return x))",
        "(fn id\n    (type-params (T))\n    (params (x T))\n    (ret T)\n"
        "    (effects)\n    (let y x)\n    (return y))", 1)
    if body_text == pub_text_src:
        fail("failed to construct template-body edit")
    body_src.write_text(body_text)
    expect_ok("template body edit check", "check", body_src,
              stdout_contains=b"check ok: example.generics_interface_public")
    expect_fail("template body edit --check", "anh", "--check", pub_anh,
                body_src,
                stderr_contains=["anh check failed:",
                                 "template function id:",
                                 "expected (fn id",
                                 "(let %0 (move $x))"])

    # Template type-params change is reported.
    tparams_src = tmp / "public_tparams.anl"
    tparams_text = pub_text_src.replace(
        "(fn id\n    (type-params (T))\n    (params (x T))",
        "(fn id\n    (type-params (T U))\n    (params (x T))", 1)
    if tparams_text == pub_text_src:
        fail("failed to construct type-params edit")
    tparams_src.write_text(tparams_text)
    expect_ok("template type-params edit check", "check", tparams_src,
              stdout_contains=b"check ok: example.generics_interface_public")
    expect_fail("template type-params edit --check", "anh", "--check",
                pub_anh, tparams_src,
                stderr_contains=["anh check failed:",
                                 "template function id:",
                                 "(type-params (T U))"])

    # Template type declaration type-params change is reported.
    type_tparams_src = tmp / "public_type_tparams.anl"
    type_tparams_text = pub_text_src.replace(
        "(type struct Box\n    (type-params (T))\n    (field value T))",
        "(type struct Box\n    (type-params (U))\n    (field value U))", 1)
    if type_tparams_text == pub_text_src:
        fail("failed to construct type template type-params edit")
    type_tparams_src.write_text(type_tparams_text)
    expect_fail("template type type-params edit --check", "anh", "--check",
                pub_anh, type_tparams_src,
                stderr_contains=["template type Box:",
                                 "(type-params (U))"])

    # Template signature change is reported.
    sig_src = tmp / "public_sig.anl"
    sig_text = pub_text_src.replace(
        "(fn id\n    (type-params (T))\n    (params (x T))",
        "(fn id\n    (type-params (T))\n    (params (x T) (y T))", 1)
    if sig_text == pub_text_src:
        fail("failed to construct template signature edit")
    sig_src.write_text(sig_text)
    expect_ok("template signature edit check", "check", sig_src,
              stdout_contains=b"check ok: example.generics_interface_public")
    expect_fail("template signature edit --check", "anh", "--check", pub_anh,
                sig_src,
                stderr_contains=["template function id:",
                                 "(params (x T) (y T))"])

    # Stripped-templates old-format .anh is rejected with an explicit
    # E_TYPE_INVALID diagnostic naming module, template and type params.
    old_anh = tmp / "public_old.anh"
    old_anh.write_text(strip_templates(pub_text))
    expect_fail("old-format .anh --check", "anh", "--check", old_anh, pub_src,
                stderr_contains=[
                    "anh check failed:",
                    "template type Box: missing in interface",
                    "template function id: missing in interface",
                    "E_TYPE_INVALID [INTERFACE] generic template for "
                    "example.generics_interface_public.Box<T> is missing "
                    "from interface",
                    "E_TYPE_INVALID [INTERFACE] generic template for "
                    "example.generics_interface_public.id<T> is missing "
                    "from interface",
                ])

    # 4. Cross-module generic use.
    cross = tmp / "cross"
    cross.mkdir()
    lib_src = cross / "lib.anl"
    main_src = cross / "main.anl"
    lib_original = (CASES / "generics_interface_lib.anl").read_text()
    main_original = (CASES / "generics_interface_main.anl").read_text()
    lib_src.write_text(lib_original)
    main_text = main_original.replace('"generics_interface_lib.anl"',
                                      f'"{lib_src.resolve()}"', 1)
    if main_text == main_original:
        fail("failed to rewrite cross-module import path")
    main_src.write_text(main_text)
    cross_expected = (CASES / "generics_interface_main.stdout").read_bytes()

    expect_ok("cross check", "check", main_src,
              stdout_contains=b"check ok: example.generics_interface_main")
    cr = expect_ok("cross run", "run", main_src)
    if cr.stderr:
        fail("cross interpreter wrote stderr", cr.stderr)
    if cr.stdout != cross_expected + b"0\n":
        fail("cross interpreter stdout mismatch",
             f"expected {cross_expected + b'0\\n'!r}", f"got {cr.stdout!r}")
    if cr.stdout.splitlines()[:-1] != cross_expected.splitlines():
        fail("cross interpreter program lines mismatch",
             cross_expected.splitlines(), cr.stdout.splitlines()[:-1])

    cross_exe = cross / "app"
    cb = expect_ok("cross build", "build", main_src, "-o", cross_exe)
    if cb.stderr:
        fail("cross build wrote stderr", cb.stderr)
    if not cross_exe.exists():
        fail("cross build produced no executable")
    app = subprocess.run([str(cross_exe)], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE)
    if app.returncode != 0 or app.stderr or app.stdout != cross_expected:
        fail("cross executable mismatch", f"rc={app.returncode}",
             repr(app.stdout), repr(app.stderr))
    cn = expect_ok("cross native-run", "native-run", main_src)
    if cn.stderr or cn.stdout != cross_expected:
        fail("cross native-run mismatch", repr(cn.stdout), repr(cn.stderr))
    ll1 = expect_ok("cross emit-llvm #1", "emit-llvm", main_src)
    ll2 = expect_ok("cross emit-llvm #2", "emit-llvm", main_src)
    if ll1.stderr or not ll1.stdout:
        fail("cross emit-llvm missing output", ll1.stderr)
    if ll1.stdout != ll2.stdout:
        fail("cross emit-llvm is not deterministic")
    if b"anl_mono_" not in ll1.stdout:
        fail("cross emit-llvm missing monomorphized instance symbols")
    for forbidden in (b"(type-params", b"(inst "):
        if forbidden in ll1.stdout:
            fail(f"cross emit-llvm leaked {forbidden!r}")

    # Dependency .anh generation and matching build verification.
    lib_anh = cross / "lib.anh"
    expect_ok("lib anh", "anh", lib_src, "-o", lib_anh)
    if not lib_anh.exists():
        fail("lib .anh was not written")
    lib_anh_text = lib_anh.read_text()
    for needle in ["(templates",
                   "(type struct Pair (type-params (T U))",
                   "(fn id (type-params (T))",
                   "(blocks (block @entry"]:
        if needle not in lib_anh_text:
            fail(f"lib .anh missing {needle!r}", lib_anh_text)
    if "hidden_id" in lib_anh_text:
        fail("private generic fn leaked into lib .anh", lib_anh_text)
    expect_ok("lib anh --check", "anh", "--check", lib_anh, lib_src,
              stdout_contains=b"anh check ok: example.generics_interface_lib")

    match_exe = cross / "app_match"
    mb = expect_ok("build with matching .anh", "build", main_src,
                   "-o", match_exe)
    if mb.stderr:
        fail("matching build wrote stderr", mb.stderr)
    mrun = subprocess.run([str(match_exe)], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    if mrun.returncode != 0 or mrun.stderr or mrun.stdout != cross_expected:
        fail("matching executable mismatch", repr(mrun.stdout), repr(mrun.stderr))

    # Modifying the template body in the dependency must fail interface
    # verification before producing the executable or cache.
    stale_lib_text = lib_original.replace(
        "(fn id\n    (type-params (T))\n    (params (x T))\n    (ret T)\n"
        "    (effects)\n    (return x))",
        "(fn id\n    (type-params (T))\n    (params (x T))\n    (ret T)\n"
        "    (effects)\n    (let y x)\n    (return y))", 1)
    if stale_lib_text == lib_original:
        fail("failed to construct stale lib template body edit")
    lib_src.write_text(stale_lib_text)
    stale_exe = cross / "app_stale"
    expect_fail("build with stale template .anh", "build", main_src,
                "-o", stale_exe,
                stderr_contains=["interface mismatch:", "lib.anh",
                                 "template function id:"])
    if stale_exe.exists() or Path(str(stale_exe) + ".anlcache").exists():
        fail("stale template build left output or cache")

    # Old-format dependency .anh lacking templates is rejected explicitly.
    lib_src.write_text(lib_original)
    lib_anh.write_text(strip_templates(lib_anh.read_text()))
    old_exe = cross / "app_old"
    expect_fail("build with old-format template .anh", "build", main_src,
                "-o", old_exe,
                stderr_contains=[
                    "interface mismatch:", "lib.anh",
                    "E_TYPE_INVALID [INTERFACE] generic template for "
                    "example.generics_interface_lib.id<T> is missing "
                    "from interface",
                    "E_TYPE_INVALID [INTERFACE] generic template for "
                    "example.generics_interface_lib.Pair<T,U> is missing "
                    "from interface",
                ])
    if old_exe.exists() or Path(str(old_exe) + ".anlcache").exists():
        fail("old-format template build left output or cache")

    # Regenerating the dependency interface restores the build.
    expect_ok("lib anh regenerate", "anh", lib_src, "-o", lib_anh)
    ok_exe = cross / "app_ok"
    ob = expect_ok("build after regenerating .anh", "build", main_src,
                   "-o", ok_exe)
    if ob.stderr:
        fail("regenerated build wrote stderr", ob.stderr)
    orun = subprocess.run([str(ok_exe)], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    if orun.returncode != 0 or orun.stderr or orun.stdout != cross_expected:
        fail("regenerated executable mismatch", repr(orun.stdout),
             repr(orun.stderr))

    # 5. Malformed templates sections are rejected cleanly.
    malformed = [
        b"(anh 1 (module x) (types) (functions) (templates 42))\n",
        b"(anh 1 (module x) (types) (functions) (templates (oops)))\n",
        b"(anh 1 (module x) (types) (functions) (templates (type)))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (type struct Box (field value u64))))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (type struct Box (type-params ()) (field value u64))))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (type opaque Box (type-params (T)))))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (type struct Box (type-params (T)) (variant none))))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (type enum E (type-params (T)) (field x T))))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (fn f (type-params (T)) (params (x T)) (ret T) "
        b"(effects))))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (fn f (type-params (T)) (params (x T)) (ret T) "
        b"(effects) (blocks))))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (fn f (type-params (T)) (params (x T)) (ret T) "
        b"(effects) (blocks (block @entry)))))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (fn f (params (x u64)) (ret u64) (effects) "
        b"(blocks (block @entry (return %0))))))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (fn f (type-params (T T)) (params (x T)) (ret T) "
        b"(effects) (blocks (block @entry (return %0))))))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (fn f (type-params (T)) (params (x T)) (ret T) "
        b"(effects) (blocks (block bad (return %0))))))\n",
        b"(anh 1 (module x) (types) (functions) "
        b"(templates (type struct Box (type-params (T)) (field value T)) "
        b"(extra)))\n",
    ]
    for idx, content in enumerate(malformed):
        bad = tmp / f"bad_template_{idx}.anh"
        bad.write_bytes(content)
        expect_fail(f"malformed .anh #{idx}", "anh", "--check", bad, pub_src,
                    stderr_contains=["invalid interface structure"])

print("generics interface ok")
