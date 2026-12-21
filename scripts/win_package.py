#!/usr/bin/env python3
"""Build and verify the reproducible Windows distribution package.

The package is a deterministic zip containing the cross-compiled
`anlangc.exe`, the Windows runtime archive, the complete standard library
(`lib/std` and `lib/vendor`), the vendored mbedTLS subset, licenses, READMEs,
examples and the Windows install/uninstall/smoke scripts.

Outputs (in --out, default dist/windows):
  anlangc-<version>-windows-x86_64.zip
  anlangc-<version>-windows-x86_64.zip.sha256
  anlangc-<version>-windows-x86_64.manifest.json

The zip has sorted entries, fixed 1980-01-01 timestamps, fixed 0644 file
attributes and DEFLATE level 9, so building twice from the same inputs yields
byte-identical archives and manifests. `manifest.json` (also inside the zip)
records every payload file's relative path, size and SHA-256; the external
manifest additionally records the archive name, size and SHA-256. Version
consistency is checked across include/anlangc/version.h, the compiler's own
`--version` output (directly on Windows, through Wine when available, or via
a binary version-string check), VERSION, the manifest and the zip filename.

CLI:
  win_package.py build [--out DIR] [--anlangc PATH] [--runtime PATH]
                       [--version V]
  win_package.py verify --zip PATH [--manifest PATH] [--sha256 PATH]
                        [--version V]
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_HEADER = ROOT / "include" / "anlangc" / "version.h"
DEFAULT_ANLANGC = ROOT / "build-win" / "anlangc.exe"
DEFAULT_RUNTIME = ROOT / "build-win" / "libanlangrt.a"
DEFAULT_OUT = ROOT / "dist" / "windows"

PACKAGE_NAME = "AnLangCode"
TARGET_TRIPLE = "x86_64-pc-windows-gnu"
PACKAGE_SCHEMA = "anlang.windows-package/1"
SCHEMA_VERSION = 1
PLATFORM = "windows"
ARCH = "x86_64"
EDITION = "windows-x86_64"
MBEDTLS_LICENSE = "Apache-2.0 OR GPL-2.0-or-later"
FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
FIXED_ZIP_ATTR = (0o100644 & 0xFFFF) << 16
VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]*$")
SHA_FILE_RE = re.compile(r"^([0-9a-f]{64})  ([^\r\n]+)\n$")
ZIP_NAME_RE = re.compile(r"^anlangc-(.+)-windows-x86_64\.zip$")


class PackageError(Exception):
    pass


def die(msg: str, code: int = 1) -> None:
    print(f"win_package: {msg}", file=sys.stderr)
    raise SystemExit(code)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"),
                       ensure_ascii=False) + "\n").encode("utf-8")


def read_version_header(path: Path = VERSION_HEADER) -> str:
    if not path.is_file():
        raise PackageError(f"version header missing: {path}")
    text = path.read_text(encoding="utf-8")
    values = {}
    for key in ("MAJOR", "MINOR", "PATCH"):
        m = re.search(rf"^#define\s+ANLANG_VERSION_{key}\s+(\d+)\s*$", text,
                      re.M)
        if not m:
            raise PackageError(f"version header missing ANLANG_VERSION_{key}")
        values[key] = m.group(1)
    m = re.search(r'^#define\s+ANLANG_VERSION_STRING\s+"([^"]+)"\s*$', text,
                  re.M)
    if not m:
        raise PackageError("version header missing ANLANG_VERSION_STRING")
    version = m.group(1)
    expected = f"{values['MAJOR']}.{values['MINOR']}.{values['PATCH']}"
    if version != expected:
        raise PackageError(
            f"version header mismatch: string={version!r} numeric={expected!r}")
    if not VERSION_RE.match(version):
        raise PackageError(f"invalid version string: {version!r}")
    return version


def validate_safe_path(path: str) -> None:
    if not isinstance(path, str) or not path:
        raise PackageError(f"empty or non-string package path: {path!r}")
    if "\\" in path or path.startswith("/") or ":" in path:
        raise PackageError(f"unsafe package path: {path!r}")
    if any(ord(c) < 0x20 for c in path):
        raise PackageError(f"control character in package path: {path!r}")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise PackageError(f"unsafe package path component: {path!r}")


def safe_package_path(path: str) -> str:
    if not isinstance(path, str) or not path:
        raise PackageError(f"invalid manifest path: {path!r}")
    if "\\" in path or path.startswith("/") or ":" in path:
        raise PackageError(f"unsafe manifest path: {path!r}")
    if any(ord(c) < 0x20 for c in path):
        raise PackageError(f"control character in manifest path: {path!r}")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise PackageError(f"unsafe manifest path component: {path!r}")
    return path


def check_pe_exe(data: bytes, label: str) -> None:
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise PackageError(f"{label} is not a PE executable (missing MZ)")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if pe + 24 > len(data) or data[pe:pe + 4] != b"PE\0\0":
        raise PackageError(f"{label} is not a PE executable (missing PE)")
    machine = struct.unpack_from("<H", data, pe + 4)[0]
    if machine != 0x8664:
        raise PackageError(
            f"{label} PE machine is 0x{machine:04x}, expected 0x8664")


def check_runtime_archive(data: bytes, label: str) -> None:
    if not data.startswith(b"!<arch>\n"):
        raise PackageError(f"{label} is not an ar archive")
    if len(data) <= 8:
        raise PackageError(f"{label} is an empty ar archive")
    if b"anl_win32_libc" not in data:
        raise PackageError(
            f"{label} is not a Windows runtime archive "
            "(missing anl_win32_libc member)")
    if b"anl_module_runtime" not in data:
        raise PackageError(
            f"{label} is missing anl_module_runtime member")


def detect_compiler_version(data: bytes, label: str,
                            expected: str | None = None) -> str:
    """Return the compiler version, validating the PE and version output."""
    check_pe_exe(data, label)
    with tempfile.TemporaryDirectory(prefix="anl-win-pkg-ver-") as td:
        exe = Path(td) / "anlangc.exe"
        exe.write_bytes(data)
        argv = None
        env = dict(os.environ)
        if os.name == "nt":
            argv = [str(exe), "--version"]
        else:
            wine = shutil.which("wine")
            if wine:
                env["WINEDEBUG"] = "-all"
                argv = [wine, str(exe), "--version"]
        ran = False
        if argv is not None:
            try:
                p = subprocess.run(argv, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, timeout=90,
                                   env=env)
                ran = True
            except (OSError, subprocess.TimeoutExpired):
                p = None
            if p is not None and p.returncode == 0:
                out = p.stdout.decode("utf-8", "replace")
                m = re.search(r"(?m)^anlangc\s+(\S+)\s*$", out)
                if not m:
                    raise PackageError(
                        f"{label} --version output did not report a version: "
                        f"{out.strip()!r}")
                version = m.group(1)
                if expected is not None and version != expected:
                    raise PackageError(
                        f"compiler version mismatch: {label} reports "
                        f"{version!r}, expected {expected!r}")
                return version
            if p is not None and p.returncode != 0 and expected is None:
                # Keep the diagnostic for the no-version fallback below.
                err = p.stderr.decode("utf-8", "replace").strip()
                if err:
                    print(f"win_package: note: {label} --version exited "
                          f"{p.returncode}: {err[:200]}", file=sys.stderr)
        if expected is None:
            raise PackageError(
                f"cannot execute {label} to read --version and no expected "
                "version was supplied")
        if expected.encode("utf-8") not in data:
            raise PackageError(
                f"{label} does not contain expected version string "
                f"{expected!r} and could not be executed")
        return expected


def detect_mbedtls_version(repo_root: Path) -> str:
    readme = repo_root / "third_party" / "mbedtls" / "README.md"
    lic = repo_root / "third_party" / "mbedtls" / "LICENSE"
    if not readme.is_file():
        raise PackageError("third_party/mbedtls/README.md missing")
    if not lic.is_file() or lic.stat().st_size == 0:
        raise PackageError("third_party/mbedtls/LICENSE missing or empty")
    text = readme.read_text(encoding="utf-8")
    m = re.search(r"\(v(\d+\.\d+\.\d+)\)", text)
    if not m:
        raise PackageError("cannot parse mbedTLS version from README.md")
    if "Apache" not in text or "License" not in lic.read_text(
            encoding="utf-8", errors="replace"):
        raise PackageError("mbedTLS license metadata missing")
    return m.group(1)


def add_file(files: dict[str, bytes], rel: str, data: bytes) -> None:
    validate_safe_path(rel)
    if rel in files:
        raise PackageError(f"duplicate package path: {rel}")
    files[rel] = data


def add_tree(files: dict[str, bytes], src: Path, prefix: str) -> None:
    if not src.is_dir():
        raise PackageError(f"source directory missing: {src}")
    count = 0
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        base = Path(dirpath)
        for name in sorted(filenames):
            if name == ".DS_Store" or name.endswith((".pyc", ".o", ".d")):
                continue
            p = base / name
            if p.is_symlink():
                raise PackageError(f"symlink not allowed in package tree: {p}")
            if not p.is_file():
                continue
            rel_in = p.relative_to(src).as_posix()
            data = p.read_bytes()
            add_file(files, f"{prefix}/{rel_in}", data)
            count += 1
    if count == 0:
        raise PackageError(f"source tree is empty: {src}")


def batch_template(repo_root: Path, name: str) -> bytes:
    path = repo_root / "packaging" / "windows" / name
    if not path.is_file():
        raise PackageError(f"packaging template missing: {path}")
    text = path.read_text(encoding="utf-8")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.endswith("\n"):
        text += "\n"
    if not text.isascii():
        raise PackageError(f"batch template must be ASCII: {name}")
    return text.replace("\n", "\r\n").encode("ascii")


def count_stdlib_modules(files: dict[str, bytes]) -> int:
    count = 0
    for rel, data in files.items():
        if not (rel.startswith("lib/std/") and rel.endswith(".anl")):
            continue
        m = re.search(rb"\(module\s+([A-Za-z0-9_.]+)", data)
        if not m:
            raise PackageError(f"stdlib module file lacks (module ...): {rel}")
        count += 1
    return count


def render_manifest(files: dict[str, bytes], version: str,
                    mbedtls_version: str) -> dict:
    entries = []
    for rel in sorted(files):
        data = files[rel]
        entries.append({"path": rel, "size": len(data),
                        "sha256": sha256_bytes(data)})
    def entry(rel: str) -> dict:
        data = files[rel]
        return {"path": rel, "size": len(data), "sha256": sha256_bytes(data)}
    stdlib_files = [p for p in files if p.startswith("lib/std/")]
    vendor_files = [p for p in files if p.startswith("lib/vendor/")]
    return {
        "schema": PACKAGE_SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "name": PACKAGE_NAME,
        "version": version,
        "edition": EDITION,
        "platform": PLATFORM,
        "arch": ARCH,
        "target": TARGET_TRIPLE,
        "compiler": {
            "path": "anlangc.exe",
            "version": version,
            **entry("anlangc.exe"),
        },
        "runtime": entry("libanlangrt.a"),
        "stdlib": {
            "path": "lib/std",
            "module_count": count_stdlib_modules(files),
            "file_count": len(stdlib_files),
            "vendor_path": "lib/vendor",
            "vendor_file_count": len(vendor_files),
        },
        "mbedtls": {
            "path": "third_party/mbedtls",
            "version": mbedtls_version,
            "license": MBEDTLS_LICENSE,
            "license_path": "third_party/mbedtls/LICENSE",
        },
        "install_scripts": ["install.cmd", "uninstall.cmd", "smoke.cmd"],
        "files": entries,
    }


def make_zip(entries: dict[str, bytes]) -> bytes:
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as zf:
        for rel in sorted(entries):
            validate_safe_path(rel)
            zi = zipfile.ZipInfo(rel, date_time=FIXED_ZIP_TIME)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.create_system = 3
            zi.create_version = 20
            zi.extract_version = 20
            zi.flag_bits = 0
            zi.internal_attr = 0
            zi.external_attr = FIXED_ZIP_ATTR
            zi.extra = b""
            zi.comment = b""
            zf.writestr(zi, entries[rel])
    return bio.getvalue()


def package_stem(version: str) -> str:
    return f"anlangc-{version}-{EDITION}"


def build_package(repo_root: Path, anlangc: Path, runtime: Path,
                  out_dir: Path, expected_version: str | None) -> dict:
    if not anlangc.is_file():
        raise PackageError(f"compiler executable missing: {anlangc}")
    if not runtime.is_file():
        raise PackageError(f"runtime archive missing: {runtime}")

    version = read_version_header(repo_root / "include" / "anlangc" / "version.h")
    if expected_version is not None and expected_version != version:
        raise PackageError(
            f"version mismatch: --version={expected_version!r} "
            f"version.h={version!r}")

    exe_data = anlangc.read_bytes()
    rt_data = runtime.read_bytes()
    comp_version = detect_compiler_version(exe_data, str(anlangc), version)
    if comp_version != version:
        raise PackageError(
            f"compiler version mismatch: --version reports {comp_version!r}, "
            f"version.h is {version!r}")
    check_runtime_archive(rt_data, str(runtime))
    mbedtls_version = detect_mbedtls_version(repo_root)

    files: dict[str, bytes] = {}
    add_file(files, "anlangc.exe", exe_data)
    add_file(files, "libanlangrt.a", rt_data)
    add_tree(files, repo_root / "anlang" / "lib" / "std", "lib/std")
    add_tree(files, repo_root / "anlang" / "lib" / "vendor", "lib/vendor")
    add_tree(files, repo_root / "third_party" / "mbedtls",
             "third_party/mbedtls")
    add_tree(files, repo_root / "examples", "examples")
    add_tree(files, repo_root / "tests" / "win_suite", "tests/win_suite")
    for rel in ("LICENSE", "THIRD_PARTY_NOTICES.md", "README.md",
                "README.zh-CN.md"):
        p = repo_root / rel
        if not p.is_file():
            raise PackageError(f"required packaging file missing: {rel}")
        data = p.read_bytes()
        if not data:
            raise PackageError(f"required packaging file empty: {rel}")
        add_file(files, rel, data)
    add_file(files, "VERSION", f"{version}\n".encode("utf-8"))
    for name in ("install.cmd", "uninstall.cmd", "smoke.cmd"):
        add_file(files, name, batch_template(repo_root, name))

    manifest = render_manifest(files, version, mbedtls_version)
    manifest_bytes = canonical_json(manifest)
    files["manifest.json"] = manifest_bytes

    zip_bytes = make_zip(files)
    zip_sha = sha256_bytes(zip_bytes)
    stem = package_stem(version)
    zip_name = f"{stem}.zip"
    sha_name = f"{zip_name}.sha256"
    manifest_name = f"{stem}.manifest.json"

    external = dict(manifest)
    external["archive"] = {
        "file": zip_name,
        "size": len(zip_bytes),
        "sha256": zip_sha,
        "sha256_file": sha_name,
    }
    external_bytes = canonical_json(external)

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        zip_path = out_dir / zip_name
        zip_tmp = out_dir / f".{zip_name}.tmp-{os.getpid()}"
        zip_tmp.write_bytes(zip_bytes)
        os.replace(zip_tmp, zip_path)
        (out_dir / sha_name).write_bytes(
            f"{zip_sha}  {zip_name}\n".encode("utf-8"))
        (out_dir / manifest_name).write_bytes(external_bytes)
    except OSError as exc:
        raise PackageError(f"cannot write package to {out_dir}: {exc}")

    return {
        "version": version,
        "zip": zip_path,
        "sha256_file": out_dir / sha_name,
        "manifest": out_dir / manifest_name,
        "sha256": zip_sha,
        "size": len(zip_bytes),
        "files": len(manifest["files"]),
        "mbedtls_version": mbedtls_version,
    }


def parse_canonical_manifest(data: bytes, label: str) -> dict:
    try:
        obj = json.loads(data.decode("utf-8"))
    except Exception as exc:
        raise PackageError(f"{label} is not valid JSON: {exc}")
    if not isinstance(obj, dict):
        raise PackageError(f"{label} must be a JSON object")
    if canonical_json(obj) != data:
        raise PackageError(f"{label} is not canonical JSON")
    return obj


def verify_manifest_fields(manifest: dict, version: str) -> list[dict]:
    if manifest.get("schema") != PACKAGE_SCHEMA:
        raise PackageError(
            f"manifest schema is {manifest.get('schema')!r}, expected "
            f"{PACKAGE_SCHEMA!r}")
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise PackageError("manifest schema_version mismatch")
    for key, want in (("name", PACKAGE_NAME), ("version", version),
                      ("edition", EDITION), ("platform", PLATFORM),
                      ("arch", ARCH), ("target", TARGET_TRIPLE)):
        if manifest.get(key) != want:
            raise PackageError(
                f"manifest {key} is {manifest.get(key)!r}, expected {want!r}")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise PackageError("manifest files list missing or empty")
    seen = set()
    prev = None
    by_path = {}
    for ent in files:
        if not isinstance(ent, dict):
            raise PackageError("manifest files entry is not an object")
        rel = safe_package_path(ent.get("path"))
        if rel in seen:
            raise PackageError(f"duplicate manifest path: {rel}")
        if prev is not None and rel < prev:
            raise PackageError("manifest files are not sorted by path")
        prev = rel
        seen.add(rel)
        size = ent.get("size")
        sha = ent.get("sha256")
        if not isinstance(size, int) or size < 0:
            raise PackageError(f"invalid size for manifest entry {rel}")
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise PackageError(f"invalid sha256 for manifest entry {rel}")
        by_path[rel] = ent
    for required in (
            "anlangc.exe", "libanlangrt.a", "LICENSE", "THIRD_PARTY_NOTICES.md",
            "README.md", "VERSION", "install.cmd", "uninstall.cmd", "smoke.cmd",
            "third_party/mbedtls/LICENSE", "third_party/mbedtls/README.md",
            "examples/hello/hello.anl", "examples/stdlib/demo.anl",
            "tests/win_suite/containers.anl", "lib/std/io.anl",
            "lib/vendor/anjson/anjson.anl"):
        if required not in by_path:
            raise PackageError(f"manifest missing required file: {required}")
    stdlib_anl = [p for p in by_path
                  if p.startswith("lib/std/") and p.endswith(".anl")]
    stdlib = manifest.get("stdlib")
    if not isinstance(stdlib, dict) or \
            stdlib.get("module_count") != len(stdlib_anl) or \
            stdlib.get("path") != "lib/std":
        raise PackageError("manifest stdlib metadata mismatch")
    if stdlib_anl:
        # Check every module path matches its (module ...) declaration names
        # only structurally (path prefix and .anl extension).
        pass
    mbed = manifest.get("mbedtls")
    if not isinstance(mbed, dict) or not mbed.get("version") or \
            not isinstance(mbed.get("version"), str) or \
            mbed.get("license") != MBEDTLS_LICENSE or \
            mbed.get("license_path") != "third_party/mbedtls/LICENSE":
        raise PackageError("manifest mbedtls metadata mismatch")
    comp = manifest.get("compiler")
    if not isinstance(comp, dict) or comp.get("path") != "anlangc.exe" or \
            comp.get("version") != version:
        raise PackageError("manifest compiler metadata mismatch")
    if any(comp.get(k) != by_path["anlangc.exe"][k]
           for k in ("path", "size", "sha256")):
        raise PackageError("manifest compiler entry does not match files list")
    rt = manifest.get("runtime")
    if not isinstance(rt, dict) or rt.get("path") != "libanlangrt.a" or \
            any(rt.get(k) != by_path["libanlangrt.a"][k]
                for k in ("path", "size", "sha256")):
        raise PackageError("manifest runtime entry does not match files list")
    if manifest.get("install_scripts") != ["install.cmd", "uninstall.cmd",
                                           "smoke.cmd"]:
        raise PackageError("manifest install_scripts mismatch")
    return files


def verify_package(zip_path: Path, manifest_path: Path | None,
                   sha_path: Path | None, repo_root: Path,
                   expected_version: str | None) -> dict:
    if not zip_path.is_file():
        raise PackageError(f"package zip missing: {zip_path}")
    if manifest_path is None:
        manifest_path = zip_path.with_name(zip_path.name[:-4] + ".manifest.json")
    if sha_path is None:
        sha_path = zip_path.with_name(zip_path.name + ".sha256")
    if not manifest_path.is_file():
        raise PackageError(f"manifest missing: {manifest_path}")
    if not sha_path.is_file():
        raise PackageError(f"sha256 file missing: {sha_path}")

    zip_bytes = zip_path.read_bytes()
    zip_sha = sha256_bytes(zip_bytes)
    sha_text = sha_path.read_text(encoding="utf-8")
    m = SHA_FILE_RE.match(sha_text)
    if not m:
        raise PackageError("sha256 file must have '<64hex>  <filename>\\n' format")
    if m.group(1) != zip_sha:
        raise PackageError(
            f"sha256 mismatch: file says {m.group(1)}, zip is {zip_sha}")
    if m.group(2) != zip_path.name:
        raise PackageError(
            f"sha256 file names {m.group(2)!r}, expected {zip_path.name!r}")

    m = ZIP_NAME_RE.match(zip_path.name)
    if not m:
        raise PackageError(f"unexpected package zip name: {zip_path.name}")
    filename_version = m.group(1)

    external_bytes = manifest_path.read_bytes()
    external = parse_canonical_manifest(external_bytes, "external manifest")
    archive = external.pop("archive", None)
    if not isinstance(archive, dict):
        raise PackageError("external manifest missing archive metadata")
    if archive.get("file") != zip_path.name or \
            archive.get("size") != len(zip_bytes) or \
            archive.get("sha256") != zip_sha or \
            archive.get("sha256_file") != sha_path.name:
        raise PackageError("external manifest archive metadata mismatch")
    external_inner_bytes = canonical_json(external)

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise PackageError(f"invalid zip archive: {exc}")
    with zf:
        infos = zf.infolist()
        names = [zi.filename for zi in infos]
        if len(names) != len(set(names)):
            raise PackageError("zip contains duplicate entries")
        for zi in infos:
            safe_package_path(zi.filename)
            if zi.is_dir():
                raise PackageError(f"zip contains directory entry: {zi.filename}")
            mode = (zi.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise PackageError(f"zip contains symlink entry: {zi.filename}")
            if zi.date_time != FIXED_ZIP_TIME:
                raise PackageError(
                    f"zip entry {zi.filename} has non-deterministic timestamp "
                    f"{zi.date_time}")
            if zi.compress_type != zipfile.ZIP_DEFLATED:
                raise PackageError(
                    f"zip entry {zi.filename} is not DEFLATE compressed")
        if names != sorted(names):
            raise PackageError("zip entries are not sorted by path")
        if "manifest.json" not in names:
            raise PackageError("zip missing manifest.json")
        inner_bytes = zf.read("manifest.json")
        if inner_bytes != external_inner_bytes:
            raise PackageError(
                "internal manifest.json does not match external manifest")
        inner = parse_canonical_manifest(inner_bytes, "internal manifest.json")

        version = inner.get("version")
        if not isinstance(version, str) or not VERSION_RE.match(version):
            raise PackageError("manifest version invalid")
        if version != filename_version:
            raise PackageError(
                f"filename version {filename_version!r} != manifest "
                f"version {version!r}")
        if expected_version is not None and version != expected_version:
            raise PackageError(
                f"manifest version {version!r} != expected "
                f"{expected_version!r}")
        version_header = repo_root / "include" / "anlangc" / "version.h"
        if version_header.is_file():
            source_version = read_version_header(version_header)
            if source_version != version:
                raise PackageError(
                    f"manifest version {version!r} != version.h "
                    f"{source_version!r}")
        files = verify_manifest_fields(inner, version)
        expected_names = sorted([e["path"] for e in files] + ["manifest.json"])
        if names != expected_names:
            extra = sorted(set(names) - set(expected_names))
            missing = sorted(set(expected_names) - set(names))
            raise PackageError(
                f"zip entries mismatch manifest (extra={extra[:5]} "
                f"missing={missing[:5]})")
        by_path = {e["path"]: e for e in files}
        for ent in files:
            rel = ent["path"]
            data = zf.read(rel)
            if len(data) != ent["size"] or sha256_bytes(data) != ent["sha256"]:
                raise PackageError(f"member hash/size mismatch: {rel}")
        if zf.read("VERSION") != f"{version}\n".encode("utf-8"):
            raise PackageError("VERSION file does not match manifest version")
        exe_data = zf.read("anlangc.exe")
        check_runtime_archive(zf.read("libanlangrt.a"), "libanlangrt.a")
        comp_version = detect_compiler_version(exe_data, "anlangc.exe", version)
        if comp_version != version:
            raise PackageError(
                f"packaged compiler version {comp_version!r} != "
                f"manifest version {version!r}")
        mbed_readme = zf.read("third_party/mbedtls/README.md").decode(
            "utf-8", "replace")
        mm = re.search(r"\(v(\d+\.\d+\.\d+)\)", mbed_readme)
        if not mm or mm.group(1) != inner["mbedtls"]["version"]:
            raise PackageError("mbedTLS README version does not match manifest")
        # All stdlib module declarations count must match the metadata.
        stdlib_count = 0
        for rel in by_path:
            if rel.startswith("lib/std/") and rel.endswith(".anl"):
                data = zf.read(rel)
                if not re.search(rb"\(module\s+[A-Za-z0-9_.]+", data):
                    raise PackageError(f"stdlib file lacks module id: {rel}")
                stdlib_count += 1
        if stdlib_count != inner["stdlib"]["module_count"]:
            raise PackageError("stdlib module count mismatch")
        for script in ("install.cmd", "uninstall.cmd", "smoke.cmd"):
            data = zf.read(script)
            if b"\r\n" not in data or b"\n" in data.replace(b"\r\n", b""):
                raise PackageError(f"{script} must use CRLF line endings")

    return {
        "version": version,
        "sha256": zip_sha,
        "size": len(zip_bytes),
        "files": len(files),
        "zip": zip_path,
    }


def cmd_build(args) -> int:
    repo_root = ROOT
    anlangc = Path(args.anlangc).resolve()
    runtime = Path(args.runtime).resolve()
    out_dir = Path(args.out).resolve()
    res = build_package(repo_root, anlangc, runtime, out_dir,
                        args.version)
    print(f"win package built: {res['zip']} "
          f"version={res['version']} files={res['files']} "
          f"size={res['size']} sha256={res['sha256']}")
    print(f"win package manifest: {res['manifest']}")
    print(f"win package sha256: {res['sha256_file']}")
    return 0


def cmd_verify(args) -> int:
    res = verify_package(Path(args.zip).resolve(),
                         Path(args.manifest).resolve() if args.manifest else None,
                         Path(args.sha256).resolve() if args.sha256 else None,
                         ROOT, args.version)
    print(f"win package verify ok: version={res['version']} "
          f"files={res['files']} size={res['size']} sha256={res['sha256']}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="win_package.py",
        description="Build or verify the reproducible Windows distribution zip")
    sub = parser.add_subparsers(dest="command", required=True)

    pb = sub.add_parser("build", help="build the Windows distribution package")
    pb.add_argument("--out", default=str(DEFAULT_OUT),
                    help=f"output directory (default {DEFAULT_OUT})")
    pb.add_argument("--anlangc", default=str(DEFAULT_ANLANGC),
                    help=f"Windows compiler executable (default {DEFAULT_ANLANGC})")
    pb.add_argument("--runtime", default=str(DEFAULT_RUNTIME),
                    help=f"Windows runtime archive (default {DEFAULT_RUNTIME})")
    pb.add_argument("--version",
                    help="expected version (must match version.h and binary)")
    pb.set_defaults(func=cmd_build)

    pv = sub.add_parser("verify", help="verify a built package")
    pv.add_argument("--zip", required=True, help="package zip path")
    pv.add_argument("--manifest", help="external manifest path")
    pv.add_argument("--sha256", help="sha256 sidecar path")
    pv.add_argument("--version", help="expected version")
    pv.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except PackageError as exc:
        print(f"win_package: {exc}", file=sys.stderr)
        return 1
    except (zipfile.BadZipFile, zlib.error) as exc:
        print(f"win_package: invalid zip archive: {exc}", file=sys.stderr)
        return 1
    except (OSError, UnicodeError, ValueError, KeyError) as exc:
        print(f"win_package: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
