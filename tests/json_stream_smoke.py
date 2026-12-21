#!/usr/bin/env python3
"""Verify std.json RFC 6901 pointer get/set/remove/escape and pull streaming
tokenizer against Python json references on interpreter and native backends,
including invalid offsets, bounds, deep nesting and multi-megabyte input."""
import copy
import json
import math
import os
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

TMP = Path(tempfile.mkdtemp(prefix="anljsonstream-"))

JSON_NAMES = """
parse_result free_handle dom_compact_or dom_pretty_or validate
ptr_get ptr_exists ptr_escape ptr_unescape ptr_set_null ptr_set_bool
ptr_set_u64 ptr_set_i64 ptr_set_f64 ptr_set_string ptr_set_array
ptr_set_object ptr_remove stream_new stream_new_depth stream_reset
stream_free stream_next ptr_result ptr_status stream_token
u64_literal i64_literal
""".split()

HELPERS = r'''
  (fn ptr_fmt
    (params (r ptr_result)) (ret string) (effects alloc)
    (return (match r
      (ok_null) "null"
      (ok_bool vb) (if vb "bool:true" "bool:false")
      (ok_int vi) (str.concat "int:" (call i64_literal vi))
      (ok_uint vu) (str.concat "uint:" (call u64_literal vu))
      (ok_real vf) (str.concat "real:" (str.from_f64 vf (const u32 15)))
      (ok_string vs) (str.concat "string:" (call hex_encode vs))
      (ok_array la) (str.concat "array:" (call u64_literal la))
      (ok_object lo) (str.concat "object:" (call u64_literal lo))
      (err_invalid_handle) "err_invalid_handle"
      (err_invalid_pointer) "err_invalid_pointer"
      (err_missing) "err_missing"
      (err_type_mismatch) "err_type_mismatch"
      (err_invalid_value) "err_invalid_value")))

  (fn status_fmt
    (params (s ptr_status)) (ret string) (effects alloc)
    (return (match s
      (ok) "ok"
      (err_invalid_handle) "err_invalid_handle"
      (err_invalid_pointer) "err_invalid_pointer"
      (err_missing) "err_missing"
      (err_type_mismatch) "err_type_mismatch"
      (err_invalid_value) "err_invalid_value")))

  (fn stream_fmt
    (params (t stream_token)) (ret string) (effects alloc)
    (return (match t
      (token tk ts te)
        (str.concat "T "
          (str.concat (call u64_literal (cast wrap u64 tk))
            (str.concat " "
              (str.concat (call u64_literal ts)
                (str.concat " " (call u64_literal te))))))
      (end) "END"
      (err off) (str.concat "E " (call u64_literal off))
      (err_invalid_handle) "EH")))

  (fn dump_stream_depth
    (params (text string) (maxd u64)) (ret unit) (effects io alloc)
    (let h (call stream_new_depth text maxd))
    (if (le h (const i64 0)) (do
      (call println_string "HANDLE_FAIL")
      (const unit))
      (do
        (let go (const bool true))
        (let guard (const u64 0))
        (while (and go (lt guard (const u64 200000))) (do
          (match (call stream_next h)
            (token tk ts te) (do
              (call println_string
                (str.concat "T "
                  (str.concat (call u64_literal (cast wrap u64 tk))
                    (str.concat " "
                      (str.concat (call u64_literal ts)
                        (str.concat " " (call u64_literal te)))))))
              (const unit))
            (end) (do
              (call println_string "END")
              (set go (const bool false))
              (const unit))
            (err off) (do
              (call println_string (str.concat "E " (call u64_literal off)))
              (set go (const bool false))
              (const unit))
            (err_invalid_handle) (do
              (call println_string "EH")
              (set go (const bool false))
              (const unit)))
          (set guard (add guard (const u64 1)))
          (const unit)))
        (call stream_free h)
        (const unit))))

  (fn dump_stream
    (params (text string)) (ret unit) (effects io alloc)
    (call dump_stream_depth text (const u64 20000))
    (return (const unit)))

  (fn stream_consume_error
    (params (text string) (maxd u64)) (ret u64) (effects alloc)
    (let h (call stream_new_depth text maxd))
    (if (le h (const i64 0)) (do (return (const u64 0))) (do))
    (let go (const bool true))
    (let guard (const u64 0))
    (let out (const u64 0))
    (while (and go (lt guard (const u64 200000))) (do
      (match (call stream_next h)
        (token tk ts te) (do (drop tk) (drop ts) (drop te) (const unit))
        (end) (do (set go (const bool false)) (const unit))
        (err off) (do (set out off) (set go (const bool false)) (const unit))
        (err_invalid_handle) (do (set out (const u64 1)) (set go (const bool false)) (const unit)))
      (set guard (add guard (const u64 1)))))
    (call stream_free h)
    (return out))

  (fn check_invalid_case
    (params (text string)) (ret unit) (effects io alloc)
    (let v (call validate text))
    (call println_string (str.concat "V " (call i64_literal v)))
    (let eo (call stream_consume_error text (const u64 20000)))
    (call println_string (str.concat "S " (call u64_literal eo)))
    (return (const unit)))
'''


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
    return out.decode("utf-8")


def hex_expr(data: bytes):
    return f'(call hex_decode_or "{data.hex()}" "FB")'


def render_program(name, body_lines, helpers=HELPERS):
    names = " ".join(JSON_NAMES)
    return (
        f'(anl 1 (module {name})\n'
        f'  (import "{ROOT}/lib/std/json.anl"\n    (only {names}))\n'
        f'  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))\n'
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))\n'
        f'{helpers}\n'
        f'  (fn main (params) (ret u32) (effects io alloc)\n'
        + "\n".join(body_lines)
        + '\n    (return (const u32 0))))\n'
    )


def split_lines(stdout: bytes, strip_return: bool):
    lines = stdout.decode("utf-8").splitlines()
    if strip_return and lines and lines[-1] == "0":
        lines = lines[:-1]
    return lines


def match_expected(actual_lines, expected):
    if len(actual_lines) != len(expected):
        print("line count", len(actual_lines), "expected", len(expected))
        for i in range(min(len(actual_lines), len(expected))):
            if actual_lines[i] != expected[i] and not isinstance(expected[i], tuple):
                print("first diff", i, repr(actual_lines[i]), repr(expected[i]))
                break
        print("actual head:", actual_lines[:20])
        print("expected head:", expected[:20])
        raise SystemExit("output line count mismatch")
    for i, (a, e) in enumerate(zip(actual_lines, expected)):
        if isinstance(e, tuple):
            if e[0] == "real":
                if not a.startswith("real:"):
                    raise SystemExit(f"line {i}: expected real, got {a!r}")
                got = float(a[5:])
                want = float(e[1])
                if abs(got - want) > max(1e-9, abs(want) * 1e-9) and not (
                        abs(want) == 0.0 and abs(got) < 1e-12):
                    raise SystemExit(f"line {i}: real {got!r} != {want!r}")
            elif e[0] == "jsonhex":
                try:
                    raw = bytes.fromhex(a)
                    got = json.loads(raw.decode("utf-8"))
                except Exception as exc:
                    raise SystemExit(f"line {i}: bad hex/json output {a!r}: {exc}")
                if got != e[1]:
                    raise SystemExit(f"line {i}: JSON mismatch\n got={got!r}\n want={e[1]!r}")
            else:
                raise SystemExit(f"unknown expected spec {e!r}")
        elif a != e:
            raise SystemExit(f"line {i}: {a!r} != {e!r}")


def render_cases_program(name, cases, fnames):
    names = " ".join(JSON_NAMES)
    lines = [
        f'(anl 1 (module {name})',
        f'  (import "{ROOT}/lib/std/json.anl"\n    (only {names}))',
        f'  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
        HELPERS,
    ]
    for fname, (code, _) in zip(fnames, cases):
        lines.append(f'  (fn {fname} (params) (ret unit) (effects io alloc)')
        lines.extend(code)
        lines.append('    (return (const unit)))')
    lines.append('  (fn main (params) (ret u32) (effects io alloc)')
    for fname in fnames:
        lines.append(f'    (call {fname})')
    lines.append('    (return (const u32 0))))')
    return "\n".join(lines) + "\n"


def run_cases(name, cases, asan=False):
    """cases: list of (code_lines, expected_specs). Runs native and chunked
    interpreter and checks exact expected output and backend parity."""
    all_fnames = [f"case_{name}_{i}" for i in range(len(cases))]
    full_src = render_cases_program(name, cases, all_fnames)
    src_path = TMP / (name + ".anl")
    src_path.write_text(full_src, encoding="utf-8")
    exe = TMP / name
    rb = subprocess.run([str(ANLANG), "build", str(src_path), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print((rb.stdout + rb.stderr).decode("utf-8", "replace")[:4000])
        raise SystemExit(f"build failed for {name}")
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rn.returncode != 0:
        print(rn.stderr.decode("utf-8", "replace")[:2000])
        raise SystemExit(f"native run failed for {name}")
    native_lines = split_lines(rn.stdout, False)
    all_expected = [e for _, ex in cases for e in ex]
    match_expected(native_lines, all_expected)

    # Interpreter chunks bounded by expected output lines and case count.
    chunks = []
    cur_idx, cur_exp = [], []
    for idx, (code, ex) in enumerate(cases):
        if cur_idx and (len(cur_exp) + len(ex) > 250 or len(cur_idx) >= 40):
            chunks.append((cur_idx[:], cur_exp))
            cur_idx, cur_exp = [], []
        cur_idx.append(idx)
        cur_exp.extend(ex)
    if cur_idx:
        chunks.append((cur_idx, cur_exp))
    interp_lines = []
    for ci, (idxs, exp) in enumerate(chunks):
        cname = f"{name}_i{ci}"
        c_cases = [cases[i] for i in idxs]
        c_fnames = [f"case_{cname}_{j}" for j in range(len(c_cases))]
        csrc = render_cases_program(cname, c_cases, c_fnames)
        cpath = TMP / (cname + ".anl")
        cpath.write_text(csrc, encoding="utf-8")
        ri = subprocess.run([str(ANLANG), "run", str(cpath)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
        if ri.returncode != 0:
            print(ri.stderr.decode("utf-8", "replace")[:2000])
            raise SystemExit(f"interpreter run failed for {cname}")
        lines = split_lines(ri.stdout, True)
        match_expected(lines, exp)
        interp_lines.extend(lines)
    if interp_lines != native_lines:
        raise SystemExit(f"interpreter/native mismatch for {name}")

    if asan:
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
            if (ra.returncode != 0 or ra.stdout != rn.stdout
                    or "LeakSanitizer" in err or "AddressSanitizer" in err):
                print(err[:3000])
                raise SystemExit(f"ASan/LSan failed for {name}")
    return native_lines


class Namer:
    def __init__(self):
        self.n = 0

    def v(self, prefix="v"):
        self.n += 1
        return f"{prefix}{self.n}"


# ------------------------- Python references -------------------------

def ref_escape_token(tok: bytes) -> bytes:
    return tok.replace(b"~", b"~0").replace(b"/", b"~1")


def ref_unescape_token(tok: bytes):
    if b"\x00" in tok:
        return None
    out = bytearray()
    i = 0
    while i < len(tok):
        c = tok[i]
        if c == 0x7E:
            if i + 1 >= len(tok) or tok[i + 1] not in (0x30, 0x31):
                return None
            out.append(0x7E if tok[i + 1] == 0x30 else 0x2F)
            i += 2
        else:
            out.append(c)
            i += 1
    return bytes(out)


def ref_tokens(ptr: bytes):
    if b"\x00" in ptr:
        return None
    if ptr == b"":
        return []
    if ptr[0] != 0x2F:
        return None
    out = []
    for raw in ptr.split(b"/")[1:]:
        toks = ref_unescape_token(raw)
        if toks is None:
            return None
        out.append(toks)
    return out


def ref_get(doc, ptr: bytes):
    toks = ref_tokens(ptr)
    if toks is None:
        return ("err_invalid_pointer", None)
    cur = doc
    for tok in toks:
        if isinstance(cur, dict):
            try:
                key = tok.decode("utf-8")
            except UnicodeDecodeError:
                return ("err_missing", None)
            if key not in cur:
                return ("err_missing", None)
            cur = cur[key]
        elif isinstance(cur, list):
            if tok == b"-":
                return ("err_missing", None)
            if not tok or any(c < 48 or c > 57 for c in tok):
                return ("err_type_mismatch", None)
            if len(tok) > 20 or int(tok) > 2**64 - 1:
                return ("err_missing", None)
            idx = int(tok)
            if idx >= len(cur):
                return ("err_missing", None)
            cur = cur[idx]
        else:
            return ("err_type_mismatch", None)
    return ("ok", cur)


def fmt_value(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool:true" if v else "bool:false"
    if isinstance(v, int):
        return ("int:" if v < 0 else "uint:") + str(v)
    if isinstance(v, float):
        return ("real", v)
    if isinstance(v, str):
        return "string:" + v.encode("utf-8").hex()
    if isinstance(v, list):
        return f"array:{len(v)}"
    if isinstance(v, dict):
        return f"object:{len(v)}"
    raise AssertionError(v)


def ref_fmt_get(doc, ptr: bytes):
    st, val = ref_get(doc, ptr)
    if st == "ok":
        return fmt_value(val)
    return st


def ref_set(doc, ptr: bytes, value):
    """mutates doc in place (root replacement returns new doc) -> (doc, status)"""
    toks = ref_tokens(ptr)
    if toks is None:
        return doc, "err_invalid_pointer"
    if not toks:
        return copy.deepcopy(value), "ok"
    cur = doc
    for tok in toks[:-1]:
        if isinstance(cur, dict):
            try:
                key = tok.decode("utf-8")
            except UnicodeDecodeError:
                return doc, "err_missing"
            if key not in cur:
                return doc, "err_missing"
            cur = cur[key]
        elif isinstance(cur, list):
            if tok == b"-":
                return doc, "err_missing"
            if not tok or any(c < 48 or c > 57 for c in tok):
                return doc, "err_type_mismatch"
            if len(tok) > 20 or int(tok) > 2**64 - 1:
                return doc, "err_missing"
            idx = int(tok)
            if idx >= len(cur):
                return doc, "err_missing"
            cur = cur[idx]
        else:
            return doc, "err_type_mismatch"
    last = toks[-1]
    if isinstance(cur, dict):
        try:
            key = last.decode("utf-8")
        except UnicodeDecodeError:
            return doc, "err_invalid_value"
        cur[key] = copy.deepcopy(value)
        return doc, "ok"
    if isinstance(cur, list):
        if last == b"-":
            cur.append(copy.deepcopy(value))
            return doc, "ok"
        if not last or any(c < 48 or c > 57 for c in last):
            return doc, "err_type_mismatch"
        if len(last) > 20 or int(last) > 2**64 - 1:
            return doc, "err_missing"
        idx = int(last)
        if idx >= len(cur):
            return doc, "err_missing"
        cur[idx] = copy.deepcopy(value)
        return doc, "ok"
    return doc, "err_type_mismatch"


def ref_remove(doc, ptr: bytes):
    toks = ref_tokens(ptr)
    if toks is None:
        return doc, "err_invalid_pointer"
    if not toks:
        return doc, "err_invalid_value"
    cur = doc
    for tok in toks[:-1]:
        if isinstance(cur, dict):
            try:
                key = tok.decode("utf-8")
            except UnicodeDecodeError:
                return doc, "err_missing"
            if key not in cur:
                return doc, "err_missing"
            cur = cur[key]
        elif isinstance(cur, list):
            if tok == b"-":
                return doc, "err_missing"
            if not tok or any(c < 48 or c > 57 for c in tok):
                return doc, "err_type_mismatch"
            if len(tok) > 20 or int(tok) > 2**64 - 1:
                return doc, "err_missing"
            idx = int(tok)
            if idx >= len(cur):
                return doc, "err_missing"
            cur = cur[idx]
        else:
            return doc, "err_type_mismatch"
    last = toks[-1]
    if isinstance(cur, dict):
        try:
            key = last.decode("utf-8")
        except UnicodeDecodeError:
            return doc, "err_missing"
        if key not in cur:
            return doc, "err_missing"
        del cur[key]
        return doc, "ok"
    if isinstance(cur, list):
        if last == b"-":
            return doc, "err_missing"
        if not last or any(c < 48 or c > 57 for c in last):
            return doc, "err_type_mismatch"
        if len(last) > 20 or int(last) > 2**64 - 1:
            return doc, "err_missing"
        idx = int(last)
        if idx >= len(cur):
            return doc, "err_missing"
        del cur[idx]
        return doc, "ok"
    return doc, "err_type_mismatch"


# ------------------------- tokenizer reference -------------------------

TOK_OBJ_BEGIN, TOK_OBJ_END = 1, 2
TOK_ARR_BEGIN, TOK_ARR_END = 3, 4
TOK_KEY, TOK_STRING, TOK_NUMBER = 5, 6, 7
TOK_TRUE, TOK_FALSE, TOK_NULL = 8, 9, 10

NUM_RE = re.compile(rb'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?')


def ref_tokenize(text: str):
    s = text.encode("utf-8")
    n = len(s)
    i = 0
    out = []

    def ws():
        nonlocal i
        while i < n and s[i] in b" \t\r\n":
            i += 1

    def string_tok(kind):
        nonlocal i
        start = i
        assert s[i] == 34
        i += 1
        while i < n:
            c = s[i]
            if c == 34:
                i += 1
                out.append((kind, start, i))
                return
            if c == 92:
                i += 2
            else:
                i += 1
        raise AssertionError("unterminated string")

    def value():
        nonlocal i
        ws()
        start = i
        c = s[i]
        if c == 123:  # {
            out.append((TOK_OBJ_BEGIN, i, i + 1))
            i += 1
            ws()
            if s[i] == 125:
                i += 1
                out.append((TOK_OBJ_END, i - 1, i))
                return
            while True:
                ws()
                string_tok(TOK_KEY)
                ws()
                assert s[i] == 58
                i += 1
                value()
                ws()
                if s[i] == 44:
                    i += 1
                    continue
                assert s[i] == 125
                i += 1
                out.append((TOK_OBJ_END, i - 1, i))
                return
        if c == 91:  # [
            out.append((TOK_ARR_BEGIN, i, i + 1))
            i += 1
            ws()
            if s[i] == 93:
                i += 1
                out.append((TOK_ARR_END, i - 1, i))
                return
            while True:
                value()
                ws()
                if s[i] == 44:
                    i += 1
                    continue
                assert s[i] == 93
                i += 1
                out.append((TOK_ARR_END, i - 1, i))
                return
        if c == 34:
            string_tok(TOK_STRING)
            return
        if c == 45 or 48 <= c <= 57:
            m = NUM_RE.match(s, i)
            assert m is not None and m.end() > i
            i = m.end()
            out.append((TOK_NUMBER, start, i))
            return
        if s.startswith(b"true", i):
            i += 4
            out.append((TOK_TRUE, start, i))
            return
        if s.startswith(b"false", i):
            i += 5
            out.append((TOK_FALSE, start, i))
            return
        if s.startswith(b"null", i):
            i += 4
            out.append((TOK_NULL, start, i))
            return
        raise AssertionError(("bad token", start, s[start:start + 8]))

    value()
    ws()
    assert i == n, (i, n, s[i:i + 8])
    return out


def retok_lines(text):
    toks = ref_tokenize(text)
    return [f"T {k} {a} {b}" for k, a, b in toks] + ["END"]


# ------------------------- random document generation -------------------------

def make_doc(rng, depth=0):
    if depth > 2 or rng.random() < 0.35:
        k = rng.randrange(7)
        if k == 0:
            return rng.randrange(-10000, 10000)
        if k == 1:
            return rng.randrange(0, 2**63)
        if k == 2:
            return round(rng.uniform(-100.0, 100.0), 3) or 1.25
        if k == 3:
            return rng.choice([True, False])
        if k == 4:
            return None
        if k == 5:
            return "".join(rng.choice("abcXYZ0123 _-/~.") for _ in range(rng.randrange(0, 12)))
        return "uni-" + rng.choice(["é", "中", "😀", "ü"]) + str(rng.randrange(100))
    if rng.random() < 0.5:
        return [make_doc(rng, depth + 1) for _ in range(rng.randrange(0, 5))]
    d = {}
    for _ in range(rng.randrange(0, 5)):
        key = "".join(rng.choice("abcxyz /~.-") for _ in range(rng.randrange(0, 6)))
        d[key] = make_doc(rng, depth + 1)
    return d


def random_paths(doc, rng, count):
    """Return non-empty byte pointers derived from doc structure + edge probes."""
    paths = []
    def walk(node, toks):
        if isinstance(node, dict) and node:
            k = rng.choice(list(node.keys()))
            nt = toks + [k.encode("utf-8")]
            paths.append(nt)
            walk(node[k], nt)
        elif isinstance(node, list) and node:
            idx = rng.randrange(len(node))
            nt = toks + [str(idx).encode()]
            paths.append(nt)
            walk(node[idx], nt)
    for _ in range(count * 2):
        walk(doc, [])
        if len(paths) >= count * 4:
            break
    result = []
    for toks in paths:
        if len(result) >= count:
            break
        p = b"".join(b"/" + ref_escape_token(t) for t in toks)
        result.append(p)
    probes = [
        b"", b"/", b"/missing", b"/arr/-", b"/arr/foo", b"/arr/999999999999999999999",
        b"bad", b"/bad~2", b"/ok/~", b"//", b"/-", b"/0", b"/0/x",
    ]
    for p in probes:
        if len(result) >= count:
            break
        result.append(p)
    while len(result) < count:
        p = b"".join(b"/" + ref_escape_token(rng.choice([b"a", b"b", b"c", b"0", b"1", b""]))
                     for _ in range(rng.randrange(0, 4)))
        result.append(p)
    return result[:count]


# ------------------------- section builders -------------------------

def build_pointer_query_cases():
    nm = Namer()
    cases = []
    doc = {
        "a/b": 1,
        "m~n": {"": "empty", "x/y~z": [1, 2, 3]},
        "arr": [10, 20, {"k": "v"}],
        "": {"nested": True},
        "unicode": "hé😀",
        "-": {"dash": "key"},
        "num": -42,
        "big": 18446744073709551615,
        "neg": -9223372036854775808,
        "real": 1.5,
        "bool": False,
        "null": None,
        "deep": {"a": {"b": {"c": [0, {"d": "end"}]}}},
        "nulstr": "a\u0000b",
    }
    text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    pointers = [
        b"", b"/a~1b", b"/m~0n", b"/m~0n/", b"/m~0n/x~1y~0z/1",
        b"/arr/2/k", b"/", b"/unicode", b"/num", b"/big", b"/neg",
        b"/real", b"/bool", b"/null", b"/deep/a/b/c/1/d", b"/deep/a/b/c/0",
        b"/missing", b"/arr/9", b"/arr/-", b"/arr/foo", b"/arr/",
        b"/num/child", b"/null/x", b"a", b"/bad~2", b"/ok/~", b"/arr/01",
        b"/m~0n/x~1y~0z/-", b"//", b"/-/dash", b"/nulstr",
    ]
    h = nm.v("h")
    dl = nm.v("d")
    ol = nm.v("o")
    code = [
        f'    (let {dl} (call parse_result {anl_lit(text)}))',
        f'    (match {dl}',
        f'      (ok {h}) (do',
    ]
    exp = []
    for p in pointers:
        code.append(f'        (call println_string (call ptr_fmt (call ptr_get {h} {anl_lit(p)})))')
        exp.append(ref_fmt_get(doc, p))
        code.append(f'        (call println_string (if (call ptr_exists {h} {anl_lit(p)}) "true" "false"))')
        exp.append("true" if ref_get(doc, p)[0] == "ok" else "false")
    # NUL pointer: invalid pointer error, exists false.
    nulptr = hex_expr(b"/a\x00b")
    code.append(f'        (call println_string (call ptr_fmt (call ptr_get {h} {nulptr})))')
    exp.append("err_invalid_pointer")
    code.append(f'        (call println_string (if (call ptr_exists {h} {nulptr}) "true" "false"))')
    exp.append("false")
    code.append(f'        (call free_handle {h}) (const unit))')
    code.append(f'      (err {ol}) (do (call println_string "PARSE_FAIL") (drop {ol}) (const unit)))')
    cases.append((code, exp))

    # Escape / unescape typed results, including raw bytes and NUL.
    esc_tokens = [
        b"", b"a/b", b"m~n", b"~", b"~0", b"~1", b"~01", b"~10", b"~~",
        b"a b", "中文/é~😀".encode("utf-8"), b"a\x00b", b"\xff\xfe/~",
    ]
    esc_code = []
    esc_exp = []
    for tok in esc_tokens:
        expr = anl_lit(tok) if (b"\x00" not in tok and tok.decode("utf-8", "ignore").encode("utf-8") == tok) else hex_expr(tok)
        esc_code.append(f'    (call println_string (call ptr_fmt (call ptr_escape {expr})))')
        esc_exp.append("string:" + ref_escape_token(tok).hex())
        esc_code.append(f'    (call println_string (call ptr_fmt (call ptr_unescape {expr})))')
        dec = ref_unescape_token(tok)
        esc_exp.append("err_invalid_pointer" if dec is None else "string:" + dec.hex())
    for tok in [b"a~1b", b"m~0n", b"~01", b"~00~1", b"", b"~1~0", b"~", b"~2", b"a~", b"x~9y",
                b"a\x00b", b"~0~1", b"~10", "日本語éü".encode("utf-8")]:
        expr = hex_expr(tok) if b"\x00" in tok else anl_lit(tok)
        esc_code.append(f'    (call println_string (call ptr_fmt (call ptr_unescape {expr})))')
        dec = ref_unescape_token(tok)
        esc_exp.append("err_invalid_pointer" if dec is None else "string:" + dec.hex())
    cases.append((esc_code, esc_exp))

    # Random JSON corpus pointer queries.
    rng = random.Random(20261221)
    for idx in range(8):
        d = make_doc(rng)
        t = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
        h = nm.v("h")
        dl = nm.v("d")
        ol = nm.v("o")
        code = [f'    (let {dl} (call parse_result {anl_lit(t)}))',
                f'    (match {dl}',
                f'      (ok {h}) (do']
        exp = []
        for p in random_paths(d, rng, 8):
            code.append(f'        (call println_string (call ptr_fmt (call ptr_get {h} {anl_lit(p)})))')
            exp.append(ref_fmt_get(d, p))
            code.append(f'        (call println_string (if (call ptr_exists {h} {anl_lit(p)}) "true" "false"))')
            exp.append("true" if ref_get(d, p)[0] == "ok" else "false")
        code.append(f'        (call free_handle {h}) (const unit))')
        code.append(f'      (err {ol}) (do (call println_string "PARSE_FAIL") (drop {ol}) (const unit)))')
        cases.append((code, exp))
    return cases


def build_mutation_cases():
    nm = Namer()
    cases = []
    doc = {
        "a/b": 1,
        "m~n": {"": "empty", "x/y~z": [1, 2, 3]},
        "arr": [10, 20, {"k": "v"}],
        "": {"nested": True},
        "unicode": "hé😀",
        "-": {"dash": "key"},
        "num": -42,
        "big": 18446744073709551615,
        "neg": -9223372036854775808,
        "real": 1.5,
        "bool": False,
        "null": None,
    }
    mirror = copy.deepcopy(doc)
    text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    h = nm.v("h")
    dl = nm.v("d")
    ol = nm.v("o")
    code = [
        f'    (let {dl} (call parse_result {anl_lit(text)}))',
        f'    (match {dl}',
        f'      (ok {h}) (do',
    ]
    exp = []

    def status_expr(expr):
        code.append(f'        (call println_string (call status_fmt {expr}))')
        return len(exp)

    def emit_json():
        code.append(f'        (call println_string (call hex_encode (call dom_compact_or {h} "FB")))')
        exp.append(("jsonhex", copy.deepcopy(mirror)))

    # Explicit ops (code, mirror action).
    ops = [
        ('(call ptr_set_u64 %H "/new" (const u64 7))',
         lambda d: ref_set(d, b"/new", 7), None, True),
        ('(call ptr_set_string %H "/new/child" "x")',
         lambda d: ref_set(d, b"/new/child", "x"), "err_type_mismatch", False),
        ('(call ptr_set_string %H "/m~0n/x~1y~0z/-" "appended")',
         lambda d: ref_set(d, b"/m~0n/x~1y~0z/-", "appended"), None, True),
        ('(call ptr_set_i64 %H "/num" (const i64 -99))',
         lambda d: ref_set(d, b"/num", -99), None, True),
        ('(call ptr_set_f64 %H "/real" (const f64 2.25))',
         lambda d: ref_set(d, b"/real", 2.25), None, True),
        ('(call ptr_set_bool %H "/bool" (const bool true))',
         lambda d: ref_set(d, b"/bool", True), None, True),
        ('(call ptr_set_null %H "/null")',
         lambda d: ref_set(d, b"/null", None), None, True),
        ('(call ptr_set_object %H "/obj")',
         lambda d: ref_set(d, b"/obj", {}), None, True),
        ('(call ptr_set_u64 %H "/obj/k" (const u64 5))',
         lambda d: ref_set(d, b"/obj/k", 5), None, True),
        ('(call ptr_set_array %H "/arr/-")',
         lambda d: ref_set(d, b"/arr/-", []), None, True),
        ('(call ptr_set_u64 %H "/arr/3/-" (const u64 42))',
         lambda d: ref_set(d, b"/arr/3/-", 42), None, True),
        ('(call ptr_set_string %H "/a~1b" "replaced")',
         lambda d: ref_set(d, b"/a~1b", "replaced"), None, True),
        ('(call ptr_set_string %H "/" "emptykey")',
         lambda d: ref_set(d, b"/", "emptykey"), None, True),
        ('(call ptr_set_u64 %H "/-" (const u64 5))',
         lambda d: ref_set(d, b"/-", 5), None, True),
        ('(call ptr_remove %H "/arr/0")',
         lambda d: ref_remove(d, b"/arr/0"), None, True),
        ('(call ptr_remove %H "/arr/-")',
         lambda d: ref_remove(d, b"/arr/-"), "err_missing", False),
        ('(call ptr_remove %H "/missing")',
         lambda d: ref_remove(d, b"/missing"), "err_missing", False),
        ('(call ptr_remove %H "/num/x")',
         lambda d: ref_remove(d, b"/num/x"), "err_type_mismatch", False),
        ('(call ptr_remove %H "/arr/foo")',
         lambda d: ref_remove(d, b"/arr/foo"), "err_type_mismatch", False),
        ('(call ptr_remove %H "/arr/99")',
         lambda d: ref_remove(d, b"/arr/99"), "err_missing", False),
        ('(call ptr_remove %H "")',
         lambda d: ref_remove(d, b""), "err_invalid_value", False),
        ('(call ptr_set_u64 %H "bad" (const u64 1))',
         lambda d: ref_set(d, b"bad", 1), "err_invalid_pointer", False),
        ('(call ptr_set_u64 %H "/bad~2" (const u64 1))',
         lambda d: ref_set(d, b"/bad~2", 1), "err_invalid_pointer", False),
        ('(call ptr_set_string %H "/new" (call hex_decode_or "ff" "FB"))',
         lambda d: (d, "err_invalid_value"), "err_invalid_value", False),
        ('(call ptr_set_f64 %H "/real" (fdiv (const f64 0.0) (const f64 0.0)))',
         lambda d: (d, "err_invalid_value"), "err_invalid_value", False),
    ]
    for code_tpl, op, forced, emit in ops:
        expr = code_tpl.replace("%H", h)
        code.append(f'        (call println_string (call status_fmt {expr}))')
        if forced is None:
            mirror, st = op(mirror)
            exp.append(st)
        else:
            _, st = op(mirror)
            if forced != "err_invalid_value":
                # verify reference agrees for sequence ops
                assert st == forced, (code_tpl, st, forced)
            exp.append(forced)
        if emit:
            emit_json()
    for p in [b"/real", b"/m~0n/x~1y~0z/3", b"/new", b"/obj"]:
        code.append(f'        (call println_string (call ptr_fmt (call ptr_get {h} {anl_lit(p)})))')
        exp.append(ref_fmt_get(mirror, p))
    # Roundtrip: compact -> parse -> pointer checks.
    comp = nm.v("comp")
    rd = nm.v("rd")
    rh = nm.v("rh")
    ro = nm.v("ro")
    code.append(f'        (let {comp} (call dom_compact_or {h} "FB"))')
    code.append(f'        (let {rd} (call parse_result {comp}))')
    code.append(f'        (match {rd}')
    code.append(f'          (ok {rh}) (do')
    for p in [b"", b"/new", b"/obj/k", b"/arr/1", b"/"]:
        code.append(f'            (call println_string (call ptr_fmt (call ptr_get {rh} {anl_lit(p)})))')
        exp.append(ref_fmt_get(mirror, p))
    code.append(f'            (call free_handle {rh}) (const unit))')
    code.append(f'          (err {ro}) (do (call println_string "REPARSE_FAIL") (drop {ro}) (const unit)))')
    code.append(f'        (call free_handle {h}) (const unit))')
    code.append(f'      (err {ol}) (do (call println_string "PARSE_FAIL") (drop {ol}) (const unit)))')
    cases.append((code, exp))

    # Root replacement sequence.
    mirror2 = None
    h2 = nm.v("h")
    dl2 = nm.v("d")
    ol2 = nm.v("o")
    code2 = [
        f'    (let {dl2} (call parse_result "{{\\"x\\":1}}"))',
        f'    (match {dl2}',
        f'      (ok {h2}) (do',
    ]
    exp2 = []
    mirror2 = {"x": 1}
    for tpl, op in [
        ('(call ptr_set_array %H "")', lambda d: ref_set(d, b"", [])),
        ('(call ptr_set_u64 %H "/-" (const u64 9))', lambda d: ref_set(d, b"/-", 9)),
        ('(call ptr_set_string %H "/0" "first")', lambda d: ref_set(d, b"/0", "first")),
        ('(call ptr_remove %H "/0")', lambda d: ref_remove(d, b"/0")),
        ('(call ptr_set_null %H "")', lambda d: ref_set(d, b"", None)),
    ]:
        expr = tpl.replace("%H", h2)
        code2.append(f'        (call println_string (call status_fmt {expr}))')
        mirror2, st = op(mirror2)
        exp2.append(st)
        code2.append(f'        (call println_string (call hex_encode (call dom_compact_or {h2} "FB")))')
        exp2.append(("jsonhex", copy.deepcopy(mirror2)))
    code2.append(f'        (call free_handle {h2}) (const unit))')
    code2.append(f'      (err {ol2}) (do (call println_string "PARSE_FAIL") (drop {ol2}) (const unit)))')
    cases.append((code2, exp2))

    # Invalid/forged handles and NUL pointer.
    fh = nm.v("fh")
    ffill = nm.v("ff")
    code3 = [
        f'    (let {fh} (vec.new_u32 (const u64 16)))',
        f'    (let {ffill} (vec.fill_u32 {fh} (const u64 0) (const u32 0) (const u64 16)))',
        f'    (call println_string (call ptr_fmt (call ptr_get (const i64 0) "")))',
        f'    (call println_string (call ptr_fmt (call ptr_get (const i64 -1) "/a")))',
        f'    (call println_string (call ptr_fmt (call ptr_get {fh} "/a")))',
        f'    (call println_string (if (call ptr_exists (const i64 0) "") "true" "false"))',
        f'    (call println_string (call status_fmt (call ptr_set_null (const i64 0) "")))',
        f'    (call println_string (call status_fmt (call ptr_set_u64 {fh} "/a" (const u64 1))))',
        f'    (call println_string (call status_fmt (call ptr_remove {fh} "/a")))',
        f'    (call println_string (if (call ptr_exists (const i64 0) "bad") "true" "false"))',
        f'    (call println_string (call status_fmt (call ptr_set_u64 {fh} "bad" (const u64 1))))',
        f'    (call free_handle {fh})',
        f'    (vec.free_u32 {fh})',
    ]
    exp3 = [
        "err_invalid_handle", "err_invalid_handle", "err_invalid_handle", "false",
        "err_invalid_handle", "err_invalid_handle", "err_invalid_handle", "false",
        "err_invalid_handle",
    ]
    # free_handle on forged raw vec is a no-op because magic mismatches; then we free it.
    cases.append((code3, exp3))

    # Random mutation corpus: deterministic set/remove sequences mirrored in Python.
    rng = random.Random(9988)
    for idx in range(5):
        d = make_doc(rng)
        if not isinstance(d, (dict, list)):
            d = {"root": d, "arr": [1, 2, 3], "a/b": 1}
        t = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
        mirror_r = copy.deepcopy(d)
        h = nm.v("h")
        dl = nm.v("d")
        ol = nm.v("o")
        code = [f'    (let {dl} (call parse_result {anl_lit(t)}))',
                f'    (match {dl}',
                f'      (ok {h}) (do']
        exp = []
        seq = []
        if isinstance(mirror_r, dict):
            existing_keys = list(mirror_r.keys())
            for k in existing_keys[:2]:
                seq.append(("remove", [k]))
            seq.append(("set_new", ["added", rng.randrange(-50, 50)]))
            seq.append(("set_new_arr", ["added_arr", [1, 2]]))
            if existing_keys:
                seq.append(("set_existing", [existing_keys[0], rng.choice([True, False, None, "v"])]))
        else:
            if len(mirror_r) > 0:
                seq.append(("set_idx", ["0", rng.randrange(10, 99)]))
                seq.append(("remove", ["0"]))
            seq.append(("append", [rng.randrange(1, 100)]))
            seq.append(("remove", ["-"]))
            seq.append(("remove", ["99"]))
        for opname, args in seq:
            if opname == "remove":
                p = b"".join(b"/" + ref_escape_token(a.encode()) for a in args)
                code.append(f'        (call println_string (call status_fmt (call ptr_remove {h} {anl_lit(p)})))')
                mirror_r, st = ref_remove(mirror_r, p)
                exp.append(st)
            elif opname == "set_new":
                p = b"/" + ref_escape_token(args[0].encode())
                code.append(f'        (call println_string (call status_fmt (call ptr_set_i64 {h} {anl_lit(p)} (const i64 {args[1]}))))')
                mirror_r, st = ref_set(mirror_r, p, args[1])
                exp.append(st)
            elif opname == "set_new_arr":
                p = b"/" + ref_escape_token(args[0].encode())
                code.append(f'        (call println_string (call status_fmt (call ptr_set_array {h} {anl_lit(p)})))')
                mirror_r, st = ref_set(mirror_r, p, [])
                exp.append(st)
            elif opname == "set_existing":
                p = b"/" + ref_escape_token(args[0].encode())
                v = args[1]
                if v is None:
                    expr = f'(call ptr_set_null {h} {anl_lit(p)})'
                elif isinstance(v, bool):
                    expr = f'(call ptr_set_bool {h} {anl_lit(p)} (const bool {"true" if v else "false"}))'
                else:
                    expr = f'(call ptr_set_string {h} {anl_lit(p)} {anl_lit(v)})'
                code.append(f'        (call println_string (call status_fmt {expr}))')
                mirror_r, st = ref_set(mirror_r, p, v)
                exp.append(st)
            elif opname == "set_idx":
                p = b"/" + args[0].encode()
                code.append(f'        (call println_string (call status_fmt (call ptr_set_u64 {h} {anl_lit(p)} (const u64 {args[1]}))))')
                mirror_r, st = ref_set(mirror_r, p, args[1])
                exp.append(st)
            elif opname == "append":
                code.append(f'        (call println_string (call status_fmt (call ptr_set_u64 {h} "/-" (const u64 {args[0]}))))')
                mirror_r, st = ref_set(mirror_r, b"/-", args[0])
                exp.append(st)
            code.append(f'        (call println_string (call hex_encode (call dom_compact_or {h} "FB")))')
            exp.append(("jsonhex", copy.deepcopy(mirror_r)))
        code.append(f'        (call free_handle {h}) (const unit))')
        code.append(f'      (err {ol}) (do (call println_string "PARSE_FAIL") (drop {ol}) (const unit)))')
        cases.append((code, exp))
    return cases


def build_stream_cases():
    nm = Namer()
    cases = []
    docs = [
        "null", "true", "false", "0", "-0", "1", "-12", "1.25", "1e+2",
        '-3.5E-2', '""', '"hello"', '"a\\"b\\\\c\\n\\t\\r\\b\\f"',
        '"\\u0041\\u00e9\\ud83d\\ude00"', '"hé😀"', "{}", "[]", "[1,2,3]",
        '{"a":1,"b":[true,false,null],"c":{"d":"e"}}',
        '  { "a" : [ 1 , 2 ] , "b" : { } }  ',
        '{\n\t"x": 1,\r\n\t"y": [ -0.5, 2e10 ]\n}',
        '{"":1,"a/b":2,"m~n":3,"-":4}',
        '[[[{"k":["v"]}]]]',
        '"line\\n\\u0000end"',
    ]
    rng = random.Random(4242)
    for _ in range(18):
        d = make_doc(rng)
        docs.append(json.dumps(d, ensure_ascii=(rng.random() < 0.5),
                               separators=rng.choice([(",", ":"), (", ", ": ")])))
    for text in docs:
        code = [f'    (call dump_stream {anl_lit(text)})']
        cases.append((code, retok_lines(text)))

    # Depth bounds, reset, repeated end/error, invalid handles, forged handle.
    code = []
    exp = []
    code.append('    (call dump_stream_depth "[[[1]]]" (const u64 2))')
    exp += ["T 3 0 1", "T 3 1 2", "E 3"]
    code.append('    (call dump_stream_depth "[[1]]" (const u64 2))')
    exp += ["T 3 0 1", "T 3 1 2", "T 7 2 3", "T 4 3 4", "T 4 4 5", "END"]
    code.append('    (call dump_stream_depth "{\\"a\\":{\\"b\\":1}}" (const u64 1))')
    exp += ["T 1 0 1", "T 5 1 4", "E 6"]
    code.append('    (call dump_stream_depth "{\\"a\\":{\\"b\\":1}}" (const u64 2))')
    exp += ["T 1 0 1", "T 5 1 4", "T 1 5 6", "T 5 6 9", "T 7 10 11",
            "T 2 11 12", "T 2 12 13", "END"]
    code.append('    (call dump_stream_depth "" (const u64 8))')
    exp += ["E 1"]
    code.append('    (call dump_stream_depth "  " (const u64 8))')
    exp += ["E 3"]
    code.append('    (call dump_stream_depth "1 2" (const u64 8))')
    exp += ["T 7 0 1", "E 3"]
    code.append('    (call dump_stream_depth "[1,]" (const u64 8))')
    exp += ["T 3 0 1", "T 7 1 2", "E 4"]
    code.append('    (call dump_stream_depth "{\\"a\\":1,}" (const u64 8))')
    exp += ["T 1 0 1", "T 5 1 4", "T 7 5 6", "E 8"]
    code.append('    (call dump_stream_depth "{\\"a\\" 1}" (const u64 8))')
    exp += ["T 1 0 1", "E 6"]
    code.append('    (call dump_stream_depth "\\"bad\\\\q\\"" (const u64 8))')
    exp += ["E 6"]
    # max depth invalid bounds
    h = nm.v("h")
    code.append(f'    (let {h} (call stream_new_depth "[]" (const u64 0)))')
    code.append(f'    (call println_string (if (le {h} (const i64 0)) "HANDLE_FAIL" "HANDLE_OK"))')
    exp.append("HANDLE_FAIL")
    hbad = nm.v("h")
    code.append(f'    (let {hbad} (call stream_new_depth "[]" (const u64 1000001)))')
    code.append(f'    (call println_string (if (le {hbad} (const i64 0)) "HANDLE_FAIL" "HANDLE_OK"))')
    exp.append("HANDLE_FAIL")
    # reset and repeated end/error
    hs = nm.v("hs")
    code.append(f'    (let {hs} (call stream_new_depth "[1,2]" (const u64 4)))')
    code.append(f'    (call println_string (call stream_fmt (call stream_next {hs})))')
    exp.append("T 3 0 1")
    code.append(f'    (call println_string (if (call stream_reset {hs}) "true" "false"))')
    exp.append("true")
    code.append(f'    (call println_string (call stream_fmt (call stream_next {hs})))')
    exp.append("T 3 0 1")
    code.append(f'    (call stream_free {hs})')
    he = nm.v("he")
    code.append(f'    (let {he} (call stream_new_depth "1" (const u64 4)))')
    code.append(f'    (call println_string (call stream_fmt (call stream_next {he})))')
    exp.append("T 7 0 1")
    code.append(f'    (call println_string (call stream_fmt (call stream_next {he})))')
    exp.append("END")
    code.append(f'    (call println_string (call stream_fmt (call stream_next {he})))')
    exp.append("END")
    code.append(f'    (call stream_free {he})')
    hb = nm.v("hb")
    code.append(f'    (let {hb} (call stream_new_depth "[" (const u64 4)))')
    code.append(f'    (call println_string (call stream_fmt (call stream_next {hb})))')
    exp.append("T 3 0 1")
    code.append(f'    (call println_string (call stream_fmt (call stream_next {hb})))')
    exp.append("E 2")
    code.append(f'    (call println_string (call stream_fmt (call stream_next {hb})))')
    exp.append("E 2")
    code.append(f'    (call stream_free {hb})')
    # invalid handles
    code.append('    (call println_string (call stream_fmt (call stream_next (const i64 0))))')
    exp.append("EH")
    code.append('    (call println_string (call stream_fmt (call stream_next (const i64 -1))))')
    exp.append("EH")
    code.append('    (call println_string (if (call stream_reset (const i64 0)) "true" "false"))')
    exp.append("false")
    code.append('    (call stream_free (const i64 0))')
    code.append('    (call stream_free (const i64 -1))')
    # forged handle
    fh = nm.v("fh")
    ffill = nm.v("ff")
    code.append(f'    (let {fh} (vec.new_u32 (const u64 16)))')
    code.append(f'    (let {ffill} (vec.fill_u32 {fh} (const u64 0) (const u32 0) (const u64 16)))')
    code.append(f'    (call println_string (call stream_fmt (call stream_next {fh})))')
    exp.append("EH")
    code.append(f'    (call println_string (if (call stream_reset {fh}) "true" "false"))')
    exp.append("false")
    code.append(f'    (call stream_free {fh})')
    code.append(f'    (vec.free_u32 {fh})')
    cases.append((code, exp))
    return cases


def build_invalid_program():
    cases = [
        ("", 1), (" ", 2), ("{", 2), ("}", 1), ("[", 2), ("]", 1),
        ("[1,", 4), ("[1,]", 4), ("[1 2]", 4), ("{\"a\":1,}", 8),
        ("{\"a\" 1}", 6), ("{\"a\":}", 6), ("{\"a\":1} {}", 9),
        ("{\"a\":1 \"b\":2}", 8), ("[1,2] x", 7),
        ("01", 2), ("-", 2), ("1.", 3), ("1e", 3), ("1e+", 4),
        ("[01]", 3), ("1e999", 1), ("tru", 1), ("truex", 5), ("nul", 1),
        ("\"unterminated", 14), ("\"bad\\q\"", 6), ("\"bad\\u12\"", 5),
        ("\"\\uD800\"", 2), ("\"\\x\"", 3), ("\"a\nb\"", 3),
        ("NaN", 1), ("[1,2", 5),
    ]
    body = []
    for text, _ in cases:
        body.append(f'    (call check_invalid_case {anl_lit(text)})')
    return cases, body


def build_deep_test():
    depth = 10000
    name = "jsonstreamdeep"
    src = f'''(anl 1 (module {name})
  (import "{ROOT}/lib/std/json.anl"
    (only parse_result free_handle pointer_type value_type validate stream_new stream_next stream_free stream_token))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn count_tokens
    (params (s string)) (ret u64) (effects io alloc)
    (let h (call stream_new s))
    (if (le h (const i64 0)) (do (return (const u64 0))) (do))
    (let n (const u64 0))
    (let go (const bool true))
    (let sum (const u64 0))
    (while go (do
      (match (call stream_next h)
        (token tk ts te) (do
          (set n (add n (const u64 1)))
          (set sum (add sum (add (cast wrap u64 tk) te)))
          (const unit))
        (end) (do (set go (const bool false)) (const unit))
        (err off) (do (set go (const bool false)) (set n (const u64 999999999)) (const unit))
        (err_invalid_handle) (do (set go (const bool false)) (set n (const u64 888888888)) (const unit)))
      ))
    (call stream_free h)
    (call println_u64 n)
    (return sum))
  (fn main (params) (ret u32) (effects io alloc)
    (let d (str.repeat "[" (const u64 {depth})))
    (set d (str.concat d "1"))
    (set d (str.concat d (str.repeat "]" (const u64 {depth}))))
    (let sum (call count_tokens d))
    (call println_u64 sum)
    (call println_i64 (call validate d))
    (let doc (call parse_result d))
    (match doc
      (ok h) (do
        (call println_string "DOM_OK")
        (call println_u64 (cast wrap u64 (call value_type h)))
        (call free_handle h)
        (const unit))
      (err o) (do (call println_string "DOM_ERR") (call println_i64 o) (const unit)))
    (let od (str.repeat "{{\\"a\\":" (const u64 {depth})))
    (set od (str.concat od "1"))
    (set od (str.concat od (str.repeat "}}" (const u64 {depth}))))
    (let osum (call count_tokens od))
    (call println_u64 osum)
    (let odoc (call parse_result od))
    (match odoc
      (ok oh) (do
        (call println_string "ODOM_OK")
        (call println_u64 (cast wrap u64 (call value_type oh)))
        (call free_handle oh)
        (const unit))
      (err oo) (do (call println_string "ODOM_ERR") (call println_i64 oo) (const unit)))
    (return (const u32 0))))
'''
    # Compute expected token count and sum using a streaming walker that
    # mirrors token kinds/end offsets without recursion.
    def deep_stats(depth_n, kind):
        if kind == "arr":
            # tokens: begin offset i; number at depth; ends at depth+1 .. 2*depth
            n = 2 * depth_n + 1
            total = 0
            for i in range(depth_n):
                total += 3 + i + 1          # kind 3 + end offset i+1
            # number token kind 7, start=depth, end=depth+1
            total += 7 + (depth_n + 1)
            for j in range(depth_n):
                pos = depth_n + 1 + j
                total += 4 + (pos + 1)
            return n, total
        else:
            # object depth: for each level: '{' kind1 at pos?, key, colon, ...
            # Easier: compute spans from actual generated bytes for the fixed
            # structure using our reference tokenizer (depth 10000 non-recursive
            # not implemented in ref); derive directly.
            # prefix per level '{"a":' length 5, final '1', then '}' * depth.
            # Level i value object begins at 5*i.
            n = 3 * depth_n + 1
            total = 0
            for i in range(depth_n):
                base = 5 * i
                total += 1 + (base + 1)      # object begin
                total += 5 + (base + 4)      # key "a" at base+1..base+4
            total += 7 + (5 * depth_n + 1)   # number 1
            for j in range(depth_n):
                pos = 5 * depth_n + 1 + j
                total += 2 + (pos + 1)
            return n, total

    n1, t1 = deep_stats(depth, "arr")
    n2, t2 = deep_stats(depth, "obj")
    expected = [str(n1), str(t1), "0", "DOM_OK", "6", str(n2), str(t2), "ODOM_OK", "7"]
    return name, src, expected


def build_large_test():
    # Generated at runtime in AnLang: ~4.6 MiB JSON without embedding a giant
    # source literal. Contains a ~4.5 MiB string plus 2500 repeated objects.
    big_rep = 281250
    big_unit = "0123456789abcdef"  # 16 bytes -> 4,500,000 bytes
    item_count = 2500
    item = '{"id":1,"name":"xyz","ok":true,"vals":[1,2,3]},'
    name = "jsonstreamlarge"
    src = f'''(anl 1 (module {name})
  (import "{ROOT}/lib/std/json.anl"
    (only parse_result free_handle ptr_get ptr_result pointer_len pointer_u64 value_type stream_new stream_next stream_free stream_token))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let big (str.repeat "{big_unit}" (const u64 {big_rep})))
    (let body (str.repeat {anl_lit(item)} (const u64 {item_count})))
    (set body (str.slice body (const u64 0) (sub (str.len body) (const u64 1))))
    (let text (str.concat "{{\\"big\\":\\"" big))
    (set text (str.concat text "\\",\\"items\\":["))
    (set text (str.concat text body))
    (set text (str.concat text "],\\"tail\\":999}}"))
    (call println_u64 (str.len text))
    (let h (call stream_new text))
    (if (le h (const i64 0)) (do
      (call println_string "STREAM_ALLOC_FAIL")
      (const unit))
      (do
        (let n (const u64 0))
        (let sum (const u64 0))
        (let first (const u64 0))
        (let last (const u64 0))
        (let go (const bool true))
        (let errf (const bool false))
        (while go (do
          (match (call stream_next h)
            (token tk ts te) (do
              (if (eq n (const u64 0)) (do (set first te)) (do))
              (set last te)
              (set n (add n (const u64 1)))
              (set sum (add sum (add (cast wrap u64 tk) te)))
              (const unit))
            (end) (do (set go (const bool false)) (const unit))
            (err off) (do (set errf (const bool true)) (set go (const bool false)) (drop off) (const unit))
            (err_invalid_handle) (do (set errf (const bool true)) (set go (const bool false)) (const unit)))
          ))
        (call stream_free h)
        (call println_u64 n)
        (call println_u64 sum)
        (call println_u64 first)
        (call println_u64 last)
        (call println_string (if errf "STREAM_ERR" "STREAM_OK"))))
    (let doc (call parse_result text))
    (match doc
      (ok dh) (do
        (call println_string "DOM_OK")
        (call println_u64 (cast wrap u64 (call value_type dh)))
        (call println_i64 (call pointer_len dh "/items"))
        (call println_u64 (call pointer_u64 dh "/tail" (const u64 0)))
        (let pr (call ptr_get dh "/big"))
        (match pr
          (ok_string ps) (do (call println_u64 (str.len ps)) (const unit))
          (ok_null) (do (call println_string "BAD") (const unit))
          (ok_bool pb) (do (drop pb) (call println_string "BAD") (const unit))
          (ok_int pi) (do (drop pi) (call println_string "BAD") (const unit))
          (ok_uint pu) (do (drop pu) (call println_string "BAD") (const unit))
          (ok_real pf) (do (drop pf) (call println_string "BAD") (const unit))
          (ok_array la) (do (drop la) (call println_string "BAD") (const unit))
          (ok_object lo) (do (drop lo) (call println_string "BAD") (const unit))
          (err_invalid_handle) (do (call println_string "BAD") (const unit))
          (err_invalid_pointer) (do (call println_string "BAD") (const unit))
          (err_missing) (do (call println_string "BAD") (const unit))
          (err_type_mismatch) (do (call println_string "BAD") (const unit))
          (err_invalid_value) (do (call println_string "BAD") (const unit)))
        (call free_handle dh)
        (const unit))
      (err eo) (do (call println_string "DOM_ERR") (call println_i64 eo) (const unit)))
    (return (const u32 0))))
'''
    # Compute exact expected length and token stats in Python.
    big = big_unit * (big_rep * 16 // len(big_unit))
    body = item * item_count
    body = body[:-1]
    text = '{"big":"' + big + '","items":[' + body + '],"tail":999}'
    toks = ref_tokenize(text)
    n = len(toks)
    total = sum(k + e for k, s, e in toks)
    first = toks[0][2]
    last = toks[-1][2]
    expected = [
        str(len(text.encode("utf-8"))),
        str(n), str(total), str(first), str(last), "STREAM_OK",
        "DOM_OK", "7", str(item_count), "999", str(len(big)),
    ]
    return name, src, expected, len(text.encode("utf-8"))


def main():
    try:
        run_cases("jsonstreamptr", build_pointer_query_cases(), asan=True)
        run_cases("jsonstreammut", build_mutation_cases(), asan=True)
        run_cases("jsonstreamtok", build_stream_cases(), asan=True)

        # Invalid JSON: tokenizer error offsets must equal validate() offsets.
        inv_cases, inv_body = build_invalid_program()
        src = render_program("jsonstreaminvalid", inv_body)
        srcp = TMP / "jsonstreaminvalid.anl"
        srcp.write_text(src, encoding="utf-8")
        exe = TMP / "jsonstreaminvalid"
        rb = subprocess.run([str(ANLANG), "build", str(srcp), "-o", str(exe)],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode != 0:
            print((rb.stdout + rb.stderr).decode("utf-8", "replace")[:3000])
            raise SystemExit("invalid-offset build failed")
        rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        if rn.returncode != 0:
            print(rn.stderr.decode("utf-8", "replace")[:1000])
            raise SystemExit("invalid-offset native failed")
        ri = subprocess.run([str(ANLANG), "run", str(srcp)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if ri.returncode != 0:
            print(ri.stderr.decode("utf-8", "replace")[:1000])
            raise SystemExit("invalid-offset interpreter failed")
        native_lines = split_lines(rn.stdout, False)
        interp_lines = split_lines(ri.stdout, True)
        if native_lines != interp_lines:
            raise SystemExit("invalid-offset interpreter/native mismatch")
        if len(native_lines) != 2 * len(inv_cases):
            raise SystemExit(f"invalid-offset line count {len(native_lines)}")
        for idx, (text, want_off) in enumerate(inv_cases):
            def bad_const(tok):
                raise ValueError(tok)
            try:
                parsed = json.loads(text, parse_constant=bad_const)
                def has_nonfinite(x):
                    if isinstance(x, float):
                        return not math.isfinite(x)
                    if isinstance(x, list):
                        return any(has_nonfinite(v) for v in x)
                    if isinstance(x, dict):
                        return any(has_nonfinite(v) for v in x.values())
                    if isinstance(x, str):
                        return any(0xD800 <= ord(ch) <= 0xDFFF for ch in x)
                    return False
                if not has_nonfinite(parsed):
                    raise SystemExit(f"invalid case accepted by strict Python json: {text!r}")
            except (ValueError, RecursionError):
                pass
            vline = native_lines[2 * idx]
            sline = native_lines[2 * idx + 1]
            if not vline.startswith("V ") or not sline.startswith("S "):
                raise SystemExit(f"bad invalid lines: {vline!r} {sline!r}")
            vo = int(vline[2:])
            so = int(sline[2:])
            if vo != so:
                raise SystemExit(
                    f"offset mismatch for {text!r}: validate={vo} stream={so}")
            if vo != want_off:
                raise SystemExit(
                    f"offset mismatch for {text!r}: got={vo} want={want_off}")
        # ASan for invalid offsets program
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
            if ra.returncode != 0 or ra.stdout != rn.stdout or "Sanitizer" in err:
                print(err[:2000])
                raise SystemExit("invalid-offset ASan failed")

        # Deep nesting (10k) and large input (4-8 MiB): native + ASan.
        for builder in (build_deep_test, build_large_test):
            built = builder()
            if len(built) == 3:
                name, src, expected = built
            else:
                name, src, expected, _ = built
            srcp = TMP / (name + ".anl")
            srcp.write_text(src, encoding="utf-8")
            exe = TMP / name
            rb = subprocess.run([str(ANLANG), "build", str(srcp), "-o", str(exe)],
                                cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if rb.returncode != 0:
                print((rb.stdout + rb.stderr).decode("utf-8", "replace")[:4000])
                raise SystemExit(f"build failed for {name}")
            rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=600)
            if rn.returncode != 0:
                print(rn.stderr.decode("utf-8", "replace")[:2000])
                raise SystemExit(f"native run failed for {name}")
            lines = split_lines(rn.stdout, False)
            if lines != expected:
                print("name:", name)
                print("got:", lines[:20])
                print("want:", expected[:20])
                raise SystemExit(f"output mismatch for {name}")
            if libasan:
                env = dict(os.environ)
                env["LD_PRELOAD"] = libasan
                env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
                ra = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=env, timeout=600)
                err = ra.stderr.decode("utf-8", "replace")
                if (ra.returncode != 0 or ra.stdout != rn.stdout
                        or "LeakSanitizer" in err or "AddressSanitizer" in err):
                    print(err[:3000])
                    raise SystemExit(f"ASan failed for {name}")
        print("json stream smoke ok")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
