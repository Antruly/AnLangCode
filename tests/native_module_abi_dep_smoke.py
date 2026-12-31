#!/usr/bin/env python3
"""Native module dependency smoke tests (ABI-02).

Covers native ABI v1 library-depends-on-library: a native module imports a
native `.anh` interface backed by `.anlo`/`.anla`/`.anl.so`, records the
dependency in its `.anh` optional `(deps ...)` section and embedded `.anlmeta`
`dep=` lines, and consumers link transitively from metadata without library
source or dependency headers. Verifies static `.anlo` and dynamic `.anl.so`
chains end-to-end, `.anla` archive dependency resolution, ABI guard symbol
references, deterministic bytes, `anh --check`, missing/mismatched/tampered
dependency and ABI rejection, cycles, consumer cache invalidation and
ASan/LSan runs where available."""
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
ANLANG_SAN = ROOT / "build-san" / "anlangc"
RUNTIME_SO = ROOT / "build" / "libanlangrt.so.1"
INCLUDE_DIR = ROOT / "anlang" / "lib"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not RUNTIME_SO.is_file():
    raise SystemExit("libanlangrt.so.1 missing; run make runtime-shared first")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)


def fail(label, proc=None, extra=""):
    print("FAIL:", label)
    if proc is not None:
        print("rc:", proc.returncode)
        print("stdout:", proc.stdout.decode("utf-8", "replace"))
        print("stderr:", proc.stderr.decode("utf-8", "replace"))
    if extra:
        print(extra)
    sys.exit(1)


def clean_env(extra=None):
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH",
                "ANLANG_ASYNC_BACKEND", "ANLANG_NET_BACKEND",
                "ANLANG_BACKENDS_FILE", "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE", "ANLANG_RUNTIME_SHARED",
                "LD_PRELOAD", "LD_LIBRARY_PATH", "ASAN_OPTIONS",
                "UBSAN_OPTIONS", "ANLANG_LIB_PATH"):
        env.pop(key, None)
    env["ANLANG_INCLUDE_PATH"] = str(INCLUDE_DIR)
    if extra:
        env.update(extra)
    return env


def run(args, cwd=None, env=None, exe=ANLANG):
    return subprocess.run([str(exe)] + [str(a) for a in args],
                          cwd=str(cwd or ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def tool(args, label):
    p = subprocess.run([str(a) for a in args], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        fail(f"{label}: tool failed", p)
    return p


def ok(args, label, cwd=None, env=None, exe=ANLANG, stdout_contains=b"",
       stderr_contains=b""):
    p = run(args, cwd=cwd, env=env, exe=exe)
    if p.returncode != 0:
        fail(f"{label}: expected success", p)
    if stdout_contains and stdout_contains not in p.stdout:
        fail(f"{label}: missing stdout {stdout_contains!r}", p)
    if stderr_contains and stderr_contains not in p.stderr:
        fail(f"{label}: missing stderr {stderr_contains!r}", p)
    return p


def bad(args, label, needles=(), cwd=None, env=None, exe=ANLANG):
    p = run(args, cwd=cwd, env=env, exe=exe)
    if p.returncode == 0:
        fail(f"{label}: expected failure", p)
    err = p.stderr.decode("utf-8", "replace")
    if not p.stderr:
        fail(f"{label}: expected stderr diagnostics", p)
    for needle in needles:
        if needle not in err:
            fail(f"{label}: missing stderr {needle!r}", p)
    return p


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", extra=text)


def run_native(binary, label, cwd=None, env=None, expected=None):
    p = subprocess.run([str(binary)], cwd=str(cwd or ROOT),
                       env=env if env is not None else clean_env(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        fail(f"{label}: nonzero exit", p)
    if expected is not None and p.stdout != expected:
        fail(f"{label}: output mismatch", p,
             f"expected {expected!r}")
    if p.stderr:
        fail(f"{label}: unexpected stderr", p)
    return p


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def tamper_same_len(path, old, new):
    data = path.read_bytes()
    if len(old) != len(new) or data.count(old) != 1:
        fail(f"cannot tamper {path}: expected unique {old!r}")
    path.write_bytes(data.replace(old, new, 1))


A_SRC = '''(anl 1
  (module demo.liba)
  (fn add2 (params (a i32) (b i32)) (ret i32) (effects) (export c)
    (return (add a b))))
'''

B_SRC = '''(anl 1
  (module demo.libb)
  (import "liba.anh" (only add2))
  (fn mul_add (params (x i32) (y i32) (z i32)) (ret i32) (effects)
    (return (add (call add2 x y) z))))
'''

APP_SRC = '''(anl 1
  (module demo.app)
  (import "libb.anh" (only mul_add))
  (fn main (params) (ret u32) (effects io)
    (println (call mul_add (const i32 2) (const i32 3) (const i32 4)))
    (println (call mul_add (const i32 20) (const i32 22) (const i32 8)))
    (return (const u32 0))))
'''

APP_EXPECTED = b"9\n50\n"


def write_sources(d):
    d.mkdir(parents=True, exist_ok=True)
    (d / "liba.anl").write_text(A_SRC)
    (d / "libb.anl").write_text(B_SRC)
    (d / "app.anl").write_text(APP_SRC)


def dep_contract(anh_text):
    m = re.search(r'\(dep demo\.liba \(contract "([0-9a-f]{64})"\) '
                  r'\(codegen "([0-9a-f]{64})"\)\)', anh_text)
    if not m:
        fail("missing dep entry in .anh", extra=anh_text)
    return m.group(1), m.group(2)


with tempfile.TemporaryDirectory(prefix="anl-native-dep-") as td_raw:
    tmp = Path(td_raw)

    # 1. Static .anlo chain: A exports add2; B imports liba.anh and exports
    #    mul_add; consumer imports only libb.anh with no library sources or
    #    A.anh present and links A transitively from B's dependency metadata.
    sta = tmp / "static_src"
    write_sources(sta)
    ok(["anlo", sta / "liba.anl", "-o", sta / "liba.anlo",
        "--anh", sta / "liba.anh"], "static A anlo")
    a_anh = (sta / "liba.anh").read_text()
    if "(deps" in a_anh:
        fail("module without deps emitted deps section", extra=a_anh)
    ok(["anh", "--native", sta / "libb.anl", "-o", sta / "libb_interface.anh"],
       "static B anh --native")
    b_anh_bytes = (sta / "libb_interface.anh").read_bytes()
    ok(["anh", "--native", sta / "libb.anl", "-o",
        sta / "libb_interface2.anh"], "static B anh --native #2")
    if (sta / "libb_interface2.anh").read_bytes() != b_anh_bytes:
        fail("B native .anh is not deterministic with deps")
    b_anh_text = b_anh_bytes.decode()
    a_contract, a_codegen = dep_contract(b_anh_text)
    if a_contract not in a_anh:
        fail("B .anh dependency contract does not match A.anh", extra=b_anh_text)
    ok(["anh", "--check", sta / "libb_interface.anh", sta / "libb.anl"],
       "static B anh --check")
    ok(["check", sta / "libb.anl"], "static B check")
    ok(["anlo", sta / "libb.anl", "-o", sta / "libb.anlo",
        "--anh", sta / "libb.anh"], "static B anlo")
    if (sta / "libb.anh").read_bytes() != b_anh_bytes:
        fail("anlo companion .anh differs from anh --native")
    b_anlo_bytes = (sta / "libb.anlo").read_bytes()
    if b"dep=demo.liba:" + a_contract.encode() not in b_anlo_bytes:
        fail("B .anlo metadata missing dep record")
    nm = tool(["nm", sta / "libb.anlo"], "nm static B").stdout.decode()
    if "demo__libb__mul_add" not in nm or "demo__liba__add2" not in nm:
        fail("B .anlo symbols missing root export or dependency reference",
             extra=nm)
    if " T " not in nm or " U demo__liba__add2" not in nm:
        fail("B .anlo dependency should be an undefined symbol", extra=nm)
    if " U " not in nm or "anl_abi_v1_l1_" not in nm:
        fail("B .anlo missing ABI guard reference", extra=nm)
    if len([ln for ln in nm.splitlines()
            if "anl_abi_v1_l1_" in ln and " U " in ln]) < 1:
        fail("B .anlo missing undefined dependency guard symbol", extra=nm)

    # Consumer directory: B.anh + B.anlo + A.anlo only (no sources, no A.anh).
    cons = tmp / "static_consumer"
    cons.mkdir()
    shutil.copyfile(sta / "libb.anh", cons / "libb.anh")
    shutil.copyfile(sta / "libb.anlo", cons / "libb.anlo")
    shutil.copyfile(sta / "liba.anlo", cons / "liba.anlo")
    shutil.copyfile(sta / "app.anl", cons / "app.anl")
    ok(["check", cons / "app.anl"], "static consumer check")
    ok(["build", cons / "app.anl", "-o", cons / "app"],
       "static consumer build")
    run_native(cons / "app", "static consumer app", cwd=cons,
               expected=APP_EXPECTED)
    ok(["native-run", cons / "app.anl"], "static consumer native-run",
       cwd=cons, stdout_contains=APP_EXPECTED)

    # 1b. `.anla` archive dependency resolution: replace A's static binary
    #     with a deterministic liba.anla archive (no .anlo/.anh).
    anla_dir = tmp / "static_anla_consumer"
    anla_dir.mkdir()
    ok(["anla", "create", sta / "liba.anlo", "--anh", sta / "liba.anh",
        "-o", anla_dir / "liba.anla"], "create A anla")
    shutil.copyfile(sta / "libb.anh", anla_dir / "libb.anh")
    shutil.copyfile(sta / "libb.anlo", anla_dir / "libb.anlo")
    shutil.copyfile(sta / "app.anl", anla_dir / "app.anl")
    ok(["build", anla_dir / "app.anl", "-o", anla_dir / "app"],
       "anla consumer build")
    run_native(anla_dir / "app", "anla consumer app", cwd=anla_dir,
               expected=APP_EXPECTED)

    # 1c. Consumer cache invalidation when only A's implementation changes
    #     (same interface/contract, new binary bytes).
    cache_dir = tmp / "cache_consumer"
    cache_dir.mkdir()
    shutil.copyfile(sta / "libb.anh", cache_dir / "libb.anh")
    shutil.copyfile(sta / "libb.anlo", cache_dir / "libb.anlo")
    shutil.copyfile(sta / "liba.anlo", cache_dir / "liba.anlo")
    shutil.copyfile(sta / "app.anl", cache_dir / "app.anl")
    ok(["build", cache_dir / "app.anl", "-o", cache_dir / "app"],
       "cache consumer first build")
    cached = ok(["build", cache_dir / "app.anl", "-o", cache_dir / "app"],
                "cache consumer cached build", stderr_contains=b"up to date")
    a_changed = cache_dir / "liba_changed.anl"
    a_changed.write_text(A_SRC.replace("(add a b)", "(sub a b)"))
    shutil.copyfile(cache_dir / "liba.anlo", cache_dir / "liba_old.anlo")
    ok(["anlo", a_changed, "-o", cache_dir / "liba_new.anlo",
        "--anh", cache_dir / "liba_new.anh"], "rebuild changed A")
    if (cache_dir / "liba_new.anh").read_text() != (sta / "liba.anh").read_text():
        fail("implementation-only A change altered A.anh")
    shutil.copyfile(cache_dir / "liba_new.anlo", cache_dir / "liba.anlo")
    p = ok(["build", cache_dir / "app.anl", "-o", cache_dir / "app"],
           "cache consumer relink after A impl change")
    if b"up to date" in p.stderr:
        fail("consumer cache did not invalidate on dependency bytes change", p)
    run_native(cache_dir / "app", "cache consumer app after A change",
               cwd=cache_dir, expected=b"3\n6\n")

    # 2. Dynamic .anl.so chain: B DT_NEEDED liba.anl.so + RUNPATH $ORIGIN,
    #    B references A's ABI guard symbol; consumer only imports B.anh and
    #    runs with just libaries beside the executable.
    dyn = tmp / "dynamic_src"
    write_sources(dyn)
    ok(["build", "--anl-shared", dyn / "liba.anl", "-o",
        dyn / "liba.anl.so", "--anh", dyn / "liba.anh"], "dynamic A .so")
    ok(["build", "--anl-shared", dyn / "libb.anl", "-o",
        dyn / "libb.anl.so", "--anh", dyn / "libb.anh"], "dynamic B .so")
    b_so_bytes = (dyn / "libb.anl.so").read_bytes()
    b_dyn_anh = (dyn / "libb.anh").read_bytes()
    if b_so_bytes == b_anlo_bytes:
        fail("sanity: dynamic and static B artifacts unexpectedly identical")
    rd = tool(["readelf", "-d", dyn / "libb.anl.so"],
              "readelf dynamic B").stdout.decode()
    for needle in ("libb.anl.so", "liba.anl.so", "libanlangrt.so.1",
                   "$ORIGIN"):
        if needle not in rd:
            fail(f"B .anl.so missing ELF metadata {needle!r}", extra=rd)
    nmd = tool(["nm", "-D", dyn / "libb.anl.so"],
               "nm dynamic B").stdout.decode()
    if " T demo__libb__mul_add" not in nmd:
        fail("B .so missing own export", extra=nmd)
    a_guard = f"anl_abi_v1_l1_{a_contract}_{a_codegen}"
    if a_guard not in nmd:
        fail("B .so missing dependency ABI guard reference", extra=nmd)
    b_contract = re.search(r'\(contract-hash "([0-9a-f]{64})"\)',
                           b_anh_text)
    b_codegen = re.search(r'\(codegen-hash "([0-9a-f]{64})"\)',
                          b_anh_text)
    if b_contract is None or b_codegen is None:
        fail("cannot parse B .anh hashes", extra=b_anh_text)
    own_guard = (f"anl_abi_v1_l1_{b_contract.group(1)}_"
                 f"{b_codegen.group(1)}")
    if " B " + own_guard not in nmd:
        fail("B .so missing own guard definition", extra=nmd)

    dyn_cons = tmp / "dynamic_consumer"
    dyn_cons.mkdir()
    shutil.copyfile(dyn / "libb.anh", dyn_cons / "libb.anh")
    shutil.copyfile(dyn / "libb.anl.so", dyn_cons / "libb.anl.so")
    shutil.copyfile(dyn / "liba.anl.so", dyn_cons / "liba.anl.so")
    shutil.copyfile(RUNTIME_SO, dyn_cons / "libanlangrt.so.1")
    shutil.copyfile(dyn / "app.anl", dyn_cons / "app.anl")
    ok(["build", dyn_cons / "app.anl", "-o", dyn_cons / "app"],
       "dynamic consumer build")
    run_native(dyn_cons / "app", "dynamic consumer app", cwd=dyn_cons,
               expected=APP_EXPECTED)
    ok(["native-run", dyn_cons / "app.anl"], "dynamic consumer native-run",
       cwd=dyn_cons, stdout_contains=APP_EXPECTED)

    # Deterministic rebuild across independent directories.
    dyn2 = tmp / "dynamic_rebuild"
    write_sources(dyn2)
    ok(["build", "--anl-shared", dyn2 / "liba.anl", "-o",
        dyn2 / "liba.anl.so", "--anh", dyn2 / "liba.anh"], "rebuild A .so")
    ok(["build", "--anl-shared", dyn2 / "libb.anl", "-o",
        dyn2 / "libb.anl.so", "--anh", dyn2 / "libb.anh"], "rebuild B .so")
    if (dyn2 / "libb.anl.so").read_bytes() != b_so_bytes:
        fail("B .anl.so with dependency is not deterministic across dirs")
    if (dyn2 / "libb.anh").read_bytes() != b_dyn_anh:
        fail("B .anh with dependency is not deterministic across dirs")

    # 3. Missing dependency diagnostics and no stale artifacts.
    miss = tmp / "missing_dep"
    write_sources(miss)
    ok(["anlo", miss / "liba.anl", "-o", miss / "liba.anlo",
        "--anh", miss / "liba.anh"], "missing fixture A")
    (miss / "liba.anlo").unlink()
    for cmd, label in [
        (["anh", "--native", miss / "libb.anl", "-o", miss / "mb.anh"],
         "missing dep anh --native"),
        (["anlo", miss / "libb.anl", "-o", miss / "mb.anlo"],
         "missing dep anlo"),
        (["build", "--anl-shared", miss / "libb.anl", "-o",
          miss / "mb.anl.so"], "missing dep anl-shared"),
    ]:
        bad(cmd, label, ["native library not found"])
    for artifact in ("mb.anh", "mb.anlo", "mb.anl.so"):
        if (miss / artifact).exists():
            fail(f"missing dependency wrote {artifact}")
    cons_miss = tmp / "consumer_missing_dep"
    cons_miss.mkdir()
    shutil.copyfile(sta / "libb.anh", cons_miss / "libb.anh")
    shutil.copyfile(sta / "libb.anlo", cons_miss / "libb.anlo")
    shutil.copyfile(sta / "app.anl", cons_miss / "app.anl")
    bad(["build", cons_miss / "app.anl", "-o", cons_miss / "app"],
        "consumer missing transitive dep",
        ["native dependency demo.liba not found"])

    # 4. Tampered/mismatched dependency rejection.
    tamper = tmp / "tamper_dep"
    write_sources(tamper)
    ok(["anlo", tamper / "liba.anl", "-o", tamper / "liba.anlo",
        "--anh", tamper / "liba.anh"], "tamper fixture A")
    # 4a. Tamper A binary metadata contract -> B build rejected.
    bad_a = tmp / "tamper_a_meta"
    bad_a.mkdir()
    shutil.copyfile(tamper / "liba.anh", bad_a / "liba.anh")
    shutil.copyfile(tamper / "liba.anlo", bad_a / "liba.anlo")
    shutil.copyfile(tamper / "libb.anl", bad_a / "libb.anl")
    data = (bad_a / "liba.anlo").read_bytes()
    old = b"contract=" + a_contract.encode()
    if data.count(old) != 1:
        fail("cannot locate contract in A .anlo metadata")
    bad_contract = (b"0" if a_contract[0] != 0 else b"1") + a_contract[1:].encode()
    tamper_same_len(bad_a / "liba.anlo", old,
                    b"contract=" + bad_contract)
    bad(["anlo", bad_a / "libb.anl", "-o", bad_a / "libb.anlo"],
        "tampered dependency contract",
        ["native library mismatch", "contract hash mismatch"])
    if (bad_a / "libb.anlo").exists():
        fail("tampered dependency wrote .anlo")
    # 4b. Dependency ABI target mismatch -> B build rejected.
    bad_abi = tmp / "tamper_a_abi"
    bad_abi.mkdir()
    shutil.copyfile(tamper / "liba.anh", bad_abi / "liba.anh")
    shutil.copyfile(tamper / "liba.anlo", bad_abi / "liba.anlo")
    shutil.copyfile(tamper / "libb.anl", bad_abi / "libb.anl")
    tamper_same_len(bad_abi / "liba.anlo", b"target=x86_64-pc-linux-gnu",
                    b"target=x86_64-pc-linux-gnx")
    bad(["anh", "--native", bad_abi / "libb.anl"],
        "dependency ABI target mismatch",
        ["native library ABI mismatch", "target mismatch"])
    # 4c. Tampered consumer dependency binary metadata -> rejected.
    bad_cons = tmp / "tamper_consumer"
    bad_cons.mkdir()
    shutil.copyfile(sta / "libb.anh", bad_cons / "libb.anh")
    shutil.copyfile(sta / "libb.anlo", bad_cons / "libb.anlo")
    shutil.copyfile(sta / "liba.anlo", bad_cons / "liba.anlo")
    shutil.copyfile(sta / "app.anl", bad_cons / "app.anl")
    data = (bad_cons / "liba.anlo").read_bytes()
    if data.count(old) != 1:
        fail("cannot locate contract in consumer A .anlo")
    bad_cons_data = data.replace(old, b"contract=" + bad_contract, 1)
    (bad_cons / "liba.anlo").write_bytes(bad_cons_data)
    bad(["build", bad_cons / "app.anl", "-o", bad_cons / "app"],
        "consumer tampered dependency metadata",
        ["native dependency demo.liba mismatch", "contract hash mismatch"])
    if (bad_cons / "app").exists():
        fail("consumer tampered dependency wrote app")
    # 4d. Tamper B binary dep record / B.anh dep record.
    bad_b = tmp / "tamper_b_meta"
    bad_b.mkdir()
    shutil.copyfile(sta / "libb.anh", bad_b / "libb.anh")
    shutil.copyfile(sta / "libb.anlo", bad_b / "libb.anlo")
    shutil.copyfile(sta / "liba.anlo", bad_b / "liba.anlo")
    shutil.copyfile(sta / "app.anl", bad_b / "app.anl")
    tamper_same_len(bad_b / "libb.anlo", b"dep=demo.liba:", b"dep=demo.libb:")
    bad(["build", bad_b / "app.anl", "-o", bad_b / "app"],
        "tampered B binary dep record",
        ["native library mismatch",
         "dependency demo.liba declared by interface is missing"])
    bad_b_anh = tmp / "tamper_b_anh"
    bad_b_anh.mkdir()
    anh_text = b_anh_text
    old_dep = f'(contract "{a_contract}")'.encode()
    new_contract = "0" if a_contract[0] != "0" else "1"
    new_contract += a_contract[1:]
    tampered = anh_text.encode().replace(
        old_dep, f'(contract "{new_contract}")'.encode(), 1)
    (bad_b_anh / "libb.anh").write_bytes(tampered)
    shutil.copyfile(sta / "libb.anl", bad_b_anh / "libb.anl")
    shutil.copyfile(sta / "liba.anh", bad_b_anh / "liba.anh")
    bad(["anh", "--check", bad_b_anh / "libb.anh", bad_b_anh / "libb.anl"],
        "tampered B.anh dep record", ["contract hash mismatch"])

    # 5. Cyclic native dependency rejection (root imports B.anh whose deps
    #    record points back at root module demo.liba).
    cyc = tmp / "cycle"
    write_sources(cyc)
    ok(["anlo", cyc / "liba.anl", "-o", cyc / "liba.anlo",
        "--anh", cyc / "liba.anh"], "cycle fixture A")
    ok(["anlo", cyc / "libb.anl", "-o", cyc / "libb.anlo",
        "--anh", cyc / "libb.anh"], "cycle fixture B")
    (cyc / "liba.anl").write_text('''(anl 1
  (module demo.liba)
  (import "libb.anh" (only mul_add))
  (fn add2 (params (a i32) (b i32)) (ret i32) (effects)
    (return (add a b))))
''')
    bad(["anlo", cyc / "liba.anl", "-o", cyc / "liba_cyc.anlo"],
        "cyclic native dependency", ["cyclic native module dependency"])

    # 6. Dependency contract change updates B's .anh deps/contract binding.
    chg = tmp / "contract_change"
    write_sources(chg)
    ok(["anlo", chg / "liba.anl", "-o", chg / "liba.anlo",
        "--anh", chg / "liba.anh"], "contract change A")
    ok(["anlo", chg / "libb.anl", "-o", chg / "libb.anlo",
        "--anh", chg / "libb.anh"], "contract change B")
    old_b_anh = (chg / "libb.anh").read_bytes()
    (chg / "liba.anl").write_text(A_SRC.replace(
        "(return (add a b))))",
        "(return (add a b)))\n  (fn extra (params) (ret u32) (effects) "
        "(return (const u32 7))))"))
    ok(["anlo", chg / "liba.anl", "-o", chg / "liba.anlo",
        "--anh", chg / "liba.anh"], "contract change A2")
    ok(["anlo", chg / "libb.anl", "-o", chg / "libb.anlo",
        "--anh", chg / "libb.anh"], "contract change B2")
    if (chg / "libb.anh").read_bytes() == old_b_anh:
        fail("dependency interface change did not alter B .anh deps/contract")
    # Old B.anh with new B binary must mismatch.
    split = tmp / "contract_change_mismatch"
    split.mkdir()
    (split / "libb.anh").write_bytes(old_b_anh)
    shutil.copyfile(chg / "libb.anlo", split / "libb.anlo")
    shutil.copyfile(chg / "liba.anlo", split / "liba.anlo")
    shutil.copyfile(chg / "app.anl", split / "app.anl")
    bad(["build", split / "app.anl", "-o", split / "app"],
        "old B.anh vs new B binary",
        ["native library mismatch", "contract hash mismatch"])

    # 7. ASan/LSan on the static consumer executable.
    if LIBASAN:
        asan = subprocess.run(
            [str(cons / "app")], cwd=str(cons),
            env=clean_env({"LD_PRELOAD": LIBASAN,
                           "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=0"}),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if asan.returncode != 0 or asan.stdout != APP_EXPECTED:
            fail("static dependency helper ASan/LSan run failed", asan)
        check_sanitizer("static dependency helper ASan/LSan", asan.stderr)
    else:
        print("skip: libasan not found; native ASan/LSan run skipped")

    # 8. Sanitized compiler for the new dependency scan/metadata paths.
    if ANLANG_SAN.is_file():
        san_env = clean_env({
            "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=0",
            "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1",
        })
        san_anh = tmp / "san_b.anh"
        p = run(["anh", "--native", sta / "libb.anl", "-o", san_anh],
                env=san_env, exe=ANLANG_SAN)
        if p.returncode != 0:
            fail("sanitized compiler anh --native with deps failed", p)
        if san_anh.read_bytes() != b_anh_bytes:
            fail("sanitized compiler .anh differs with deps")
        check_sanitizer("sanitized anh --native deps", p.stderr)
        p = run(["check", sta / "libb.anl"], env=san_env, exe=ANLANG_SAN)
        if p.returncode != 0 or b"check ok: demo.libb" not in p.stdout:
            fail("sanitized compiler check with deps failed", p)
        check_sanitizer("sanitized check deps", p.stderr)
        p = run(["anlo", sta / "libb.anl", "-o", tmp / "san_b.anlo"],
                env=san_env, exe=ANLANG_SAN)
        if p.returncode != 0:
            fail("sanitized compiler anlo with deps failed", p)
        check_sanitizer("sanitized anlo deps", p.stderr)
    else:
        print("skip: sanitized compiler not built")

print("NATIVE_MODULE_ABI_DEP_OK")
