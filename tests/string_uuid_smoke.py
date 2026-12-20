#!/usr/bin/env python3
"""Verify std.string UUID text helpers against a strict Python reference."""
import random, subprocess, sys, tempfile, uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="uuidstring-"))
src = tmp / "uuid.anl"

HEX_BYTES = set(b"0123456789abcdefABCDEF")
HEX_CHARS = "0123456789abcdefABCDEF"
DASH_POS = {8, 13, 18, 23}
FB_STR = "<invalid>"
FB_U64 = 424242


def ref_valid(b: bytes) -> bool:
    if len(b) == 36:
        for i, c in enumerate(b):
            if i in DASH_POS:
                if c != 0x2D:
                    return False
            elif c not in HEX_BYTES:
                return False
        return True
    if len(b) == 32:
        return all(c in HEX_BYTES for c in b)
    return False


def ref_canonical_or(b: bytes, fallback: bytes) -> bytes:
    if not ref_valid(b):
        return fallback
    h = bytes(c + 0x20 if 0x41 <= c <= 0x5A else c for c in b if c != 0x2D)
    return (
        h[0:8] + b"-" + h[8:12] + b"-" + h[12:16] + b"-"
        + h[16:20] + b"-" + h[20:32]
    )


def ref_version_or(b: bytes, fallback: int) -> int:
    if not ref_valid(b):
        return fallback
    h = [c for c in b if c != 0x2D]
    c = h[12]
    if 0x30 <= c <= 0x39:
        return c - 0x30
    if 0x61 <= c <= 0x66:
        return c - 0x61 + 10
    return c - 0x41 + 10


def ref_format(hi: int, lo: int) -> bytes:
    h = f"{((hi << 64) | lo):032x}"
    return (
        f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"
    ).encode("ascii")


def anl_str(b: bytes) -> str:
    out = []
    for c in b:
        if c == 0x22:
            out.append('\\"')
        elif c == 0x5C:
            out.append("\\\\")
        elif c == 0x0A:
            out.append("\\n")
        elif c == 0x0D:
            out.append("\\r")
        elif c == 0x09:
            out.append("\\t")
        elif 32 <= c < 127:
            out.append(chr(c))
        else:
            raise ValueError(f"cannot encode byte {c}")
    return '"' + "".join(out) + '"'


lines = []
expected_lines = []


def add_uuid(b: bytes, expected_valid=None, expected_canonical=None,
             expected_version=None):
    valid = ref_valid(b)
    canonical = ref_canonical_or(b, FB_STR.encode())
    version = ref_version_or(b, FB_U64)
    if expected_valid is not None:
        assert valid == expected_valid, (b, valid, expected_valid)
    if expected_canonical is not None:
        assert canonical == expected_canonical, (b, canonical, expected_canonical)
    if expected_version is not None:
        assert version == expected_version, (b, version, expected_version)
    if valid:
        u = uuid.UUID(canonical.decode("ascii"))
        assert u.hex == "".join(chr(c) for c in b if c != 0x2D).lower()
        assert str(u) == canonical.decode("ascii")
        assert ((u.int >> 76) & 0xF) == version
    lines.append(
        f"    (call emit_uuid {anl_str(b)} {anl_str(FB_STR.encode())})"
    )
    expected_lines.append(
        ("1" if valid else "0") + "\n"
        + canonical.decode("ascii") + "\n"
        + str(version)
    )


def add_format(hi: int, lo: int, expected=None):
    s = ref_format(hi, lo)
    if expected is not None:
        assert s == expected, (hi, lo, s, expected)
    assert ref_valid(s)
    assert ref_canonical_or(s, b"<bad>") == s
    u = uuid.UUID(int=(hi << 64) | lo)
    assert str(u).encode("ascii") == s
    lines.append(
        f"    (call emit_fmt (const u64 {hi}) (const u64 {lo}))"
    )
    expected_lines.append(s.decode("ascii") + "\n1\n" + s.decode("ascii"))


# Fixed valid vectors.
add_uuid(b"550e8400-e29b-41d4-a716-446655440000", True,
         b"550e8400-e29b-41d4-a716-446655440000", 4)
add_uuid(b"550E8400-E29B-41D4-A716-446655440000", True,
         b"550e8400-e29b-41d4-a716-446655440000", 4)
add_uuid(b"550e8400e29b41d4a716446655440000", True,
         b"550e8400-e29b-41d4-a716-446655440000", 4)
add_uuid(b"550E8400E29B41D4A716446655440000", True,
         b"550e8400-e29b-41d4-a716-446655440000", 4)
add_uuid(b"00000000-0000-0000-0000-000000000000", True,
         b"00000000-0000-0000-0000-000000000000", 0)
add_uuid(b"00000000000000000000000000000000", True,
         b"00000000-0000-0000-0000-000000000000", 0)
add_uuid(b"018f3d2c-7b1e-7c3a-9f10-1a2b3c4d5e6f", True,
         b"018f3d2c-7b1e-7c3a-9f10-1a2b3c4d5e6f", 7)
add_uuid(b"ffffffff-ffff-ffff-ffff-ffffffffffff", True,
         b"ffffffff-ffff-ffff-ffff-ffffffffffff", 15)

# Fixed invalid vectors.
for bad in [
    b"",
    b"550e8400-e29b-41d4-a716-44665544000",
    b"550e8400-e29b-41d4-a716-4466554400000",
    b"550e8400-e29b-41d4-a716-44665544000g",
    b"550e8400e29b41d4a71644665544000",
    b"550e8400e29b41d4a7164466554400000",
    b"550e840-0e29b-41d4-a716-446655440000",
    b"{550e8400-e29b-41d4-a716-446655440000}",
    b"urn:uuid:550e8400-e29b-41d4-a716-446655440000",
    b"550e8400-e29b-41d4-a716-446655440000 ",
    b" 550e8400-e29b-41d4-a716-446655440000",
    b"550e8400-e29b-41d4-a716-446655440000\n",
    b"550e8400:e29b:41d4:a716:446655440000",
    b"550e8400e29b41d4a716446655440000-",
]:
    add_uuid(bad, False,
             FB_STR.encode(), FB_U64)

# Fixed format vectors.
add_format(0x550E8400E29B41D4, 0xA716446655440000,
           b"550e8400-e29b-41d4-a716-446655440000")
add_format(0, 0, b"00000000-0000-0000-0000-000000000000")
add_format(0xFFFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFF,
           b"ffffffff-ffff-ffff-ffff-ffffffffffff")
add_format(0, 1, b"00000000-0000-0000-0000-000000000001")
add_format(0x0123456789ABCDEF, 0xFEDCBA9876543210,
           b"01234567-89ab-cdef-fedc-ba9876543210")

# Fixed-seed randomized cases.
rng = random.Random(20261225)

for _ in range(200):
    h = "".join(rng.choice(HEX_CHARS) for _ in range(32))
    if rng.random() < 0.5:
        text = h
    else:
        text = (
            h[0:8] + "-" + h[8:12] + "-" + h[12:16] + "-"
            + h[16:20] + "-" + h[20:32]
        )
    add_uuid(text.encode("ascii"))

for _ in range(100):
    add_format(rng.getrandbits(64), rng.getrandbits(64))

HEADER = f'''(anl 1 (module uuidcheck)
  (import "{ROOT}/lib/std/string.anl" (only uuid_is_valid uuid_canonical_or uuid_format uuid_version_or println_string format_u64))
  (fn emit_uuid
    (params (s string) (fb string)) (ret unit) (effects io alloc)
    (let v (call uuid_is_valid s))
    (call println_string (select v "1" "0"))
    (call println_string (call uuid_canonical_or s fb))
    (call println_string (call format_u64 (call uuid_version_or s (const u64 {FB_U64}))))
    (return (const unit)))
  (fn emit_fmt
    (params (hi u64) (lo u64)) (ret unit) (effects io alloc)
    (let s (call uuid_format hi lo))
    (call println_string s)
    (call println_string (select (call uuid_is_valid s) "1" "0"))
    (call println_string (call uuid_canonical_or s "<mismatch>"))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
'''


def make_source(body_lines):
    return HEADER + chr(10).join(body_lines) + "\n    (return (const u32 0))))\n"


expected = ("\n".join(expected_lines) + "\n").encode("utf-8")

# The interpreter has a 1,000,000-step budget per run and the native backend
# limits each function to 2048 temporaries, so run both over chunks of 30
# cases and concatenate stdout.
CHUNK = 30
interp_out = bytearray()
native_out = bytearray()
for start in range(0, len(lines), CHUNK):
    chunk_cases = lines[start:start + CHUNK]
    chunk_src = tmp / f"uuid_{start}.anl"
    chunk_src.write_text(make_source(chunk_cases), encoding="utf-8")
    chunk_expected = ("\n".join(expected_lines[start:start + CHUNK]) + "\n").encode("utf-8")
    ri = subprocess.run([str(ANLANG), "run", str(chunk_src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        print(ri.stderr.decode()); sys.exit(1)
    if ri.stdout != chunk_expected + b"0\n":
        print("interp:", ri.stdout); print("expected:", chunk_expected + b"0\n")
        print(ri.stderr.decode()); sys.exit(1)
    interp_out.extend(chunk_expected)
    exe = tmp / f"uuid_{start}"
    rb = subprocess.run([str(ANLANG), "build", str(chunk_src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print(rb.stderr.decode()); sys.exit(1)
    rn = subprocess.run([str(exe)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rn.returncode != 0 or rn.stdout != chunk_expected:
        print("native:", rn.stdout); print("expected:", chunk_expected)
        print(rn.stderr.decode()); sys.exit(1)
    native_out.extend(rn.stdout)

if bytes(interp_out) != expected or bytes(native_out) != expected:
    print("interp:", bytes(interp_out)); print("native:", bytes(native_out))
    print("expected:", expected)
    sys.exit(1)
print("string uuid smoke ok")
