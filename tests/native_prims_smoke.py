#!/usr/bin/env python3
"""Verify the low-level str/vec primitives added for the native JSON DOM
on the interpreter and native backends."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
TMP = Path(tempfile.mkdtemp(prefix="anlprims-"))
U64_MAX = (1 << 64) - 1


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


def find_special(data, start, c1, c2, lo, hi):
    for i in range(start, len(data)):
        b = data[i]
        if b == c1 or b == c2 or b < lo or b > hi:
            return i
    return U64_MAX


def scan_quoted(data, start, quote, esc, lo, hi):
    for i in range(start, len(data)):
        b = data[i]
        if b == quote:
            return i + 1
        if b == esc or b < lo or b > hi:
            return -(i + 1)
    return 0


def parse_digits8(data, pos):
    if pos >= len(data):
        return 0
    val = 0
    cnt = 0
    while cnt < 8 and pos < len(data):
        b = data[pos]
        if b < 48 or b > 57:
            break
        val = val * 10 + (b - 48)
        pos += 1
        cnt += 1
    return (val << 4) | cnt


def load_u32(data, pos):
    if pos + 4 > len(data):
        return 0
    return int.from_bytes(data[pos:pos + 4], "little")


def load_u64(data, pos):
    if pos + 8 > len(data):
        return 0
    return int.from_bytes(data[pos:pos + 8], "little")


def build_source():
    lines = [
        '(anl 1 (module nativeprims)',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_i64 println_u32 println_bool))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
        '  (fn main (params) (ret u32) (effects io alloc)',
    ]
    expected = []
    # str.load_u32_le / str.load_u64_le
    s_bytes = b"ABCDEFGH"
    s_lit = anl_lit(s_bytes)
    lines.append(f'    (let s {s_lit})')
    for pos in (0, 4, 5, 100):
        lines.append(f'    (call println_u32 (str.load_u32_le s (const u64 {pos})))')
        expected.append(str(load_u32(s_bytes, pos)).encode())
    for pos in (0, 1, 100):
        lines.append(f'    (call println_u64 (str.load_u64_le s (const u64 {pos})))')
        expected.append(str(load_u64(s_bytes, pos)).encode())
    # str.find_special / str.find_special_slow
    fs_cases = [
        (b"0123456789abcdef\"rest", 0, 34, 92, 32, 127),
        (b"0123456789abcdef\"rest", 17, 34, 92, 32, 127),
        (b"abc\"", 0, 34, 92, 32, 127),
        (b"abc\"", 4, 34, 92, 32, 127),
        (b"abc\xffdef", 0, 34, 92, 32, 127),
        (b"0123456789abcdefghij0123456789abcdefghij", 0, 34, 92, 32, 127),
    ]
    for data, start, c1, c2, lo, hi in fs_cases:
        lit = anl_lit(data)
        for op in ("str.find_special", "str.find_special_slow"):
            lines.append(
                f'    (call println_u64 ({op} {lit} (const u64 {start}) '
                f'(const u32 {c1}) (const u32 {c2}) (const u32 {lo}) (const u32 {hi})))')
            expected.append(str(find_special(data, start, c1, c2, lo, hi)).encode())
    # str.parse_digits8
    pd_cases = [
        (b"12345678rest", 0),
        (b"12345678rest", 2),
        (b"123x", 0),
        (b"abc", 0),
        (b"999999999", 0),
        (b"7", 0),
        (b"0123456789abcdef", 0),
        (b"0123456789abcdef", 16),
        (b"00000000x", 0),
        (b"1234567x", 0),
    ]
    for data, pos in pd_cases:
        lines.append(f'    (call println_u64 (str.parse_digits8 {anl_lit(data)} (const u64 {pos})))')
        expected.append(str(parse_digits8(data, pos)).encode())
    # str.scan_quoted
    sq_cases = [
        (b"abcdefghijklmnop\"rest", 0, 34, 92, 32, 127),
        (b"abcdefghijklmnop\\rest", 0, 34, 92, 32, 127),
        (b"abc\x01def0123456789abcdef", 0, 34, 92, 32, 127),
        (b"abcdefghijklmnopqrst", 0, 34, 92, 32, 127),
        (b"abc\"", 0, 34, 92, 32, 127),
        (b"abc\"", 4, 34, 92, 32, 127),
    ]
    for data, start, q, esc, lo, hi in sq_cases:
        lines.append(
            f'    (call println_i64 (str.scan_quoted {anl_lit(data)} (const u64 {start}) '
            f'(const u32 {q}) (const u32 {esc}) (const u32 {lo}) (const u32 {hi})))')
        expected.append(str(scan_quoted(data, start, q, esc, lo, hi)).encode())
    # vec batch primitives
    lines += [
        '    (let h (vec.new_u32 (const u64 4)))',
        '    (call println_bool (vec.append_u32_4 h (const u32 1) (const u32 2) (const u32 3) (const u32 4)))',
        '    (call println_bool (vec.append_u32_5 h (const u32 5) (const u32 6) (const u32 7) (const u32 8) (const u32 9)))',
        '    (call println_u64 (vec.len_u32 h))',
        '    (call println_bool (vec.set_u32_2 h (const u64 2) (const u32 30) (const u32 40)))',
        '    (call println_bool (vec.set_u32_2 h (const u64 8) (const u32 11) (const u32 12)))',
        '    (call println_u32 (vec.get_u32 h (const u64 2) (const u32 0)))',
        '    (call println_u32 (vec.get_u32 h (const u64 3) (const u32 0)))',
        '    (call println_i64 (vec.replace_u32_2 h (const u64 1) (const u32 20) (const u32 200)))',
        '    (call println_u32 (vec.get_u32 h (const u64 1) (const u32 0)))',
        '    (call println_i64 (vec.exchange_u32_2 h (const u64 0) (const u32 11) (const u32 22)))',
        '    (call println_u32 (vec.get_u32 h (const u64 0) (const u32 0)))',
        '    (call println_u32 (vec.get_u32 h (const u64 1) (const u32 0)))',
        '    (call println_bool (vec.set_len_u32 h (const u64 3)))',
        '    (call println_u64 (vec.len_u32 h))',
        '    (call println_bool (vec.set_len_u32 h (const u64 9999)))',
        '    (call println_bool (vec.write_u32_5 h (const u64 20) (const u32 100) (const u32 101) (const u32 102) (const u32 103) (const u32 104)))',
        '    (call println_u64 (vec.len_u32 h))',
        '    (call println_bool (vec.set_len_u32 h (const u64 25)))',
        '    (call println_u64 (vec.len_u32 h))',
        '    (call println_u32 (vec.get_u32 h (const u64 20) (const u32 0)))',
        '    (call println_u32 (vec.get_u32 h (const u64 24) (const u32 0)))',
        '    (let b (bytes.new (const u64 2)))',
        '    (call println_bool (bytes.append_str b "hello"))',
        '    (call println_bool (bytes.append_range b "XXworldYY" (const u64 2) (const u64 7)))',
        '    (call println_bool (bytes.append_range b "abcdef" (const u64 4) (const u64 99)))',
        '    (call println_bool (bytes.append_range b "abc" (const u64 9) (const u64 10)))',
        '    (call println_bool (bytes.append_range_u8 b "0123" (const u64 1) (const u64 3) (const u32 33)))',
        '    (call println_bool (bytes.append_range2_u8 b "0123" (const u64 0) (const u64 2) (const u32 44) (const u32 45)))',
        '    (call println_bool (bytes.append_u8 b (const u32 33)))',
        '    (call println_bool (bytes.append2_u8 b (const u32 63) (const u32 33)))',
        '    (call println_u64 (bytes.len b))',
        '    (let bs (bytes.take_string b))',
        '    (call println_string bs)',
        '    (bytes.free b)',
        '    (let b2 (bytes.new (const u64 1)))',
        '    (let okb (bytes.append_str b2 "ok"))',
        '    (call println_string (bytes.to_string b2))',
        '    (bytes.free b2)',
        '    (drop okb)',
        # bytes.get_u8 / bytes.set_u8 boundaries
        '    (let b3 (bytes.new (const u64 1)))',
        '    (call println_bool (bytes.append_str b3 "abcdefghij"))',
        '    (call println_u64 (bytes.len b3))',
        '    (call println_u32 (bytes.get_u8 b3 (const u64 0) (const u32 99)))',
        '    (call println_u32 (bytes.get_u8 b3 (const u64 9) (const u32 99)))',
        '    (call println_u32 (bytes.get_u8 b3 (const u64 10) (const u32 99)))',
        '    (call println_u32 (bytes.get_u8 b3 (const u64 18446744073709551615) (const u32 77)))',
        '    (call println_bool (bytes.set_u8 b3 (const u64 0) (const u32 300)))',
        '    (call println_u32 (bytes.get_u8 b3 (const u64 0) (const u32 0)))',
        '    (call println_bool (bytes.set_u8 b3 (const u64 9) (const u32 255)))',
        '    (call println_bool (bytes.set_u8 b3 (const u64 10) (const u32 1)))',
        '    (call println_bool (bytes.set_u8 b3 (const u64 18446744073709551615) (const u32 1)))',
        '    (call println_u32 (bytes.get_u8 b3 (const u64 9) (const u32 0)))',
        '    (call println_u32 (bytes.get_u8 b3 (const u64 10) (const u32 123)))',
        '    (call println_u64 (bytes.len b3))',
        '    (bytes.free b3)',
        # bytes.copy_within overlap directions and bounds
        '    (let b4 (bytes.new (const u64 1)))',
        '    (call println_bool (bytes.append_str b4 "abcdefghij"))',
        '    (call println_bool (bytes.copy_within b4 (const u64 2) (const u64 4) (const u64 5)))',
        '    (call println_string (bytes.to_string b4))',
        '    (bytes.free b4)',
        '    (let b5 (bytes.new (const u64 1)))',
        '    (call println_bool (bytes.append_str b5 "abcdefghij"))',
        '    (call println_bool (bytes.copy_within b5 (const u64 4) (const u64 0) (const u64 5)))',
        '    (call println_string (bytes.to_string b5))',
        '    (call println_bool (bytes.copy_within b5 (const u64 3) (const u64 3) (const u64 4)))',
        '    (call println_string (bytes.to_string b5))',
        '    (call println_bool (bytes.copy_within b5 (const u64 10) (const u64 0) (const u64 0)))',
        '    (call println_bool (bytes.copy_within b5 (const u64 0) (const u64 10) (const u64 0)))',
        '    (call println_bool (bytes.copy_within b5 (const u64 11) (const u64 0) (const u64 0)))',
        '    (call println_bool (bytes.copy_within b5 (const u64 0) (const u64 11) (const u64 0)))',
        '    (call println_bool (bytes.copy_within b5 (const u64 6) (const u64 0) (const u64 5)))',
        '    (call println_bool (bytes.copy_within b5 (const u64 0) (const u64 6) (const u64 5)))',
        '    (call println_bool (bytes.copy_within b5 (const u64 0) (const u64 0) (const u64 11)))',
        '    (call println_bool (bytes.copy_within b5 (const u64 18446744073709551615) (const u64 0) (const u64 1)))',
        '    (call println_bool (bytes.copy_within b5 (const u64 0) (const u64 18446744073709551615) (const u64 1)))',
        '    (call println_string (bytes.to_string b5))',
        '    (call println_bool (bytes.copy_within b5 (const u64 0) (const u64 0) (const u64 0)))',
        '    (call println_string (bytes.to_string b5))',
        '    (bytes.free b5)',
        # invalid handle behavior
        '    (call println_u32 (bytes.get_u8 (const i64 0) (const u64 0) (const u32 55)))',
        '    (call println_bool (bytes.set_u8 (const i64 0) (const u64 0) (const u32 1)))',
        '    (call println_bool (bytes.copy_within (const i64 0) (const u64 0) (const u64 0) (const u64 0)))',
        '    (call println_string (bytes.slice_to_string (const i64 0) (const u64 0) (const u64 5)))',
        '    (call println_string (bytes.as_string (const i64 0) (const u64 0) (const u64 5)))',
        '    (call println_bool (bytes.truncate (const i64 0) (const u64 0)))',
        '    (call println_bool (bytes.reserve (const i64 0) (const u64 8)))',
        '    (bytes.free (const i64 0))',
        # bytes.truncate / bytes.reserve
        '    (let b6 (bytes.new (const u64 1)))',
        '    (call println_bool (bytes.append_str b6 "abcdef"))',
        '    (call println_bool (bytes.truncate b6 (const u64 3)))',
        '    (call println_u64 (bytes.len b6))',
        '    (call println_string (bytes.slice_to_string b6 (const u64 0) (const u64 10)))',
        '    (call println_bool (bytes.truncate b6 (const u64 4)))',
        '    (call println_u64 (bytes.len b6))',
        '    (call println_bool (bytes.truncate b6 (const u64 0)))',
        '    (call println_u64 (bytes.len b6))',
        '    (call println_bool (bytes.append_str b6 "xy"))',
        '    (call println_bool (bytes.reserve b6 (const u64 2)))',
        '    (call println_bool (bytes.reserve b6 (const u64 0)))',
        '    (call println_bool (bytes.reserve b6 (const u64 1024)))',
        '    (call println_bool (bytes.append_str b6 "0123456789"))',
        '    (call println_u64 (bytes.len b6))',
        '    (call println_string (bytes.slice_to_string b6 (const u64 0) (const u64 100)))',
        '    (call println_bool (bytes.reserve b6 (const u64 18446744073709551615)))',
        '    (call println_bool (bytes.append_str b6 "Z"))',
        '    (call println_string (bytes.to_string b6))',
        '    (bytes.free b6)',
        # bytes.slice_to_string / bytes.as_string
        '    (let b7 (bytes.new (const u64 2)))',
        '    (call println_bool (bytes.append_str b7 "abcdef"))',
        '    (call println_string (bytes.slice_to_string b7 (const u64 1) (const u64 3)))',
        '    (call println_string (bytes.slice_to_string b7 (const u64 4) (const u64 10)))',
        '    (call println_string (bytes.slice_to_string b7 (const u64 6) (const u64 3)))',
        '    (call println_string (bytes.slice_to_string b7 (const u64 100) (const u64 100)))',
        '    (call println_string (bytes.slice_to_string b7 (const u64 18446744073709551615) (const u64 18446744073709551615)))',
        '    (let indep (bytes.slice_to_string b7 (const u64 0) (const u64 3)))',
        '    (call println_string indep)',
        '    (call println_bool (bytes.set_u8 b7 (const u64 0) (const u32 90)))',
        '    (call println_string indep)',
        '    (call println_string (bytes.slice_to_string b7 (const u64 0) (const u64 3)))',
        '    (call println_string (bytes.as_string b7 (const u64 1) (const u64 3)))',
        '    (call println_string (bytes.as_string b7 (const u64 4) (const u64 10)))',
        '    (call println_string (bytes.as_string b7 (const u64 6) (const u64 3)))',
        '    (call println_string (bytes.as_string b7 (const u64 100) (const u64 100)))',
        '    (call println_string (bytes.as_string b7 (const u64 0) (const u64 6)))',
        '    (call println_string (bytes.to_string b7))',
        '    (bytes.free b7)',
        '    (vec.free_u32 h)',
    ]
    expected += [
        b"true", b"true", b"9", b"true", b"false", b"30", b"40",
        str(2 | (30 << 32)).encode(), b"20",
        str(1 | (20 << 32)).encode(), b"11", b"22",
        b"true", b"3", b"false", b"true", b"3", b"true", b"25", b"100", b"104",
        b"true", b"true", b"true", b"true", b"true", b"true", b"true", b"true",
        b"22", b"helloworldef12!01,-!?!", b"ok",
        # bytes get/set
        b"true", b"10", b"97", b"106", b"99", b"77",
        b"true", b"44", b"true", b"false", b"false", b"255", b"123", b"10",
        # copy_within
        b"true", b"true", b"abefghihij",
        b"true", b"true", b"abcdabcdej", b"true", b"abcdabcdej",
        b"true", b"true", b"false", b"false", b"false", b"false",
        b"false", b"false", b"false", b"abcdabcdej", b"true", b"abcdabcdej",
        # invalid handle
        b"55", b"false", b"false", b"", b"", b"false", b"false",
        # truncate / reserve
        b"true", b"true", b"3", b"abc", b"false", b"3", b"true", b"0",
        b"true", b"true", b"true", b"true", b"true", b"12", b"xy0123456789",
        b"false", b"true", b"xy0123456789Z",
        # slice_to_string / as_string
        b"true", b"bcd", b"ef", b"", b"", b"", b"abc", b"true", b"abc", b"Zbc",
        b"bcd", b"ef", b"", b"", b"Zbcdef", b"Zbcdef",
    ]
    lines += [
        '    (return (const u32 0))))',
    ]
    return ("\n".join(lines) + "\n").encode("latin-1"), b"\n".join(expected) + b"\n"


def main():
    source, expected = build_source()
    src = TMP / "prims.anl"
    src.write_bytes(source)
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    interp = ri.stdout
    if interp == expected + b"0\n":
        interp = expected
    exe = TMP / "prims"
    rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0 or rb.returncode != 0:
        print("interp rc:", ri.returncode, "build rc:", rb.returncode)
        print(ri.stderr.decode("utf-8", "replace"))
        print(rb.stderr.decode("utf-8", "replace"))
        sys.exit(1)
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=env)
    if (rn.returncode != 0 or interp != expected or rn.stdout != expected
            or "LeakSanitizer" in rn.stderr.decode("utf-8", "replace")
            or "AddressSanitizer" in rn.stderr.decode("utf-8", "replace")):
        print("interp:", interp)
        print("native:", rn.stdout)
        print("expected:", expected)
        print(rn.stderr.decode("utf-8", "replace")[:2000])
        sys.exit(1)
    print("native primitives smoke ok")


if __name__ == "__main__":
    main()
