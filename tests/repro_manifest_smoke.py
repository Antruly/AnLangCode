#!/usr/bin/env python3
"""Smoke tests for deterministic native build manifests.

Covers `anlangc build --repro-manifest <file>` and
`anlangc verify-repro-manifest <manifest.json>`:
  * release (-O2) and debug (-O0 -g) manifests for an imported source project;
  * identical artifact SHA-256 and identical non-path manifest fields across
    different output directories and different TMPDIR values;
  * compiler/clang identity, source expansion hashes, target triple/datalayout,
    mode flags and artifact size/SHA-256;
  * release artifacts contain no ELF debug sections;
  * verification failures for tampered artifacts, manifests (including
    recomputed digests), source/import files, missing/relocated paths;
  * boundary cases: CLI option errors, dry-run rejection, failed builds,
    unwritable manifest path, --artifact/--source overrides, shared/static
    build kinds, and docs/Makefile/CI wiring.
"""
import copy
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
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

CHECK_COUNT = 0


def fail(label, *details):
    print(f"FAIL: {label}")
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def ok(label):
    global CHECK_COUNT
    CHECK_COUNT += 1


def check(label, cond, *details):
    if not cond:
        fail(label, *details)
    ok(label)


def clean_env(tmpdir=None, extra=None):
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_CLANG",
                "ANLANG_MINGW_GCC", "ANLANG_RUNTIME_ARCHIVE",
                "ANLANG_RUNTIME_SHARED", "LD_PRELOAD"):
        env.pop(key, None)
    if tmpdir is not None:
        env["TMPDIR"] = str(tmpdir)
    if extra:
        env.update(extra)
    return env


def run(args, cwd=None, env=None, exe=ANLANG):
    return subprocess.run([str(exe)] + [str(a) for a in args],
                          cwd=str(cwd or ROOT), env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=120)


def ok_run(args, label, cwd=None, env=None, stdout_contains=b""):
    p = run(args, cwd=cwd, env=env)
    if p.returncode != 0:
        fail(f"{label}: expected success", p)
    if stdout_contains and stdout_contains not in p.stdout:
        fail(f"{label}: missing stdout {stdout_contains!r}", p)
    ok(label)
    return p


def bad_run(args, label, needles=(), cwd=None, env=None, expect_rc=None):
    p = run(args, cwd=cwd, env=env)
    if p.returncode == 0:
        fail(f"{label}: expected failure", p)
    if expect_rc is not None and p.returncode != expect_rc:
        fail(f"{label}: expected exit {expect_rc}, got {p.returncode}", p)
    err = p.stderr.decode("utf-8", "replace")
    if not p.stderr:
        fail(f"{label}: expected stderr diagnostics", p)
    for needle in needles:
        if needle not in err:
            fail(f"{label}: missing stderr {needle!r}", p)
    ok(label)
    return p


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


def load_manifest(path):
    raw = Path(path).read_bytes()
    try:
        obj = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        fail(f"manifest {path} is not valid JSON: {exc}", raw[:400])
    return obj, raw


def strip_paths(value):
    if isinstance(value, dict):
        return {k: strip_paths(v) for k, v in value.items() if k != "path"}
    if isinstance(value, list):
        return [strip_paths(v) for v in value]
    return value


def neutral_payload(obj):
    def neutral(v):
        if isinstance(v, dict):
            out = {}
            for k, val in v.items():
                if k == "manifest_sha256":
                    continue
                if k == "path" and isinstance(val, str):
                    out[k] = ""
                else:
                    out[k] = neutral(val)
            return out
        if isinstance(v, list):
            return [neutral(x) for x in v]
        return v
    payload = neutral(obj)
    return json.dumps(payload, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def set_digest(obj):
    obj.pop("manifest_sha256", None)
    digest = sha256_bytes(neutral_payload(obj))
    obj["manifest_sha256"] = digest
    return digest


def canonical_bytes(obj):
    return (json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
            + "\n").encode("utf-8")


def dump_canonical(path, obj):
    Path(path).write_bytes(canonical_bytes(obj))


def debug_sections(path):
    p = subprocess.run(["readelf", "-S", str(path)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        fail("readelf -S failed", p)
    names = []
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith("[") or (
                len(parts) >= 3 and parts[1].startswith(".")):
            for tok in parts[1:]:
                if tok.startswith(".") and (
                        tok.startswith(".debug") or
                        tok.startswith(".zdebug") or tok == ".gdb_index"):
                    names.append(tok)
    return names


DEP_SRC = """(anl 1
  (module repro.dep)
  (fn greeting
    (params)
    (ret i64)
    (effects)
    (return (const i64 41))))
"""

MAIN_SRC = """(anl 1
  (module repro.main)
  (import "dep.anl")
  (fn main
    (params)
    (ret u32)
    (effects io)
    (println (call repro.dep.greeting))
    (return (const u32 0))))
"""


def main():
    with tempfile.TemporaryDirectory(prefix="anl-repro-manifest-") as td_raw:
        tmp = Path(td_raw)
        proj = tmp / "proj"
        proj.mkdir()
        dep = proj / "dep.anl"
        main_src = proj / "main.anl"
        dep.write_text(DEP_SRC)
        main_src.write_text(MAIN_SRC)

        # Exit-code parity between interpreter and native for the fixture.
        ri = ok_run(["run", main_src], "interpreter fixture run",
                    env=clean_env())
        check("interpreter fixture output",
              ri.stdout == b"41\n0\n", ri.stdout, ri.stderr)

        # --- CLI option boundary cases ----------------------------------
        bad_run(["build", main_src, "-o", tmp / "x", "--repro-manifest"],
                "build --repro-manifest missing value",
                ["--repro-manifest requires"], expect_rc=2)
        bad_run(["build", main_src, "-o", tmp / "x", "--repro-manifest="],
                "build --repro-manifest empty value",
                ["--repro-manifest requires"], expect_rc=2)
        bad_run(["build", main_src, "-o", tmp / "x",
                 "--repro-manifest", tmp / "a.json",
                 "--repro-manifest", tmp / "b.json"],
                "build --repro-manifest duplicate",
                ["specified more than once"], expect_rc=2)
        bad_run(["build", main_src, "-o", tmp / "x", "--dry-run",
                 "--repro-manifest", tmp / "dry.json"],
                "build --repro-manifest with dry-run",
                ["--repro-manifest is not supported with --dry-run"],
                expect_rc=2)
        check("dry-run did not create manifest",
              not (tmp / "dry.json").exists())
        check("dry-run did not create artifact",
              not (tmp / "x").exists())

        # Failed builds leave no manifest behind.
        bad_src = tmp / "bad.anl"
        bad_src.write_text("(anl 1 (module repro.bad)\n (fn main (params")
        bad_manifest = tmp / "bad.json"
        p = run(["build", bad_src, "-o", tmp / "bad_bin",
                 "--repro-manifest", bad_manifest], env=clean_env())
        check("failed build returns nonzero and writes no manifest",
              p.returncode != 0 and not bad_manifest.exists(), p.stderr)

        # Unwritable manifest destination fails clearly.
        unwritable = tmp / "missing-dir" / "m.json"
        p = run(["build", main_src, "-o", tmp / "unwritable_bin",
                 "--repro-manifest", unwritable], env=clean_env())
        check("unwritable manifest path fails clearly",
              p.returncode == 1 and
              b"cannot write repro manifest" in p.stderr, p.stderr)

        # Verify CLI argument errors.
        bad_run(["verify-repro-manifest"], "verify missing manifest arg",
                ["requires a manifest file"], expect_rc=2)
        bad_run(["verify-repro-manifest", tmp / "nope.json"],
                "verify missing manifest file",
                ["repro manifest verification failed", "cannot read manifest"],
                expect_rc=1)
        bad_run(["verify-repro-manifest", tmp / "x.json", "--bogus"],
                "verify unknown option",
                ["unknown verify-repro-manifest option"], expect_rc=2)
        bad_run(["verify-repro-manifest", tmp / "x.json",
                 "--artifact", "a", "--artifact", "b"],
                "verify duplicate --artifact",
                ["--artifact specified more than once"], expect_rc=2)
        bad_run(["verify-repro-manifest", tmp / "x.json",
                 "--source", "a", "--source", "b"],
                "verify duplicate --source",
                ["--source specified more than once"], expect_rc=2)

        # --- reproducibility across output dirs and TMPDIR ---------------
        tmp_a = tmp / "tmpdir-a"
        tmp_b = tmp / "tmpdir-b"
        tmp_a.mkdir()
        tmp_b.mkdir()
        out_a = tmp / "out-a"
        out_b = tmp / "out-b"
        out_a.mkdir()
        out_b.mkdir()

        rel_manifest = out_a / "rel.json"
        rel_manifest_b = out_b / "rel.json"
        dbg_manifest = out_a / "dbg.json"
        dbg_manifest_b = out_b / "dbg.json"
        rel_exe = out_a / "app"
        rel_exe_b = out_b / "app"
        dbg_exe = out_a / "app-debug"
        dbg_exe_b = out_b / "app-debug"

        ok_run(["build", main_src, "-o", rel_exe, "--force",
                "--repro-manifest", rel_manifest],
               "release build A manifest",
               env=clean_env(tmp_a))
        # Alternate option form and option-before-input ordering.
        ok_run(["build", "--repro-manifest=" + str(rel_manifest_b),
                main_src, "-o", rel_exe_b, "--force", "-O2"],
               "release build B manifest",
               env=clean_env(tmp_b))
        ok_run(["build", main_src, "-o", dbg_exe, "--debug", "--force",
                "--repro-manifest", dbg_manifest],
               "debug build A manifest",
               env=clean_env(tmp_a))
        ok_run(["build", main_src, "-o", dbg_exe_b, "-g", "--force",
                "--repro-manifest", dbg_manifest_b],
               "debug build B manifest",
               env=clean_env(tmp_b))

        check("release artifacts identical across output dirs/TMPDIR",
              sha256_file(rel_exe) == sha256_file(rel_exe_b),
              sha256_file(rel_exe), sha256_file(rel_exe_b))
        check("debug artifacts identical across output dirs/TMPDIR",
              sha256_file(dbg_exe) == sha256_file(dbg_exe_b),
              sha256_file(dbg_exe), sha256_file(dbg_exe_b))
        check("debug and release artifacts differ",
              sha256_file(rel_exe) != sha256_file(dbg_exe))

        ra, ra_raw = load_manifest(rel_manifest)
        rb, rb_raw = load_manifest(rel_manifest_b)
        da, da_raw = load_manifest(dbg_manifest)
        db, db_raw = load_manifest(dbg_manifest_b)
        check("rel manifests non-path fields identical",
              strip_paths(ra) == strip_paths(rb))
        check("debug manifests non-path fields identical",
              strip_paths(da) == strip_paths(db))
        check("manifest_sha256 identical across output dirs",
              ra["manifest_sha256"] == rb["manifest_sha256"] and
              da["manifest_sha256"] == db["manifest_sha256"])
        check("release manifest canonical single-line JSON",
              ra_raw.endswith(b"}\n") and ra_raw.count(b"\n") == 1 and
              canonical_bytes(ra) == ra_raw)
        check("debug manifest canonical single-line JSON",
              canonical_bytes(da) == da_raw)
        check("manifest digest matches independent Python calculation",
              set_digest(copy.deepcopy(ra)) == ra["manifest_sha256"])
        check("manifest contains no TMPDIR paths",
              str(tmp_a).encode() not in ra_raw and
              str(tmp_b).encode() not in rel_manifest_b.read_bytes() and
              str(tmp_a).encode() not in da_raw and
              str(tmp_b).encode() not in db_raw)
        for raw in (ra_raw, rel_manifest_b.read_bytes(), da_raw,
                    db_raw):
            for needle in (b"anlangc-ir-", b"anlangc-anlo-",
                           b"anlangc-static-", b".anlangc-tmp-"):
                if needle in raw:
                    fail("temporary build path leaked into manifest", raw)

        # --- manifest field semantics -----------------------------------
        anlang_version = run(["--version"], env=clean_env()).stdout.decode().strip()
        anlang_version = anlang_version.split()[-1]
        compiler_sha = sha256_file(ANLANG)
        check("release manifest schema/compiler",
              ra["schema"] == "anlang.build-manifest/1" and
              ra["schema_version"] == 1 and
              ra["compiler"]["name"] == "anlangc" and
              ra["compiler"]["version"] == anlang_version and
              ra["compiler"]["sha256"] == compiler_sha)
        clang_path = Path(ra["toolchain"]["clang"]["path"])
        check("manifest clang path exists and sha256 matches",
              clang_path.is_file() and
              ra["toolchain"]["clang"]["sha256"] == sha256_file(clang_path))
        clang_ver = subprocess.run(
            [str(clang_path), "--version"], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=30)
        clang_first = clang_ver.stdout.decode("utf-8", "replace").splitlines()[0].strip()
        check("manifest clang version matches first line",
              clang_ver.returncode == 0 and
              ra["toolchain"]["clang"]["version"] == clang_first)
        check("manifest target triple/datalayout",
              ra["target"]["triple"] == "x86_64-pc-linux-gnu" and
              ra["target"]["datalayout"] ==
              "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-"
              "f80:128-n8:16:32:64-S128")
        check("release manifest mode flags",
              ra["mode"] == {"optimization": "O2", "debug": False,
                             "debug_info": False, "cpu": "baseline",
                             "kind": "exe"})
        check("debug manifest mode flags",
              da["mode"] == {"optimization": "O0", "debug": True,
                             "debug_info": True, "cpu": "baseline",
                             "kind": "exe"})
        check("manifest artifact path/size/sha256 matches file",
              Path(ra["artifact"]["path"]) == rel_exe.resolve() and
              ra["artifact"]["size"] == rel_exe.stat().st_size and
              ra["artifact"]["sha256"] == sha256_file(rel_exe))
        check("source hashes: entry and expanded differ for imported project",
              ra["source"]["entry_sha256"] == sha256_file(main_src) and
              ra["source"]["expanded_sha256"] != ra["source"]["entry_sha256"])
        files = ra["source"]["files"]
        check("source files list includes entry and imported dependency",
              [f["path"] for f in files] ==
              sorted([str(dep.resolve()), str(main_src.resolve())]) and
              all(sha256_file(f["path"]) == f["sha256"] for f in files))
        check("source file hashes present in debug manifest too",
              da["source"]["files"] == ra["source"]["files"] and
              da["source"]["entry_sha256"] == ra["source"]["entry_sha256"] and
              da["source"]["expanded_sha256"] == ra["source"]["expanded_sha256"])

        # Debug/release ELF debug-section declarations.
        rel_debug = debug_sections(rel_exe)
        dbg_debug = debug_sections(dbg_exe)
        check("release artifact contains no debug sections",
              not rel_debug, rel_debug)
        check("debug artifact contains .debug_info",
              ".debug_info" in dbg_debug and ".debug_line" in dbg_debug,
              dbg_debug)

        # Artifacts run identically and match interpreter output.
        for label, exe in (("release", rel_exe), ("debug", dbg_exe)):
            rp = subprocess.run([str(exe)], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=30)
            check(f"{label} artifact runs with expected output",
                  rp.returncode == 0 and rp.stdout == b"41\n" and not rp.stderr,
                  rp.returncode, rp.stdout, rp.stderr)

        # --- positive verification and relocations ----------------------
        ok_run(["verify-repro-manifest", rel_manifest],
               "verify release manifest",
               stdout_contains=f"sha256={ra['artifact']['sha256']}".encode())
        ok_run(["verify-repro-manifest", dbg_manifest],
               "verify debug manifest",
               stdout_contains=b"debug=true")

        copy_exe = tmp / "relocated-app"
        shutil.copyfile(rel_exe, copy_exe)
        ok_run(["verify-repro-manifest", rel_manifest,
                "--artifact", copy_exe],
               "verify with --artifact override")
        reloc_proj = tmp / "reloc-proj"
        shutil.copytree(proj, reloc_proj)
        ok_run(["verify-repro-manifest", rel_manifest,
                "--source", reloc_proj / "main.anl"],
               "verify with --source override")
        bad_run(["verify-repro-manifest", rel_manifest,
                 "--artifact", dbg_exe],
                "release manifest rejects debug artifact override",
                ["artifact size mismatch"])

        # --- artifact tampering -----------------------------------------
        tampered = tmp / "tampered-app"
        shutil.copyfile(rel_exe, tampered)
        with open(tampered, "ab") as f:
            f.write(b"\x00")
        bad_run(["verify-repro-manifest", rel_manifest,
                 "--artifact", tampered],
                "verify rejects appended artifact bytes",
                ["artifact size mismatch"])

        shutil.copyfile(rel_exe, tampered)
        data = bytearray(tampered.read_bytes())
        pos = next(i for i in range(len(data)) if data[i] != 0)
        data[pos] ^= 0xFF
        tampered.write_bytes(data)
        bad_run(["verify-repro-manifest", rel_manifest,
                 "--artifact", tampered],
                "verify rejects same-size artifact byte flip",
                ["artifact sha256 mismatch"])

        tampered.write_bytes(tampered.read_bytes()[:len(data) // 2])
        bad_run(["verify-repro-manifest", rel_manifest,
                 "--artifact", tampered],
                "verify rejects truncated artifact",
                ["artifact size mismatch"])
        bad_run(["verify-repro-manifest", rel_manifest,
                 "--artifact", tmp / "no-such-artifact"],
                "verify rejects missing artifact",
                ["cannot read artifact"])

        # --- source and import tampering --------------------------------
        mutated_proj = tmp / "mutated-proj"
        shutil.copytree(proj, mutated_proj)
        for target_name, label in (
                ("main.anl", "entry source tamper"),
                ("dep.anl", "imported source tamper")):
            target = mutated_proj / target_name
            original = target.read_bytes()
            try:
                target.write_bytes(original + b"\n; tampered\n")
                bad_run(["verify-repro-manifest", rel_manifest,
                         "--source", mutated_proj / "main.anl"],
                        f"verify rejects {label}",
                        ["source file hash set mismatch"])
            finally:
                target.write_bytes(original)
        moved = mutated_proj / "main.anl"
        original = moved.read_bytes()
        try:
            moved.unlink()
            bad_run(["verify-repro-manifest", rel_manifest,
                     "--source", moved],
                    "verify rejects missing source",
                    ["cannot read source"])
        finally:
            moved.write_bytes(original)

        # Relocated source tree with a modified import must fail as well.
        bad_src_copy = tmp / "reloc-bad"
        shutil.copytree(proj, bad_src_copy)
        with open(bad_src_copy / "dep.anl", "ab") as f:
            f.write(b"\n; changed\n")
        bad_run(["verify-repro-manifest", rel_manifest,
                 "--source", bad_src_copy / "main.anl"],
                "verify rejects changed relocated source tree",
                ["source file hash set mismatch"])

        # --- manifest tampering -----------------------------------------
        def write_tampered(name, obj, recompute=True):
            t = copy.deepcopy(obj)
            if recompute:
                set_digest(t)
            path = tmp / name
            dump_canonical(path, t)
            return path

        # Non-path field change without digest update.
        t = copy.deepcopy(ra)
        t["mode"]["cpu"] = "native"
        path = tmp / "tamper-digest.json"
        dump_canonical(path, t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects manifest field without digest update",
                ["manifest_sha256 digest mismatch"])

        # Schema errors and malformed JSON.
        t = copy.deepcopy(ra)
        t["schema_version"] = 2
        path = write_tampered("tamper-schema.json", t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects unsupported schema_version",
                ["unsupported manifest schema_version"])
        t = copy.deepcopy(ra)
        del t["target"]
        path = tmp / "tamper-missing.json"
        # Keep canonical rendering impossible/irrelevant: raw JSON missing field.
        path.write_text(json.dumps(t, separators=(",", ":")) + "\n")
        bad_run(["verify-repro-manifest", path],
                "verify rejects manifest missing field",
                ["missing field", "target"])
        t = copy.deepcopy(ra)
        t["extra"] = 1
        path = tmp / "tamper-extra.json"
        path.write_text(json.dumps(t, separators=(",", ":")) + "\n")
        bad_run(["verify-repro-manifest", path],
                "verify rejects manifest unknown field",
                ["fields, expected"])
        path = tmp / "tamper-pretty.json"
        path.write_text(json.dumps(ra, indent=2) + "\n")
        bad_run(["verify-repro-manifest", path],
                "verify rejects non-canonical manifest formatting",
                ["not in canonical form"])
        path = tmp / "tamper-malformed.json"
        path.write_text(ra_raw[:-5].decode("utf-8", "replace"))
        bad_run(["verify-repro-manifest", path],
                "verify rejects malformed JSON",
                ["malformed manifest JSON"])
        path = tmp / "tamper-truncated.json"
        path.write_bytes(ra_raw[:120])
        bad_run(["verify-repro-manifest", path],
                "verify rejects truncated manifest",
                ["malformed manifest JSON"])

        # Semantically invalid manifests with recomputed canonical digests.
        t = copy.deepcopy(ra)
        t["artifact"]["sha256"] = "0" * 64
        path = write_tampered("tamper-art-sha.json", t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects recomputed digest with wrong artifact sha",
                ["artifact sha256 mismatch"])

        t = copy.deepcopy(ra)
        t["compiler"]["sha256"] = "0" * 64
        path = write_tampered("tamper-compiler-sha.json", t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects recomputed digest with wrong compiler sha",
                ["compiler sha256 mismatch"])

        t = copy.deepcopy(ra)
        t["toolchain"]["clang"]["version"] = "fake clang version"
        path = write_tampered("tamper-clang-version.json", t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects recomputed digest with wrong clang version",
                ["clang version mismatch"])

        t = copy.deepcopy(ra)
        t["target"]["datalayout"] = "bogus-layout"
        path = write_tampered("tamper-target.json", t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects recomputed digest with bogus target layout",
                ["unsupported target triple/datalayout"])

        t = copy.deepcopy(ra)
        t["mode"] = {"optimization": "O0", "debug": True,
                     "debug_info": True, "cpu": "baseline", "kind": "exe"}
        path = write_tampered("tamper-release-debug-flag.json", t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects release artifact claiming debug_info=true",
                ["declares debug_info=true but artifact has no debug sections"])

        t = copy.deepcopy(da)
        t["mode"] = {"optimization": "O2", "debug": False,
                     "debug_info": False, "cpu": "baseline", "kind": "exe"}
        path = write_tampered("tamper-debug-false-flag.json", t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects debug artifact claiming debug_info=false",
                ["declares debug_info=false but artifact contains debug"])

        t = copy.deepcopy(ra)
        t["source"]["files"][0]["sha256"] = "0" * 64
        path = write_tampered("tamper-source-files.json", t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects recomputed digest with wrong source file hash",
                ["source file sha256 mismatch"])

        t = copy.deepcopy(ra)
        t["source"]["expanded_sha256"] = "0" * 64
        path = write_tampered("tamper-source-expanded.json", t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects recomputed digest with wrong expanded source hash",
                ["source expanded sha256 mismatch"])

        # Path-field tampering (path fields are excluded from the identity digest).
        t = copy.deepcopy(ra)
        t["artifact"]["path"] = str(tmp / "does-not-exist")
        path = tmp / "tamper-artifact-path.json"
        dump_canonical(path, t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects manifest artifact path tamper",
                ["cannot read artifact"])

        t = copy.deepcopy(ra)
        t["source"]["path"] = str(dep)
        path = tmp / "tamper-source-path.json"
        dump_canonical(path, t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects manifest source path tamper",
                ["source file count mismatch"])

        t = copy.deepcopy(ra)
        t["source"]["files"][1]["path"] = str(dep)
        path = tmp / "tamper-source-file-path.json"
        dump_canonical(path, t)
        bad_run(["verify-repro-manifest", path],
                "verify rejects manifest source file path tamper",
                ["source file path mismatch"])

        # --- shared and static build kinds ------------------------------
        hello = ROOT / "examples" / "hello" / "hello.anl"
        shared_a = tmp / "shared-a.json"
        shared_b = tmp / "shared-b.json"
        lib_a = out_a / "libhello.so"
        lib_b = out_b / "libhello.so"
        ok_run(["build", "--shared", hello, "-o", lib_a, "--force",
                "--repro-manifest", shared_a],
               "shared release build A manifest", env=clean_env(tmp_a))
        ok_run(["build", "--shared", hello, "-o", lib_b, "--force",
                "--repro-manifest", shared_b],
               "shared release build B manifest", env=clean_env(tmp_b))
        sa, _ = load_manifest(shared_a)
        sb, _ = load_manifest(shared_b)
        check("shared artifacts reproducible across dirs/TMPDIR",
              sha256_file(lib_a) == sha256_file(lib_b) and
              strip_paths(sa) == strip_paths(sb) and
              sa["mode"]["kind"] == "shared")
        ok_run(["verify-repro-manifest", shared_a],
               "verify shared manifest")

        static_a = tmp / "static-a.json"
        lib_anla = out_a / "libhello.anla"
        ok_run(["build", "--static", hello, "-o", lib_anla, "--force",
                "--repro-manifest", static_a],
               "static release build manifest", env=clean_env(tmp_a))
        st, _ = load_manifest(static_a)
        check("static manifest records kind=static",
              st["mode"]["kind"] == "static" and
              st["artifact"]["sha256"] == sha256_file(lib_anla))
        ok_run(["verify-repro-manifest", static_a],
               "verify static manifest")

        # --- docs / Makefile / CI wiring --------------------------------
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        ai_doc = (ROOT / "docs" / "AI_TOOLING.md").read_text(encoding="utf-8")
        ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8")
        sync_script = (ROOT / "scripts" / "check_sync.py").read_text(
            encoding="utf-8")
        repro_doc = ROOT / "docs" / "REPRODUCIBLE_BUILDS.md"
        compiler_doc = (ROOT / "docs" / "COMPILER.md").read_text(
            encoding="utf-8")
        check("Makefile defines repro-manifest-test",
              "repro-manifest-test:" in makefile and
              "tests/repro_manifest_smoke.py" in makefile)
        check("docs/AI_TOOLING.md records repro-manifest-test",
              "repro-manifest-test" in ai_doc and
              "tests/repro_manifest_smoke.py" in ai_doc)
        check("CI workflow runs make repro-manifest-test",
              "make repro-manifest-test" in ci)
        check("scripts/check_sync.py enforces repro manifest docs",
              "repro-manifest-test" in sync_script and
              "REPRODUCIBLE_BUILDS.md" in sync_script)
        check("docs/REPRODUCIBLE_BUILDS.md exists and COMPILER.md links it",
              repro_doc.is_file() and "REPRODUCIBLE_BUILDS.md" in compiler_doc)

    print(f"REPRO_MANIFEST_SMOKE_OK: {CHECK_COUNT} checks "
          "(release+debug reproducibility, verification, tamper, boundary)")


if __name__ == "__main__":
    main()
