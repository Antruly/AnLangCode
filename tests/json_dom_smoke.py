#!/usr/bin/env python3
"""Verify std.json DOM construction, mutation, serialization and escaped pointer
queries on interpreter and native backends against Python's json module."""
import copy
import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anljsondom-"))

JSON_NAMES = """
dom_new dom_reset dom_set_null dom_set_bool dom_set_u64 dom_set_i64 dom_set_f64
dom_set_string dom_set_array dom_set_object dom_array_push_null dom_array_push_bool
dom_array_push_u64 dom_array_push_i64 dom_array_push_f64 dom_array_push_string
dom_array_push_array dom_array_push_object dom_object_put_null dom_object_put_bool
dom_object_put_u64 dom_object_put_i64 dom_object_put_f64 dom_object_put_string
dom_object_put_array dom_object_put_object dom_array_remove dom_object_remove
dom_compact_or dom_pretty_or parse_result free_handle validate valid minify_or
pretty_or path_u64 path_i64 path_f64 path_bool path_string path_type path_len
value_type pointer_u64 pointer_i64 pointer_f64 pointer_bool pointer_string
pointer_type pointer_len pointer_escape pointer_unescape_or pointer_join_or
""".split()


def anl_lit(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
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
    return out.decode("latin-1")


class Program:
    def __init__(self, name):
        self.name = name
        self.fns = []
        self.cur = None
        self.checks = []
        self.n = 0
        self.main_calls = []

    def begin_fn(self, name, params="", ret="unit", effects="io alloc", auto_return=True):
        fn = {"name": name, "params": params, "ret": ret,
              "effects": effects, "body": [], "auto_return": auto_return}
        self.fns.append(fn)
        self.cur = fn
        self.pending = None
        return fn

    def var(self, prefix):
        self.n += 1
        return f"{prefix}{self.n}"

    def emit(self, line):
        stripped = line.lstrip()
        pad = line[:len(line) - len(stripped)]
        if stripped.startswith("(call dom_") and "free_handle" not in stripped:
            v = self.var("ok")
            self.cur["body"].append("    " + pad + f"(let {v} {stripped})")
            self.pending = v
        else:
            self.cur["body"].append("    " + line)

    def emit_fixed(self, call_kind, expr, expected_text):
        self.emit(f"(call println_{call_kind} {expr})")
        self.checks.append(("fixed", expected_text.encode("utf-8")))

    def emit_bool(self, expr, expected=True):
        if expr == "true" and getattr(self, "pending", None):
            expr = self.pending
            self.pending = None
        else:
            self.pending = None
            if expr == "true":
                expr = "(const bool true)"
            elif expr == "false":
                expr = "(const bool false)"
        self.emit_fixed("bool", expr, "true" if expected else "false")

    def emit_u32(self, expr, expected):
        self.emit_fixed("u32", expr, str(expected))

    def emit_u64(self, expr, expected):
        self.emit_fixed("u64", expr, str(expected))

    def emit_i64(self, expr, expected):
        self.emit_fixed("i64", expr, str(expected))

    def emit_hex(self, expr, expected_bytes):
        self.emit(f"(call println_string (call hex_encode {expr}))")
        self.checks.append(("fixed", expected_bytes.hex().encode("ascii")))

    def emit_json(self, expr, expected_obj, exact=None):
        self.emit(f"(call println_string (call hex_encode {expr}))")
        self.checks.append(("json", copy.deepcopy(expected_obj), exact))

    def render(self):
        names = " ".join(JSON_NAMES)
        lines = [
            f"(anl 1 (module {self.name})",
            f'  (import "{ROOT}/lib/std/json.anl" (only {names}))',
            f'  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))',
            f'  (import "{ROOT}/lib/std/io.anl" (only println_bool println_u32 println_u64 println_i64))',
            f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
        ]
        for fn in self.fns:
            lines.append(f"  (fn {fn['name']}")
            lines.append(f"    (params {fn['params']}) (ret {fn['ret']}) (effects {fn['effects']})")
            lines.extend(fn["body"])
            if fn.get("auto_return", True):
                lines.append("    (return (const " + (
                    "unit)))" if fn["ret"] == "unit" else (
                        "i64 0)))" if fn["ret"] == "i64" else "u32 0)))")))
        lines.append("  (fn main (params) (ret u32) (effects io alloc)")
        calls = self.main_calls
        if not calls:
            calls = [f"(call {fn['name']})" for fn in self.fns]
        for call in calls:
            lines.append("    " + call)
        lines.append("    (return (const u32 0))))")
        return "\n".join(lines) + "\n"


def run_program(prog):
    src = TMP / (prog.name + ".anl")
    src.write_text(prog.render(), encoding="latin-1")
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        print(ri.stderr.decode("utf-8", "replace"))
        raise SystemExit(f"interpreter failed for {prog.name}")
    interp = ri.stdout
    exe = TMP / prog.name
    rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print((rb.stdout + rb.stderr).decode("utf-8", "replace")[:2000])
        raise SystemExit(f"native build failed for {prog.name}")
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rn.returncode != 0:
        print(rn.stderr.decode("utf-8", "replace"))
        raise SystemExit(f"native run failed for {prog.name}")
    if interp == rn.stdout + b"0\n":
        interp = rn.stdout
    if rn.stdout != interp:
        print("interpreter:", interp[:1000])
        print("native:", rn.stdout[:1000])
        raise SystemExit(f"interpreter/native mismatch for {prog.name}")
    lines = rn.stdout.split(b"\n")
    if lines and lines[-1] == b"":
        lines = lines[:-1]
    if len(lines) != len(prog.checks):
        print("output line count", len(lines), "expected", len(prog.checks))
        print(rn.stdout[:2000].decode("utf-8", "replace"))
        raise SystemExit(f"line count mismatch for {prog.name}")
    for idx, (chk, line) in enumerate(zip(prog.checks, lines)):
        if chk[0] == "fixed":
            if line != chk[1]:
                raise SystemExit(
                    f"{prog.name} check {idx}: got {line!r} expected {chk[1]!r}")
        else:
            try:
                raw = bytes.fromhex(line.decode("ascii"))
                got = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise SystemExit(
                    f"{prog.name} check {idx}: invalid JSON output {line[:120]!r}: {exc}")
            expected, exact = chk[1], chk[2]
            if exact is not None and raw != exact:
                raise SystemExit(
                    f"{prog.name} check {idx}: exact bytes mismatch: {raw[:200]!r}")
            if got != expected:
                raise SystemExit(
                    f"{prog.name} check {idx}: JSON mismatch got={got!r} expected={expected!r}")
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env = dict(os.environ)
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        ra = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env)
        err = ra.stderr.decode("utf-8", "replace")
        if ra.returncode != 0 or ra.stdout != rn.stdout or "LeakSanitizer" in err or "AddressSanitizer" in err:
            print(err[:3000])
            raise SystemExit(f"ASan leak/error for {prog.name}")


def build_corpus_program():
    prog = Program("jsondomcorpus")
    docs = [
        {"name": "AnLang", "nest": {"arr": [1, -2, 3.5, True, False, None, "x"]},
         "obj": {"a": {}, "b": []}, "empty": []},
        {"q": "\"\\/\b\f\n\r\t", "u": "café 中 😀", "ctrl": "\u0000\u001f",
         "slash": "a/b", "emoji": "😀😀"},
        {"zero": 0, "negzero": -0, "neg": -1234567890123456789,
         "u64": 18446744073709551615, "i64min": -9223372036854775808,
         "big": 123456789012345678901234567890, "r": -1.25e10,
         "tiny": 1e-300, "huge": 1e300},
        {"emoji": "\\ud83d\\ude00", "mixed": "A\\ud83d\\ude00"},
        "string-root", 123, -4.5e-3, [], {}, None, True, False,
        {"nested": [[[[{"k": [1, {"z": None}]}]]]]},
        {"": "empty-key", "a/b": "slash-key", "m~n": "tilde-key",
         "é😀": "unicode-key"},
    ]
    rng = random.Random(20261221)
    alphabet = "abcXYZ0123 _-\"\\\n\té中😀/"

    def gen(depth=0):
        if depth > 2 or rng.random() < 0.35:
            k = rng.randrange(6)
            if k == 0:
                return rng.randrange(-10**12, 10**12)
            if k == 1:
                return round(rng.uniform(-1e6, 1e6), 4)
            if k == 2:
                return rng.choice([True, False])
            if k == 3:
                return None
            return "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 12)))
        if rng.random() < 0.5:
            return [gen(depth + 1) for _ in range(rng.randrange(0, 5))]
        d = {}
        for _ in range(rng.randrange(0, 5)):
            key = "".join(rng.choice(alphabet) for _ in range(rng.randrange(1, 7)))
            d[key] = gen(depth + 1)
        return d

    for _ in range(12):
        docs.append(gen())
    for i, doc in enumerate(docs):
        ensure_ascii = (i % 2 == 0)
        text = json.dumps(doc, separators=(",", ":"), ensure_ascii=ensure_ascii)
        fn_name = f"doc_case_{i}"
        prog.begin_fn(fn_name)
        program = prog
        lit = anl_lit(text)
        dname = program.var("d")
        hname = program.var("h")
        program.emit(f"(let {dname} (call parse_result {lit}))")
        program.emit(f"(match {dname}")
        program.emit(f"  (ok {hname}) (do")
        program.emit(f'    (call println_string (call hex_encode (call dom_compact_or {hname} "FB")))')
        program.checks.append(("json", doc, None))
        program.emit(f'    (call println_string (call hex_encode (call dom_pretty_or {hname} (const u32 2) "FB")))')
        program.checks.append(("json", doc, None))
        if i < 8:
            program.emit(f'    (call println_string (call hex_encode (call minify_or {lit} "FB")))')
            program.checks.append(("json", doc, None))
            program.emit(f'    (call println_string (call hex_encode (call pretty_or {lit} (const u32 4) "FB")))')
            program.checks.append(("json", doc, None))
        program.emit(f"    (call free_handle {hname}) (const unit))")
        program.emit(f"  (err {program.var('o')}) (do")
        program.emit('    (call println_string (call hex_encode "PARSE_FAIL"))')
        program.emit("    (const unit)))")

    invalid = [
        ("", 1), ("   ", 4), ("{", 2), ("[1,]", 4), ('{"a":1,}', 8),
        ("01", 2), ("1.", 3), ("1e", 3), ("1e+", 4), ("[1 2]", 4),
        ('{"a" 1}', 6), ('{"a":}', 6), ("tru", 1), ("nul", 1),
        ('"unterminated', 14), ('"a\nb"', 3), ('"\\x"', 3),
        ('"\\u12"', 2), ('"\\u12g4"', 3), ('"\\ud800"', 2),
        ('"\\udc00"', 3), ('"\\ud83d\\u0041"', 10),
        ("NaN", 1), ("[1,]", 4), ("1e999", 1),
    ]
    for i, (text, off) in enumerate(invalid):
        prog.begin_fn(f"bad_case_{i}")
        lit = anl_lit(text)
        offname = prog.var("iv")
        prog.emit(f"(let {offname} (call validate {lit}))")
        prog.emit(f"(call println_i64 {offname})")
        prog.checks.append(("fixed", str(off).encode()))
        docname = prog.var("bad")
        hname = prog.var("bh")
        oname = prog.var("bo")
        prog.emit(f"(let {docname} (call parse_result {lit}))")
        prog.emit(f"(match {docname}")
        prog.emit(f"  (ok {hname}) (do")
        prog.emit('    (call println_string (call hex_encode "UNEXPECTED_OK"))')
        prog.emit(f"    (call free_handle {hname}) (const unit))")
        prog.emit(f"  (err {oname}) (do")
        prog.emit(f"    (call println_i64 {oname})")
        prog.checks.append(("fixed", str(off).encode()))
        prog.emit("    (const unit)))")

    prog.begin_fn("malformed_loop")
    loop_name = prog.var("mi")
    fail_name = prog.var("mf")
    bad_lit = anl_lit('{"a":[1,')
    prog.emit(f"(let {loop_name} (const u64 0))")
    prog.emit(f"(let {fail_name} (const u64 0))")
    prog.emit(f"(while (lt {loop_name} (const u64 100)) (do")
    md = prog.var("md")
    mo = prog.var("mo")
    mh = prog.var("mh")
    prog.emit(f"  (let {md} (call parse_result {bad_lit}))")
    prog.emit(f"  (match {md} (ok {mh}) (do (set {fail_name} (add {fail_name} (const u64 1))) (const unit)) (err {mo}) (do (const unit)))")
    prog.emit(f"  (set {loop_name} (add {loop_name} (const u64 1)))))")
    prog.emit(f"(call println_u64 {fail_name})")
    prog.checks.append(("fixed", b"0"))
    return prog


def build_mutation_program():
    prog = Program("jsondommutation")
    emit = prog.emit
    h = "h"

    # --- build DOM from scratch ---
    prog.begin_fn("build_init", ret="i64", auto_return=False)
    emit(f"(let {h} (call dom_new))")
    prog.emit_bool(f"(gt {h} (const i64 0))", True)
    prog.emit_json(f'(call dom_compact_or {h} "FB")', None)
    prog.emit_bool(f'(call dom_set_object {h} "")', True)
    prog.emit_u32(f"(call value_type {h})", 7)
    obj = {}

    name_val = 'AnLang 😀 \\ "x"\n'
    emit(f'(call dom_object_put_string {h} "" "name" {anl_lit(name_val)})')
    prog.emit_bool("true", True)
    obj["name"] = name_val
    emit(f'(call dom_object_put_u64 {h} "" "count" (const u64 42))')
    prog.emit_bool("true", True); obj["count"] = 42
    emit(f'(call dom_object_put_i64 {h} "" "neg" (const i64 -7))')
    prog.emit_bool("true", True); obj["neg"] = -7
    emit(f'(call dom_object_put_i64 {h} "" "min" (const i64 -9223372036854775808))')
    prog.emit_bool("true", True); obj["min"] = -9223372036854775808
    emit(f'(call dom_object_put_u64 {h} "" "umax" (const u64 18446744073709551615))')
    prog.emit_bool("true", True); obj["umax"] = 18446744073709551615
    emit(f'(call dom_object_put_bool {h} "" "flag" (const bool true))')
    prog.emit_bool("true", True); obj["flag"] = True
    emit(f'(call dom_object_put_null {h} "" "none")')
    prog.emit_bool("true", True); obj["none"] = None
    emit(f'(call dom_object_put_f64 {h} "" "pi" (const f64 3.5))')
    prog.emit_bool("true", True); obj["pi"] = 3.5
    emit(f'(call dom_object_put_f64 {h} "" "tiny" (const f64 1.0e-30))')
    prog.emit_bool("true", True); obj["tiny"] = 1e-30
    emit(f'(call dom_object_put_array {h} "" "arr")')
    prog.emit_bool("true", True); obj["arr"] = []
    emit(f'(call dom_object_put_object {h} "" "nested")')
    prog.emit_bool("true", True); obj["nested"] = {}
    emit(f'(call dom_object_put_string {h} "" "a/b~c" "slash")')
    prog.emit_bool("true", True); obj["a/b~c"] = "slash"
    emit(f'(call dom_object_put_string {h} "" "" "emptykey")')
    prog.emit_bool("true", True); obj[""] = "emptykey"
    for fn, arg in [
        ("dom_array_push_i64", "(const i64 -1)"),
        ("dom_array_push_string", anl_lit("line1\nline2")),
        ("dom_array_push_f64", "(const f64 -0.25)"),
        ("dom_array_push_bool", "(const bool false)"),
        ("dom_array_push_null", None),
        ("dom_array_push_u64", "(const u64 7)"),
    ]:
        if arg is None:
            emit(f'(call {fn} {h} "arr")')
        else:
            emit(f'(call {fn} {h} "arr" {arg})')
        prog.emit_bool("true", True)
    obj["arr"] = [-1, "line1\nline2", -0.25, False, None, 7]
    emit(f'(call dom_array_push_array {h} "arr")')
    prog.emit_bool("true", True)
    emit(f'(call dom_array_push_object {h} "arr")')
    prog.emit_bool("true", True)
    emit(f'(call dom_array_push_string {h} "arr/6" "deep")')
    prog.emit_bool("true", True)
    emit(f'(call dom_object_put_string {h} "arr/7" "k" "v")')
    prog.emit_bool("true", True)
    obj["arr"].extend([["deep"], {"k": "v"}])
    emit(f'(call dom_object_put_object {h} "nested" "deep")')
    prog.emit_bool("true", True)
    emit(f'(call dom_object_put_u64 {h} "nested/deep" "z" (const u64 9))')
    prog.emit_bool("true", True)
    emit(f'(call dom_object_put_string {h} "arr/7" "k2" "v2")')
    prog.emit_bool("true", True)
    obj["nested"] = {"deep": {"z": 9}}
    obj["arr"][7]["k2"] = "v2"

    prog.emit_json(f'(call dom_compact_or {h} "FB")', obj)
    prog.emit_json(f'(call dom_pretty_or {h} (const u32 2) "FB")', obj)
    prog.emit_json(f'(call dom_pretty_or {h} (const u32 0) "FB")', obj)
    prog.emit_json(f'(call dom_pretty_or {h} (const u32 8) "FB")', obj)
    prog.emit_fixed("string", f'(call dom_pretty_or {h} (const u32 9) "FB")', "FB")
    emit(f"(return {h}))")

    # --- queries and pointer escaping ---
    prog.begin_fn("queries", params="(h i64)")
    prog.emit_hex(f'(call path_string {h} "name" "FB")', name_val.encode())
    prog.emit_hex(f'(call pointer_string {h} "/name" "FB")', name_val.encode())
    prog.emit_u64(f'(call path_u64 {h} "count" (const u64 0))', 42)
    prog.emit_u64(f'(call pointer_u64 {h} "/count" (const u64 0))', 42)
    prog.emit_i64(f'(call path_i64 {h} "min" (const i64 0))', -9223372036854775808)
    prog.emit_bool(f'(eq (call path_f64 {h} "pi" (const f64 0.0)) (const f64 3.5))', True)
    prog.emit_bool(f'(call pointer_bool {h} "/none" (const bool true))', True)
    prog.emit_bool(f'(eq (call path_f64 {h} "tiny" (const f64 0.0)) (const f64 1.0e-30))', True)
    prog.emit_i64(f'(call path_len {h} "arr")', 8)
    prog.emit_i64(f'(call pointer_len {h} "/arr")', 8)
    prog.emit_u32(f'(call path_type {h} "arr/7")', 7)
    prog.emit_u32(f'(call pointer_type {h} "/arr/6")', 6)
    prog.emit_hex(f'(call pointer_string {h} "/a~1b~0c" "FB")', b"slash")
    prog.emit_hex(f'(call pointer_string {h} "/" "FB")', b"emptykey")
    prog.emit_hex(f'(call pointer_string {h} "/arr/6/0" "FB")', b"deep")
    prog.emit_u32(f'(call pointer_type {h} "/arr/7/k2")', 5)
    prog.emit_u64(f'(call pointer_u64 {h} "/missing/0" (const u64 77))', 77)
    prog.emit_u32(f'(call pointer_type {h} "/bad~2")', 0)
    prog.emit_u32(f'(call pointer_type {h} "/pi/x")', 0)
    prog.emit_u64(f'(call pointer_u64 {h} "nopointer" (const u64 77))', 77)
    tok = "a/b~c 😀"
    prog.emit_hex(f'(call pointer_escape {anl_lit(tok)})', tok.replace("~", "~0").replace("/", "~1").encode())
    prog.emit_hex('(call pointer_unescape_or "a~1b~0c" "FB")', b"a/b~c")
    prog.emit_hex('(call pointer_unescape_or "bad~2" "FB")', b"FB")
    prog.emit_hex('(call pointer_join_or "/nested" "a/b~c" "FB")', b"/nested/a~1b~0c")
    prog.emit_hex('(call pointer_join_or "bad" "x" "FB")', b"FB")
    ptr = prog.var("ptr")
    emit(f'(let {ptr} (call pointer_join_or "" "a/b~c" "FB"))')
    prog.emit_hex(f'(call pointer_string {h} {ptr} "FB")', b"slash")
    ptr2 = prog.var("ptr")
    emit(f'(let {ptr2} (call pointer_join_or "/nested" {anl_lit("é😀")} "FB"))')
    emit(f'(call dom_object_put_string {h} "nested" {anl_lit("é😀")} "uni")')
    prog.emit_bool("true", True)
    obj["nested"]["é😀"] = "uni"
    prog.emit_hex(f'(call pointer_string {h} {ptr2} "FB")', "uni".encode())

    # --- mutation, failing ops, serialization ---
    prog.begin_fn("mutate", params="(h i64)")
    name2 = 'renamed\t"x"'
    emit(f'(call dom_set_string {h} "name" {anl_lit(name2)})')
    prog.emit_bool("true", True); obj["name"] = name2
    emit(f'(call dom_set_u64 {h} "count" (const u64 100))')
    prog.emit_bool("true", True); obj["count"] = 100
    emit(f'(call dom_set_i64 {h} "neg" (const i64 -100))')
    prog.emit_bool("true", True); obj["neg"] = -100
    emit(f'(call dom_set_bool {h} "flag" (const bool false))')
    prog.emit_bool("true", True); obj["flag"] = False
    emit(f'(call dom_set_null {h} "pi")')
    prog.emit_bool("true", True); obj["pi"] = None
    emit(f'(call dom_set_f64 {h} "pi" (const f64 6.25))')
    prog.emit_bool("true", True); obj["pi"] = 6.25
    emit(f'(call dom_set_string {h} "nested/deep/z" "zstr")')
    prog.emit_bool("true", True); obj["nested"]["deep"]["z"] = "zstr"
    emit(f'(call dom_object_put_string {h} "nested/deep" "z" "replaced")')
    prog.emit_bool("true", True); obj["nested"]["deep"]["z"] = "replaced"
    prog.emit_i64(f'(call pointer_len {h} "/nested/deep")', 1)
    emit(f'(call dom_object_put_u64 {h} "arr/7" "k3" (const u64 3))')
    prog.emit_bool("true", True); obj["arr"][7]["k3"] = 3
    emit(f'(call dom_object_remove {h} "arr/7" "k")')
    prog.emit_bool("true", True); del obj["arr"][7]["k"]
    emit(f'(call dom_array_remove {h} "arr" (const u64 0))')
    prog.emit_bool("true", True); del obj["arr"][0]
    emit(f'(call dom_set_string {h} "arr/0" "first")')
    prog.emit_bool("true", True); obj["arr"][0] = "first"
    emit(f'(call dom_object_put_string {h} "" "newkey" "newval")')
    prog.emit_bool("true", True); obj["newkey"] = "newval"
    emit(f'(call dom_object_put_null {h} "" "none")')
    prog.emit_bool("true", True); obj["none"] = None
    prog.emit_bool(f'(call dom_set_null {h} "missing")', False)
    prog.emit_bool(f'(call dom_object_remove {h} "" "missing")', False)
    prog.emit_bool(f'(call dom_array_remove {h} "arr" (const u64 99))', False)
    prog.emit_bool(f'(call dom_array_push_u64 {h} "nested" (const u64 1))', False)
    prog.emit_bool(f'(call dom_object_put_u64 {h} "arr" "x" (const u64 1))', False)
    bad = prog.var("badutf")
    emit(f'(let {bad} (call hex_decode_or "ff" "FB"))')
    prog.emit_bool(f'(call dom_set_string {h} "name" {bad})', False)
    prog.emit_bool(f'(call dom_object_put_string {h} "" "badkey" {bad})', False)
    prog.emit_bool(f'(call dom_object_put_string {h} "" {bad} "x")', False)
    nan = prog.var("nan")
    inf = prog.var("inf")
    emit(f'(let {nan} (fdiv (const f64 0.0) (const f64 0.0)))')
    emit(f'(let {inf} (fdiv (const f64 1.0) (const f64 0.0)))')
    prog.emit_bool(f'(call dom_set_f64 {h} "pi" {nan})', False)
    prog.emit_bool(f'(call dom_set_f64 {h} "pi" {inf})', False)
    prog.emit_bool(f'(call dom_object_put_f64 {h} "" "pi2" {nan})', False)
    prog.emit_json(f'(call dom_compact_or {h} "FB")', obj)
    prog.emit_json(f'(call dom_pretty_or {h} (const u32 4) "FB")', obj)

    # --- root replacement, reset/reuse ---
    prog.begin_fn("root_ops", params="(h i64)")
    emit(f'(call dom_set_array {h} "")')
    prog.emit_bool("true", True)
    prog.emit_json(f'(call dom_compact_or {h} "FB")', [])
    emit(f'(call dom_array_push_u64 {h} "" (const u64 1))')
    prog.emit_bool("true", True)
    prog.emit_json(f'(call dom_compact_or {h} "FB")', [1])
    emit(f'(call dom_set_null {h} "")')
    prog.emit_bool("true", True)
    prog.emit_json(f'(call dom_compact_or {h} "FB")', None, b"null")
    emit(f'(call dom_set_bool {h} "" (const bool true))')
    prog.emit_bool("true", True)
    prog.emit_json(f'(call dom_compact_or {h} "FB")', True, b"true")
    emit(f'(call dom_set_i64 {h} "" (const i64 -5))')
    prog.emit_bool("true", True)
    prog.emit_json(f'(call dom_compact_or {h} "FB")', -5, b"-5")
    emit(f'(call dom_set_string {h} "" "scalar")')
    prog.emit_bool("true", True)
    prog.emit_json(f'(call dom_compact_or {h} "FB")', "scalar", b'"scalar"')
    emit(f'(call dom_set_object {h} "")')
    prog.emit_bool("true", True)
    emit(f'(call dom_object_put_u64 {h} "" "a" (const u64 1))')
    prog.emit_bool("true", True)
    prog.emit_json(f'(call dom_compact_or {h} "FB")', {"a": 1}, b'{"a":1}')
    emit(f'(call dom_reset {h})')
    prog.emit_bool("true", True)
    prog.emit_json(f'(call dom_compact_or {h} "FB")', None, b"null")
    emit(f'(call dom_set_object {h} "")')
    prog.emit_bool("true", True)
    emit(f'(call dom_object_put_bool {h} "" "reused" (const bool true))')
    prog.emit_bool("true", True)
    prog.emit_json(f'(call dom_compact_or {h} "FB")', {"reused": True}, b'{"reused":true}')
    emit(f"(call free_handle {h})")

    # --- parse, mutate, serialize, free ---
    prog.begin_fn("parse_mutate")
    ptext = json.dumps({"a": [1, 2, 3], "b": "hi", "c": {"d": True, "keep": 1},
                        "e": "\\u0041\\ud83d\\ude00"}, ensure_ascii=True)
    pdoc = {"a": [1, 2, 3], "b": "hi", "c": {"d": True, "keep": 1},
            "e": "A\U0001F600"}
    pd = prog.var("pd")
    ph = prog.var("ph")
    emit(f"(let {pd} (call parse_result {anl_lit(ptext)}))")
    emit(f"(match {pd}")
    emit(f"  (ok {ph}) (do")
    emit(f'    (call dom_set_string {ph} "b" "new\\n\\"line\\"")')
    emit(f'    (call dom_array_push_u64 {ph} "a" (const u64 4))')
    emit(f'    (call dom_object_put_bool {ph} "c" "f" (const bool false))')
    emit(f'    (call dom_object_remove {ph} "c" "d")')
    emit(f'    (call dom_object_put_f64 {ph} "c" "r" (const f64 -2.5))')
    emit(f'    (call dom_set_string {ph} "e" {anl_lit("literal é😀")})')
    pdoc["b"] = 'new\n"line"'
    pdoc["a"].append(4)
    pdoc["c"]["f"] = False
    del pdoc["c"]["d"]
    pdoc["c"]["r"] = -2.5
    pdoc["e"] = "literal é😀"
    prog.emit(f'    (call println_string (call hex_encode (call dom_compact_or {ph} "FB")))')
    prog.checks.append(("json", pdoc, None))
    prog.emit(f'    (call println_string (call hex_encode (call dom_pretty_or {ph} (const u32 2) "FB")))')
    prog.checks.append(("json", pdoc, None))
    prog.emit(f"    (call free_handle {ph}) (const unit))")
    emit(f"  (err {prog.var('po')}) (do")
    emit('    (call println_string (call hex_encode "PARSE_FAIL"))')
    emit("    (const unit)))")

    # --- forged/invalid handles ---
    prog.begin_fn("forged")
    fh = prog.var("fh")
    emit(f"(let {fh} (vec.new_u32 (const u64 16)))")
    emit(f"(let {prog.var('fill')} (vec.fill_u32 {fh} (const u64 0) (const u32 0) (const u64 16)))")
    zero = "(const i64 0)"
    neg = "(const i64 -1)"
    prog.emit_bool(f'(call dom_set_null {zero} "")', False)
    prog.emit_bool(f'(call dom_set_null {neg} "")', False)
    prog.emit_bool(f'(call dom_set_null {fh} "")', False)
    prog.emit_bool(f"(call dom_reset {zero})", False)
    prog.emit_bool(f"(call dom_reset {neg})", False)
    prog.emit_bool(f"(call dom_reset {fh})", False)
    prog.emit_u32(f"(call value_type {zero})", 0)
    prog.emit_u32(f"(call value_type {neg})", 0)
    prog.emit_u32(f"(call value_type {fh})", 0)
    prog.emit_u32(f'(call path_type {zero} "")', 0)
    prog.emit_u32(f'(call pointer_type {fh} "")', 0)
    prog.emit_hex(f'(call pointer_string {fh} "/a" "FB")', b"FB")
    prog.emit_hex(f'(call dom_compact_or {fh} "FB")', b"FB")
    prog.emit_hex(f'(call dom_pretty_or {fh} (const u32 2) "FB")', b"FB")
    prog.emit_bool(f"(gt {fh} (const i64 0))", True)
    emit(f"(call free_handle {zero})")
    emit(f"(call free_handle {neg})")
    emit(f"(call free_handle {fh})")
    emit(f"(vec.free_u32 {fh})")

    prog.main_calls = [
        '(let h0 (call build_init))',
        '(call queries h0)',
        '(call mutate h0)',
        '(call root_ops h0)',
        '(call parse_mutate)',
        '(call forged)',
    ]
    return prog


def build_cycles_program():
    prog = Program("jsondomcycles")
    prog.begin_fn("cycles")
    emit = prog.emit
    ci = prog.var("ci")
    sumv = prog.var("sumv")
    emit(f"(let {ci} (const u64 0))")
    emit(f"(let {sumv} (const u64 0))")
    emit(f"(while (lt {ci} (const u64 20)) (do")
    ch = prog.var("ch")
    emit(f"  (let {ch} (call dom_new))")
    emit(f'  (call dom_set_object {ch} "")')
    emit(f'  (call dom_object_put_u64 {ch} "" "x" {ci})')
    emit(f'  (call dom_object_put_string {ch} "" "s" "cycle")')
    ctxt = prog.var("ctxt")
    emit(f'  (let {ctxt} (call dom_compact_or {ch} "FB"))')
    cdoc = prog.var("cdoc")
    emit(f"  (let {cdoc} (call parse_result {ctxt}))")
    ch2 = prog.var("ch2")
    co = prog.var("co")
    emit(f"  (match {cdoc}")
    emit(f"    (ok {ch2}) (do (set {sumv} (add {sumv} (const u64 1))) (call free_handle {ch2}) (const unit))")
    emit(f"    (err {co}) (do (const unit)))")
    emit(f"  (call free_handle {ch})")
    emit(f"  (set {ci} (add {ci} (const u64 1)))))")
    prog.emit_u64(sumv, 20)
    return prog


def build_large_doc_test():
    size = 1000000
    big = "a" * size
    text = '{"big":"' + big + '","meta":{"n":-1234567890,"ok":true},"arr":[1,2,3]}'
    expected = json.loads(text)
    name = "jsondomlarge"
    src = f'''(anl 1 (module {name})
  (import "{ROOT}/lib/std/json.anl" (only parse_result free_handle dom_compact_or dom_pretty_or path_string path_i64 pointer_i64))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let big (str.repeat "a" (const u64 {size})))
    (let text (str.concat "{{\\"big\\":\\"" big))
    (set text (str.concat text "\\",\\"meta\\":{{\\"n\\":-1234567890,\\"ok\\":true}},\\"arr\\":[1,2,3]}}"))
    (let doc (call parse_result text))
    (match doc
      (ok h) (do
        (call println_string "<BEGIN>")
        (call println_string (call dom_compact_or h "FB"))
        (call println_string "<MID>")
        (call println_string (call dom_pretty_or h (const u32 2) "FB"))
        (call println_string "<END>")
        (call println_u64 (str.len (call path_string h "big" "FB")))
        (call println_i64 (call path_i64 h "meta/n" (const i64 0)))
        (call println_i64 (call pointer_i64 h "/arr/2" (const i64 0)))
        (call free_handle h) (const unit))
      (err o) (do (call println_u64 (cast wrap u64 o)) (const unit)))
    (return (const u32 0))))
'''
    src_path = TMP / (name + ".anl")
    src_path.write_text(src, encoding="utf-8")
    ri = subprocess.run([str(ANLANG), "run", str(src_path)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        print(ri.stderr.decode("utf-8", "replace"))
        raise SystemExit("large doc interpreter failed")
    interp = ri.stdout
    if interp.endswith(b"0\n"):
        interp = interp[:-2]
    exe = TMP / name
    rb = subprocess.run([str(ANLANG), "build", str(src_path), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print((rb.stdout + rb.stderr).decode("utf-8", "replace")[:2000])
        raise SystemExit("large doc build failed")
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rn.returncode != 0 or rn.stdout != interp:
        print("large interp len", len(interp), "native len", len(rn.stdout))
        print(rn.stderr.decode("utf-8", "replace")[:1000])
        raise SystemExit("large doc backend mismatch")
    out = rn.stdout.decode("utf-8")
    begin = out.index("<BEGIN>\n") + len("<BEGIN>\n")
    mid = out.index("\n<MID>\n", begin)
    compact = out[begin:mid]
    pstart = mid + len("\n<MID>\n")
    end = out.index("\n<END>\n", pstart)
    pretty = out[pstart:end]
    tail = out[end + len("\n<END>\n"):].splitlines()
    if compact != text:
        raise SystemExit(f"large compact mismatch len={len(compact)} expected={len(text)}")
    if json.loads(pretty) != expected:
        raise SystemExit("large pretty JSON mismatch")
    if tail != [str(size), "-1234567890", "3"]:
        raise SystemExit(f"large query mismatch: {tail}")
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env = dict(os.environ)
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        ra = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env)
        err = ra.stderr.decode("utf-8", "replace")
        if ra.returncode != 0 or ra.stdout != rn.stdout or "LeakSanitizer" in err or "AddressSanitizer" in err:
            print(err[:3000])
            raise SystemExit("large doc ASan leak/error")


def main():
    run_program(build_corpus_program())
    run_program(build_mutation_program())
    run_program(build_cycles_program())
    build_large_doc_test()
    print("json dom smoke ok")


if __name__ == "__main__":
    try:
        main()
    finally:
        import shutil
        shutil.rmtree(TMP, ignore_errors=True)
