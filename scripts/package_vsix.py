#!/usr/bin/env python3
"""Package editors/vscode as a VSIX using only the Python standard library."""

import argparse
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = ROOT / "editors" / "vscode"

CONTENT_TYPES = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension=".json" ContentType="application/json"/>
<Default Extension=".js" ContentType="application/javascript"/>
<Default Extension=".md" ContentType="text/markdown"/>
<Default Extension=".svg" ContentType="image/svg+xml"/>
<Default Extension=".png" ContentType="image/png"/>
<Default Extension=".vsixmanifest" ContentType="text/xml"/>
</Types>
"""

MANIFEST_TEMPLATE = """<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
 <Metadata>
  <Identity Language="en-US" Id="anlang" Version="{version}" Publisher="{publisher}" />
  <DisplayName>AnLang</DisplayName>
  <Description xml:space="preserve">AnLang (.anl/.anlir) language support: syntax highlighting, diagnostics, formatting, debugger and compiler tasks.</Description>
  <Tags>anlang,language,formatter,debugger</Tags>
  <Categories>Programming Languages</Categories>
  <Properties>
    <Property Id="Microsoft.VisualStudio.Code.Engine" Value="{engine}" />
    <Property Id="Microsoft.VisualStudio.Code.ExtensionDependencies" Value="" />
    <Property Id="Microsoft.VisualStudio.Code.ExtensionPack" Value="" />
    <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace" />
  </Properties>
 </Metadata>
 <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code" /></Installation>
 <Dependencies/>
 <Assets>
  <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true" />
  <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true" />
 </Assets>
</PackageManifest>
"""


def collect_files(ext_dir: Path):
    files = []
    for dirpath, dirnames, filenames in os.walk(ext_dir):
        rel_dir = Path(dirpath).relative_to(ext_dir)
        dirnames[:] = sorted(
            d for d in dirnames
            if not (rel_dir == Path(".") and d == "test")
        )
        for name in sorted(filenames):
            rel = rel_dir / name if rel_dir != Path(".") else Path(name)
            if rel.parts and rel.parts[0] == "test":
                continue
            if name.endswith(".vsix"):
                continue
            files.append(rel)
    return files


def package(out_dir: Path | None = None) -> Path:
    pkg_path = EXT_DIR / "package.json"
    pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    version = pkg["version"]
    publisher = pkg.get("publisher", "Antruly")
    engine = pkg.get("engines", {}).get("vscode", "^1.75.0")
    dest_dir = out_dir if out_dir is not None else EXT_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_path = dest_dir / f"anlang-{version}.vsix"

    manifest = MANIFEST_TEMPLATE.format(version=version, publisher=publisher, engine=engine)
    files = collect_files(EXT_DIR)

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES)
        zf.writestr("extension.vsixmanifest", manifest)
        for rel in files:
            zf.write(EXT_DIR / rel, "extension/" + rel.as_posix())

    try:
        shown = out_path.resolve().relative_to(ROOT.resolve())
    except ValueError:
        shown = out_path
    print(f"packaged {shown} ({len(files)} extension files, version {version})")
    return out_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=None,
                        help="output directory (default: editors/vscode)")
    args = parser.parse_args(argv)
    package(Path(args.out_dir) if args.out_dir else None)


if __name__ == "__main__":
    main()
