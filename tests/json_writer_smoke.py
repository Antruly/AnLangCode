#!/usr/bin/env python3
"""Verify std.json minify_or/pretty_or formatting on interpreter and native."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anljsonw-"))
src = tmp / "jsonwriter.anl"

body = []
expected = []


def anl_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def add_string(expr, value):
    body.append(f"    (call println_string {expr})")
    expected.append(value)


def add_bool(expr, value):
    body.append(f"    (call println_bool {expr})")
    expected.append("true" if value else "false")


def add_validate(expr):
    add_bool(f'(eq (call validate {expr}) (const i64 0))', True)


nested_in = ' {"a" : [ 1 , { "b" : "x" , "c" : [ true , false ] } ] , "d" : null } '
nested_min = '{"a":[1,{"b":"x","c":[true,false]}],"d":null}'
nested_p0 = '{\n"a": [\n1,\n{\n"b": "x",\n"c": [\ntrue,\nfalse\n]\n}\n],\n"d": null\n}'
nested_p2 = '{\n  "a": [\n    1,\n    {\n      "b": "x",\n      "c": [\n        true,\n        false\n      ]\n    }\n  ],\n  "d": null\n}'
nested_p4 = '{\n    "a": [\n        1,\n        {\n            "b": "x",\n            "c": [\n                true,\n                false\n            ]\n        }\n    ],\n    "d": null\n}'
bs = chr(92)
special = '{"s":"{}[]:,' + bs + '"' + bs + bs + ' and' + bs + 'nline ' + bs + 'u0041"}'
special_p2 = '{\n  "s": "{}[]:,' + bs + '"' + bs + bs + ' and' + bs + 'nline ' + bs + 'u0041"\n}'
utf_in = '{"u":"café 中"}'
spaced_obj = ' { } '
spaced_arr = ' [ ] '
utf_p2 = '{\n  "u": "café 中"\n}'
empty_nested = '{"a":{},"b":[]}'
empty_nested_p2 = '{\n  "a": {},\n  "b": []\n}'
indent8_in = '{"k":1}'
indent8_out = '{\n        "k": 1\n}'
indent9_in = '{"a":1}'

# minify: whitespace outside strings only; strings stay byte-for-byte.
add_string(f'(call minify_or {anl_str(nested_in)} "MIN_FALLBACK")', nested_min)
add_validate(f'(call minify_or {anl_str(nested_in)} "MIN_FALLBACK")')
add_string(f'(call minify_or {anl_str(special)} "MIN_FALLBACK")', special)
add_validate(f'(call minify_or {anl_str(special)} "MIN_FALLBACK")')
add_string(f'(call minify_or {anl_str(spaced_obj)} "MIN_FALLBACK")', "{}")
add_string(f'(call minify_or {anl_str(spaced_arr)} "MIN_FALLBACK")', "[]")
add_string(f'(call minify_or {anl_str(utf_in)} "MIN_FALLBACK")', utf_in)

# pretty: indentation 0/2/4, empty containers, strings preserved, UTF-8 preserved.
add_string(f'(call pretty_or {anl_str(nested_in)} (const u32 0) "PRETTY_FALLBACK")', nested_p0)
add_validate(f'(call pretty_or {anl_str(nested_in)} (const u32 0) "PRETTY_FALLBACK")')
add_string(f'(call pretty_or {anl_str(nested_in)} (const u32 2) "PRETTY_FALLBACK")', nested_p2)
add_validate(f'(call pretty_or {anl_str(nested_in)} (const u32 2) "PRETTY_FALLBACK")')
add_string(f'(call pretty_or {anl_str(nested_in)} (const u32 4) "PRETTY_FALLBACK")', nested_p4)
add_validate(f'(call pretty_or {anl_str(nested_in)} (const u32 4) "PRETTY_FALLBACK")')
add_string(f'(call pretty_or {anl_str(special)} (const u32 2) "PRETTY_FALLBACK")', special_p2)
add_validate(f'(call pretty_or {anl_str(special)} (const u32 2) "PRETTY_FALLBACK")')
add_string(f'(call pretty_or {anl_str(spaced_obj)} (const u32 2) "PRETTY_FALLBACK")', "{}")
add_string(f'(call pretty_or {anl_str(spaced_arr)} (const u32 4) "PRETTY_FALLBACK")', "[]")
add_string(f'(call pretty_or {anl_str(empty_nested)} (const u32 2) "PRETTY_FALLBACK")', empty_nested_p2)
add_validate(f'(call pretty_or {anl_str(empty_nested)} (const u32 2) "PRETTY_FALLBACK")')
add_string(f'(call pretty_or {anl_str(utf_in)} (const u32 2) "PRETTY_FALLBACK")', utf_p2)
add_validate(f'(call pretty_or {anl_str(utf_in)} (const u32 2) "PRETTY_FALLBACK")')
add_string(f'(call pretty_or {anl_str(indent8_in)} (const u32 8) "PRETTY_FALLBACK")', indent8_out)

# invalid input and out-of-range indent return fallback.
add_string(f'(call minify_or {anl_str("{bad")} "MIN_FALLBACK")', "MIN_FALLBACK")
add_string(f'(call minify_or "[1,]" "MIN_FALLBACK")', "MIN_FALLBACK")
add_string(f'(call minify_or "" "MIN_FALLBACK")', "MIN_FALLBACK")
add_string(f'(call minify_or "   " "MIN_FALLBACK")', "MIN_FALLBACK")
add_string(f'(call pretty_or {anl_str("{bad")} (const u32 2) "PRETTY_FALLBACK")', "PRETTY_FALLBACK")
add_string(f'(call pretty_or "[1 2]" (const u32 2) "PRETTY_FALLBACK")', "PRETTY_FALLBACK")
add_string(f'(call pretty_or "" (const u32 2) "PRETTY_FALLBACK")', "PRETTY_FALLBACK")
add_string(f'(call pretty_or {anl_str(indent9_in)} (const u32 9) "PRETTY_FALLBACK")', "PRETTY_FALLBACK")

src_text = f'''(anl 1 (module jsonwriter)
  (import "{ROOT}/lib/std/json.anl" (only minify_or pretty_or validate))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (fn main (params) (ret u32) (effects io alloc)
{chr(10).join(body)}
    (return (const u32 0))))
'''
src.write_text(src_text, encoding="utf-8")
expected_bytes = ("\n".join(expected) + "\n").encode("utf-8")

ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected_bytes + b"0\n":
    out = expected_bytes
exe = tmp / "jsonwriter"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected_bytes or rn.stdout != expected_bytes:
    print("interp:", out); print("native:", rn.stdout); print("expected:", expected_bytes)
    print(rn.stderr.decode()); sys.exit(1)
print("json writer smoke ok")
