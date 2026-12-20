#!/usr/bin/env python3
"""Verify in-place bytes SIMD primitives on interpreter and native backends:
bytes.xor_pattern, bytes.copy_from_str, bytes.load_u64_le, bytes.store_u64_le."""
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
U64_MAX = (1 << 64) - 1
TMP = Path(tempfile.mkdtemp(prefix="anlbytesprims3-"))


def anl_lit(data):
    out = ['"']
    for b in data:
        if b == 34:
            out.append('\\"')
        elif b == 92:
            out.append("\\\\")
        elif b == 10:
            out.append("\\n")
        elif b == 13:
            out.append("\\r")
        elif b == 9:
            out.append("\\t")
        elif b < 0x20 or b == 0x7F:
            out.append("\\u{%x}" % b)
        else:
            out.append(chr(b))
    out.append('"')
    return "".join(out)


def fail(msg, extra=b""):
    print(msg)
    if extra:
        sys.stdout.buffer.write(extra)
        if not extra.endswith(b"\n"):
            print()
    sys.exit(1)


def run_interp(path):
    ri = subprocess.run([str(ANLANG), "run", str(path)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        fail(f"{path.name}: interpreter failed rc={ri.returncode}",
             ri.stderr + ri.stdout)
    out = ri.stdout
    if out.endswith(b"0\n"):
        out = out[:-2]
    return out


def build_and_run(path, name, cpu):
    exe = TMP / f"{name}_{cpu}.bin"
    rb = subprocess.run([str(ANLANG), "build", str(path), "-o", str(exe),
                         "--cpu", cpu],
                        cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rb.returncode != 0:
        fail(f"{name}: {cpu} build failed rc={rb.returncode}",
             rb.stderr + rb.stdout)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rn.returncode != 0:
        fail(f"{name}: {cpu} run failed rc={rn.returncode}", rn.stderr)
    return rn.stdout, exe


def run_all(name, source, expected):
    path = TMP / (name + ".anl")
    path.write_bytes(source.encode("latin-1"))
    interp = run_interp(path)
    if interp != expected:
        fail(f"{name}: interpreter output mismatch",
             b"got:\n" + interp[:4000] + b"\nexpected:\n" + expected[:4000])
    for cpu in ("baseline", "native"):
        out, _ = build_and_run(path, name, cpu)
        if out != expected:
            fail(f"{name}: {cpu} output mismatch",
                 b"got:\n" + out[:4000] + b"\nexpected:\n" + expected[:4000])
        if out != interp:
            fail(f"{name}: interpreter/{cpu} outputs differ")


def ref_xor(data, off, count, pat):
    buf = bytearray(data)
    hlen = len(buf)
    if off > hlen or count > hlen - off:
        return False, bytes(buf)
    if count and pat:
        plen = len(pat)
        for i in range(count):
            buf[off + i] ^= pat[i % plen]
    return True, bytes(buf)


def ref_copy(data, dst, src, start, end):
    buf = bytearray(data)
    slen = len(src)
    s0 = min(start, slen)
    e0 = min(end, slen)
    if s0 > e0:
        s0 = e0
    cnt = e0 - s0
    hlen = len(buf)
    if dst > hlen or cnt > hlen - dst:
        return False, bytes(buf)
    buf[dst:dst + cnt] = src[s0:e0]
    return True, bytes(buf)


def add_xor_case(cases, exp, idx, data, off, count, pat):
    lines = []
    lines.append(f'    (let hx{idx} (bytes.new (const u64 1)))')
    lines.append(f'    (let ax{idx} (bytes.append_str hx{idx} {anl_lit(data)}))')
    lines.append(
        f'    (call println_bool (bytes.xor_pattern hx{idx} (const u64 {off}) '
        f'(const u64 {count}) {anl_lit(pat)}))')
    ok, out = ref_xor(data, off, count, pat)
    exp.append(b"true\n" if ok else b"false\n")
    lines.append(f'    (call println_string (bytes.to_string hx{idx}))')
    exp.append(out + b"\n")
    lines.append(f'    (bytes.free hx{idx})')
    lines.append(f'    (drop ax{idx})')
    cases.append(lines)


def add_copy_case(cases, exp, idx, data, dst, src, start, end):
    lines = []
    lines.append(f'    (let hc{idx} (bytes.new (const u64 1)))')
    lines.append(f'    (let ac{idx} (bytes.append_str hc{idx} {anl_lit(data)}))')
    lines.append(
        f'    (call println_bool (bytes.copy_from_str hc{idx} (const u64 {dst}) '
        f'{anl_lit(src)} (const u64 {start}) (const u64 {end})))')
    ok, out = ref_copy(data, dst, src, start, end)
    exp.append(b"true\n" if ok else b"false\n")
    lines.append(f'    (call println_string (bytes.to_string hc{idx}))')
    exp.append(out + b"\n")
    lines.append(f'    (bytes.free hc{idx})')
    lines.append(f'    (drop ac{idx})')
    cases.append(lines)


def add_store_case(cases, exp, idx, data, off, value):
    lines = []
    lines.append(f'    (let hs{idx} (bytes.new (const u64 1)))')
    lines.append(f'    (let as{idx} (bytes.append_str hs{idx} {anl_lit(data)}))')
    lines.append(
        f'    (call println_bool (bytes.store_u64_le hs{idx} '
        f'(const u64 {off}) (const u64 {value})))')
    hlen = len(data)
    ok = off <= hlen and hlen - off >= 8
    buf = bytearray(data)
    if ok:
        buf[off:off + 8] = value.to_bytes(8, "little")
    exp.append(b"true\n" if ok else b"false\n")
    lines.append(f'    (call println_string (bytes.to_string hs{idx}))')
    exp.append(bytes(buf) + b"\n")
    lines.append(f'    (bytes.free hs{idx})')
    lines.append(f'    (drop as{idx})')
    cases.append(lines)


def add_load_case(cases, exp, idx, data, off, default):
    lines = []
    lines.append(f'    (let hl{idx} (bytes.new (const u64 1)))')
    lines.append(f'    (let al{idx} (bytes.append_str hl{idx} {anl_lit(data)}))')
    lines.append(
        f'    (call println_u64 (bytes.load_u64_le hl{idx} '
        f'(const u64 {off}) (const u64 {default})))')
    hlen = len(data)
    if off <= hlen and hlen - off >= 8:
        val = int.from_bytes(data[off:off + 8], "little")
    else:
        val = default
    exp.append(str(val).encode() + b"\n")
    lines.append(f'    (bytes.free hl{idx})')
    lines.append(f'    (drop al{idx})')
    cases.append(lines)


def build_source():
    rng = random.Random(0xB17E5)
    cases = []
    exp = []
    idx = 0

    # Deterministic boundary cases for xor_pattern.
    xor_cases = [
        (b"", 0, 0, b""),
        (b"", 0, 0, b"a"),
        (b"", 1, 0, b"a"),
        (b"abc", 0, 0, b""),
        (b"abc", 3, 0, b"K"),
        (b"abc", 4, 0, b"K"),
        (b"abc", 2, 2, b"K"),
        (b"abcdef", 0, 6, b"\x00"),
        (b"abcdef", 0, 6, b"\xff"),
        (b"abcdef", 0, 6, b"ABCD"),
        (b"abcdef", 1, 5, b"ABCD"),
        (b"abcdef", 0, 6, b"0123456789abcdef"),
        (b"abcdef", 0, 6, b"0123456789abcdefg"),
        (b"abcdef", 0, 7, b"ABCD"),
        (b"abcdef", 7, 1, b"ABCD"),
        (b"abcdef", 1, U64_MAX, b"ABCD"),
        (b"abcdef", U64_MAX, 0, b"ABCD"),
        (b"0123456789abcdef0123456789abcdef", 0, 32, b"WXYZ"),
        (bytes(range(32)), 0, 32, b"WXYZ"),
        (bytes(range(32)), 4, 28, b"AB"),
        (bytes(range(33)), 1, 32, b"0123456789abcdef"),
        (bytes(range(65)), 2, 63, b"0123456789abcdefg"),
        (bytes(range(65)), 0, 65, b"z"),
    ]
    for data, off, count, pat in xor_cases:
        add_xor_case(cases, exp, idx, data, off, count, pat)
        idx += 1

    # Random xor_pattern cases covering all pattern lengths and boundary shapes.
    pat_lens = [1, 2, 3, 4, 5, 7, 8, 15, 16, 17, 31, 32, 33]
    lengths = [0, 1, 2, 3, 4, 7, 15, 16, 17, 31, 32, 33, 47, 63, 64, 65, 96, 100]
    for t in range(45):
        data = bytes(rng.randrange(0, 256) for _ in range(rng.choice(lengths)))
        plen = rng.choice(pat_lens)
        pat = bytes(rng.randrange(0, 256) for _ in range(plen))
        if t % 13 == 0:
            pat = b""
        hlen = len(data)
        mode = t % 7
        if mode == 0:
            off, count = 0, hlen
        elif mode == 1:
            off = hlen
            count = 0
        elif mode == 2:
            off = rng.randrange(0, hlen + 1) if hlen else 0
            count = rng.randrange(0, hlen - off + 1)
        elif mode == 3:
            off = rng.randrange(0, hlen + 1) if hlen else 0
            count = min(32, hlen - off)
        elif mode == 4:
            off = rng.randrange(0, hlen + 1) if hlen else 0
            count = rng.randrange(0, min(8, hlen - off) + 1)
        elif mode == 5:
            off = hlen + rng.randrange(1, 4)
            count = rng.randrange(0, 4)
        else:
            off = rng.randrange(0, hlen + 1) if hlen else 0
            count = hlen - off + rng.randrange(1, 4)
        add_xor_case(cases, exp, idx, data, off, count, pat)
        idx += 1

    # copy_from_str boundary and truncation cases.
    copy_cases = [
        (b"", 0, b"", 0, 0),
        (b"", 0, b"abc", 0, 3),
        (b"", 1, b"abc", 0, 3),
        (b"abcd", 0, b"", 0, 0),
        (b"abcd", 4, b"abc", 0, 3),
        (b"abcd", 4, b"", 0, 0),
        (b"abcd", 5, b"ab", 0, 2),
        (b"abcd", 0, b"abcdef", 0, 6),
        (b"abcd", 0, b"abcdef", 0, 4),
        (b"abcd", 0, b"abcdef", 4, 9),
        (b"abcd", 0, b"abcdef", 4, 2),
        (b"abcd", 0, b"abcdef", 10, 2),
        (b"abcd", 1, b"abcdef", 2, 5),
        (b"abcd", 2, b"abcdef", 2, 5),
        (b"abcd", 4, b"abcdef", 2, 5),
        (b"abcd", U64_MAX, b"abcdef", 0, 1),
        (b"abcd", 0, b"abcdef", U64_MAX, U64_MAX),
        (b"0123456789abcdef", 5, b"0123456789abcdef", 0, 8),
        (b"0123456789abcdef", 0, b"0123456789abcdef", 3, 3),
    ]
    for data, dst, src, start, end in copy_cases:
        add_copy_case(cases, exp, idx, data, dst, src, start, end)
        idx += 1
    for t in range(25):
        data = bytes(rng.randrange(0, 256) for _ in range(rng.choice(lengths)))
        src = bytes(rng.randrange(0, 256) for _ in range(rng.choice(lengths)))
        hlen, slen = len(data), len(src)
        dst = rng.choice([0, hlen, hlen + 1, U64_MAX,
                          rng.randrange(0, hlen + 1) if hlen else 0])
        start = rng.choice([0, 1, slen, slen + 1, U64_MAX,
                            rng.randrange(0, slen + 2) if slen else 0])
        end = rng.choice([0, 1, slen, slen + 1, U64_MAX,
                          rng.randrange(0, slen + 2) if slen else 0])
        add_copy_case(cases, exp, idx, data, dst, src, start, end)
        idx += 1

    # load_u64_le / store_u64_le boundary and unaligned cases.
    lbs = [0, 1, 7, 8, 9, 16, 17, 23, 32, 64]
    vals = [0, 1, 0x0102030405060708, 0xFFFFFFFFFFFFFFFF, 0x8000000000000000]
    defaults = [0, 42, 0x1122334455667788, U64_MAX]
    for t, data in enumerate(bytes(rng.randrange(0, 256) for _ in range(n))
                             for n in lbs):
        hlen = len(data)
        if hlen >= 8:
            offs = sorted({0, 1, hlen - 8, hlen - 7, hlen, hlen + 1, U64_MAX})
        else:
            offs = sorted({0, hlen, hlen + 1, U64_MAX})
        for k, off in enumerate(offs):
            add_load_case(cases, exp, idx, data, off, defaults[(t + k) % len(defaults)])
            idx += 1
            val = vals[(t + k) % len(vals)] if (t + k) % 3 else rng.getrandbits(64)
            add_store_case(cases, exp, idx, data, off, val)
            idx += 1
        # round-trip store then load through one buffer
        if hlen >= 8:
            val = rng.getrandbits(64)
            off = rng.randrange(0, hlen - 7)
            lines = [
                f'    (let hr{idx} (bytes.new (const u64 1)))',
                f'    (let ar{idx} (bytes.append_str hr{idx} {anl_lit(data)}))',
                f'    (call println_bool (bytes.store_u64_le hr{idx} (const u64 {off}) (const u64 {val})))',
                f'    (call println_u64 (bytes.load_u64_le hr{idx} (const u64 {off}) (const u64 12345)))',
                f'    (call println_string (bytes.to_string hr{idx}))',
                f'    (bytes.free hr{idx})',
                f'    (drop ar{idx})',
            ]
            buf = bytearray(data)
            buf[off:off + 8] = val.to_bytes(8, "little")
            exp.extend([b"true\n", str(val).encode() + b"\n", bytes(buf) + b"\n"])
            cases.append(lines)
            idx += 1

    # Invalid handle behavior.
    cases.append([
        '    (call println_bool (bytes.xor_pattern (const i64 0) (const u64 0) (const u64 0) ""))',
        '    (call println_bool (bytes.copy_from_str (const i64 0) (const u64 0) "abc" (const u64 0) (const u64 1)))',
        '    (call println_bool (bytes.store_u64_le (const i64 -1) (const u64 0) (const u64 7)))',
        '    (call println_u64 (bytes.load_u64_le (const i64 0) (const u64 0) (const u64 777)))',
        '    (call println_u64 (bytes.load_u64_le (const i64 -1) (const u64 0) (const u64 888)))',
    ])
    exp.extend([b"false\n", b"false\n", b"false\n", b"777\n", b"888\n"])

    # Group cases into small functions to stay below the frontend variable cap.
    chunks = []
    cur = []
    lets = 0
    ncases = 0
    for case in cases:
        nlet = sum(1 for ln in case if ln.startswith('    (let '))
        if cur and (lets + nlet > 12 or ncases >= 6):
            chunks.append(cur)
            cur = []
            lets = 0
            ncases = 0
        cur.extend(case)
        lets += nlet
        ncases += 1
    if cur:
        chunks.append(cur)

    lines = [
        '(anl 1 (module bytesprims3)',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_bool))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    ]
    for k, chunk in enumerate(chunks):
        lines.append(f'  (fn case{k} (params) (ret unit) (effects io alloc)')
        lines.extend(chunk)
        lines.append('    (return (const unit)))')
    lines.append('  (fn main (params) (ret u32) (effects io alloc)')
    for k in range(len(chunks)):
        lines.append(f'    (call case{k})')
    lines.append('    (return (const u32 0))))')
    src = "\n".join(lines) + "\n"
    return src, b"".join(exp)


def check_negative():
    cases = [
        ("neg_xor_off_type", '''(anl 1 (module negxoroff)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.xor_pattern h (const u32 0) (const u64 1) "k"))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_copy_start_type", '''(anl 1 (module negcopy)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.copy_from_str h (const u64 0) "abc" (const u32 0) (const u64 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_load_default_type", '''(anl 1 (module negload)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.load_u64_le h (const u64 0) (const u32 0)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_store_value_type", '''(anl 1 (module negstore)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.store_u64_le h (const u64 0) (const i64 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_xor_effect", '''(anl 1 (module negeffect)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (bytes.xor_pattern h (const u64 0) (const u64 0) "ab"))
    (return (const u32 0))))
''', b"effect"),
        ("neg_store_effect", '''(anl 1 (module negeffect2)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (bytes.store_u64_le h (const u64 0) (const u64 1)))
    (return (const u32 0))))
''', b"effect"),
    ]
    for name, source, needle in cases:
        path = TMP / (name + ".anl")
        path.write_bytes(source.encode("latin-1"))
        r = subprocess.run([str(ANLANG), "check", str(path)], cwd=str(ROOT),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        diag = r.stdout + r.stderr
        if r.returncode == 0 or needle.lower() not in diag.lower():
            fail(f"{name}: expected check failure containing {needle!r}", diag)


def evidence_source():
    return f'''(anl 1 (module bytesprims3evidence)
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn kernel_xor (params (p string) (n u64)) (ret bool) (effects io alloc)
    (let b (bytes.new (const u64 8)))
    (let a (bytes.append_str b p))
    (let r (bytes.xor_pattern b (const u64 0) n "WXYZ"))
    (call println_string (bytes.to_string b))
    (bytes.free b)
    (drop a)
    (return r))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (args.get (const u64 0)))
    (let ok (call kernel_xor s (str.len s)))
    (call println_bool ok)
    (return (const u32 0))))
'''


def check_evidence():
    src = evidence_source()
    path = TMP / "evidence.anl"
    path.write_bytes(src.encode("latin-1"))
    ll = TMP / "evidence.ll"
    r = subprocess.run([str(ANLANG), "emit-llvm", str(path), str(ll)],
                       cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0 or not ll.exists():
        fail("evidence: emit-llvm failed", r.stderr + r.stdout)
    ir = ll.read_text()
    for needle in ("load <32 x i8>", "xor <32 x i8>", "store <32 x i8>",
                   "shufflevector <4 x i8>"):
        if needle not in ir:
            fail(f"evidence: IR missing {needle!r}", ir.encode())

    exes = {}
    for cpu in ("baseline", "native"):
        exes[cpu] = TMP / f"evidence_{cpu}.bin"
        rb = subprocess.run([str(ANLANG), "build", str(path), "-o", str(exes[cpu]),
                             "--cpu", cpu],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode != 0:
            fail(f"evidence: {cpu} build failed", rb.stderr + rb.stdout)
        arg = ("0123456789abcdefghijklmnopqrstuvwxyz" * 3)
        rr = subprocess.run([str(exes[cpu]), arg], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rr.returncode != 0:
            fail(f"evidence: {cpu} run failed", rr.stderr)
        out = rr.stdout
        expect = bytes(a ^ b"WXYZ"[i % 4] for i, a in enumerate(arg.encode()))
        if out != expect + b"\ntrue\n":
            fail(f"evidence: {cpu} output mismatch", out)

    if platform.machine().lower() in ("x86_64", "amd64") and shutil.which("objdump"):
        dis = {}
        for cpu in ("baseline", "native"):
            p = subprocess.run(["objdump", "-d", str(exes[cpu])],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if p.returncode != 0:
                fail(f"evidence: objdump failed for {cpu}")
            dis[cpu] = p.stdout.decode("latin-1")
        if not re.search(r"(movdqu|movups)", dis["baseline"]):
            fail("evidence: baseline binary missing unaligned vector move")
        if not re.search(r"\b(pxor|xorps)\b", dis["baseline"]):
            fail("evidence: baseline binary missing vector xor")
        if not re.search(r"\bv(pxor|pternlogd|xorps)\b[^\n]*%ymm", dis["native"]):
            fail("evidence: native binary missing 32-byte vector xor")
        if not re.search(r"\bvmov(dqu|ups)\b[^\n]*%ymm", dis["native"]):
            fail("evidence: native binary missing 32-byte unaligned vector move")
        sample = [line.strip() for line in dis["native"].splitlines()
                  if re.search(r"\bv(pxor|xorps)\b[^\n]*%ymm", line)]
        print("evidence ok: native 32-byte vector xor loop present:")
        for line in sample[:4]:
            print("  " + line)


def main():
    src, exp = build_source()
    run_all("bytesprims3", src, exp)
    check_negative()
    check_evidence()
    print("bytes prims3 smoke ok")


if __name__ == "__main__":
    main()
