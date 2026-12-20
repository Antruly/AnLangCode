#!/usr/bin/env python3
"""Parity gate for the pure AnLang std.json DOM vs the yyjson backend.

Compares value_type/path_* /parse_result error offsets byte-for-byte across the
native DOM parser and the yyjson C backend for a generated corpus, edge cases,
deep nesting, and repeated parse/free reuse. Also runs a subset on the
interpreter for both backends.
"""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="uvjsonparity-"))
PATHS = [
    b"", b"a", b"b", b"arr", b"arr/0", b"arr/1", b"arr/01", b"arr/2/k",
    b"arr/3", b"arr/-1", b"arr/99999999999999999999999999999999999", b"/",
    b"//a//", b"../a", b"s", b"t", b"f", b"n", b"i", b"r", b"c", b"d",
    b"missing", b"a/", b"x",
]


def anl_lit(data: bytes) -> str:
    out = bytearray(b'"')
    for b in data:
        if b == 34:
            out += b'\\"'
        elif b == 92:
            out += b'\\\\'
        elif b == 10:
            out += b'\\n'
        elif b == 13:
            out += b'\\r'
        elif b == 9:
            out += b'\\t'
        elif b < 0x20 or b == 0x7F:
            out += ("\\u{%x}" % b).encode()
        else:
            out.append(b)
    out += b'"'
    return bytes(out).decode("latin-1")


def make_cases():
    rng = random.Random(777)
    alpha = "abcXYZ0123 _-"

    def gen(depth=0):
        if depth > 2 or rng.random() < 0.35:
            k = rng.randrange(5)
            if k == 0:
                return rng.randrange(-10000, 10000)
            if k == 1:
                return round(rng.uniform(-100.0, 100.0), 3)
            if k == 2:
                return rng.choice([True, False])
            if k == 3:
                return None
            return ''.join(rng.choice(alpha) for _ in range(rng.randrange(0, 10)))
        if rng.random() < 0.5:
            return [gen(depth + 1) for _ in range(rng.randrange(0, 5))]
        d = {}
        for _ in range(rng.randrange(0, 5)):
            d[''.join(rng.choice("abcxyz") for _ in range(rng.randrange(1, 6)))] = gen(depth + 1)
        return d

    cases = []
    for _ in range(30):
        doc = gen()
        cases.append(json.dumps(doc, separators=(',', ':'), ensure_ascii=True).encode())
    edges = [
        b"", b" ", b"null", b"true", b"false", b"0", b"-0", b"1", b"-1",
        b"1.0", b"1e2", b"1E+2", b"-0.0", b"18446744073709551615",
        b"18446744073709551616", b"-9223372036854775808",
        b"-9223372036854775809", b"9223372036854775808", b"1e999", b"-1e999",
        b"1e-999", b"-1e-999", b"5e-324", b"-5e-324", b"1e308", b"1e309",
        b"0.0", b"-0e0", b"[1,2]", b"{}", b"[]", b" {\"a\":1} ",
        b"{\"a\":1} x", b"[1,]", b"{\"a\":1,}", b"01", b"1.", b".1", b"+1",
        b"1e", b"1e+", b"tru", b"nul", b"\"a\"", b"\"a\\u0041\"",
        b"\"\\ud83d\\ude00\"", b"\"\\ud800\"", b"\"\\udc00\"", b"\"\\ud800x\"",
        b"\"\\ud83d\\ude00\\ud83d\\ude01\"", b"\"\\u0000a\"", b"\"a\nb\"",
        b"\"a\tb\"", b"\"\\x\"", b"\"\\/\"", b"\"\\b\\f\\n\\r\\t\"",
        b"\"\\u12\"", b"\"\\u12g4\"", b"NaN", b"Infinity", b"-Infinity",
        b"\xef\xbb\xbf{}", b"\"\xef\xbb\xbf\"", b"\"\xc0\x80\"",
        b"\"\xe0\x80\x80\"", b"\"\xed\xa0\x80\"", b"\"\xf4\x90\x80\x80\"",
        b"\"\xf0\x90\x80\x80\"", b"\"\xe2\x82\xac\"", b"\"\x01\"", b"\"\x7f\"",
        b"\"\xff\"", b"\"\xc3\"",
        b"{\"a\":1,\"a\":2,\"arr\":[10,20,{\"k\":\"v\"}],\"\":7}",
        b"{\"a\\u0062\":4,\"ab\":5}", b"{\"x\\u0000y\":1,\"x\":2}",
        b"{\"a\":{\"b\":1},\"a\":{\"c\":2}}",
        b"{\"a\":1e2,\"b\":-0,\"c\":9223372036854775808,\"d\":18446744073709551615}",
        b"[[[[[[[[[[[[[[[[[[[[1]]]]]]]]]]]]]]]]]]]]", b"{\"arr\":[1,2]}",
        b"{\"a\":[1,2,3,4,5]}",
        b"{\"s\":\"hi\",\"t\":true,\"f\":false,\"n\":null,\"i\":-5,\"r\":1.25}",
        b"{\"a\":1,\"b\":2}",
    ]
    cases.extend(edges)
    return cases


def build_program(cases, paths, stem):
    lines = [
        '(anl 1 (module parity)',
        f'  (import "{ROOT}/lib/std/json.anl" (only parse_result free_handle path_u64 path_i64 path_f64 path_bool path_string value_type path_type path_len valid))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_i64 println_f64 println_bool println_u32))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
        '  (fn run_case (params (s string)) (ret unit) (effects io alloc)',
        '    (call println_bool (call valid s))',
        '    (let doc (call parse_result s))',
        '    (match doc (ok h) (do',
        '      (call println_string "<OK>")',
        '      (call println_u32 (call value_type h))',
    ]
    for p in paths:
        lit = anl_lit(p)
        lines += [
            '      (call println_string "<P>")',
            f'      (call println_u32 (call path_type h {lit}))',
            f'      (call println_i64 (call path_len h {lit}))',
            f'      (call println_u64 (call path_u64 h {lit} (const u64 777777)))',
            f'      (call println_i64 (call path_i64 h {lit} (const i64 -777777)))',
            f'      (call println_f64 (call path_f64 h {lit} (const f64 -777.5)))',
            f'      (call println_bool (call path_bool h {lit} (const bool true)))',
            f'      (call println_string (call path_string h {lit} "FALLBACK"))',
            '      (call println_string "|")',
        ]
    lines += [
        '      (call free_handle h) (const unit)) (err o) (do',
        '      (call println_string "<ERR>")',
        '      (call println_i64 o) (const unit)))',
        '    (call println_string "<END>")',
        '    (return (const unit)))',
        '  (fn main (params) (ret u32) (effects io alloc)',
    ]
    for s in cases:
        lines.append(f'    (call run_case {anl_lit(s)})')
    lines.append('    (return (const u32 0))))')
    src = ('\n'.join(lines) + '\n').encode('latin-1')
    srcp = TMP / (stem + '.anl')
    srcp.write_bytes(src)
    exe = TMP / stem
    rb = subprocess.run([str(ANLANG), 'build', str(srcp), '-o', str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print((rb.stdout + rb.stderr).decode('utf-8', 'replace')[:2000])
        raise SystemExit(f"build failed for {stem}")
    return srcp, exe


def run_backend(exe, backend):
    env = dict(os.environ)
    env["ANLANG_JSON_BACKEND"] = backend
    r = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, env=env)
    if r.returncode != 0:
        print(r.stderr.decode('utf-8', 'replace')[:1000])
        raise SystemExit(f"{backend} run failed")
    return r.stdout


def check_binary_parity(cases, paths, stem, asan=False):
    srcp, exe = build_program(cases, paths, stem)
    native = run_backend(exe, "native")
    yyjson = run_backend(exe, "yyjson")
    if native != yyjson:
        al, bl = native.split(b'\n'), yyjson.split(b'\n')
        for i, (x, y) in enumerate(zip(al, bl)):
            if x != y:
                idx = sum(1 for z in al[:i] if z == b'<END>')
                print("first diff line", i, "native=", x, "yyjson=", y,
                      "case", idx, cases[idx] if idx < len(cases) else b'?')
                break
        raise SystemExit(f"parity mismatch ({stem})")
    if asan:
        libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                    "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                        if Path(p).exists()), None)
        if libasan:
            env = dict(os.environ)
            env["ANLANG_JSON_BACKEND"] = "native"
            env["LD_PRELOAD"] = libasan
            env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
            r = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env=env)
            err = r.stderr.decode('utf-8', 'replace')
            if r.returncode != 0 or r.stdout != native or "LeakSanitizer" in err or "AddressSanitizer" in err:
                print(err[:2000])
                raise SystemExit(f"ASan parity failed ({stem})")
    return native


def check_interpreter_parity(cases, paths):
    srcp, _ = build_program(cases, paths, "parity_interp")
    outs = {}
    for backend in ("native", "yyjson"):
        env = dict(os.environ)
        env["ANLANG_JSON_BACKEND"] = backend
        r = subprocess.run([str(ANLANG), "run", str(srcp)], cwd=str(ROOT),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=env, timeout=120)
        if r.returncode != 0:
            print(r.stderr.decode('utf-8', 'replace')[:1000])
            raise SystemExit(f"interpreter parity failed ({backend})")
        out = r.stdout
        if out.endswith(b"0\n"):
            out = out[:-2]
        outs[backend] = out
    if outs["native"] != outs["yyjson"]:
        raise SystemExit("interpreter parity mismatch")


def check_deep(depth):
    text = "[" * depth + "1" + "]" * depth
    src = f'''(anl 1 (module deep)
  (import "{ROOT}/lib/std/json.anl" (only parse_result free_handle path_type path_len valid validate))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64 println_u32))
  (fn main (params) (ret u32) (effects io alloc)
    (let s {anl_lit(text.encode())})
    (call println_bool (call valid s))
    (call println_i64 (call validate s))
    (let doc (call parse_result s))
    (match doc (ok h) (do
      (call println_u32 (call path_type h ""))
      (call println_i64 (call path_len h ""))
      (call free_handle h) (const unit))
      (err o) (do (call println_i64 o) (const unit)))
    (return (const u32 0))))
'''
    srcp = TMP / f"deep_{depth}.anl"
    srcp.write_text(src)
    exe = TMP / f"deep_{depth}"
    rb = subprocess.run([str(ANLANG), "build", str(srcp), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print((rb.stdout + rb.stderr).decode('utf-8', 'replace')[:1000])
        raise SystemExit(f"deep build failed ({depth})")
    native = run_backend(exe, "native")
    yyjson = run_backend(exe, "yyjson")
    expected = b"true\n0\n6\n1\n"
    if native != expected or yyjson != expected:
        raise SystemExit(f"deep parity mismatch ({depth}): {native!r} vs {yyjson!r}")


def check_reuse():
    src = f'''(anl 1 (module reuse)
  (import "{ROOT}/lib/std/json.anl" (only parse_result free_handle path_u64 path_len path_string path_f64 path_bool))
  (import "{ROOT}/lib/std/string.anl" (only equals println_string))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (let s "{{\\"a\\":[1,2,3],\\"b\\":\\"hi\\",\\"c\\":3.5,\\"k\\":true}}")
    (let i (const u64 0))
    (let ok (const u64 0))
    (let total (const u64 0))
    (while (lt i (const u64 1000)) (do
      (let doc (call parse_result s))
      (match doc (ok h) (do
        (let a (call path_u64 h "a/2" (const u64 0)))
        (let l (call path_len h "a"))
        (let str (call path_string h "b" "x"))
        (let f (call path_f64 h "c" (const f64 0.0)))
        (let b (call path_bool h "k" (const bool false)))
        (if (and (eq a (const u64 3)) (and (eq l (const i64 3))
                 (and (call equals str "hi") (and (gt f (const f64 3.0)) b))))
          (do (set ok (add ok (const u64 1)))) (do))
        (set total (add total a))
        (call free_handle h) (const unit))
        (err o) (do (drop o) (const unit)))
      (set i (add i (const u64 1)))))
    (call println_u64 ok)
    (call println_u64 total)
    (return (const u32 0))))
'''
    srcp = TMP / "reuse.anl"
    srcp.write_text(src)
    exe = TMP / "reuse"
    rb = subprocess.run([str(ANLANG), "build", str(srcp), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print((rb.stdout + rb.stderr).decode('utf-8', 'replace')[:1000])
        raise SystemExit("reuse build failed")
    native = run_backend(exe, "native")
    yyjson = run_backend(exe, "yyjson")
    expected = b"1000\n3000\n"
    if native != expected or yyjson != expected:
        raise SystemExit(f"reuse mismatch: {native!r} {yyjson!r}")
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env = dict(os.environ)
        env["ANLANG_JSON_BACKEND"] = "native"
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        r = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=env)
        err = r.stderr.decode('utf-8', 'replace')
        if r.returncode != 0 or r.stdout != expected or "LeakSanitizer" in err or "AddressSanitizer" in err:
            print(err[:2000])
            raise SystemExit("reuse ASan failed")


def main():
    cases = make_cases()
    full = check_binary_parity(cases, PATHS, "parity_full", asan=True)
    if full.count(b"<END>") != len(cases):
        raise SystemExit("missing case output")
    interp_cases = cases[:3] + [cases[39], cases[43], cases[44], cases[45],
                                cases[84], cases[85], cases[86], cases[87],
                                cases[88], cases[89]]
    check_interpreter_parity(interp_cases, PATHS)
    check_deep(2000)
    check_deep(10000)
    check_reuse()
    print(f"json native parity ok: {len(cases)} cases, deep=2000/10000, reuse=1000")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
