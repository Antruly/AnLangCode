#!/usr/bin/env python3
"""Gate for the reproducible Windows distribution package.

Checks:
  * packaging script syntax (Python AST, bash -n, batch template contract);
  * building the real package from build-win/anlangc.exe and
    build-win/libanlangrt.a twice into different output directories, TMPDIRs
    and working directories produces byte-identical zip, manifest and sha256;
  * artifact manifest schema/completeness/hashes, required payload (compiler,
    runtime archive, stdlib + vendor tree, mbedTLS subset with license,
    licenses/READMEs, examples, suite, install/uninstall/smoke scripts);
  * version consistency across version.h, `anlangc.exe --version`, VERSION,
    manifest and zip filename; mbedTLS version consistency;
  * deterministic zip invariants (sorted entries, fixed timestamps/attrs,
    DEFLATE, no symlinks/traversal);
  * extracted layout runs hello and stdlib smoke on the host interpreter;
  * positive/negative/boundary CLI and tamper cases (bad PE/ar, version
    mismatch, bad/missing sidecars, tampered member, extra/missing member,
    path traversal, malformed/non-canonical manifests, missing arguments).
"""
import argparse
import ast
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
WIN_ANLANGC = ROOT / "build-win" / "anlangc.exe"
WIN_RUNTIME = ROOT / "build-win" / "libanlangrt.a"
PACKAGE_PY = ROOT / "scripts" / "win_package.py"
PACKAGE_SH = ROOT / "scripts" / "win_package.sh"
TEMPLATES = ROOT / "packaging" / "windows"
VERSION_HEADER = ROOT / "include" / "anlangc" / "version.h"

CHECK_COUNT = 0


def fail(msg, proc=None):
    print("FAIL:", msg)
    if proc is not None:
        print("  rc:", proc.returncode)
        print("  stdout:", proc.stdout.decode("utf-8", "replace")[:4000])
        print("  stderr:", proc.stderr.decode("utf-8", "replace")[:4000])
    sys.exit(1)


def ok(label):
    global CHECK_COUNT
    CHECK_COUNT += 1


def check(label, cond, *details):
    if not cond:
        fail(label, *details)
    ok(label)


def run(args, cwd=None, env=None, timeout=180):
    e = os.environ.copy()
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_CLANG",
                "ANLANG_MINGW_GCC", "ANLANG_RUNTIME_ARCHIVE",
                "ANLANG_WIN_CC", "ANLANG_WIN_AR"):
        e.pop(key, None)
    if env:
        e.update(env)
    return subprocess.run([str(a) for a in args], cwd=str(cwd or ROOT),
                          env=e, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)


def expect_fail(args, label, needle=None, cwd=None, env=None, rc=None):
    p = run(args, cwd=cwd, env=env)
    if p.returncode == 0:
        fail(f"{label}: unexpectedly succeeded", p)
    if rc is not None and p.returncode != rc:
        fail(f"{label}: expected exit {rc}, got {p.returncode}", p)
    err = p.stderr.decode("utf-8", "replace")
    if needle and needle not in err:
        fail(f"{label}: missing stderr {needle!r}", p)
    if "Traceback (most recent call last)" in err:
        fail(f"{label}: leaked Python traceback", p)
    ok(label)
    return p


def expect_ok(args, label, marker=None, cwd=None, env=None, rc=0):
    p = run(args, cwd=cwd, env=env)
    if p.returncode != rc:
        fail(f"{label}: expected exit {rc}", p)
    out = p.stdout.decode("utf-8", "replace")
    if marker and marker not in out:
        fail(f"{label}: missing stdout marker {marker!r}", p)
    ok(label)
    return p


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_version_header():
    text = VERSION_HEADER.read_text(encoding="utf-8")
    m = re.search(r'^#define\s+ANLANG_VERSION_STRING\s+"([^"]+)"\s*$',
                  text, re.M)
    if not m:
        fail("cannot parse version.h")
    return m.group(1)


def load_package_module():
    spec = importlib.util.spec_from_file_location("win_package_mod",
                                                  PACKAGE_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def deterministic_zip(entries):
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as zf:
        for rel in sorted(entries):
            zi = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.create_system = 3
            zi.create_version = 20
            zi.extract_version = 20
            zi.flag_bits = 0
            zi.internal_attr = 0
            zi.external_attr = (0o100644 & 0xFFFF) << 16
            zi.extra = b""
            zi.comment = b""
            zf.writestr(zi, entries[rel])
    return bio.getvalue()


def write_variant(wp, outdir, entries, inner_manifest=None,
                  external_extra=None, zip_name=None):
    """Write a crafted zip + sidecar + external manifest for negative tests."""
    if inner_manifest is not None:
        entries["manifest.json"] = wp.canonical_json(inner_manifest)
    zbytes = deterministic_zip(entries)
    zname = zip_name or (
        "anlangc-" + json.loads(entries["manifest.json"].decode())["version"] +
        "-windows-x86_64.zip")
    zpath = outdir / zname
    zpath.write_bytes(zbytes)
    zsha = sha256(zbytes)
    (outdir / (zname + ".sha256")).write_bytes(
        f"{zsha}  {zname}\n".encode())
    external = dict(inner_manifest if inner_manifest is not None else
                    json.loads(entries["manifest.json"]))
    external["archive"] = {
        "file": zname,
        "size": len(zbytes),
        "sha256": zsha,
        "sha256_file": zname + ".sha256",
    }
    if external_extra:
        external.update(external_extra)
    mpath = outdir / (zname[:-4] + ".manifest.json")
    mpath.write_bytes(wp.canonical_json(external))
    return zpath, mpath


def extract_entries(zip_path):
    with zipfile.ZipFile(zip_path) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def check_batch(name, data):
    check(f"{name} is ASCII CRLF only",
          b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"") and
          data.replace(b"\r\n", b"").isascii() and data.endswith(b"\r\n"),
          data[:120])
    text = data.decode("ascii")
    for needle in ("@echo off", "setlocal", "exit /b"):
        check(f"{name} contains {needle}", needle in text)
    stripped = text.replace("\r\n", "\n")
    for line in stripped.splitlines():
        if line.count("(") != line.count(")"):
            # Multi-line if-blocks put "if ... (" on their own line and the
            # closing ")" on another; allow those two forms.
            if not (line.rstrip().endswith("(") or
                    line.strip() == ")" or line.strip() == ") else (" or
                    line.strip() == ") else ("):
                fail(f"{name} has unbalanced parentheses: {line!r}")
    return text


def main():
    version = read_version_header()
    for p in (ANLANG, WIN_ANLANGC, WIN_RUNTIME, PACKAGE_PY, PACKAGE_SH):
        if not p.is_file():
            fail(f"required prerequisite missing: {p} (run make and "
                 f"scripts/win_package.sh / make -f Makefile.win)")
    if not os.access(PACKAGE_SH, os.X_OK):
        fail(f"{PACKAGE_SH} is not executable")

    stdlib_files = sorted(p for p in (ROOT / "anlang" / "lib" / "std").iterdir()
                          if p.is_file())
    vendor_dir = ROOT / "anlang" / "lib" / "vendor"
    vendor_files = sorted(p for p in vendor_dir.rglob("*") if p.is_file())
    mbedtls_dir = ROOT / "third_party" / "mbedtls"
    mbedtls_files = sorted(p for p in mbedtls_dir.rglob("*") if p.is_file())
    mbedtls_readme = (mbedtls_dir / "README.md").read_text(encoding="utf-8")
    mm = re.search(r"\(v(\d+\.\d+\.\d+)\)", mbedtls_readme)
    check("mbedTLS README parses version", bool(mm))
    mbedtls_version = mm.group(1)
    stdlib_count = len([p for p in stdlib_files if p.suffix == ".anl"])
    check("stdlib module count non-trivial", stdlib_count >= 60, stdlib_count)

    # --- 1. Script syntax and help -------------------------------------
    for label, path, fn in (("win_package.py AST", PACKAGE_PY,
                             lambda t: ast.parse(t)),
                            ("win_package.sh bash -n", PACKAGE_SH, None)):
        if fn is None:
            p = run(["bash", "-n", str(path)])
            check(label, p.returncode == 0, p.stderr)
        else:
            fn(path.read_text(encoding="utf-8"))
            ok(label)
    for name in ("install.cmd", "uninstall.cmd", "smoke.cmd"):
        p = TEMPLATES / name
        check(f"template exists: {name}", p.is_file())
        text = p.read_text(encoding="utf-8")
        check(f"template ASCII LF: {name}", text.isascii() and
              "\r" not in text)
    mw = (ROOT / "Makefile.win").read_text(encoding="utf-8")
    for needle in ("CFLAGS ?= -O2", "-ffile-prefix-map=$(CURDIR)=.",
                   "-Wl,--no-insert-timestamp", "$(AR) rcsD",
                   "src/abi/anla_archive.c", "src/repro_manifest.c",
                   "$(BUILD_DIR)/rtobj/anl_module_runtime.o",
                   "win-dist:"):
        check(f"Makefile.win reproducible/build contract: {needle}",
              needle in mw)
    # Link/archive lists must not repeat an object: duplicates cause multiple
    # definition errors (anl_module_runtime.o was previously listed twice).
    rt_block = re.search(r"^RT_OBJ\s*:=(.*?)^MT_SRC\s*:=", mw, re.M | re.S)
    check("Makefile.win RT_OBJ block parses", bool(rt_block))
    rt_tokens = rt_block.group(1).replace("\\", " ").split()
    check("Makefile.win RT_OBJ has no duplicate objects",
          len(rt_tokens) == len(set(rt_tokens)),
          [obj for obj in rt_tokens if rt_tokens.count(obj) > 1])
    lib_block = re.search(r"^LIB_SRC\s*:=(.*?)^APP_SRC\s*:=", mw, re.M | re.S)
    check("Makefile.win LIB_SRC block parses", bool(lib_block))
    lib_tokens = lib_block.group(1).replace("\\", " ").split()
    check("Makefile.win LIB_SRC has no duplicate sources",
          len(lib_tokens) == len(set(lib_tokens)),
          [src for src in lib_tokens if lib_tokens.count(src) > 1])
    expect_ok([sys.executable, PACKAGE_PY, "--help"], "win_package.py --help")
    expect_ok([sys.executable, PACKAGE_PY, "build", "--help"],
              "win_package.py build --help")
    expect_ok([sys.executable, PACKAGE_PY, "verify", "--help"],
              "win_package.py verify --help")
    p = expect_ok([PACKAGE_SH, "--help"], "win_package.sh --help")
    check("win_package.sh help mentions verify/build",
          b"verify" in p.stdout and b"build" in p.stdout)
    ok("script syntax and help")
    print(f"ok: script syntax/help (version={version}, "
          f"stdlib={stdlib_count}, mbedtls={mbedtls_version})")

    wp = load_package_module()

    with tempfile.TemporaryDirectory(prefix="anl-win-pkg-gate-") as td_raw:
        tmp = Path(td_raw)
        tmp_a = tmp / "tmpdir-a"
        tmp_b = tmp / "tmpdir-b"
        tmp_a.mkdir()
        tmp_b.mkdir()
        out_a = tmp / "out-a"
        out_b = tmp / "out-b"
        out_c = tmp / "out-c"
        work_b = tmp / "cwd-b"
        work_b.mkdir()

        # --- 2. Build twice: byte-identical reproducibility ------------
        pa = expect_ok(
            [sys.executable, PACKAGE_PY, "build", "--out", out_a,
             "--anlangc", WIN_ANLANGC, "--runtime", WIN_RUNTIME],
            "package build A", marker="win package built:",
            env={"TMPDIR": str(tmp_a)})
        pb = expect_ok(
            [sys.executable, PACKAGE_PY, "build", "--out", out_b,
             "--anlangc", WIN_ANLANGC, "--runtime", WIN_RUNTIME,
             "--version", version],
            "package build B (different out/TMPDIR/cwd)",
            marker="win package built:", cwd=work_b,
            env={"TMPDIR": str(tmp_b)})
        check("build A and B both name the versioned zip",
              f"anlangc-{version}-windows-x86_64.zip".encode() in pa.stdout and
              f"anlangc-{version}-windows-x86_64.zip".encode() in pb.stdout)
        stem = f"anlangc-{version}-windows-x86_64"
        zip_a = out_a / f"{stem}.zip"
        zip_b = out_b / f"{stem}.zip"
        man_a = out_a / f"{stem}.manifest.json"
        man_b = out_b / f"{stem}.manifest.json"
        sha_a = out_a / f"{stem}.zip.sha256"
        sha_b = out_b / f"{stem}.zip.sha256"
        check("package outputs exist",
              all(p.is_file() for p in (zip_a, zip_b, man_a, man_b,
                                        sha_a, sha_b)))
        check("zip reproducible across out dir/TMPDIR/cwd",
              zip_a.read_bytes() == zip_b.read_bytes(),
              sha256(zip_a.read_bytes()), sha256(zip_b.read_bytes()))
        check("manifest reproducible across out dir/TMPDIR/cwd",
              man_a.read_bytes() == man_b.read_bytes())
        check("sha256 sidecar reproducible across out dir/TMPDIR/cwd",
              sha_a.read_bytes() == sha_b.read_bytes())
        check("sidecar format and hash",
              sha_a.read_text(encoding="utf-8") ==
              f"{sha256(zip_a.read_bytes())}  {stem}.zip\n")
        check("reproducibility does not depend on output path text",
              str(tmp_a) not in man_a.read_text(encoding="utf-8") and
              str(tmp_b) not in man_b.read_text(encoding="utf-8") and
              str(out_a) not in man_a.read_text(encoding="utf-8"))

        # Build script wrapper --skip-build must produce identical bytes.
        expect_ok(
            [PACKAGE_SH, "--skip-build", "--out", out_c,
             "--anlangc", WIN_ANLANGC, "--runtime", WIN_RUNTIME,
             "--version", version],
            "win_package.sh --skip-build", marker="win package built:")
        zip_c = out_c / f"{stem}.zip"
        check("win_package.sh package identical to direct build",
              zip_c.read_bytes() == zip_a.read_bytes())

        # Verify CLI positive cases.
        pv = expect_ok(
            [sys.executable, PACKAGE_PY, "verify", "--zip", zip_a],
            "verify built package", marker="win package verify ok:")
        check("verify marker reports version/files/sha256",
              f"version={version} ".encode() in pv.stdout and
              sha256(zip_a.read_bytes()).encode() in pv.stdout)
        expect_ok(
            [sys.executable, PACKAGE_PY, "verify", "--zip", zip_b,
             "--manifest", man_b, "--sha256", sha_b,
             "--version", version],
            "verify with explicit manifest/sha256/version")
        expect_ok(
            [PACKAGE_SH, "verify", "--zip", zip_a],
            "win_package.sh verify")
        print("ok: deterministic build twice + verify + wrapper parity")

        # --- 3. Package layout, manifest and zip invariants ------------
        zb = zip_a.read_bytes()
        with zipfile.ZipFile(io.BytesIO(zb)) as zf:
            infos = zf.infolist()
            names = [zi.filename for zi in infos]
            entries = {zi.filename: zf.read(zi.filename) for zi in infos}
        check("zip entries unique and sorted",
              len(names) == len(set(names)) and names == sorted(names))
        check("zip entries fixed timestamp/attrs/DEFLATE",
              all(zi.date_time == (1980, 1, 1, 0, 0, 0) and
                  zi.compress_type == zipfile.ZIP_DEFLATED and
                  zi.external_attr == ((0o100644 & 0xFFFF) << 16) and
                  zi.create_system == 3 and
                  ((zi.external_attr >> 16) & 0o170000) != 0o120000
                  for zi in infos))
        check("zip paths safe",
              all(not n.startswith("/") and "\\" not in n and ":" not in n and
                  ".." not in n.split("/") for n in names))
        required_entries = [
            "anlangc.exe", "libanlangrt.a", "VERSION", "manifest.json",
            "LICENSE", "THIRD_PARTY_NOTICES.md", "README.md",
            "README.zh-CN.md",
            "install.cmd", "uninstall.cmd", "smoke.cmd",
            "examples/hello/hello.anl", "examples/stdlib/demo.anl",
            "tests/win_suite/manifest.txt",
            "lib/std/io.anl", "lib/vendor/anjson/anjson.anl",
            "third_party/mbedtls/LICENSE", "third_party/mbedtls/README.md",
            "third_party/mbedtls/include/mbedtls/sha256.h",
            "third_party/mbedtls/library/sha256.c",
        ]
        for req in required_entries:
            check(f"package contains {req}", req in entries)

        # Tree completeness matches repository inputs.
        expected_std = {f"lib/std/{p.name}" for p in stdlib_files}
        expected_vendor = {f"lib/vendor/{p.relative_to(vendor_dir).as_posix()}"
                           for p in vendor_files}
        expected_mbed = {
            f"third_party/mbedtls/{p.relative_to(mbedtls_dir).as_posix()}"
            for p in mbedtls_files}
        actual_std = {n for n in names if n.startswith("lib/std/")}
        actual_vendor = {n for n in names if n.startswith("lib/vendor/")}
        actual_mbed = {n for n in names if n.startswith("third_party/mbedtls/")}
        check("stdlib tree complete", actual_std == expected_std,
              sorted(expected_std - actual_std)[:3],
              sorted(actual_std - expected_std)[:3])
        check("vendor tree complete", actual_vendor == expected_vendor)
        check("mbedTLS tree complete with license", actual_mbed == expected_mbed)
        check("stdlib module files match count",
              len([n for n in actual_std if n.endswith(".anl")]) ==
              stdlib_count)
        for rel, src in (
                ("lib/std/io.anl", ROOT / "anlang" / "lib" / "std" / "io.anl"),
                ("third_party/mbedtls/LICENSE",
                 mbedtls_dir / "LICENSE"),
                ("LICENSE", ROOT / "LICENSE"),
                ("README.md", ROOT / "README.md")):
            check(f"package member matches source: {rel}",
                  entries[rel] == src.read_bytes())

        check("anlangc.exe is PE32+ x86-64",
              entries["anlangc.exe"][:2] == b"MZ" and
              entries["anlangc.exe"][
                  int.from_bytes(entries["anlangc.exe"][0x3C:0x40], "little"):
                  int.from_bytes(entries["anlangc.exe"][0x3C:0x40], "little") + 6]
              == b"PE\0\0\x64\x86")
        check("libanlangrt.a is Windows runtime archive",
              entries["libanlangrt.a"].startswith(b"!<arch>\n") and
              b"anl_win32_libc" in entries["libanlangrt.a"] and
              b"anl_module_runtime" in entries["libanlangrt.a"])
        exe_bytes = entries["anlangc.exe"]
        pe_off = int.from_bytes(exe_bytes[0x3C:0x40], "little")
        check("anlangc.exe PE timestamp is deterministic zero",
              pe_off + 24 <= len(exe_bytes) and
              exe_bytes[pe_off + 8:pe_off + 12] == b"\x00\x00\x00\x00")
        check("VERSION matches version", entries["VERSION"] ==
              f"{version}\n".encode())

        inner_raw = entries["manifest.json"]
        inner = json.loads(inner_raw.decode("utf-8"))
        check("internal manifest canonical JSON",
              wp.canonical_json(inner) == inner_raw)
        check("manifest identity/version",
              inner["schema"] == "anlang.windows-package/1" and
              inner["schema_version"] == 1 and
              inner["name"] == "AnLangCode" and
              inner["version"] == version and
              inner["edition"] == "windows-x86_64" and
              inner["platform"] == "windows" and
              inner["arch"] == "x86_64" and
              inner["target"] == "x86_64-pc-windows-gnu")
        check("manifest compiler/runtime entries",
              inner["compiler"]["path"] == "anlangc.exe" and
              inner["compiler"]["version"] == version and
              inner["compiler"]["size"] == len(entries["anlangc.exe"]) and
              inner["compiler"]["sha256"] == sha256(entries["anlangc.exe"]) and
              inner["runtime"]["path"] == "libanlangrt.a" and
              inner["runtime"]["size"] == len(entries["libanlangrt.a"]) and
              inner["runtime"]["sha256"] == sha256(entries["libanlangrt.a"]))
        check("manifest stdlib/vendor metadata",
              inner["stdlib"]["path"] == "lib/std" and
              inner["stdlib"]["module_count"] == stdlib_count and
              inner["stdlib"]["vendor_path"] == "lib/vendor" and
              inner["stdlib"]["vendor_file_count"] == len(vendor_files))
        check("manifest mbedTLS metadata",
              inner["mbedtls"]["path"] == "third_party/mbedtls" and
              inner["mbedtls"]["version"] == mbedtls_version and
              inner["mbedtls"]["license"] ==
              "Apache-2.0 OR GPL-2.0-or-later" and
              inner["mbedtls"]["license_path"] ==
              "third_party/mbedtls/LICENSE")
        check("manifest install_scripts",
              inner["install_scripts"] ==
              ["install.cmd", "uninstall.cmd", "smoke.cmd"])
        mpaths = [e["path"] for e in inner["files"]]
        check("manifest files sorted and match zip minus manifest",
              mpaths == sorted(mpaths) and
              sorted(mpaths + ["manifest.json"]) == names)
        check("manifest file sizes/hashes match zip members",
              all(e["size"] == len(entries[e["path"]]) and
                  e["sha256"] == sha256(entries[e["path"]])
                  for e in inner["files"]))

        ext_raw = man_a.read_bytes()
        ext = json.loads(ext_raw.decode("utf-8"))
        check("external manifest canonical JSON",
              wp.canonical_json(ext) == ext_raw)
        arch = ext.pop("archive")
        check("external manifest archive metadata",
              arch == {"file": f"{stem}.zip", "size": len(zb),
                       "sha256": sha256(zb),
                       "sha256_file": f"{stem}.zip.sha256"})
        check("external manifest inner matches zip manifest",
              wp.canonical_json(ext) == inner_raw)

        install_text = check_batch("install.cmd", entries["install.cmd"])
        check("install.cmd contract",
              "%LOCALAPPDATA%\\AnLangCode" in install_text and
              "xcopy" in install_text and "install.cmd: copy failed" in
              install_text and "exit /b 0" in install_text and
              "exit /b 1" in install_text)
        uninstall_text = check_batch("uninstall.cmd",
                                     entries["uninstall.cmd"])
        check("uninstall.cmd contract",
              "rmdir /s /q" in uninstall_text and
              "anlangc.exe" in uninstall_text and
              "exit /b 1" in uninstall_text)
        smoke_text = check_batch("smoke.cmd", entries["smoke.cmd"])
        for needle in ("anlangc.exe", "--version", "examples\\hello\\hello.anl",
                       "examples\\stdlib\\demo.anl",
                       "tests\\win_suite\\containers.anl",
                       "AnLangCode smoke ok"):
            check(f"smoke.cmd references {needle}", needle in smoke_text)
        ok("batch template contract")
        print(f"ok: manifest + zip invariants ({len(names)} entries, "
              f"{len(inner['files'])} hashed files)")

        # --- 4. Extracted layout runs on host interpreter --------------
        extracted = tmp / "extracted"
        extracted.mkdir()
        with zipfile.ZipFile(zip_a) as zf:
            zf.extractall(extracted)
        for e in inner["files"]:
            p = extracted / e["path"]
            if not p.is_file() or p.stat().st_size != e["size"] or \
                    sha256(p.read_bytes()) != e["sha256"]:
                fail(f"extracted file mismatch: {e['path']}")
        ok("extracted files match manifest hashes")
        r = expect_ok([ANLANG, "check",
                       extracted / "examples" / "hello" / "hello.anl"],
                      "extracted hello check")
        check("extracted hello check marker",
              b"check ok: example.hello" in r.stdout)
        r = expect_ok([ANLANG, "run",
                       extracted / "examples" / "hello" / "hello.anl"],
                      "extracted hello interpreter")
        check("extracted hello output",
              b"Hello, World!\n" in r.stdout and r.returncode == 0)
        r = expect_ok([ANLANG, "run",
                       extracted / "examples" / "stdlib" / "demo.anl"],
                      "extracted stdlib demo interpreter")
        repo_demo = expect_ok(
            [ANLANG, "run", ROOT / "examples" / "stdlib" / "demo.anl"],
            "repository stdlib demo interpreter")
        check("extracted stdlib demo output matches repository run",
              b"stdlib demo\n" in r.stdout and
              r.stdout == repo_demo.stdout)
        r = expect_ok([ANLANG, "run",
                       extracted / "tests" / "win_suite" / "containers.anl"],
                      "extracted win_suite containers interpreter")
        got = r.stdout
        if got.endswith(b"0\n"):
            got = got[:-2]
        want = (ROOT / "tests" / "win_suite" / "containers.expected").read_bytes()
        check("extracted containers matches golden", got == want,
              got[:300], want[:300])
        ok("extracted host hello + stdlib smoke")
        print("ok: extracted layout host interpreter hello/stdlib smoke")

        # --- 5. Negative CLI and invalid input boundaries --------------
        expect_fail([sys.executable, PACKAGE_PY], "missing subcommand",
                    rc=2)
        expect_fail([sys.executable, PACKAGE_PY, "bogus"],
                    "unknown subcommand", rc=2)
        expect_fail([sys.executable, PACKAGE_PY, "build", "--out"],
                    "build missing --out value", rc=2)
        expect_fail([sys.executable, PACKAGE_PY, "verify"],
                    "verify missing --zip", rc=2)
        expect_fail([PACKAGE_SH, "bogus"], "shell unknown command",
                    "unknown command")
        expect_fail([PACKAGE_SH, "verify"], "shell verify missing --zip",
                    rc=2)
        expect_fail([PACKAGE_SH, "--out"], "shell missing --out value",
                    "--out requires")
        expect_fail([PACKAGE_SH, "--jobs", "0"], "shell jobs zero",
                    "positive integer")
        expect_fail([PACKAGE_SH, "--jobs", "x"], "shell jobs non-numeric",
                    "positive integer")
        expect_fail([PACKAGE_SH, "--bogus"], "shell unknown option",
                    "unknown argument")
        expect_fail([sys.executable, PACKAGE_PY, "build", "--out",
                     tmp / "bad-exe", "--anlangc", ANLANG,
                     "--runtime", WIN_RUNTIME],
                    "non-PE compiler rejected", "not a PE executable", rc=1)
        expect_fail([sys.executable, PACKAGE_PY, "build", "--out",
                     tmp / "bad-rt", "--anlangc", WIN_ANLANGC,
                     "--runtime", ROOT / "README.md"],
                    "non-ar runtime rejected", "not an ar archive", rc=1)
        empty = tmp / "empty.a"
        empty.write_bytes(b"")
        expect_fail([sys.executable, PACKAGE_PY, "build", "--out",
                     tmp / "empty-rt", "--anlangc", WIN_ANLANGC,
                     "--runtime", empty],
                    "empty runtime rejected", "not an ar archive", rc=1)
        trunc = tmp / "trunc.a"
        trunc.write_bytes(b"!<arch>\n")
        expect_fail([sys.executable, PACKAGE_PY, "build", "--out",
                     tmp / "trunc-rt", "--anlangc", WIN_ANLANGC,
                     "--runtime", trunc],
                    "truncated runtime rejected", "empty ar archive", rc=1)
        expect_fail([sys.executable, PACKAGE_PY, "build", "--out",
                     tmp / "bad-ver", "--anlangc", WIN_ANLANGC,
                     "--runtime", WIN_RUNTIME, "--version", "9.9.9"],
                    "version mismatch rejected", "version mismatch", rc=1)
        expect_fail([sys.executable, PACKAGE_PY, "build", "--out",
                     tmp / "no-exe", "--anlangc", tmp / "missing.exe",
                     "--runtime", WIN_RUNTIME],
                    "missing compiler rejected", "compiler executable missing",
                    rc=1)
        expect_fail([sys.executable, PACKAGE_PY, "build", "--out",
                     tmp / "no-rt", "--anlangc", WIN_ANLANGC,
                     "--runtime", tmp / "missing.a"],
                    "missing runtime rejected", "runtime archive missing",
                    rc=1)
        out_file = tmp / "out-is-file"
        out_file.write_text("x")
        expect_fail([sys.executable, PACKAGE_PY, "build", "--out", out_file,
                     "--anlangc", WIN_ANLANGC, "--runtime", WIN_RUNTIME],
                    "file as --out rejected", "cannot write package",
                    rc=1)
        expect_fail([PACKAGE_SH, "--skip-build", "--out", tmp / "shell-miss",
                     "--anlangc", tmp / "missing.exe",
                     "--runtime", WIN_RUNTIME],
                    "shell missing compiler rejected",
                    "compiler executable missing")
        expect_fail([PACKAGE_SH, "--skip-build", "--out", tmp / "shell-miss-rt",
                     "--anlangc", WIN_ANLANGC,
                     "--runtime", tmp / "missing.a"],
                    "shell missing runtime rejected",
                    "runtime archive missing")
        expect_fail([sys.executable, PACKAGE_PY, "verify", "--zip", zip_a,
                     "--version", "9.9.9"],
                    "verify version mismatch", "!= expected", rc=1)
        print("ok: negative CLI + invalid PE/ar/version/out boundaries")

        # --- 6. Verify tamper detection -------------------------------
        def vfail(zpath, label, needle=None, mpath=None, spath=None):
            args = [sys.executable, PACKAGE_PY, "verify", "--zip", zpath]
            if mpath:
                args += ["--manifest", mpath]
            if spath:
                args += ["--sha256", spath]
            return expect_fail(args, label, needle, rc=1)

        vfail(tmp / "missing.zip", "verify missing zip", "package zip missing")
        # Missing manifest and missing sha sidecar.
        no_man = out_a / f"{stem}.manifest.json"
        saved_man = no_man.read_bytes()
        no_man.unlink()
        vfail(zip_a, "verify missing manifest", "manifest missing")
        no_man.write_bytes(saved_man)
        no_sha = out_a / f"{stem}.zip.sha256"
        saved_sha = no_sha.read_bytes()
        no_sha.unlink()
        vfail(zip_a, "verify missing sha256 sidecar", "sha256 file missing")
        no_sha.write_bytes(saved_sha)
        # Tampered zip bytes: keep names consistent so the zip parser is
        # reached, then fail on the corrupt archive/member payload.
        badzip = tmp / "badzip"
        badzip.mkdir()
        tz = badzip / f"{stem}.zip"
        raw = bytearray(zb)
        raw[len(raw) // 2] ^= 0x01
        tz.write_bytes(bytes(raw))
        side = badzip / f"{stem}.zip.sha256"
        side.write_text(f"{sha256(bytes(raw))}  {stem}.zip\n")
        man_t = badzip / f"{stem}.manifest.json"
        ext_t = json.loads(ext_raw.decode())
        ext_t["archive"]["size"] = len(raw)
        ext_t["archive"]["sha256"] = sha256(bytes(raw))
        man_t.write_bytes(wp.canonical_json(ext_t))
        vfail(tz, "verify corrupt zip payload",
              "invalid zip archive", mpath=man_t, spath=side)
        # Sidecar format/value errors.
        bad_side = tmp / "bad.sha256"
        bad_side.write_text("0" * 64 + f"  {stem}.zip\n")
        vfail(zip_a, "verify wrong sha256 value", "sha256 mismatch",
              spath=bad_side)
        bad_side.write_text("NOTHEX  x\n")
        vfail(zip_a, "verify malformed sha256 sidecar", "format",
              spath=bad_side)
        bad_side.write_text(f"{sha256(zb)}  other.zip\n")
        vfail(zip_a, "verify wrong sha256 filename", "names",
              spath=bad_side)
        # External manifest tampering: wrong version / wrong archive / spacing.
        ext_bad = json.loads(ext_raw.decode())
        ext_bad["version"] = "9.9.9"
        man_bad = tmp / "badver.manifest.json"
        man_bad.write_bytes(wp.canonical_json(ext_bad))
        vfail(zip_a, "verify manifest version mismatch",
              "does not match external manifest", mpath=man_bad)
        ext_bad2 = json.loads(ext_raw.decode())
        ext_bad2["archive"]["sha256"] = "0" * 64
        man_bad2 = tmp / "badarch.manifest.json"
        man_bad2.write_bytes(wp.canonical_json(ext_bad2))
        vfail(zip_a, "verify manifest archive mismatch",
              "archive metadata mismatch", mpath=man_bad2)
        man_noncanon = tmp / "noncanon.manifest.json"
        man_noncanon.write_text(json.dumps(ext, indent=2) + "\n")
        vfail(zip_a, "verify non-canonical manifest",
              "not canonical JSON", mpath=man_noncanon)
        man_mal = tmp / "mal.manifest.json"
        man_mal.write_text("{broken\n")
        vfail(zip_a, "verify malformed manifest", "not valid JSON",
              mpath=man_mal)
        # Deep tamper: change README member while keeping external manifest
        # and sidecar consistent with the new archive.
        negdir = tmp / "neg"
        negdir.mkdir()
        orig_entries = extract_entries(zip_a)
        inner_obj = json.loads(orig_entries["manifest.json"].decode())
        tam_e = dict(orig_entries)
        tam_e["README.md"] = tam_e["README.md"] + b"\nTAMPERED\n"
        zpath, mpath = write_variant(wp, negdir, tam_e, inner_obj)
        vfail(zpath, "verify tampered member hash", "member hash/size mismatch",
              mpath=mpath)
        # Extra member.
        extra_e = dict(orig_entries)
        extra_e["extra.txt"] = b"extra\n"
        zpath, mpath = write_variant(wp, negdir, extra_e, inner_obj)
        vfail(zpath, "verify unexpected extra member",
              "zip entries mismatch manifest", mpath=mpath)
        # Missing member.
        miss_e = dict(orig_entries)
        miss_e.pop("README.zh-CN.md")
        zpath, mpath = write_variant(wp, negdir, miss_e, inner_obj)
        vfail(zpath, "verify missing member", "zip entries mismatch manifest",
              mpath=mpath)
        # Path traversal member.
        trav_e = dict(orig_entries)
        trav_e["../escape.txt"] = b"escape\n"
        zpath, mpath = write_variant(wp, negdir, trav_e, inner_obj)
        vfail(zpath, "verify path traversal member", "unsafe",
              mpath=mpath)
        # Manifest missing required file but otherwise consistent.
        bad_inner = json.loads(orig_entries["manifest.json"].decode())
        bad_inner["files"] = [e for e in bad_inner["files"]
                              if e["path"] != "LICENSE"]
        bad_e = dict(orig_entries)
        bad_e.pop("LICENSE")
        zpath, mpath = write_variant(wp, negdir, bad_e, bad_inner)
        vfail(zpath, "verify manifest missing required file",
              "manifest missing required file", mpath=mpath)
        # VERSION version inconsistency.
        ver_e = dict(orig_entries)
        ver_e["VERSION"] = b"9.9.9\n"
        bad_inner2 = json.loads(orig_entries["manifest.json"].decode())
        for e in bad_inner2["files"]:
            if e["path"] == "VERSION":
                e["size"] = len(ver_e["VERSION"])
                e["sha256"] = sha256(ver_e["VERSION"])
        zpath, mpath = write_variant(wp, negdir, ver_e, bad_inner2)
        vfail(zpath, "verify VERSION mismatch",
              "VERSION file does not match", mpath=mpath)
        # Stdlib module_count mismatch in manifest.
        bad_inner3 = json.loads(orig_entries["manifest.json"].decode())
        bad_inner3["stdlib"]["module_count"] = 1
        zpath, mpath = write_variant(wp, negdir, orig_entries, bad_inner3)
        vfail(zpath, "verify stdlib module_count mismatch",
              "stdlib metadata mismatch", mpath=mpath)
        print("ok: verify tamper detection (sidecar/manifest/member/traversal)")

    print(f"ok: {CHECK_COUNT} packaging checks")
    print("win packaging smoke ok")


if __name__ == "__main__":
    main()
