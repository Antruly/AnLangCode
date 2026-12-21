#!/usr/bin/env python3
"""Build a Linux .deb package for the anlangc compiler toolchain.

The package is assembled from the local build outputs (build/anlangc,
build/libanlangrt.so.1, build/libanlangrt.a) and the standard library in
anlang/lib.  It is meant for release verification and local installs; it does
not fetch anything from the network.  Requires dpkg-deb.
"""

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_HEADER = Path("include/anlangc/version.h")
ARCH_MAP = {
    "x86_64": "amd64",
    "amd64": "amd64",
    "aarch64": "arm64",
    "arm64": "arm64",
    "riscv64": "riscv64",
    "i386": "i386",
    "i686": "i386",
}

CONTROL_TEMPLATE = """Package: anlangc
Version: {version}
Section: devel
Priority: optional
Architecture: {arch}
Maintainer: zhuweiye <61441059+Antruly@users.noreply.github.com>
Installed-Size: {installed_size}
Depends: libc6, zlib1g
Recommends: clang
Description: AnLang compiler toolchain and standard library
 AnLangCode compiles AnLang (.anl/.anlir) programs to native executables
 through LLVM textual IR and clang, with a reference interpreter, static
 ownership/effect validation, runtime providers, and the AnLang standard
 library.
"""


def read_version(root: Path) -> str:
    header = root / VERSION_HEADER
    if not header.is_file():
        raise SystemExit(f"package_deb: missing version header: {header}")
    import re
    m = re.search(r'#define\s+ANLANG_VERSION_STRING\s+"([0-9]+\.[0-9]+\.[0-9]+)"',
                  header.read_text(encoding="utf-8"))
    if not m:
        raise SystemExit(f"package_deb: cannot parse ANLANG_VERSION_STRING from {header}")
    return m.group(1)


def detect_arch(override: str | None = None) -> str:
    if override:
        return override
    machine = platform.machine().lower()
    arch = ARCH_MAP.get(machine)
    if not arch:
        raise SystemExit(f"package_deb: unsupported architecture: {machine}")
    return arch


def copy_file(src: Path, dst: Path, mode: int) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    os.chmod(dst, mode)


def build_package(root: Path, output_dir: Path,
                  arch_override: str | None = None,
                  explicit_output: Path | None = None) -> Path:
    root = root.resolve()
    if shutil.which("dpkg-deb") is None:
        raise SystemExit("package_deb: dpkg-deb not found; install dpkg")
    version = read_version(root)
    arch = detect_arch(arch_override)
    build = root / "build"
    required = [
        build / "anlangc",
        build / "libanlangrt.so.1",
        build / "libanlangrt.a",
        root / "anlang" / "lib" / "std",
        root / "LICENSE",
    ]
    for path in required:
        if not path.exists():
            raise SystemExit(
                f"package_deb: missing build artifact or source tree: {path.relative_to(root)}; "
                "run make first")
    if not (root / "anlang" / "lib" / "std").is_dir():
        raise SystemExit("package_deb: missing anlang/lib/std directory")

    stage_parent = Path(tempfile.mkdtemp(prefix="anlangc-deb-"))
    try:
        pkg_root = stage_parent / f"anlangc_{version}_{arch}"
        (pkg_root / "DEBIAN").mkdir(parents=True)
        lib_dir = pkg_root / "usr" / "lib" / "anlang"
        lib_dir.mkdir(parents=True)
        copy_file(build / "anlangc", lib_dir / "anlangc", 0o755)
        copy_file(build / "libanlangrt.so.1", lib_dir / "libanlangrt.so.1", 0o755)
        copy_file(build / "libanlangrt.a", lib_dir / "libanlangrt.a", 0o644)
        (pkg_root / "usr" / "bin").mkdir(parents=True)
        os.symlink("../lib/anlang/anlangc", pkg_root / "usr" / "bin" / "anlangc")
        os.symlink("libanlangrt.so.1", lib_dir / "libanlangrt.so")

        lib_tree = root / "anlang" / "lib"
        shutil.copytree(lib_tree, lib_dir / "lib", symlinks=True)
        for dirpath, dirnames, filenames in os.walk(lib_dir / "lib"):
            os.chmod(dirpath, 0o755)
            for name in filenames:
                p = Path(dirpath) / name
                if not p.is_symlink():
                    os.chmod(p, 0o644)

        doc_dir = pkg_root / "usr" / "share" / "doc" / "anlangc"
        doc_dir.mkdir(parents=True)
        copy_file(root / "LICENSE", doc_dir / "copyright", 0o644)
        if (root / "README.md").is_file():
            copy_file(root / "README.md", doc_dir / "README.md", 0o644)
        if (root / "docs" / "STDLIB.md").is_file():
            copy_file(root / "docs" / "STDLIB.md", doc_dir / "STDLIB.md", 0o644)

        total_bytes = 0
        file_count = 0
        for dirpath, _, filenames in os.walk(pkg_root):
            for name in filenames:
                p = Path(dirpath) / name
                if not p.is_symlink():
                    total_bytes += p.stat().st_size
                    file_count += 1
        control = CONTROL_TEMPLATE.format(
            version=version, arch=arch,
            installed_size=max(1, (total_bytes + 1023) // 1024))
        (pkg_root / "DEBIAN" / "control").write_text(control, encoding="utf-8")
        os.chmod(pkg_root / "DEBIAN" / "control", 0o644)

        output_dir.mkdir(parents=True, exist_ok=True)
        out_path = explicit_output.resolve() if explicit_output else (
            output_dir / f"anlangc_{version}_{arch}.deb")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            ["dpkg-deb", "--root-owner-group", "--build", str(pkg_root), str(out_path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if proc.returncode != 0:
            raise SystemExit(
                "package_deb: dpkg-deb failed: " +
                (proc.stderr.strip() or proc.stdout.strip()))
        print(f"packaged {out_path} (version {version}, architecture {arch}, "
              f"{file_count} files)")
        return out_path
    finally:
        shutil.rmtree(stage_parent, ignore_errors=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT), help="repository root")
    parser.add_argument("--output-dir", default=None,
                        help="output directory (default: <root>/dist)")
    parser.add_argument("-o", "--output", default=None, help="explicit .deb path")
    parser.add_argument("--arch", default=None, help="override Debian architecture")
    args = parser.parse_args(argv)
    root = Path(args.root)
    output_dir = Path(args.output_dir) if args.output_dir else root / "dist"
    explicit = Path(args.output) if args.output else None
    build_package(root, output_dir, args.arch, explicit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
