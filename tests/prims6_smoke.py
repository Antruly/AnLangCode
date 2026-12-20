#!/usr/bin/env python3
"""Verify prims v6: simd.sub_u8/add_u8, unchecked digit parsers, and
vec/bytes data addresses with raw pointer access on interpreter, baseline and
native backends, plus objdump evidence."""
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
TMP = Path(tempfile.mkdtemp(prefix="anlprims6-"))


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


def ref_count(data, off):
    c = 0
    for i in range(8):
        if off + i >= len(data):
            break
        if 48 <= data[off + i] <= 57:
            c += 1
        else:
            break
    return c


def ref_parse(data, off, count):
    v = 0
    for i in range(count):
        v = v * 10 + (data[off + i] - 48)
    return v


def build_functional():
    rng = random.Random(0x6A11C0DE)
    chunks = []
    cur = {"lines": [], "exp": [], "lets": 0}

    def flush():
        if cur["lines"]:
            chunks.append((list(cur["lines"]), list(cur["exp"])))
            cur["lines"] = []
            cur["exp"] = []
            cur["lets"] = 0

    seq = [0]

    def uniq(prefix):
        seq[0] += 1
        return f"{prefix}{seq[0]}"

    def add_let(line):
        cur["lines"].append(line)
        cur["lets"] += 1

    def add_call(line):
        cur["lines"].append(line)

    def add_exp(v):
        cur["exp"].append(str(v).encode())

    def emit_vec_case(data, k, wide, op):
        if cur["lets"] + 2 > 40:
            flush()
        lit = anl_lit(bytes(data))
        ty = f"simd.{op}_u8_32" if wide else f"simd.{op}_u8_16"
        load = "simd.load_str32" if wide else "simd.load_str16"
        show = "show32" if wide else "show16"
        vn = uniq("v")
        rn = uniq("r")
        add_let(f'    (let {vn} ({load} {lit} (const u64 0)))')
        add_let(f'    (let {rn} ({ty} {vn} (const u32 {k})))')
        add_call(f'    (call {show} {rn})')
        for b in data:
            v = ((b - (k & 0xFF)) & 0xFF) if op == "sub" else ((b + (k & 0xFF)) & 0xFF)
            add_exp(v)

    ks = [0, 32, 0x7F, 255]
    for wide in (False, True):
        width = 32 if wide else 16
        cases = [bytes(range(width)), bytes([255] * width), bytes([0] * width)]
        cases += [bytes(rng.randrange(0, 256) for _ in range(width))
                  for _ in range(4)]
        for k in ks:
            for data in cases:
                emit_vec_case(data, k, wide, "sub")
        for _ in range(3):
            emit_vec_case(bytes(rng.randrange(0, 256) for _ in range(width)),
                          rng.randrange(0, 256), wide, "sub")
        for k in (0, 1, 255):
            emit_vec_case(bytes(rng.randrange(0, 256) for _ in range(width)),
                          k, wide, "add")
        flush()
        # (v - 0x20) > 0x5E yields the printable-byte stop mask.
        for data in (bytes(range(32)), bytes(range(32, 64)),
                     bytes(rng.randrange(0, 256) for _ in range(width))):
            if cur["lets"] + 2 > 40:
                flush()
            lit = anl_lit(data)
            load = "simd.load_str32" if wide else "simd.load_str16"
            splat = "simd.splat_u8_32" if wide else "simd.splat_u8"
            subop = "simd.sub_u8_32" if wide else "simd.sub_u8_16"
            vn = uniq("s")
            gn = uniq("g")
            add_let(f'    (let {vn} ({load} {lit} (const u64 0)))')
            add_let(f'    (let {gn} (simd.gt ({subop} {vn} (const u32 32)) '
                    f'({splat} (const u32 94))))')
            add_call(f'    (call println_u32 (simd.movemask {gn}))')
            mask = 0
            for i, b in enumerate(data[:width]):
                if ((b - 32) & 0xFF) > 0x5E:
                    mask |= 1 << i
            add_exp(mask)
        flush()

    # --- unchecked digit parsers ---
    digit_cases = [
        (b"123456789", 0, 8),
        (b"12345abc", 0, 5),
        (b"abcdefgh", 0, None),
        (b"7", 0, 1),
        (b"42xyz", 0, 2),
        (b"123xyz", 0, 3),
        (b"1234", 0, 4),
        (b"12345", 0, 5),
        (b"123456", 0, 6),
        (b"1234567", 0, 7),
        (b"12345678", 0, 8),
        (b"12a45678", 0, 2),
        (b"xx12345678", 2, 8),
        (b"abc99999999", 3, 8),
        (b"00000000", 0, 8),
        (b"00001234", 0, 8),
        (b"abc123", 3, 3),
        (b"99", 0, 2),
        (b"z9", 1, 1),
        (b"a1b", 1, None),
        (b"12345678zz", 0, 8),
    ]
    for data, off, parse_count in digit_cases:
        lit = anl_lit(data)
        add_call(f'    (call println_u64 (str.count_digits8_unchecked {lit} '
                 f'(const u64 {off})))')
        add_exp(ref_count(data, off))
        if parse_count is not None:
            add_call(f'    (call println_u64 (str.parse_digits8_unchecked {lit} '
                     f'(const u64 {off}) (const u64 {parse_count})))')
            add_exp(ref_parse(data, off, parse_count))
    for _ in range(12):
        count = rng.randrange(1, 9)
        digits = bytes(rng.randrange(48, 58) for _ in range(count))
        prefix = b"x" * rng.randrange(0, 3)
        suffix = b"abc" if rng.randrange(2) else b""
        data = prefix + digits + suffix
        off = len(prefix)
        add_call(f'    (call println_u64 (str.parse_digits8_unchecked {anl_lit(data)} '
                 f'(const u64 {off}) (const u64 {count})))')
        add_exp(ref_parse(data, off, count))
    flush()

    # --- vec.data_addr_u32 with raw pointer stores/loads ---
    add_let('    (let vh (vec.new_u32 (const u64 4)))')
    model = [10, 20, 30, 40, 50, 60, 70, 80]
    for val in model:
        add_let(f'    (let {uniq("vp")} (vec.push_u32 vh (const u32 {val})))')
    add_let('    (let vok (vec.reserve_u32 vh (const u64 16)))')
    add_call('    (call println_bool vok)')
    add_exp("true")
    add_let('    (let vaddr (vec.data_addr_u32 vh))')
    add_let('    (let vptr (unsafe (ptr.from_u64 u32 vaddr)))')
    add_call('    (call println_bool (unsafe (eq (ptr.to_u64 vptr) vaddr)))')
    add_exp("true")
    vec_writes = [(0, 111), (1, 222), (3, 333), (5, 444), (7, 555)]
    for idx, val in vec_writes:
        model[idx] = val
        add_call(f'    (unsafe (ptr.store (ptr.offset vptr (const i64 {idx * 4})) '
                 f'(const u32 {val})))')
    for idx, val in vec_writes:
        add_call(f'    (call println_u32 (unsafe (ptr.load (ptr.offset vptr '
                 f'(const i64 {idx * 4})))))')
        add_exp(val)
        add_call(f'    (call println_u32 (vec.get_u32 vh (const u64 {idx}) (const u32 0)))')
        add_exp(model[idx])
    add_call('    (call println_bool (vec.set_u32_unchecked vh (const u64 2) (const u32 777)))')
    add_exp("true")
    add_call('    (call println_u32 (unsafe (ptr.load (ptr.offset vptr (const i64 8)))))')
    add_exp(777)
    add_call('    (call println_u64 (vec.data_addr_u32 (const i64 0)))')
    add_exp(0)
    add_call('    (call println_u64 (vec.data_addr_u32 (const i64 -1)))')
    add_exp(0)
    add_call('    (vec.free_u32 vh)')
    flush()

    # --- bytes.data_addr with raw pointer stores/loads ---
    add_let('    (let bh (bytes.new (const u64 8)))')
    add_let('    (let ba (bytes.append_str bh "0123456789abcdef"))')
    add_let('    (let bok (bytes.reserve bh (const u64 32)))')
    add_call('    (call println_bool bok)')
    add_exp("true")
    add_let('    (let baddr (bytes.data_addr bh))')
    add_let('    (let bptr (unsafe (ptr.from_u64 u8 baddr)))')
    add_call('    (call println_bool (unsafe (eq (ptr.to_u64 bptr) baddr)))')
    add_exp("true")
    b_writes = [(0, 90), (1, 0), (5, 255), (15, 65)]
    for idx, val in b_writes:
        add_call(f'    (unsafe (ptr.store (ptr.offset bptr (const i64 {idx})) '
                 f'(const u8 {val})))')
    for idx, val in b_writes:
        add_call(f'    (call println_u32 (bytes.get_u8 bh (const u64 {idx}) (const u32 999)))')
        add_exp(val)
        add_call(f'    (call println_u32 (cast wrap u32 (unsafe (ptr.load '
                 f'(ptr.offset bptr (const i64 {idx}))))))')
        add_exp(val)
    add_call('    (call println_bool (bytes.set_u8 bh (const u64 2) (const u32 66)))')
    add_exp("true")
    add_call('    (call println_u32 (cast wrap u32 (unsafe (ptr.load (ptr.offset bptr (const i64 2))))))')
    add_exp(66)
    add_call('    (call println_u64 (bytes.data_addr (const i64 0)))')
    add_exp(0)
    add_call('    (call println_u64 (bytes.data_addr (const i64 -1)))')
    add_exp(0)
    add_call('    (bytes.free bh)')
    flush()

    lines = [
        '(anl 1 (module prims6)',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_u32 println_bool))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
        '  (fn show16 (params (v u8x16)) (ret unit) (effects io)',
        '    (let i (const u64 0))',
        '    (while (lt i (const u64 16)) (do',
        '      (call println_u32 (simd.extract v i))',
        '      (set i (add i (const u64 1)))))',
        '    (return (const unit)))',
        '  (fn show32 (params (v u8x32)) (ret unit) (effects io)',
        '    (let i (const u64 0))',
        '    (while (lt i (const u64 32)) (do',
        '      (call println_u32 (simd.extract v i))',
        '      (set i (add i (const u64 1)))))',
        '    (return (const unit)))',
    ]
    exp_lines = []
    for idx, (clines, cexp) in enumerate(chunks):
        lines.append(f'  (fn case{idx} (params) (ret unit) (effects io alloc)')
        lines.extend(clines)
        lines.append('    (return (const unit)))')
        exp_lines.extend(cexp)
    lines.append('  (fn main (params) (ret u32) (effects io alloc)')
    for idx in range(len(chunks)):
        lines.append(f'    (call case{idx})')
    lines.append('    (return (const u32 0))))')
    return "\n".join(lines) + "\n", b"\n".join(exp_lines) + b"\n"


def check_negative():
    cases = [
        ("neg_sub16_k_type", '''(anl 1 (module negp6a)
  (fn main (params) (ret u32) (effects alloc)
    (let v (simd.splat_u8 (const u32 1)))
    (let r (simd.sub_u8_16 v (const u64 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_sub32_width", '''(anl 1 (module negp6b)
  (fn main (params) (ret u32) (effects alloc)
    (let v (simd.splat_u8 (const u32 1)))
    (let r (simd.sub_u8_32 v (const u32 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_count_off_type", '''(anl 1 (module negp6c)
  (fn main (params) (ret u32) (effects alloc)
    (let r (str.count_digits8_unchecked "12345678" (const u32 0)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_parse_count_type", '''(anl 1 (module negp6d)
  (fn main (params) (ret u32) (effects alloc)
    (let r (str.parse_digits8_unchecked "12345678" (const u64 0) (const u32 8)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_vec_addr_effect", '''(anl 1 (module negp6e)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (vec.data_addr_u32 h))
    (return (const u32 0))))
''', b"effect"),
        ("neg_bytes_addr_effect", '''(anl 1 (module negp6f)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (bytes.data_addr h))
    (return (const u32 0))))
''', b"effect"),
        ("neg_sub_effect", '''(anl 1 (module negp6g)
  (fn main (params) (ret u32) (effects)
    (let v (simd.splat_u8 (const u32 1)))
    (let r (simd.sub_u8_16 v (const u32 1)))
    (return (const u32 0))))
''', b"effect"),
        ("neg_digits_effect", '''(anl 1 (module negp6h)
  (fn main (params) (ret u32) (effects)
    (let r (str.count_digits8_unchecked "12345678" (const u64 0)))
    (return (const u32 0))))
''', b"effect"),
        ("neg_ptr_store_safe", '''(anl 1 (module negp6i)
  (fn main (params) (ret u32) (effects alloc)
    (let h (vec.new_u32 (const u64 4)))
    (let p (ptr.from_u64 u32 (vec.data_addr_u32 h)))
    (ptr.store p (const u32 1))
    (vec.free_u32 h)
    (return (const u32 0))))
''', b"unsafe"),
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
    return f'''(anl 1 (module prims6evidence)
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_u32 println_bool))
  (import "{ROOT}/lib/std/args.anl" (only (get aget)))
  (fn kernel_sub16 (params (v u8x16) (k u32)) (ret u32) (effects alloc)
    (let r (simd.sub_u8_16 v k))
    (return (simd.movemask r)))
  (fn kernel_sub32 (params (v u8x32) (k u32)) (ret u32) (effects alloc)
    (let r (simd.sub_u8_32 v k))
    (return (simd.movemask r)))
  (fn kernel_stop16 (params (v u8x16)) (ret u32) (effects alloc)
    (let r (simd.gt (simd.sub_u8_16 v (const u32 32)) (simd.splat_u8 (const u32 94))))
    (return (simd.movemask r)))
  (fn kernel_count (params (s string) (off u64)) (ret u64) (effects alloc)
    (return (str.count_digits8_unchecked s off)))
  (fn kernel_parse (params (s string) (off u64) (cnt u64)) (ret u64) (effects alloc)
    (return (str.parse_digits8_unchecked s off cnt)))
  (fn kernel_vaddr (params (h i64)) (ret u64) (effects alloc)
    (return (vec.data_addr_u32 h)))
  (fn kernel_baddr (params (h i64)) (ret u64) (effects alloc)
    (return (bytes.data_addr h)))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (call aget (const u64 0)))
    (let v16 (simd.load_str16_unchecked s (const u64 0)))
    (let v32 (simd.load_str32_unchecked s (const u64 0)))
    (let k (cast wrap u32 (str.len s)))
    (call println_u32 (call kernel_sub16 v16 k))
    (call println_u32 (call kernel_sub32 v32 k))
    (call println_u32 (call kernel_stop16 v16))
    (call println_u64 (call kernel_count s (const u64 0)))
    (call println_u64 (call kernel_parse s (const u64 0) (const u64 8)))
    (let vh (vec.new_u32 (const u64 2)))
    (call println_bool (ne (call kernel_vaddr vh) (const u64 0)))
    (vec.free_u32 vh)
    (let bh (bytes.new (const u64 2)))
    (call println_bool (ne (call kernel_baddr bh) (const u64 0)))
    (bytes.free bh)
    (return (const u32 0))))
'''


def extract_ir_function(ir, name):
    m = re.search(rf"^define [^\n]*@{re.escape(name)}\([^)]*\)[^\n]*\{{\n(.*?)^\}}",
                  ir, re.M | re.S)
    if not m:
        fail(f"evidence: IR function {name} not found", ir.encode()[:4000])
    return m.group(1)


def extract_dis_function(dis, name):
    lines = dis.splitlines()
    start = None
    for i, ln in enumerate(lines):
        if re.search(rf"<{re.escape(name)}>:", ln):
            start = i
            break
    if start is None:
        fail(f"evidence: disassembly function {name} not found")
    out = [lines[start]]
    for ln in lines[start + 1:]:
        if re.match(r"^[0-9a-fA-F]+ <", ln):
            break
        out.append(ln)
    return "\n".join(out)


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
    sub16 = extract_ir_function(ir, "kernel_sub16")
    sub32 = extract_ir_function(ir, "kernel_sub32")
    if "sub <16 x i8>" not in sub16:
        fail("evidence: kernel_sub16 IR missing sub <16 x i8>", sub16.encode())
    if "sub <32 x i8>" not in sub32:
        fail("evidence: kernel_sub32 IR missing sub <32 x i8>", sub32.encode())
    stop16 = extract_ir_function(ir, "kernel_stop16")
    if not re.search(r"sub <16 x i8>", stop16) or "icmp ugt <16 x i8>" not in stop16:
        fail("evidence: kernel_stop16 IR missing sub+ugt pair", stop16.encode())
    cnt = extract_ir_function(ir, "kernel_count")
    cnt_nointr = re.sub(r"call [^\n]*@llvm\.[^\n]*\n", "", cnt)
    if "call" in cnt_nointr:
        fail("evidence: kernel_count IR calls a helper", cnt.encode())
    if "load i64" not in cnt:
        fail("evidence: kernel_count IR missing 64-bit load", cnt.encode())
    parse = extract_ir_function(ir, "kernel_parse")
    if "call" in parse:
        fail("evidence: kernel_parse IR calls a helper", parse.encode())
    for needle in ("4294967296000100", "42949672960001", "lshr i64"):
        if needle not in parse:
            fail(f"evidence: kernel_parse IR missing {needle!r}", parse.encode())
    for name in ("kernel_vaddr", "kernel_baddr"):
        body = extract_ir_function(ir, name)
        if "call" in body:
            fail(f"evidence: {name} IR calls a helper", body.encode())
        loads = len(re.findall(r"load ptr, ptr", body))
        if loads != 1:
            fail(f"evidence: {name} IR expected one data load, got {loads}",
                 body.encode())

    exes = {}
    outputs = {}
    for cpu in ("baseline", "native"):
        exes[cpu] = TMP / f"evidence_{cpu}.bin"
        rb = subprocess.run([str(ANLANG), "build", str(path), "-o", str(exes[cpu]),
                             "--cpu", cpu, "--debug"],
                            cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        if rb.returncode != 0:
            fail(f"evidence: {cpu} build failed", rb.stderr + rb.stdout)
        rr = subprocess.run([str(exes[cpu]), "12345678abcdefghijklmnopqrstuvwx"],
                            cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        if rr.returncode != 0:
            fail(f"evidence: {cpu} run failed", rr.stderr)
        outputs[cpu] = rr.stdout
    if outputs["baseline"] != outputs["native"]:
        fail("evidence: baseline/native output mismatch",
             outputs["baseline"] + b"---" + outputs["native"])

    if platform.machine().lower() in ("x86_64", "amd64") and shutil.which("objdump"):
        dis = {}
        for cpu in ("baseline", "native"):
            p = subprocess.run(["objdump", "-d", str(exes[cpu])],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if p.returncode != 0:
                fail(f"evidence: objdump failed for {cpu}")
            dis[cpu] = p.stdout.decode("latin-1")
        d16 = extract_dis_function(dis["native"], "kernel_sub16")
        d32 = extract_dis_function(dis["native"], "kernel_sub32")
        if not re.search(r"\bvpsubb\b", d16):
            fail("evidence: native kernel_sub16 missing vpsubb", d16.encode())
        if not re.search(r"\bvpsubb\b[^\n]*%ymm", d32):
            fail("evidence: native kernel_sub32 missing ymm vpsubb", d32.encode())
        for name, body in (("kernel_sub16", d16), ("kernel_sub32", d32)):
            if re.search(r"\bcall", body):
                fail(f"evidence: native {name} contains call", body.encode())
        dtype = extract_dis_function(dis["native"], "kernel_parse")
        if re.search(r"\bcall", dtype):
            fail("evidence: native kernel_parse contains call", dtype.encode())
        insts = [ln for ln in dtype.splitlines() if re.match(r"\s+[0-9a-f]+:", ln)]
        if len(insts) > 90:
            fail(f"evidence: native kernel_parse too long ({len(insts)} insns)",
                 dtype.encode())
        for name in ("kernel_vaddr", "kernel_baddr"):
            body = extract_dis_function(dis["native"], name)
            if re.search(r"\bcall", body):
                fail(f"evidence: native {name} contains call", body.encode())
            ins = [ln for ln in body.splitlines() if re.match(r"\s+[0-9a-f]+:", ln)]
            if len(ins) > 20:
                fail(f"evidence: native {name} has {len(ins)} instructions",
                     body.encode())
        print("evidence ok: native vpsubb present, parse call-free and short "
              f"({len(insts)} insns), data_addr single load")
        print("  kernel_sub16:", " | ".join(
            ln.strip() for ln in d16.splitlines() if "vpsubb" in ln))
        print("  kernel_sub32:", " | ".join(
            ln.strip() for ln in d32.splitlines() if "vpsubb" in ln))
        print("  kernel_parse insns:", len(insts))
    else:
        print("evidence skipped objdump checks (non-x86 host or missing objdump)")


def main():
    source, expected = build_functional()
    run_all("prims6", source, expected)
    print(f"functional ok: {len(expected.splitlines())} output lines on "
          "interpreter, baseline and native")
    check_negative()
    print("negative diagnostics ok")
    check_evidence()


if __name__ == "__main__":
    main()
