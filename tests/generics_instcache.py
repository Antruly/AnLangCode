#!/usr/bin/env python3
"""Verify per-instance cache keys and .anlinstcache manifests (phase 12(e2b)).

Covers deterministic 64-hex instance keys and sorted manifests for generic
native builds, cache hits without extra clang calls, per-template invalidation
when a template body changes, sensitivity to concrete type arguments, --cpu,
and --debug, non-generic builds (including hand-written concrete .anlir) that
must not create a manifest, and malformed/stale manifest and missing cache
recovery.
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

VERSION = re.search(
    r'ANLANG_VERSION_STRING\s+"([^"]+)"',
    (ROOT / "include" / "anlangc" / "version.h").read_text(),
).group(1)


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def encode_component(text):
    out = []
    for byte in text.encode("utf-8"):
        c = chr(byte)
        if c.isascii() and c.isalnum():
            out.append(c)
        else:
            out.append(f"_{byte:02X}")
    return f"{len(text.encode('utf-8'))}_{''.join(out)}"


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
    if lines[1] != f"version={VERSION}":
        fail("manifest version mismatch", lines[1], f"expected version={VERSION}")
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


def key_map(entries):
    return {symbol: key for symbol, key in entries}


def find_symbol(entries, template_name, suffix=None):
    marker = f"__{encode_component(template_name)}__"
    found = [
        symbol
        for symbol, _ in entries
        if marker in symbol and (suffix is None or symbol.endswith(suffix))
    ]
    if not found:
        fail(f"missing instance for template {template_name}", entries)
    if suffix is None and len(found) != 1:
        fail(f"ambiguous instance for template {template_name}", found)
    return found[0]


with tempfile.TemporaryDirectory(prefix="anl-generics-instcache-") as td:
    tmp = Path(td)
    real_clang = shutil.which("clang")
    if real_clang is None:
        fail("clang not found")

    wrapper = tmp / "clang-wrap.sh"
    log = tmp / "clang-count.log"
    wrapper.write_text(
        "#!/bin/sh\n"
        'echo call >> "$ANLANG_COUNT_LOG"\n'
        'exec "$ANLANG_REAL_CLANG" "$@"\n'
    )
    wrapper.chmod(0o755)
    log.write_text("")
    env = os.environ.copy()
    env["ANLANG_CLANG"] = str(wrapper)
    env["ANLANG_REAL_CLANG"] = real_clang
    env["ANLANG_COUNT_LOG"] = str(log)

    def clang_calls():
        return len(log.read_text().splitlines())

    def run(*args):
        return subprocess.run(
            [str(ANLANG), *map(str, args)],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def build(label, *args, expect_calls, uptodate=False, stdout_empty=True):
        before = clang_calls()
        result = run("build", *args)
        if result.returncode != 0:
            fail(f"{label}: build failed", result.stdout, result.stderr)
        if stdout_empty and result.stdout:
            fail(f"{label}: unexpected build stdout", result.stdout)
        want = before + (0 if uptodate else 1)
        if clang_calls() != expect_calls or clang_calls() != want:
            fail(
                f"{label}: clang call count mismatch: got {clang_calls()}, "
                f"expected {expect_calls} (before={before})",
                result.stderr,
            )
        if uptodate:
            if b"up to date" not in result.stderr:
                fail(f"{label}: missing up-to-date message", result.stderr)
        elif b"up to date" in result.stderr:
            fail(f"{label}: unexpected up-to-date message", result.stderr)
        return result

    # 1. Generic manifest determinism, sorting, content and cache hits.
    opt_src = CASES / "generics_interp_option_pair.anl"
    g1 = tmp / "opt1"
    build("option_pair first build", opt_src, "-o", g1, expect_calls=1)
    entries1, raw1 = parse_manifest(Path(str(g1) + ".anlinstcache"))
    if clang_calls() != 1:
        fail("option_pair first build clang calls mismatch")
    if not any(symbol.startswith("anl_mono_") for symbol, _ in entries1):
        fail("manifest missing function instances", entries1)
    if not any(symbol.startswith("anl_mono_t_") for symbol, _ in entries1):
        fail("manifest missing type instances", entries1)
    if not Path(str(g1) + ".anlcache").exists():
        fail("option_pair build missing .anlcache")
    exe_run = subprocess.run(
        [str(g1)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    expected = (CASES / "generics_interp_option_pair.stdout").read_bytes()
    if exe_run.returncode != 0 or exe_run.stderr or exe_run.stdout != expected:
        fail(
            "option_pair executable output mismatch",
            exe_run.stderr,
            repr(exe_run.stdout),
        )

    # Unchanged rebuild hits the cache and leaves the manifest intact.
    build("option_pair cache hit", opt_src, "-o", g1, expect_calls=1,
          uptodate=True)
    entries1b, raw1b = parse_manifest(Path(str(g1) + ".anlinstcache"))
    if raw1b != raw1 or entries1b != entries1:
        fail("cache hit modified the manifest")

    # Second independent output produces byte-identical manifest.
    g2 = tmp / "opt2"
    build("option_pair second output", opt_src, "-o", g2, expect_calls=2)
    _, raw2 = parse_manifest(Path(str(g2) + ".anlinstcache"))
    if raw2 != raw1 or hashlib.sha256(raw2).hexdigest() != hashlib.sha256(
        raw1
    ).hexdigest():
        fail("manifest is not deterministic across outputs")

    # 2. Non-generic hello: no manifest, unchanged .anlcache behavior.
    hello_out = tmp / "hello"
    before = clang_calls()
    build("hello first build", HELLO, "-o", hello_out, expect_calls=before + 1)
    if Path(str(hello_out) + ".anlinstcache").exists():
        fail("non-generic hello build created .anlinstcache")
    cache_text = Path(str(hello_out) + ".anlcache").read_text()
    cache_lines = cache_text.splitlines()
    if (
        len(cache_lines) != 3
        or cache_lines[0] != "anlangc-build-cache 1"
        or cache_lines[1] != f"version={VERSION}"
        or not re.fullmatch(r"fingerprint=[0-9a-f]{64}", cache_lines[2])
    ):
        fail("hello .anlcache format mismatch", cache_text)
    build("hello cache hit", HELLO, "-o", hello_out,
          expect_calls=before + 1, uptodate=True)
    if Path(str(hello_out) + ".anlinstcache").exists():
        fail("hello rebuild created .anlinstcache")

    # Hand-written concrete Core (.anlir) without generic instances behaves
    # like a non-generic build.
    plain_ir = tmp / "plain.anlir"
    lower = run("lower", CASES / "generics_interp_plain.anl")
    if lower.returncode != 0 or lower.stderr:
        fail("failed to lower plain fixture", lower.stderr)
    if b"type-params" in lower.stdout:
        fail("plain lowered Core unexpectedly generic", lower.stdout)
    plain_ir.write_bytes(lower.stdout)
    plain_out = tmp / "plain"
    before = clang_calls()
    build("plain .anlir build", plain_ir, "-o", plain_out,
          expect_calls=before + 1)
    if Path(str(plain_out) + ".anlinstcache").exists():
        fail("non-generic .anlir build created .anlinstcache")
    build("plain .anlir cache hit", plain_ir, "-o", plain_out,
          expect_calls=before + 1, uptodate=True)

    # 3. Two independent templates: body edit changes only its own instance.
    two_src = CASES / "generics_instcache_two.anl"
    two_base = tmp / "two_base"
    build("two base build", two_src, "-o", two_base, expect_calls=clang_calls() + 1)
    base_entries, _ = parse_manifest(Path(str(two_base) + ".anlinstcache"))
    base_keys = key_map(base_entries)
    first_sym = find_symbol(base_entries, "first_id")
    second_sym = find_symbol(base_entries, "second_id")
    if len(base_entries) != 2:
        fail("two-template fixture should materialize exactly 2 instances",
             base_entries)

    two_text = two_src.read_text()
    edited_text = two_text.replace(
        "(return x)", "(let y x)\n    (return y)", 1
    )
    if edited_text == two_text:
        fail("failed to construct template body edit")
    edited_src = tmp / "two_modified.anl"
    edited_src.write_text(edited_text)
    two_mod = tmp / "two_mod"
    build("two modified build", edited_src, "-o", two_mod,
          expect_calls=clang_calls() + 1)
    mod_entries, _ = parse_manifest(Path(str(two_mod) + ".anlinstcache"))
    mod_keys = key_map(mod_entries)
    if set(mod_keys) != set(base_keys):
        fail("template body edit changed instance symbols", mod_keys, base_keys)
    if mod_keys[first_sym] == base_keys[first_sym]:
        fail("edited template instance key did not change", mod_keys[first_sym])
    if mod_keys[second_sym] != base_keys[second_sym]:
        fail("unrelated template instance key changed",
             mod_keys[second_sym], base_keys[second_sym])

    # 4. Concrete type arguments change only the affected instance key.
    typed_text = two_text.replace(
        "    (return (const u32 0)))",
        "    (println (call (inst first_id u32) (const u32 33)))\n"
        "    (return (const u32 0)))",
        1,
    )
    if typed_text == two_text:
        fail("failed to construct type-argument variant")
    typed_src = tmp / "two_types.anl"
    typed_src.write_text(typed_text)
    two_typed = tmp / "two_typed"
    build("two type-arg build", typed_src, "-o", two_typed,
          expect_calls=clang_calls() + 1)
    typed_entries, _ = parse_manifest(Path(str(two_typed) + ".anlinstcache"))
    typed_keys = key_map(typed_entries)
    u64_sym = find_symbol(typed_entries, "first_id", encode_component("u64"))
    u32_sym = find_symbol(typed_entries, "first_id", encode_component("u32"))
    if typed_keys[u64_sym] != base_keys[first_sym]:
        fail("u64 instance key changed when a u32 instance was added")
    if typed_keys[u32_sym] == typed_keys[u64_sym]:
        fail("different concrete type arguments produced the same key",
             typed_keys[u32_sym])
    if typed_keys[second_sym] != base_keys[second_sym]:
        fail("unrelated template key changed by type-argument variant")

    # 5. --cpu and --debug each change affected instance keys.
    two_cpu = tmp / "two_cpu"
    build("two cpu build", two_src, "-o", two_cpu, "--cpu", "x86-64-v2",
          expect_calls=clang_calls() + 1)
    cpu_entries, _ = parse_manifest(Path(str(two_cpu) + ".anlinstcache"))
    cpu_keys = key_map(cpu_entries)
    if set(cpu_keys) != set(base_keys):
        fail("--cpu changed instance symbols", cpu_keys, base_keys)
    for symbol in base_keys:
        if cpu_keys[symbol] == base_keys[symbol]:
            fail("--cpu did not change instance key", symbol)

    two_dbg = tmp / "two_debug"
    build("two debug build", two_src, "-o", two_dbg, "--debug",
          expect_calls=clang_calls() + 1)
    dbg_entries, _ = parse_manifest(Path(str(two_dbg) + ".anlinstcache"))
    dbg_keys = key_map(dbg_entries)
    if set(dbg_keys) != set(base_keys):
        fail("--debug changed instance symbols", dbg_keys, base_keys)
    for symbol in base_keys:
        if dbg_keys[symbol] == base_keys[symbol]:
            fail("--debug did not change instance key", symbol)

    # 6. Region-parameter templates persist region-shaped instance symbols.
    regions_src = CASES / "generics_interp_core_regions.anlir"
    regions_out = tmp / "regions"
    build("core regions build", regions_src, "-o", regions_out,
          expect_calls=clang_calls() + 1)
    region_entries, _ = parse_manifest(Path(str(regions_out) + ".anlinstcache"))
    region_marker = "__r" + encode_component("(regions r)")
    if not any(region_marker in symbol for symbol, _ in region_entries):
        fail("missing region-shaped instance in manifest", region_entries)

    # 7. Private templates still contribute canonical template codegen hashes.
    public_src = CASES / "generics_interface_public.anl"
    public_out = tmp / "public"
    build("public generic build", public_src, "-o", public_out,
          expect_calls=clang_calls() + 1)
    public_entries, _ = parse_manifest(Path(str(public_out) + ".anlinstcache"))
    if not any("secret_5Fid" in symbol for symbol, _ in public_entries):
        fail("private template instance missing from manifest", public_entries)

    # 8. Malformed/stale manifests are rewritten; missing .anlcache rebuilds.
    manifest_path = Path(str(g1) + ".anlinstcache")
    manifest_path.write_text("{{{ not a manifest\n")
    before = clang_calls()
    build("malformed manifest recovery", opt_src, "-o", g1,
          expect_calls=before + 1)
    _, raw_after = parse_manifest(manifest_path)
    if raw_after != raw1:
        fail("malformed manifest was not rewritten to expected content")

    stale_text = raw1.decode("utf-8")
    stale_key = entries1[0][1]
    replacement = ("0" if stale_key[0] != "0" else "1") + stale_key[1:]
    stale_text = stale_text.replace(
        f"instance={entries1[0][0]} key={stale_key}",
        f"instance={entries1[0][0]} key={replacement}",
        1,
    )
    manifest_path.write_text(stale_text)
    before = clang_calls()
    build("stale manifest recovery", opt_src, "-o", g1,
          expect_calls=before + 1)
    _, raw_after = parse_manifest(manifest_path)
    if raw_after != raw1:
        fail("stale manifest was not rewritten to expected content")

    cache_path = Path(str(g1) + ".anlcache")
    cache_path.unlink()
    before = clang_calls()
    build("generic missing .anlcache rebuild", opt_src, "-o", g1,
          expect_calls=before + 1)
    if not cache_path.exists():
        fail("missing .anlcache was not recreated")
    _, raw_after = parse_manifest(manifest_path)
    if raw_after != raw1:
        fail("manifest changed after forced rebuild")

    # 9. Stale manifest still does not break a non-generic build: a generic
    # manifest left next to a non-generic rebuild is removed.
    stale_extra = Path(str(hello_out) + ".anlinstcache")
    stale_extra.write_text(raw1.decode("utf-8"))
    hello_src_text = HELLO.read_text().replace("Hello, World!", "Hello, Cache!")
    hello_edit = tmp / "hello_edit.anl"
    hello_edit.write_text(hello_src_text)
    build("hello non-generic rebuild after generic", hello_edit, "-o",
          hello_out, expect_calls=clang_calls() + 1)
    if stale_extra.exists():
        fail("non-generic rebuild left a stale .anlinstcache")

print("generics instcache ok")
