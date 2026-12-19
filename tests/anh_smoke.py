#!/usr/bin/env python3
"""Verify canonical .anh module interface generation and consistency checks."""
import hashlib, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
HELLO = ROOT / "examples" / "hello" / "hello.anl"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def run(args):
    return subprocess.run([str(ANLANG)] + [str(a) for a in args], cwd=str(ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    UTIL = tmp / "util.anl"
    UTIL.write_text(
        "(anl 1\n"
        "  (module anlang_demo.util)\n"
        "  (fn add_two\n"
        "    (params (x u32)) (ret u32) (effects)\n"
        "    (return (add x (const u32 2)))))\n"
    )

    # Generate util.anh twice: content and deterministic bytes.
    a1 = tmp / "util1.anh"
    a2 = tmp / "util2.anh"
    for out in (a1, a2):
        r = run(["anh", UTIL, "-o", out])
        if r.returncode != 0:
            print(r.stderr.decode(), end="")
            sys.exit(1)
        if r.stderr:
            print("unexpected stderr:", r.stderr.decode())
            sys.exit(1)
    text = a1.read_text()
    if not text.startswith("(anh 1"):
        print("bad header:", text[:40])
        sys.exit(1)
    for needle in ["(module anlang_demo.util)",
                   "(fn add_two (params (x u32)) (ret u32) (effects))"]:
        if needle not in text:
            print("missing", needle, "in:\n", text)
            sys.exit(1)
    h1 = hashlib.sha256(a1.read_bytes()).hexdigest()
    h2 = hashlib.sha256(a2.read_bytes()).hexdigest()
    if h1 != h2:
        print("non-deterministic output", h1, h2)
        sys.exit(1)

    # stdout generation matches file output.
    r = run(["anh", UTIL])
    if r.returncode != 0 or r.stdout.decode() != text:
        print("stdout output mismatch")
        sys.exit(1)

    # hello.anl interface with doc and effect.
    rh = run(["anh", HELLO])
    if rh.returncode != 0:
        print(rh.stderr.decode())
        sys.exit(1)
    htext = rh.stdout.decode()
    for needle in ["(module example.hello)", "(fn main", "(effects io)",
                   '(doc "print Hello, World! using built-in println")']:
        if needle not in htext:
            print("missing", needle, "in:\n", htext)
            sys.exit(1)

    # Check succeeds on matching source.
    r = run(["anh", "--check", a1, UTIL])
    ok_line = "anh check ok: anlang_demo.util"
    if r.returncode != 0 or ok_line not in r.stdout.decode():
        print("check ok failed:", r.returncode, r.stdout.decode(), r.stderr.decode())
        sys.exit(1)

    # Body-only change keeps interface identical.
    util_src = UTIL.read_text()
    same_sig = tmp / "util_body.anl"
    same_sig.write_text(util_src.replace("(add x (const u32 2))",
                                         "(add x (const u32 3))"))
    r = run(["anh", "--check", a1, same_sig])
    if r.returncode != 0 or ok_line not in r.stdout.decode():
        print("body-only change broke check:", r.stderr.decode())
        sys.exit(1)

    # Signature change must fail with a listed difference.
    diff_sig = tmp / "util_sig.anl"
    diff_text = util_src.replace("(params (x u32))", "(params (x u32) (y u32))")
    diff_text = diff_text.replace("(add x (const u32 2))",
                                  "(add (add x y) (const u32 2))")
    diff_sig.write_text(diff_text)
    r = run(["anh", "--check", a1, diff_sig])
    err = r.stderr.decode()
    if r.returncode != 1 or "anh check failed:" not in err or "function add_two" not in err:
        print("signature change not detected:", r.returncode, err)
        sys.exit(1)

    # Modified returned type must also be reported.
    ret_sig = tmp / "util_ret.anl"
    ret_text = util_src.replace("(ret u32)", "(ret u64)").replace(
        "(const u32 2)", "(const u64 2)").replace("(x u32)", "(x u64)")
    ret_sig.write_text(ret_text)
    r = run(["anh", "--check", a1, ret_sig])
    if r.returncode != 1 or "anh check failed:" not in r.stderr.decode():
        print("return type change not detected:", r.returncode, r.stderr.decode())
        sys.exit(1)

    # Garbage and malformed interface files fail cleanly.
    bad_ifaces = [
        b"{{{",
        b"(anh 1 (module x) (functions (fn",
        b"",
        b"(anh 1 (module x) (types) (functions (fn f)))",
        b"\x00\x01\xfe\xff binary junk",
        b"(" * 5000 + b")" * 5000,
    ]
    for i, content in enumerate(bad_ifaces):
        bad = tmp / f"bad{i}.anh"
        bad.write_bytes(content)
        r = run(["anh", "--check", bad, UTIL])
        if r.returncode != 1 or not r.stderr:
            print("bad interface accepted:", i, r.returncode, r.stdout.decode(),
                  r.stderr.decode())
            sys.exit(1)

    # Invalid source fails with diagnostics and writes no output file.
    bad_src = tmp / "bad.anl"
    bad_src.write_text("(anl 1 (module bad)\n")
    bad_out = tmp / "bad.anh"
    r = run(["anh", bad_src, "-o", bad_out])
    if r.returncode != 1 or not r.stderr or bad_out.exists():
        print("invalid source handling failed:", r.returncode,
              r.stderr.decode(), bad_out.exists())
        sys.exit(1)

    # Build verifies .anh interfaces for imported modules.
    proj = tmp / "proj"
    proj.mkdir()
    main_src = proj / "main.anl"
    util_src_path = proj / "util.anl"
    util_iface = proj / "util.anh"
    main_src.write_text(
        "(anl 1\n"
        "  (module proj.main)\n"
        '  (import "util.anl" (only add_two))\n'
        "  (fn main (params) (ret u32) (effects io)\n"
        "    (println (call add_two (const u32 40)))\n"
        "    (return (const u32 0))))\n"
    )

    def write_util(extra_param=False, body="2"):
        params = "(x u32) (y u32)" if extra_param else "(x u32)"
        expr = ("(add (add x y) (const u32 2))" if extra_param
                else f"(add x (const u32 {body}))")
        util_src_path.write_text(
            "(anl 1\n"
            "  (module proj.util)\n"
            "  (fn add_two\n"
            f"    (params {params}) (ret u32) (effects)\n"
            f"    (return {expr})))"
        )

    write_util()
    # No util.anh yet: build succeeds.
    app0 = proj / "app0"
    r = run(["build", main_src, "-o", app0])
    if r.returncode != 0:
        print("build without .anh failed:", r.returncode,
              r.stdout.decode(), r.stderr.decode())
        sys.exit(1)

    # Generate util.anh, then build succeeds.
    r = run(["anh", util_src_path, "-o", util_iface])
    if r.returncode != 0 or not util_iface.exists():
        print("generate proj util.anh failed:", r.stderr.decode())
        sys.exit(1)
    app1 = proj / "app1"
    r = run(["build", main_src, "-o", app1])
    if r.returncode != 0:
        print("build with matching .anh failed:", r.returncode,
              r.stdout.decode(), r.stderr.decode())
        sys.exit(1)

    # Signature change without updating util.anh fails and leaves no cache.
    write_util(extra_param=True)
    app2 = proj / "app2"
    r = run(["build", main_src, "-o", app2])
    err = r.stderr.decode()
    if (r.returncode != 1 or "interface mismatch:" not in err or
            "util.anh" not in err or "add_two" not in err or
            Path(str(app2) + ".anlcache").exists()):
        print("build signature mismatch handling failed:", r.returncode,
              r.stdout.decode(), err, Path(str(app2) + ".anlcache").exists())
        sys.exit(1)

    # Body-only change keeps interface consistent and builds.
    write_util(body="3")
    app3 = proj / "app3"
    r = run(["build", main_src, "-o", app3])
    if r.returncode != 0:
        print("build body-only change failed:", r.returncode,
              r.stdout.decode(), r.stderr.decode())
        sys.exit(1)

    # Regenerated interface builds again.
    r = run(["anh", util_src_path, "-o", util_iface])
    if r.returncode != 0:
        print("regenerate proj util.anh failed:", r.stderr.decode())
        sys.exit(1)
    app4 = proj / "app4"
    r = run(["build", main_src, "-o", app4])
    if r.returncode != 0:
        print("build after regenerating .anh failed:", r.returncode,
              r.stdout.decode(), r.stderr.decode())
        sys.exit(1)

    # Corrupt interface fails with a diagnostic.
    util_iface.write_bytes(b"{{{")
    app5 = proj / "app5"
    r = run(["build", main_src, "-o", app5])
    err = r.stderr.decode()
    if (r.returncode != 1 or "interface check failed:" not in err or
            "util.anh" not in err):
        print("build corrupt .anh handling failed:", r.returncode,
              r.stdout.decode(), err)
        sys.exit(1)

print("anh smoke ok")
