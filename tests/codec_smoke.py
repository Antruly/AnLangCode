#!/usr/bin/env python3
"""Cross-check std.codec hex/base64 helpers against Python reference."""
import base64, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
inputs = ["", "a", "ab", "abc", "hello", "The quick brown fox", "0123456789"]
lines = [f'''(anl 1 (module codectest)
  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or base64_encode base64_decode_or url_encode url_decode_or base64url_encode base64url_decode_or))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
''']
expected = []
for s in inputs:
    esc = s.replace('\\', '\\\\').replace('"', '\\"')
    hx = s.encode().hex()
    b64 = base64.b64encode(s.encode()).decode()
    expected += [hx, b64, s, s]
    lines.append(f'    (call println_string (call hex_encode "{esc}"))\n')
    lines.append(f'    (call println_string (call base64_encode "{esc}"))\n')
    lines.append(f'    (call println_string (call hex_decode_or "{hx}" "ERR"))\n')
    lines.append(f'    (call println_string (call base64_decode_or "{b64}" "ERR"))\n')
    u64 = base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")
    expected += [u64, s]
    lines.append(f'    (call println_string (call base64url_encode "{esc}"))\n')
    lines.append(f'    (call println_string (call base64url_decode_or "{u64}" "ERR"))\n')
# invalid decode paths
for bad in ["0", "zz", "AA=A"]:
    lines.append(f'    (call println_string (call base64_decode_or "{bad}" "BAD"))\n')
    expected.append("BAD")
lines.append('    (call println_string (call base64url_decode_or "!!" "BAD"))\n')
expected.append("BAD")
lines.append('    (call println_string (call url_encode "a b+c/é"))\n')
expected.append("a%20b%2Bc%2F%C3%A9")
lines.append('    (call println_string (call url_decode_or "a+b%20c%2F%C3%A9" "BAD"))\n')
expected.append("a b c/é")
lines.append('    (call println_string (call url_decode_or "bad%2" "BAD"))\n')
expected.append("BAD")
lines.append('    (call println_string (call url_decode_or "bad%ZZ" "BAD"))\n')
expected.append("BAD")
lines.append('    (return (const u32 0))))\n')
exp = ('\n'.join(expected) + '\n').encode()
tmp = Path(tempfile.mkdtemp(prefix="anlangc-"))
src = tmp / "codec.anl"
src.write_text(''.join(lines))
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == exp + b"0\n": out = exp
exe = tmp / "codec"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != exp or rn.stdout != exp:
    print("mismatch"); print("interp:", out); print("native:", rn.stdout); print("expected:", exp); sys.exit(1)
print(f"codec smoke ok: {len(inputs)} roundtrips")
