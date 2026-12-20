#!/usr/bin/env python3
"""Verify unchecked SIMD loads, per-byte shifts, nibble classification,
std.simd wrappers and type diagnostics on interpreter and native backends."""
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
U32_MAX = (1 << 32) - 1
TMP = Path(tempfile.mkdtemp(prefix="anlsimdprims2-"))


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


DIRECT_DEFS = '''  (fn show_vec16
    (params (v u8x16)) (ret unit) (effects io)
    (let i (const u64 0))
    (while (lt i (const u64 16)) (do
      (println (simd.extract v i))
      (set i (add i (const u64 1)))))
    (return (const unit)))

  (fn show_vec32
    (params (v u8x32)) (ret unit) (effects io)
    (let i (const u64 0))
    (while (lt i (const u64 32)) (do
      (println (simd.extract v i))
      (set i (add i (const u64 1)))))
    (return (const unit)))

  (fn show_unchecked16
    (params (s string) (off u64)) (ret unit) (effects io)
    (let v (simd.load_str16_unchecked s off))
    (call show_vec16 v)
    (let safe (simd.load_str16 s off))
    (println (simd.movemask (simd.eq v safe)))
    (return (const unit)))

  (fn show_unchecked32
    (params (s string) (off u64)) (ret unit) (effects io)
    (let v (simd.load_str32_unchecked s off))
    (call show_vec32 v)
    (let safe (simd.load_str32 s off))
    (println (simd.movemask (simd.eq v safe)))
    (return (const unit)))

  (fn test_shifts16
    (params (s string)) (ret unit) (effects io)
    (let v (simd.load_str16_unchecked s (const u64 0)))
    (let n (const u32 0))
    (while (lt n (const u32 16)) (do
      (call show_vec16 (simd.shr_u8 v n))
      (call show_vec16 (simd.shl_u8 v n))
      (set n (add n (const u32 1)))))
    (call show_vec16 (simd.shr_u8 v (const u32 16)))
    (call show_vec16 (simd.shl_u8 v (const u32 16)))
    (call show_vec16 (simd.shr_u8 v (const u32 255)))
    (call show_vec16 (simd.shl_u8 v (const u32 255)))
    (return (const unit)))

  (fn test_shifts32
    (params (s string)) (ret unit) (effects io)
    (let v (simd.load_str32_unchecked s (const u64 0)))
    (let n (const u32 0))
    (while (lt n (const u32 16)) (do
      (call show_vec32 (simd.shr_u8 v n))
      (call show_vec32 (simd.shl_u8 v n))
      (set n (add n (const u32 1)))))
    (call show_vec32 (simd.shr_u8 v (const u32 16)))
    (call show_vec32 (simd.shl_u8 v (const u32 16)))
    (call show_vec32 (simd.shr_u8 v (const u32 255)))
    (call show_vec32 (simd.shl_u8 v (const u32 255)))
    (return (const unit)))

  (fn classify16
    (params (s string) (off u64) (tlo string) (thi string)) (ret unit) (effects io)
    (let v (simd.load_str16_unchecked s off))
    (let lowbits (simd.and v (simd.splat_u8 (const u32 15))))
    (let highbits (simd.shr_u8 v (const u32 4)))
    (let lo (simd.shuffle_u8 (simd.load_str16_unchecked tlo (const u64 0)) lowbits))
    (let hi (simd.shuffle_u8 (simd.load_str16_unchecked thi (const u64 0)) highbits))
    (call show_vec16 (simd.or lo hi))
    (return (const unit)))

  (fn classify32
    (params (s string) (off u64) (tlo string) (thi string)) (ret unit) (effects io)
    (let v (simd.load_str32_unchecked s off))
    (let lowbits (simd.and v (simd.splat_u8_32 (const u32 15))))
    (let highbits (simd.shr_u8 v (const u32 4)))
    (let lo (simd.shuffle_u8 (simd.load_str32_unchecked tlo (const u64 0)) lowbits))
    (let hi (simd.shuffle_u8 (simd.load_str32_unchecked thi (const u64 0)) highbits))
    (call show_vec32 (simd.or lo hi))
    (return (const unit)))
'''


def ref_shift(data, n, left):
    if n >= 8:
        return [0] * len(data)
    if left:
        return [(x << n) & 0xFF for x in data]
    return [x >> n for x in data]


def ref_classify(data, tlo, thi, width):
    out = []
    for i in range(width):
        lane = (i // 16) * 16 if width == 32 else 0
        out.append(tlo[lane + (data[i] & 15)] | thi[lane + ((data[i] >> 4) & 15)])
    return out


def build_direct():
    rng = random.Random(0x512D)
    calls = []
    exp = []

    # 1. unchecked loads at legal offsets match safe loads / byte values
    lengths = [15, 16, 17, 23, 31, 32, 33, 40, 47, 64, 75]
    for length in lengths:
        data = bytes(rng.randrange(0, 256) for _ in range(length))
        lit = anl_lit(data)
        if length >= 16:
            maxoff = length - 16
            offs = sorted({o for o in (0, 1, 7, maxoff // 2, maxoff) if o <= maxoff})
            for off in offs:
                calls.append(f"    (call show_unchecked16 {lit} (const u64 {off}))")
                exp.extend(data[off:off + 16])
                exp.append(0xFFFF)
        if length >= 32:
            maxoff = length - 32
            offs = sorted({o for o in (0, 1, 3, maxoff // 2, maxoff) if o <= maxoff})
            for off in offs:
                calls.append(f"    (call show_unchecked32 {lit} (const u64 {off}))")
                exp.extend(data[off:off + 32])
                exp.append(U32_MAX)

    # 2. per-byte logical shifts for n = 0..15, 16, 255 on both widths
    patterns16 = [
        bytes(range(16)),
        bytes([0xFF] * 16),
        bytes([0x80, 0x7F, 0x01, 0xFE, 0x0F, 0xF0, 0x55, 0xAA] * 2),
        bytes(rng.randrange(0, 256) for _ in range(16)),
    ]
    patterns32 = [
        bytes(range(32)),
        bytes([0x80] * 32),
        bytes((i * 37 + 11) & 0xFF for i in range(32)),
        bytes(rng.randrange(0, 256) for _ in range(32)),
    ]
    shift_ns = list(range(16)) + [16, 255]
    for pat in patterns16:
        calls.append(f"    (call test_shifts16 {anl_lit(pat)})")
        for n in shift_ns:
            exp.extend(ref_shift(pat, n, False))
            exp.extend(ref_shift(pat, n, True))
    for pat in patterns32:
        calls.append(f"    (call test_shifts32 {anl_lit(pat)})")
        for n in shift_ns:
            exp.extend(ref_shift(pat, n, False))
            exp.extend(ref_shift(pat, n, True))

    # 3. nibble table classification: shuffle(tbl, and(v, 0x0F)) | shuffle(tbl, shr(v, 4))
    tlo16 = bytes((i * 17 + 3) & 0xFF for i in range(16))
    thi16 = bytes((i * 29 + 7) & 0xFF for i in range(16))
    tlo32 = tlo16 + bytes((i * 13 + 91) & 0xFF for i in range(16))
    thi32 = thi16 + bytes((i * 41 + 23) & 0xFF for i in range(16))
    cls16 = [
        (bytes(rng.randrange(0, 256) for _ in range(16)), 0),
        (bytes(rng.randrange(0, 256) for _ in range(40)), 9),
        (bytes([0x00, 0xFF, 0x0F, 0xF0] * 4), 0),
    ]
    for data, off in cls16:
        calls.append(
            f"    (call classify16 {anl_lit(data)} (const u64 {off}) "
            f"{anl_lit(tlo16)} {anl_lit(thi16)})")
        exp.extend(ref_classify(data[off:off + 16], tlo16, thi16, 16))
    cls32 = [
        (bytes(rng.randrange(0, 256) for _ in range(32)), 0),
        (bytes(rng.randrange(0, 256) for _ in range(64)), 17),
        (bytes([0x00, 0xFF, 0x0F, 0xF0] * 8), 0),
    ]
    for data, off in cls32:
        calls.append(
            f"    (call classify32 {anl_lit(data)} (const u64 {off}) "
            f"{anl_lit(tlo32)} {anl_lit(thi32)})")
        exp.extend(ref_classify(data[off:off + 32], tlo32, thi32, 32))

    src = "\n".join([
        "(anl 1 (module simdprims2direct)",
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u32))',
        DIRECT_DEFS.rstrip("\n"),
        "  (fn main (params) (ret u32) (effects io)",
        *calls,
        "    (return (const u32 0))))",
    ]) + "\n"
    expected = b"".join(str(v).encode() + b"\n" for v in exp)
    return src, expected


def build_std_wrappers():
    s16 = b"0123456789abcdef"
    s32 = s16 + b"ABCDEFGHIJKLMNOP"
    lines = [
        "(anl 1 (module simdprims2wrap)",
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u32))',
        f'  (import "{ROOT}/lib/std/simd.anl" (only load_str16_unchecked load_str32_unchecked shr_u8_16 shr_u8_32 shl_u8_16 shl_u8_32))',
        "  (fn main (params) (ret u32) (effects io alloc)",
        f'    (let v16 (call load_str16_unchecked {anl_lit(s16)} (const u64 0)))',
        f'    (let v32 (call load_str32_unchecked {anl_lit(s32)} (const u64 0)))',
        '    (println (simd.movemask (simd.eq v16 (simd.load_str16 "0123456789abcdef" (const u64 0)))))',
        f'    (println (simd.movemask (simd.eq v32 (simd.load_str32 {anl_lit(s32)} (const u64 0)))))',
        '    (let r16 (call shr_u8_16 v16 (const u32 4)))',
        '    (let l16 (call shl_u8_16 v16 (const u32 2)))',
        '    (let r32 (call shr_u8_32 v32 (const u32 4)))',
        '    (let l32 (call shl_u8_32 v32 (const u32 2)))',
        '    (println (simd.extract r16 (const u64 0)))',
        '    (println (simd.extract r16 (const u64 1)))',
        '    (println (simd.extract r16 (const u64 15)))',
        '    (println (simd.extract l16 (const u64 0)))',
        '    (println (simd.extract l16 (const u64 1)))',
        '    (println (simd.extract l16 (const u64 15)))',
        '    (println (simd.extract r32 (const u64 0)))',
        '    (println (simd.extract r32 (const u64 16)))',
        '    (println (simd.extract r32 (const u64 31)))',
        '    (println (simd.extract l32 (const u64 0)))',
        '    (println (simd.extract l32 (const u64 16)))',
        '    (println (simd.extract l32 (const u64 31)))',
        '    (println (simd.movemask (call shr_u8_32 v32 (const u32 8))))',
        '    (println (simd.movemask (call shl_u8_16 v16 (const u32 15))))',
        "    (return (const u32 0))))",
    ]
    exp = [
        0xFFFF,
        U32_MAX,
        s16[0] >> 4, s16[1] >> 4, s16[15] >> 4,
        (s16[0] << 2) & 0xFF, (s16[1] << 2) & 0xFF, (s16[15] << 2) & 0xFF,
        s32[0] >> 4, s32[16] >> 4, s32[31] >> 4,
        (s32[0] << 2) & 0xFF, (s32[16] << 2) & 0xFF, (s32[31] << 2) & 0xFF,
        0, 0,
    ]
    expected = b"".join(str(v).encode() + b"\n" for v in exp)
    return "\n".join(lines) + "\n", expected


def check_negative():
    cases = [
        ("neg_shr_scalar", '''(anl 1 (module negshrscalar)
  (fn main (params) (ret u32) (effects)
    (let r (simd.shr_u8 (const u32 1) (const u32 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_shl_shift_u64", '''(anl 1 (module negshlu64)
  (fn main (params) (ret u32) (effects)
    (let v (simd.splat_u8 (const u32 1)))
    (let r (simd.shl_u8 v (const u64 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_shr_shift_i32", '''(anl 1 (module negshri32)
  (fn main (params) (ret u32) (effects)
    (let v (simd.splat_u8_32 (const u32 1)))
    (let r (simd.shr_u8 v (const i32 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_load16_unchecked_str", '''(anl 1 (module negload16u)
  (fn main (params) (ret u32) (effects)
    (let v (simd.load_str16_unchecked (const u32 1) (const u64 0)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_load32_unchecked_off", '''(anl 1 (module negload32u)
  (fn main (params) (ret u32) (effects)
    (let v (simd.load_str32_unchecked "abcdefghijklmnopqrstuvwxyz012345" (const u32 0)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_bytes_get_handle", '''(anl 1 (module negbytesget)
  (fn main (params) (ret u32) (effects alloc)
    (let r (bytes.get_u8 (const u64 0) (const u64 0) (const u32 0)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_bytes_set_index", '''(anl 1 (module negbytesset)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.set_u8 h (const u32 0) (const u32 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_bytes_copy_n", '''(anl 1 (module negbytescopy)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.copy_within h (const u64 0) (const u64 0) (const u32 0)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_bytes_slice_start", '''(anl 1 (module negbytesslice)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.slice_to_string h (const u32 0) (const u64 0)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_bytes_reserve_effect", '''(anl 1 (module negbytesreserve)
  (fn main (params) (ret u32) (effects)
    (let r (bytes.reserve (const i64 0) (const u64 8)))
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
    return f'''(anl 1 (module simdprims2evidence)
  (import "{ROOT}/lib/std/io.anl" (only println_u32))
  (fn kernel_unchecked16
    (params (s string) (off u64)) (ret u32) (effects)
    (let v (simd.load_str16_unchecked s off))
    (return (simd.movemask v)))
  (fn kernel_unchecked32
    (params (s string) (off u64)) (ret u32) (effects)
    (let v (simd.load_str32_unchecked s off))
    (return (simd.movemask v)))
  (fn kernel_shr16 (params (v u8x16) (n u32)) (ret u32) (effects)
    (let r (simd.shr_u8 v n))
    (return (simd.movemask r)))
  (fn kernel_shl16 (params (v u8x16) (n u32)) (ret u32) (effects)
    (let r (simd.shl_u8 v n))
    (return (simd.movemask r)))
  (fn kernel_shr32 (params (v u8x32) (n u32)) (ret u32) (effects)
    (let r (simd.shr_u8 v n))
    (return (simd.movemask r)))
  (fn kernel_shl32 (params (v u8x32) (n u32)) (ret u32) (effects)
    (let r (simd.shl_u8 v n))
    (return (simd.movemask r)))
  (fn main (params) (ret u32) (effects io)
    (let s (args.get (const u64 0)))
    (let off (const u64 1))
    (let n (band (cast wrap u32 (str.len s)) (const u32 7)))
    (let b16 (simd.load_str16_unchecked s off))
    (let b32 (simd.load_str32_unchecked s off))
    (call println_u32 (call kernel_unchecked16 s off))
    (call println_u32 (call kernel_unchecked32 s off))
    (call println_u32 (call kernel_shr16 b16 n))
    (call println_u32 (call kernel_shl16 b16 n))
    (call println_u32 (call kernel_shr32 b32 n))
    (call println_u32 (call kernel_shl32 b32 n))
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
    if "anl_simd_load_str" in ir:
        fail("evidence: unchecked-only module emitted safe load helper")
    for fname, width in (("kernel_unchecked16", 16), ("kernel_unchecked32", 32)):
        m = re.search(rf"define [^\n]*@{fname}\([^)]*\).*?\n\}}\n", ir, re.S)
        if not m:
            fail(f"evidence: missing IR body for {fname}")
        body = m.group(0)
        if f"load <{width} x i8>" not in body:
            fail(f"evidence: {fname} missing vector load", body.encode())
        if "br i1" in body:
            fail(f"evidence: {fname} contains conditional branch", body.encode())
        if "anl_simd_load" in body:
            fail(f"evidence: {fname} calls safe load helper", body.encode())
    for width in (16, 32):
        for op in ("lshr", "shl"):
            needle = f"{op} <{width} x i8>"
            if needle not in ir:
                fail(f"evidence: IR missing {needle}")

    exes = {}
    for cpu in ("baseline", "native"):
        exes[cpu] = TMP / f"evidence_{cpu}.bin"
        rb = subprocess.run([str(ANLANG), "build", str(path), "-o", str(exes[cpu]),
                             "--cpu", cpu],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode != 0:
            fail(f"evidence: {cpu} build failed", rb.stderr + rb.stdout)

    if platform.machine().lower() in ("x86_64", "amd64") and shutil.which("objdump"):
        dis = {}
        for cpu in ("baseline", "native"):
            p = subprocess.run(["objdump", "-d", str(exes[cpu])],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if p.returncode != 0:
                fail(f"evidence: objdump failed for {cpu}")
            dis[cpu] = p.stdout.decode("latin-1")
            if "anl_simd_load" in dis[cpu]:
                fail(f"evidence: {cpu} binary contains safe load helper")
        if not ("movdqu" in dis["baseline"] or "movups" in dis["baseline"]):
            fail("evidence: baseline binary missing unaligned vector load")
        if not ("vmovdqu" in dis["native"] or "vmovups" in dis["native"]):
            fail("evidence: native binary missing unaligned vector load")
        if not (("psrlw" in dis["baseline"]) and ("psllw" in dis["baseline"])):
            fail("evidence: baseline binary missing byte-shift lowering (psrlw/psllw)")
        if not (("vpsrlw" in dis["native"]) and ("vpsllw" in dis["native"])):
            fail("evidence: native binary missing byte-shift lowering (vpsrlw/vpsllw)")
        print("evidence ok: unchecked load IR has vector load and no branch; "
              "baseline movdqu/movups + psrlw/psllw, native vmovdqu/vmovups + vpsrlw/vpsllw")


def main():
    src, exp = build_direct()
    run_all("direct", src, exp)
    src, exp = build_std_wrappers()
    run_all("wrap", src, exp)
    check_negative()
    check_evidence()
    print("simd prims2 smoke ok")


if __name__ == "__main__":
    main()
