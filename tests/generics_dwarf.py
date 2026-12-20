#!/usr/bin/env python3
"""Verify debug DWARF names and template line mapping for generic instances
(phase 12(e3)).

Covers same-file and cross-module generic fixtures (id<T> and pair_swap<T,U>),
readable canonical DW_TAG_subprogram DW_AT_name values with the mangled
symbol retained in DW_AT_linkage_name, template source file/line mapping for
distinct instantiations, deterministic debug builds, `.anh` interface builds,
release builds without debug sections, and non-generic debug output.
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


def run_cmd(cmd, cwd=ROOT, env=None):
    return subprocess.run([str(c) for c in cmd], cwd=str(cwd), env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def anlang(*args):
    return run_cmd([ANLANG, *args])


def expect_ok(label, args, env=None):
    p = run_cmd([ANLANG, *args], env=env)
    if p.returncode != 0:
        fail(f"{label}: command failed", f"rc={p.returncode}",
             p.stdout, p.stderr)
    if p.stderr:
        fail(f"{label}: unexpected stderr", p.stderr)
    return p


def readelf(exe, flag, label):
    p = run_cmd(["readelf", flag, exe])
    if p.returncode != 0:
        fail(f"{label}: readelf {flag} failed", p.stdout, p.stderr)
    return p.stdout.decode("utf-8", "replace")


DIE_RE = re.compile(
    r"^\s*<(\d+)><[0-9a-fA-F]+>.*?\((DW_TAG_[A-Za-z0-9_]+)\)\s*$")
ATTR_RE = re.compile(
    r"^\s*<[0-9a-fA-F]+>\s+(DW_AT_[A-Za-z0-9_]+)\s*:\s*(.*)$")


def strip_indices(value):
    value = value.strip()
    m = re.match(r"^\([^)]*\):\s*(.*)$", value)
    return m.group(1).strip() if m else value


def hex_value(value):
    m = re.search(r"0x[0-9a-fA-F]+", value)
    return int(m.group(0), 16) if m else None


def parse_subprograms(info_text):
    """Return a list of DW_TAG_subprogram attribute dictionaries."""
    subs = []
    cur = None
    sub_depth = None
    last_depth = None
    for line in info_text.splitlines():
        m = DIE_RE.match(line)
        if m:
            depth = int(m.group(1))
            tag = m.group(2)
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
        am = ATTR_RE.match(line)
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


def find_subprograms(subs, name):
    return [s for s in subs if s.get("DW_AT_name") == name]


def parse_decodedlines(text):
    rows = []
    row_re = re.compile(
        r"^\s*(\S+)\s+(-|\d+)\s+0x([0-9a-fA-F]+)\s*(.*)$")
    for line in text.splitlines():
        m = row_re.match(line)
        if not m:
            continue
        fname = m.group(1)
        if fname.endswith(":"):
            continue
        line_no = None if m.group(2) == "-" else int(m.group(2))
        addr = int(m.group(3), 16)
        rest = m.group(4).split()
        rows.append({
            "file": Path(fname).name,
            "line": line_no,
            "addr": addr,
            "stmt": "x" in rest,
        })
    return rows


def template_lines(path):
    text = path.read_text().splitlines()

    def block(fn_name):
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
        return start, end

    def find_line(fn_name, needle):
        start, end = block(fn_name)
        for i in range(start, end):
            if needle in text[i]:
                return i + 1
        fail(f"template line {needle!r} missing in {fn_name}", str(path))
        return 0

    return {
        "id": find_line("id", "(return x)"),
        "pair_return": find_line("pair_swap", "(return"),
        "pair_left": find_line("pair_swap", "(field left (get p right))"),
        "pair_right": find_line("pair_swap", "(field right (get p left))"),
    }


def check_instances(label, exe, subs, source_file, lines, expected):
    """Expected: dict display name -> (base template key, set of required lines)."""
    linkage_seen = {}
    for display, (tkey, required) in expected.items():
        matches = find_subprograms(subs, display)
        if len(matches) != 1:
            fail(f"{label}: expected one subprogram named {display!r}, "
                 f"found {len(matches)}",
                 [s.get("DW_AT_name") for s in subs])
        sub = matches[0]
        linkage = sub_linkage(sub)
        if not linkage or not linkage.startswith("anl_mono_"):
            fail(f"{label}: instance {display!r} missing mangled linkage name",
                 str(sub))
        if linkage == display:
            fail(f"{label}: instance linkage name equals display", display)
        if display.startswith("anl_mono_"):
            fail(f"{label}: readable display should not be mangled", display)
        if linkage in linkage_seen:
            fail(f"{label}: duplicate linkage name", linkage)
        linkage_seen[linkage] = display
        if any(s.get("DW_AT_name", "").startswith("anl_mono_") for s in subs):
            fail(f"{label}: DWARF still exposes a mangled subprogram name",
                 [s.get("DW_AT_name") for s in subs])

        rows = parse_decodedlines(readelf(exe, "--debug-dump=decodedline", label))
        instance_rows = [r for r in rows
                         if sub["_low"] <= r["addr"] < sub["_end"]]
        if not instance_rows:
            fail(f"{label}: no decoded line rows in {display!r}", str(sub))
        stmt_rows = [r for r in instance_rows if r["stmt"]]
        if not stmt_rows:
            fail(f"{label}: no statement line rows in {display!r}")
        for row in stmt_rows:
            if row["line"] is None or row["line"] <= 0:
                fail(f"{label}: instance statement mapped to line 0 in "
                     f"{display!r}", str(row))
            if row["file"] != source_file:
                fail(f"{label}: instance statement mapped to wrong file in "
                     f"{display!r}", str(row))
        seen_lines = {r["line"] for r in instance_rows
                      if r["line"] is not None and r["line"] > 0}
        for key in required:
            want = lines[key]
            if want not in seen_lines:
                fail(f"{label}: {display!r} missing template line {want} "
                     f"({key}); rows={sorted(seen_lines)}")
    return linkage_seen


def check_distinct_instances(label, exe, subs, name_a, name_b, line_no):
    rows = parse_decodedlines(readelf(exe, "--debug-dump=decodedline", label))
    asubs = find_subprograms(subs, name_a)
    bsubs = find_subprograms(subs, name_b)
    if len(asubs) != 1 or len(bsubs) != 1:
        fail(f"{label}: cannot find both instances for {name_a}/{name_b}")
    a, b = asubs[0], bsubs[0]
    if (a["_low"], a["_end"]) == (b["_low"], b["_end"]):
        fail(f"{label}: distinct instances share address range",
             name_a, name_b)
    a_addrs = {r["addr"] for r in rows
               if a["_low"] <= r["addr"] < a["_end"]
               and r["line"] == line_no and r["stmt"]}
    b_addrs = {r["addr"] for r in rows
               if b["_low"] <= r["addr"] < b["_end"]
               and r["line"] == line_no and r["stmt"]}
    if not a_addrs or not b_addrs:
        fail(f"{label}: distinct instances missing template line rows",
             f"{name_a}={sorted(a_addrs)}", f"{name_b}={sorted(b_addrs)}")
    if a_addrs & b_addrs:
        fail(f"{label}: distinct instances share line rows",
             sorted(a_addrs & b_addrs))


def check_gdb(label, exe, source_abs, line_no, linkage_names):
    if shutil.which("gdb") is None:
        print(f"{label}: gdb not available; skipped interactive probes")
        return
    p = run_cmd(["gdb", "-q", "-batch",
                 "-ex", "info functions anl_mono", exe])
    gout = p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")
    for sym in linkage_names:
        if sym not in gout:
            fail(f"{label}: gdb info functions missing {sym}", gout)

    p = run_cmd(["gdb", "-q", "-batch",
                 "-ex", "set debuginfod enabled off",
                 "-ex", f"break {source_abs}:{line_no}",
                 "-ex", "run",
                 "-ex", "info line *$pc",
                 "-ex", "bt 3",
                 "-ex", "continue",
                 "-ex", "info line *$pc",
                 "-ex", "bt 3",
                 "-ex", "quit", exe])
    gout = p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")
    if "No line " in gout or "No source file" in gout:
        fail(f"{label}: gdb template line breakpoint failed", gout)
    if len(re.findall(
            rf'Line {line_no} of "[^"]*{re.escape(Path(source_abs).name)}"',
            gout)) < 2:
        fail(f"{label}: gdb did not stop at template line in both "
             f"instantiations: line {line_no}", gout)
    if "main ()" not in gout:
        fail(f"{label}: gdb backtrace did not resolve caller", gout)


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


with tempfile.TemporaryDirectory(prefix="anl-generics-dwarf-") as td:
    tmp = Path(td)
    same_src = CASES / "generics_dwarf_same.anl"
    same_stdout = (CASES / "generics_dwarf_same.stdout").read_bytes()
    main_src = CASES / "generics_dwarf_main.anl"
    cross_stdout = (CASES / "generics_dwarf_main.stdout").read_bytes()
    lib_src = CASES / "generics_dwarf_lib.anl"

    same_lines = template_lines(same_src)
    lib_lines = template_lines(lib_src)

    # 1. Same-file instances: id<u64>, id<u32>, pair_swap<u64,u32>.
    same_exe = tmp / "same_debug"
    expect_ok("same debug build",
              ["build", same_src, "-o", same_exe, "--debug", "--force"])
    r = run_cmd([same_exe])
    if r.returncode != 0 or r.stderr or r.stdout != same_stdout:
        fail("same debug executable output mismatch",
             f"got: {r.stdout!r}", f"expected: {same_stdout!r}", r.stderr)
    interp = expect_ok("same interpreter run", ["run", same_src])
    if interp.stdout != same_stdout + b"0\n":
        fail("same interpreter output mismatch", interp.stdout)
    info = readelf(same_exe, "--debug-dump=info", "same")
    same_subs = parse_subprograms(info)
    same_expected = {
        "example.generics_dwarf_same.id<u64>":
            ("id", {"id"}),
        "example.generics_dwarf_same.id<u32>":
            ("id", {"id"}),
        "example.generics_dwarf_same.pair_swap<u64,u32>":
            ("pair_swap", {"pair_return", "pair_left", "pair_right"}),
    }
    same_links = check_instances("same-file", same_exe, same_subs,
                                 "generics_dwarf_same.anl", same_lines,
                                 same_expected)
    check_distinct_instances("same-file", same_exe, same_subs,
                             "example.generics_dwarf_same.id<u64>",
                             "example.generics_dwarf_same.id<u32>",
                             same_lines["id"])
    main_sub = find_subprograms(same_subs, "main")
    if len(main_sub) != 1 or sub_linkage(main_sub[0]) is not None:
        fail("same-file: non-generic main DWARF changed", str(main_sub))
    check_gdb("same-file", same_exe, same_src, same_lines["id"],
              list(same_links))

    # Deterministic debug output: rebuilding to the same output path.
    before = sha256_file(same_exe)
    expect_ok("same debug rebuild",
              ["build", same_src, "-o", same_exe, "--debug", "--force"])
    after = sha256_file(same_exe)
    if before != after:
        fail("debug build is not deterministic", before, after)

    # Instance symbol naming and manifests are unchanged.
    manifest = Path(str(same_exe) + ".anlinstcache")
    if not manifest.exists():
        fail("missing .anlinstcache for generic debug build")
    manifest_text = manifest.read_text()
    for sym in same_links:
        if f"instance={sym} " not in manifest_text:
            fail(f"manifest missing instance symbol {sym}", manifest_text)

    # 2. Cross-module instances imported from source.
    cross_exe = tmp / "cross_debug"
    expect_ok("cross debug build",
              ["build", main_src, "-o", cross_exe, "--debug", "--force"])
    r = run_cmd([cross_exe])
    if r.returncode != 0 or r.stderr or r.stdout != cross_stdout:
        fail("cross debug executable output mismatch",
             f"got: {r.stdout!r}", f"expected: {cross_stdout!r}", r.stderr)
    interp = expect_ok("cross interpreter run", ["run", main_src])
    if interp.stdout != cross_stdout + b"0\n":
        fail("cross interpreter output mismatch", interp.stdout)
    info = readelf(cross_exe, "--debug-dump=info", "cross")
    cross_subs = parse_subprograms(info)
    cross_expected = {
        "example.generics_dwarf_lib.id<u64>":
            ("id", {"id"}),
        "example.generics_dwarf_lib.id<u32>":
            ("id", {"id"}),
        "example.generics_dwarf_lib.pair_swap<u64,u32>":
            ("pair_swap", {"pair_return", "pair_left", "pair_right"}),
    }
    cross_links = check_instances("cross-module", cross_exe, cross_subs,
                                  "generics_dwarf_lib.anl", lib_lines,
                                  cross_expected)
    check_distinct_instances("cross-module", cross_exe, cross_subs,
                             "example.generics_dwarf_lib.id<u64>",
                             "example.generics_dwarf_lib.id<u32>",
                             lib_lines["id"])
    cross_before = sha256_file(cross_exe)
    expect_ok("cross debug rebuild",
              ["build", main_src, "-o", cross_exe, "--debug", "--force"])
    if sha256_file(cross_exe) != cross_before:
        fail("cross-module debug build is not deterministic")
    check_gdb("cross-module", cross_exe, lib_src, lib_lines["id"],
              list(cross_links))

    # 3. Cross-module with a matching persisted .anh interface.
    anh_dir = tmp / "cross_anh"
    anh_dir.mkdir()
    lib_copy = anh_dir / lib_src.name
    main_copy = anh_dir / main_src.name
    shutil.copyfile(lib_src, lib_copy)
    shutil.copyfile(main_src, main_copy)
    expect_ok("anh emit", ["anh", lib_copy, "-o",
                           anh_dir / "generics_dwarf_lib.anh"])
    anh_exe = anh_dir / "cross_anh_debug"
    expect_ok("cross .anh debug build",
              ["build", main_copy, "-o", anh_exe, "--debug", "--force"])
    r = run_cmd([anh_exe])
    if r.returncode != 0 or r.stderr or r.stdout != cross_stdout:
        fail("cross .anh debug executable output mismatch", r.stdout, r.stderr)
    info = readelf(anh_exe, "--debug-dump=info", "cross .anh")
    anh_subs = parse_subprograms(info)
    check_instances("cross-module .anh", anh_exe, anh_subs,
                    "generics_dwarf_lib.anl", lib_lines, cross_expected)
    check_distinct_instances("cross-module .anh", anh_exe, anh_subs,
                             "example.generics_dwarf_lib.id<u64>",
                             "example.generics_dwarf_lib.id<u32>",
                             lib_lines["id"])

    # 4. Release builds carry no debug sections and keep working.
    rel_exe = tmp / "cross_release"
    expect_ok("cross release build",
              ["build", main_src, "-o", rel_exe, "--force"])
    r = run_cmd([rel_exe])
    if r.returncode != 0 or r.stderr or r.stdout != cross_stdout:
        fail("cross release executable output mismatch", r.stdout, r.stderr)
    sections = readelf(rel_exe, "-S", "cross release")
    for section in (".debug_info", ".debug_line", ".debug_abbrev",
                    ".debug_str"):
        if section in sections:
            fail(f"release binary contains {section}", sections)
    ll = expect_ok("cross emit-llvm", ["emit-llvm", main_src])
    for needle in (b"!dbg", b"!DISubprogram", b"linkageName"):
        if needle in ll.stdout:
            fail(f"release emit-llvm contains debug metadata {needle!r}")

    # 5. Non-generic hello debug output keeps its original DWARF shape.
    hello_exe = tmp / "hello_debug"
    expect_ok("hello debug build",
              ["build", HELLO, "-o", hello_exe, "--debug", "--force"])
    r = run_cmd([hello_exe])
    if r.returncode != 0 or r.stderr or r.stdout != b"Hello, World!\n":
        fail("hello debug executable output mismatch", r.stdout, r.stderr)
    hello_info = readelf(hello_exe, "--debug-dump=info", "hello")
    hello_subs = parse_subprograms(hello_info)
    if [s.get("DW_AT_name") for s in hello_subs] != ["main"]:
        fail("hello debug subprogram names changed",
             [s.get("DW_AT_name") for s in hello_subs])
    if "DW_AT_linkage_name" in hello_info or "DW_AT_MIPS_linkage_name" in hello_info:
        fail("non-generic hello debug unexpectedly gained a linkage name")
    if "anl_mono_" in hello_info:
        fail("non-generic hello debug contains instance metadata")

    hello_rel = tmp / "hello_release"
    expect_ok("hello release build",
              ["build", HELLO, "-o", hello_rel, "--force"])
    if ".debug" in readelf(hello_rel, "-S", "hello release"):
        fail("non-generic release binary contains .debug sections")

print("generics dwarf ok")
