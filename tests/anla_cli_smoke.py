#!/usr/bin/env python3
"""Smoke tests for the deterministic .anla archive CLI.

Covers `anlangc anla create/list/extract`, fixed member order/timestamps,
checksums, byte-identical repeat packaging, archive consumption via
`foo.anh` + `libfoo.anla`, JSON output, stable exit codes, negative cases
(tampered/truncated/version mismatch/path traversal/missing manifest/
mismatched interface) and ASan/LSan runs with the sanitized compiler build."""
import hashlib
import json
import os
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
    raise SystemExit("sanitized anlangc missing; run make anla-cli-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

SAN_ENV = dict(os.environ)
SAN_ENV["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1:abort_on_error=1"
SAN_ENV["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
SAN_ENV.pop("LD_PRELOAD", None)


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


def ok(args, label, cwd=None, exe=ANLANG, env=None, stdout_contains=b""):
    p = run(args, cwd=cwd, exe=exe, env=env)
    if p.returncode != 0:
        fail(f"{label}: expected success", p)
    if stdout_contains and stdout_contains not in p.stdout:
        fail(f"{label}: missing stdout {stdout_contains!r}", p)
    return p


def bad(args, label, needles=(), cwd=None, exe=ANLANG, env=None, expect_rc=3):
    p = run(args, cwd=cwd, exe=exe, env=env)
    if p.returncode != expect_rc:
        fail(f"{label}: expected exit {expect_rc}", p)
    err = p.stderr.decode("utf-8", "replace")
    if not p.stderr:
        fail(f"{label}: expected stderr diagnostics", p)
    for needle in needles:
        if needle not in err:
            fail(f"{label}: missing stderr {needle!r}", p)
    return p


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


def assert_no_sanitizer(proc, label):
    err = proc.stderr.decode("utf-8", "replace")
    for needle in ("AddressSanitizer", "LeakSanitizer", "UndefinedBehaviorSanitizer",
                   "runtime error:"):
        if needle in err:
            fail(f"{label}: sanitizer diagnostic reported", proc)


def parse_ar(data, strict_headers=True):
    if not data.startswith(b"!<arch>\n"):
        fail("ar magic missing", extra=data[:16].hex())
    pos = 8
    members = []
    while pos < len(data):
        if len(data) - pos < 60:
            fail("truncated ar member header in fixture", extra=str(pos))
        hdr = data[pos:pos + 60]
        if hdr[58:60] != b"`\n":
            fail("invalid ar header terminator", extra=hdr.hex())
        raw_name = hdr[0:16].decode("ascii")
        name = raw_name.rstrip(" ")
        if name.endswith("/"):
            name = name[:-1]
        mtime = hdr[16:28].decode("ascii").strip()
        uid = hdr[28:34].decode("ascii").strip()
        gid = hdr[34:40].decode("ascii").strip()
        mode = hdr[40:48].decode("ascii").strip()
        size = int(hdr[48:58].decode("ascii").strip())
        body_start = pos + 60
        body = data[body_start:body_start + size]
        if len(body) != size:
            fail("truncated ar body in fixture")
        pad = data[body_start + size:body_start + size + (size & 1)]
        if size & 1:
            if pad != b"\n":
                fail("invalid ar padding newline", extra=repr(pad))
        if strict_headers:
            if (mtime, uid, gid, mode) != ("0", "0", "0", "100644"):
                fail("non-deterministic ar header fields",
                     extra=f"{name}: {mtime}/{uid}/{gid}/{mode}")
        members.append({
            "name": name,
            "raw_name": raw_name,
            "body": body,
            "size": size,
            "header": hdr,
        })
        pos = body_start + size + (size & 1)
    return members


def build_ar(entries, raw_names=False):
    out = bytearray(b"!<arch>\n")
    for entry in entries:
        if raw_names:
            name, body = entry[0], entry[1]
            if isinstance(name, bytes):
                raw = name
            else:
                raw = name.encode("ascii")
        else:
            name, body = entry
            raw = (name + "/").encode("ascii")
        if len(raw) > 16:
            fail("test ar member name too long", extra=repr(raw))
        hdr = bytearray(b" " * 60)
        hdr[0:len(raw)] = raw
        hdr[16:17] = b"0"
        hdr[28:29] = b"0"
        hdr[34:35] = b"0"
        hdr[40:46] = b"100644"
        sized = str(len(body)).encode("ascii")
        hdr[48:48 + len(sized)] = sized
        hdr[58:60] = b"`\n"
        out += hdr
        out += body
        if len(body) & 1:
            out += b"\n"
    return bytes(out)


def json_run(args, label, cwd=None, exe=ANLANG, env=None):
    p = ok(args, label, cwd=cwd, exe=exe, env=env)
    try:
        return json.loads(p.stdout.decode("utf-8")), p
    except Exception as exc:
        fail(f"{label}: invalid JSON ({exc})", p)


LIB_SRC = '''(anl 1
  (module demo.foo)
  (type struct pair
    (field a u32)
    (field b u32))
  (fn double
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x x)))
  (fn make_pair
    (params (a u32) (b u32))
    (ret pair)
    (effects)
    (return (make pair (field a a) (field b b)))))
'''

OTHER_SRC = '''(anl 1
  (module demo.bar)
  (fn triple
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x (add x x)))))
'''

APP_SRC = '''(anl 1
  (module demo.app)
  (import "foo.anh" (only double))
  (fn main
    (params)
    (ret u32)
    (effects io)
    (println (call double (const u32 21)))
    (return (const u32 0))))
'''


def main():
    tmp = Path(tempfile.mkdtemp(prefix="anla-cli-"))
    try:
        foo_src = tmp / "foo.anl"
        foo_src.write_text(LIB_SRC)
        other_src = tmp / "bar.anl"
        other_src.write_text(OTHER_SRC)
        anlo = tmp / "foo.anlo"
        anh = tmp / "foo.anh"
        ok(["anlo", foo_src, "-o", anlo, "--anh", anh], "build foo.anlo")
        bar_anh = tmp / "bar.anh"
        ok(["anlo", other_src, "-o", tmp / "bar.anlo", "--anh", bar_anh],
           "build bar.anlo")

        # Positive: default output name, fixed order/timestamps/checksums.
        p = ok(["anla", "create", "foo.anlo", "--anh", "foo.anh"],
               "anla create default output", cwd=tmp,
               stdout_contains=b"anla create ok: libfoo.anla")
        archive = tmp / "libfoo.anla"
        if not archive.is_file():
            fail("default libfoo.anla was not created", p)
        members = parse_ar(archive.read_bytes())
        if [m["name"] for m in members] != ["module.anlo", "module.anh",
                                            "anla.manifest"]:
            fail("unexpected archive member order",
                 extra=str([m["name"] for m in members]))
        if members[0]["body"] != anlo.read_bytes():
            fail("module.anlo member bytes differ from input")
        if members[1]["body"] != anh.read_bytes():
            fail("module.anh member bytes differ from input")
        manifest = members[0 + 2]["body"].decode("utf-8")
        expected_manifest_lines = [
            "anla-manifest 1",
            "format=1",
            "module=demo.foo",
            "abi=1",
            "layout=1",
            "target=x86_64-pc-linux-gnu",
            "compiler=0.1.0",
            "entry=module.anlo size=%d sha256=%s" % (
                anlo.stat().st_size, sha256_file(anlo)),
            "entry=module.anh size=%d sha256=%s" % (
                anh.stat().st_size, sha256_file(anh)),
        ]
        for needle in expected_manifest_lines:
            if needle not in manifest:
                fail(f"manifest missing expected line {needle!r}",
                     extra=manifest)
        if not manifest.endswith("\n"):
            fail("manifest missing trailing newline")

        # Deterministic repeat packaging (same bytes, different output path).
        second = tmp / "second.anla"
        created, p = json_run(
            ["anla", "create", "foo.anlo", "--anh", "foo.anh",
             "-o", "second.anla", "--json"],
            "anla create json", cwd=tmp)
        if created.get("command") != "create" or created.get("format") != 1:
            fail("create JSON header mismatch", p)
        if created.get("module") != "demo.foo":
            fail("create JSON module mismatch", p)
        if [e["name"] for e in created.get("entries", [])] != [
                "module.anlo", "module.anh", "anla.manifest"]:
            fail("create JSON entries mismatch", p)
        if sha256_file(archive) != sha256_file(second):
            fail("two .anla packages are not byte-identical")
        if created.get("archive_sha256") != sha256_file(archive):
            fail("create JSON archive_sha256 mismatch", p)
        for e in created["entries"]:
            if e["sha256"] not in manifest and e["name"] != "anla.manifest":
                fail(f"entry hash missing from manifest: {e}", p)

        # Positive: list text and JSON.
        p = ok(["anla", "list", "libfoo.anla"], "anla list text", cwd=tmp,
               stdout_contains=b"module=demo.foo")
        for needle in (b"entry module.anlo size=", b"entry module.anh size=",
                       b"entry anla.manifest size=",
                       f"archive-sha256={sha256_file(archive)}".encode()):
            if needle not in p.stdout:
                fail(f"list text missing {needle!r}", p)
        listed, p = json_run(["anla", "list", "libfoo.anla", "--json"],
                             "anla list json", cwd=tmp)
        if listed.get("command") != "list" or listed.get("module") != "demo.foo":
            fail("list JSON metadata mismatch", p)
        if listed.get("archive_sha256") != sha256_file(archive):
            fail("list JSON archive sha mismatch", p)
        listed_by_name = {e["name"]: e for e in listed.get("entries", [])}
        for m in members:
            entry = listed_by_name.get(m["name"])
            if entry is None:
                fail(f"list JSON missing entry {m['name']}", p)
            if entry["size"] != m["size"] or \
                    entry["sha256"] != sha256_bytes(m["body"]):
                fail(f"list JSON entry mismatch for {m['name']}", p)

        # Positive: extract JSON, files match archive members.
        out_dir = tmp / "extracted"
        extracted, p = json_run(
            ["anla", "extract", "libfoo.anla", "-o", "extracted", "--json"],
            "anla extract json", cwd=tmp)
        if extracted.get("command") != "extract" or \
                extracted.get("output") != "extracted":
            fail("extract JSON header mismatch", p)
        for m in members:
            path = out_dir / m["name"]
            if not path.is_file():
                fail(f"extracted file missing: {path}", p)
            if path.read_bytes() != m["body"]:
                fail(f"extracted file differs: {m['name']}", p)
        # Re-extracting over regular files is allowed and deterministic.
        ok(["anla", "extract", "libfoo.anla", "-o", "extracted"],
           "anla extract text overwrite", cwd=tmp,
           stdout_contains=b"anla extract ok: extracted")

        # Positive: consume the archive via foo.anh + libfoo.anla only.
        consume = tmp / "consume"
        consume.mkdir()
        shutil.copyfile(anh, consume / "foo.anh")
        shutil.copyfile(archive, consume / "libfoo.anla")
        (consume / "app.anl").write_text(APP_SRC)
        ok(["check", "app.anl"], "archive consumer check", cwd=consume)
        app_bin = consume / "app"
        ok(["build", "app.anl", "-o", "app"], "archive consumer build",
           cwd=consume)
        p = subprocess.run([str(app_bin)], cwd=str(consume),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if p.returncode != 0 or p.stdout != b"42\n" or p.stderr:
            fail("archive consumer run output mismatch", p)
        asan_app_env = dict(os.environ)
        if LIBASAN:
            asan_app_env["LD_PRELOAD"] = LIBASAN
            asan_app_env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1"
        p = subprocess.run([str(app_bin)], cwd="/", env=asan_app_env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if p.returncode != 0 or p.stdout != b"42\n":
            fail("archive consumer ASan/LSan run failed", p)
        assert_no_sanitizer(p, "archive consumer ASan/LSan")

        # Negative: tampered member checksum (both CLI and build consumer).
        original = archive.read_bytes()
        first_body = 8 + 60
        tampered_bytes = bytearray(original)
        tampered_bytes[first_body + 16] ^= 0xFF
        tampered = tmp / "tampered.anla"
        tampered.write_bytes(bytes(tampered_bytes))
        bad(["anla", "list", "tampered.anla"], "tampered list",
            ["checksum mismatch"], cwd=tmp)
        missing_out = tmp / "tamper-out"
        bad(["anla", "extract", "tampered.anla", "-o", "tamper-out"],
            "tampered extract", ["checksum mismatch"], cwd=tmp)
        if missing_out.exists():
            fail("tampered archive extract created an output directory")
        c2 = tmp / "consume_bad"
        c2.mkdir()
        shutil.copyfile(anh, c2 / "foo.anh")
        shutil.copyfile(tampered, c2 / "libfoo.anla")
        (c2 / "app.anl").write_text(APP_SRC)
        p = run(["build", "app.anl", "-o", "app"], cwd=c2)
        if p.returncode == 0 or b"checksum mismatch" not in p.stderr:
            fail("consumer build accepted tampered archive", p)

        # Negative: truncation at body and header boundaries.
        trunc_body = tmp / "truncated.anla"
        trunc_body.write_bytes(original[:-10])
        bad(["anla", "list", "truncated.anla"], "truncated body list",
            ["truncated"], cwd=tmp)
        bad(["anla", "extract", "truncated.anla", "-o", "trunc-out"],
            "truncated body extract", ["truncated"], cwd=tmp)
        trunc_header = tmp / "truncated_header.anla"
        trunc_header.write_bytes(original[:8 + 20])
        bad(["anla", "list", "truncated_header.anla"], "truncated header",
            ["truncated ar member header"], cwd=tmp)

        # Negative: manifest/format version mismatches and ABI mismatch.
        def mutate_manifest(old_bytes, new_bytes):
            payload = [(m["name"], m["body"]) for m in members]
            mf = members[2]["body"]
            if old_bytes not in mf:
                fail("cannot locate manifest field in fixture",
                     extra=mf.decode("utf-8", "replace"))
            changed = mf.replace(old_bytes, new_bytes, 1)
            return build_ar(payload[:2] + [("anla.manifest", changed)])

        version_bad = tmp / "version_bad.anla"
        version_bad.write_bytes(mutate_manifest(b"anla-manifest 1",
                                                b"anla-manifest 2"))
        bad(["anla", "list", "version_bad.anla"], "manifest version mismatch",
            ["unsupported anla manifest version"], cwd=tmp)
        bad(["anla", "extract", "version_bad.anla", "-o", "ver-out"],
            "manifest version mismatch extract",
            ["unsupported anla manifest version"], cwd=tmp)
        format_bad = tmp / "format_bad.anla"
        format_bad.write_bytes(mutate_manifest(b"\nformat=1\n",
                                               b"\nformat=2\n"))
        bad(["anla", "list", "format_bad.anla"], "format version mismatch",
            ["unsupported anla archive format version"], cwd=tmp)
        abi_bad = tmp / "abi_bad.anla"
        abi_bad.write_bytes(mutate_manifest(b"\nabi=1\n", b"\nabi=2\n"))
        bad(["anla", "list", "abi_bad.anla"], "manifest ABI mismatch",
            ["ABI"], cwd=tmp)

        # Negative: path traversal / absolute member names.
        trav = tmp / "traversal.anla"
        trav.write_bytes(build_ar([("../evil", b"owned")], raw_names=True))
        bad(["anla", "list", "traversal.anla"], "traversal list",
            ["unsafe archive member path"], cwd=tmp)
        trav_out = tmp / "trav-out"
        bad(["anla", "extract", "traversal.anla", "-o", "trav-out"],
            "traversal extract", ["unsafe archive member path"], cwd=tmp)
        if trav_out.exists() or (tmp / "evil").exists():
            fail("path traversal archive wrote outside target")
        abs_arch = tmp / "absolute.anla"
        abs_arch.write_bytes(build_ar([("/tmp/evil", b"owned")],
                                      raw_names=True))
        bad(["anla", "list", "absolute.anla"], "absolute path list",
            ["unsafe archive member path"], cwd=tmp)

        # Negative: missing manifest, missing member, out of order, extra.
        no_manifest = tmp / "no_manifest.anla"
        no_manifest.write_bytes(build_ar(
            [("module.anlo", members[0]["body"]),
             ("module.anh", members[1]["body"])]))
        bad(["anla", "list", "no_manifest.anla"], "missing manifest list",
            ["missing manifest"], cwd=tmp)
        bad(["anla", "extract", "no_manifest.anla", "-o", "noman-out"],
            "missing manifest extract", ["missing manifest"], cwd=tmp)
        no_anh = tmp / "no_anh.anla"
        no_anh.write_bytes(build_ar([("module.anlo", members[0]["body"])]))
        bad(["anla", "list", "no_anh.anla"], "missing anh list",
            ["missing member module.anh"], cwd=tmp)
        out_of_order = tmp / "out_of_order.anla"
        out_of_order.write_bytes(build_ar(
            [("module.anh", members[1]["body"]),
             ("module.anlo", members[0]["body"]),
             ("anla.manifest", members[2]["body"])]))
        bad(["anla", "list", "out_of_order.anla"], "out of order list",
            ["out of order"], cwd=tmp)
        extra = tmp / "extra.anla"
        extra.write_bytes(build_ar(
            [("module.anlo", members[0]["body"]),
             ("module.anh", members[1]["body"]),
             ("anla.manifest", members[2]["body"]),
             ("extra.bin", b"x")]))
        bad(["anla", "list", "extra.anla"], "unexpected member list",
            ["unexpected archive member"], cwd=tmp)
        empty = tmp / "empty.anla"
        empty.write_bytes(b"")
        bad(["anla", "list", "empty.anla"], "empty archive list",
            ["not an ar archive"], cwd=tmp)
        garbage = tmp / "garbage.anla"
        garbage.write_bytes(b"not an archive")
        bad(["anla", "list", "garbage.anla"], "garbage archive list",
            ["not an ar archive"], cwd=tmp)

        # Negative: create validation, I/O and usage exit codes.
        bad(["anla", "create", "foo.anlo", "--anh", "bar.anh",
             "-o", "mismatch.anla"], "create mismatched interface",
            ["mismatch"], cwd=tmp)
        if (tmp / "mismatch.anla").exists():
            fail("failed create wrote an output archive")
        bad(["anla", "create", "missing.anlo", "--anh", "foo.anh",
             "-o", "missing.anla"], "create missing input",
            ["cannot read"], cwd=tmp, expect_rc=4)
        bad(["anla", "create", "foo.anlo", "--anh", "missing.anh",
             "-o", "missing.anla"], "create missing header",
            ["cannot read"], cwd=tmp, expect_rc=4)
        bad(["anla", "list", "does-not-exist.anla"], "list missing archive",
            ["cannot read"], cwd=tmp, expect_rc=4)
        bad(["anla"], "anla missing subcommand", ["usage"], cwd=tmp,
            expect_rc=2)
        bad(["anla", "create"], "create missing args", ["requires input"],
            cwd=tmp, expect_rc=2)
        bad(["anla", "create", "foo.anlo"], "create missing --anh",
            ["requires --anh"], cwd=tmp, expect_rc=2)
        bad(["anla", "list"], "list missing archive", ["requires an archive"],
            cwd=tmp, expect_rc=2)
        bad(["anla", "list", "libfoo.anla", "--bogus"],
            "list unknown option", ["unknown anla list option"], cwd=tmp,
            expect_rc=2)
        bad(["anla", "extract", "libfoo.anla", "-o"],
            "extract missing -o value", ["requires a directory"], cwd=tmp,
            expect_rc=2)
        bad(["anla", "frobnicate"], "unknown subcommand",
            ["unknown anla subcommand"], cwd=tmp, expect_rc=2)

        # ASan/LSan on the sanitized compiler binary.
        san_archive = tmp / "asan.anla"
        p = ok(["anla", "create", "foo.anlo", "--anh", "foo.anh",
                "-o", "asan.anla", "--json"], "ASan create", cwd=tmp,
               exe=ANLANG_SAN, env=SAN_ENV)
        assert_no_sanitizer(p, "ASan create")
        if sha256_file(san_archive) != sha256_file(archive):
            fail("ASan-built archive differs from release archive")
        san_list, p = json_run(["anla", "list", "asan.anla", "--json"],
                               "ASan list", cwd=tmp, exe=ANLANG_SAN,
                               env=SAN_ENV)
        assert_no_sanitizer(p, "ASan list")
        if san_list.get("archive_sha256") != sha256_file(archive):
            fail("ASan list archive hash mismatch", p)
        p = ok(["anla", "extract", "asan.anla", "-o", "asan-out"],
               "ASan extract", cwd=tmp, exe=ANLANG_SAN, env=SAN_ENV)
        assert_no_sanitizer(p, "ASan extract")
        for m in members:
            if (tmp / "asan-out" / m["name"]).read_bytes() != m["body"]:
                fail(f"ASan extract mismatch: {m['name']}")
        p = bad(["anla", "list", "tampered.anla"], "ASan tampered list",
                ["checksum mismatch"], cwd=tmp, exe=ANLANG_SAN, env=SAN_ENV)
        assert_no_sanitizer(p, "ASan tampered list")
        p = bad(["anla", "list", "truncated.anla"], "ASan truncated list",
                ["truncated"], cwd=tmp, exe=ANLANG_SAN, env=SAN_ENV)
        assert_no_sanitizer(p, "ASan truncated list")
        p = bad(["anla", "create", "foo.anlo", "--anh", "bar.anh",
                 "-o", "san-mismatch.anla"], "ASan mismatch create",
                ["mismatch"], cwd=tmp, exe=ANLANG_SAN, env=SAN_ENV)
        assert_no_sanitizer(p, "ASan mismatch create")

        print("anla CLI smoke ok")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
