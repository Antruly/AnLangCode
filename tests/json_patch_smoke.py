#!/usr/bin/env python3
"""Verify std.json RFC 6902 JSON Patch and RFC 7396 JSON Merge Patch on the
interpreter and native backends: Python reference vectors, valid/invalid/
boundary cases, atomic rollback, handle lifecycle, large and deep documents."""
import copy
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

TMP = Path(tempfile.mkdtemp(prefix="anljsonpatch-"))

JSON_NAMES = """
parse_result free_handle dom_compact_or patch_apply merge_patch_apply patch_status
""".split()

HELPERS = r'''
  (fn status_fmt
    (params (s patch_status)) (ret string) (effects alloc)
    (return (match s
      (ok) "ok"
      (err_invalid_handle) "err_invalid_handle"
      (err_invalid_pointer) "err_invalid_pointer"
      (err_invalid_patch) "err_invalid_patch"
      (err_missing) "err_missing"
      (err_type_mismatch) "err_type_mismatch"
      (err_invalid_index) "err_invalid_index"
      (err_index_out_of_range) "err_index_out_of_range"
      (err_test_failed) "err_test_failed"
      (err_invalid_value) "err_invalid_value")))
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


def load_json_strict(text):
    def bad_const(tok):
        raise ValueError(tok)
    return json.loads(text, parse_constant=bad_const)


def json_equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return (set(a.keys()) == set(b.keys())
                and all(json_equal(a[k], b[k]) for k in a))
    return False


# ------------------------- Python references -------------------------

def ptr_tokens(ptr):
    """RFC 6901 pointer -> list of decoded tokens or None for invalid."""
    if "\x00" in ptr:
        return None
    if ptr == "":
        return []
    if not ptr.startswith("/"):
        return None
    out = []
    for raw in ptr.split("/")[1:]:
        s = []
        i = 0
        while i < len(raw):
            c = raw[i]
            if c == "~":
                if i + 1 >= len(raw) or raw[i + 1] not in "01":
                    return None
                s.append("~" if raw[i + 1] == "0" else "/")
                i += 2
            else:
                s.append(c)
                i += 1
        out.append("".join(s))
    return out


def parse_index(tok):
    if tok == "" or any(c < "0" or c > "9" for c in tok):
        return "err_invalid_index", None
    if len(tok) > 1 and tok[0] == "0":
        return "err_invalid_index", None
    v = int(tok)
    if v > 2**64 - 1:
        return "err_index_out_of_range", None
    return "ok", v


def ref_resolve_tokens(doc, tokens):
    cur = doc
    for tok in tokens:
        if isinstance(cur, dict):
            if tok not in cur:
                return "err_missing", None
            cur = cur[tok]
        elif isinstance(cur, list):
            if tok == "-":
                return "err_missing", None
            st, idx = parse_index(tok)
            if st != "ok":
                return st, None
            if idx >= len(cur):
                return "err_index_out_of_range", None
            cur = cur[idx]
        else:
            return "err_type_mismatch", None
    return "ok", cur


def ref_resolve(doc, ptr):
    toks = ptr_tokens(ptr)
    if toks is None:
        return "err_invalid_pointer", None
    return ref_resolve_tokens(doc, toks)


def ref_parent(doc, ptr):
    if "\x00" in ptr:
        return "err_invalid_pointer", None, None
    toks = ptr_tokens(ptr)
    if toks is None:
        return "err_invalid_pointer", None, None
    if len(toks) == 0:
        return "err_invalid_pointer", None, None
    st, par = ref_resolve_tokens(doc, toks[:-1])
    if st != "ok":
        return st, None, None
    if not isinstance(par, (dict, list)):
        return "err_type_mismatch", None, None
    return "ok", par, toks[-1]


def ref_add(doc, ptr, value):
    if ptr_tokens(ptr) is None:
        return "err_invalid_pointer"
    if ptr == "":
        return "err_invalid_pointer"
    st, par, tok = ref_parent(doc, ptr)
    if st != "ok":
        return st
    if isinstance(par, dict):
        par[tok] = copy.deepcopy(value)
        return "ok"
    if tok == "-":
        par.append(copy.deepcopy(value))
        return "ok"
    st2, idx = parse_index(tok)
    if st2 != "ok":
        return st2
    if idx > len(par):
        return "err_index_out_of_range"
    par.insert(idx, copy.deepcopy(value))
    return "ok"


def ref_replace(doc, ptr, value):
    if ptr_tokens(ptr) is None:
        return "err_invalid_pointer"
    if ptr == "":
        return "err_invalid_pointer"
    st, par, tok = ref_parent(doc, ptr)
    if st != "ok":
        return st
    if isinstance(par, dict):
        if tok not in par:
            return "err_missing"
        par[tok] = copy.deepcopy(value)
        return "ok"
    if tok == "-":
        return "err_missing"
    st2, idx = parse_index(tok)
    if st2 != "ok":
        return st2
    if idx >= len(par):
        return "err_index_out_of_range"
    par[idx] = copy.deepcopy(value)
    return "ok"


def ref_remove(doc, ptr):
    if ptr_tokens(ptr) is None:
        return "err_invalid_pointer"
    if ptr == "":
        return "err_invalid_value"
    st, par, tok = ref_parent(doc, ptr)
    if st != "ok":
        return st
    if isinstance(par, dict):
        if tok not in par:
            return "err_missing"
        del par[tok]
        return "ok"
    if tok == "-":
        return "err_missing"
    st2, idx = parse_index(tok)
    if st2 != "ok":
        return st2
    if idx >= len(par):
        return "err_index_out_of_range"
    del par[idx]
    return "ok"


def ref_get_value_for_add(doc, ptr):
    """Returns (status, value)."""
    toks = ptr_tokens(ptr)
    if toks is None:
        return "err_invalid_pointer", None
    st, val = ref_resolve_tokens(doc, toks)
    if st != "ok":
        return st, None
    return "ok", copy.deepcopy(val)


def ref_patch(target, patch):
    """Apply RFC 6902 with our strict error taxonomy; returns (status, doc)."""
    doc = copy.deepcopy(target)
    if not isinstance(patch, list):
        return "err_invalid_patch", doc
    for op_obj in patch:
        if not isinstance(op_obj, dict):
            return "err_invalid_patch", doc
        if "op" not in op_obj or not isinstance(op_obj["op"], str):
            return "err_invalid_patch", doc
        if "path" not in op_obj or not isinstance(op_obj["path"], str):
            return "err_invalid_patch", doc
        op = op_obj["op"]
        path = op_obj["path"]
        if op in ("add", "replace", "test"):
            if "value" not in op_obj:
                return "err_invalid_patch", doc
            val = op_obj["value"]
        if op == "add":
            if ptr_tokens(path) is None:
                return "err_invalid_pointer", doc
            if path == "":
                doc = copy.deepcopy(val)
                continue
            st, par, tok = ref_parent(doc, path)
            if st != "ok":
                return st, doc
            if isinstance(par, dict):
                par[tok] = copy.deepcopy(val)
            elif tok == "-":
                par.append(copy.deepcopy(val))
            else:
                st2, idx = parse_index(tok)
                if st2 != "ok":
                    return st2, doc
                if idx > len(par):
                    return "err_index_out_of_range", doc
                par.insert(idx, copy.deepcopy(val))
        elif op == "replace":
            if ptr_tokens(path) is None:
                return "err_invalid_pointer", doc
            if path == "":
                doc = copy.deepcopy(val)
                continue
            st, par, tok = ref_parent(doc, path)
            if st != "ok":
                return st, doc
            if isinstance(par, dict):
                if tok not in par:
                    return "err_missing", doc
                par[tok] = copy.deepcopy(val)
            elif tok == "-":
                return "err_missing", doc
            else:
                st2, idx = parse_index(tok)
                if st2 != "ok":
                    return st2, doc
                if idx >= len(par):
                    return "err_index_out_of_range", doc
                par[idx] = copy.deepcopy(val)
        elif op == "remove":
            if ptr_tokens(path) is None:
                return "err_invalid_pointer", doc
            if path == "":
                return "err_invalid_value", doc
            st, par, tok = ref_parent(doc, path)
            if st != "ok":
                return st, doc
            if isinstance(par, dict):
                if tok not in par:
                    return "err_missing", doc
                del par[tok]
            elif tok == "-":
                return "err_missing", doc
            else:
                st2, idx = parse_index(tok)
                if st2 != "ok":
                    return st2, doc
                if idx >= len(par):
                    return "err_index_out_of_range", doc
                del par[idx]
        elif op == "test":
            st, got = ref_resolve(doc, path)
            if st != "ok":
                return st, doc
            if not json_equal(got, val):
                return "err_test_failed", doc
        elif op in ("move", "copy"):
            if "from" not in op_obj or not isinstance(op_obj["from"], str):
                return "err_invalid_patch", doc
            frm = op_obj["from"]
            if ptr_tokens(frm) is None:
                return "err_invalid_pointer", doc
            if ptr_tokens(path) is None:
                return "err_invalid_pointer", doc
            st, val = ref_get_value_for_add(doc, frm)
            if st != "ok":
                return st, doc
            if op == "copy":
                if path == "":
                    doc = copy.deepcopy(val)
                else:
                    st = ref_add(doc, path, val)
                    if st != "ok":
                        return st, doc
            else:
                if frm == path:
                    continue
                if frm == "" and path != "":
                    return "err_invalid_patch", doc
                if frm != "" and path.startswith(frm + "/"):
                    return "err_invalid_patch", doc
                st = ref_remove(doc, frm)
                if st != "ok":
                    return st, doc
                if path == "":
                    doc = copy.deepcopy(val)
                else:
                    st = ref_add(doc, path, val)
                    if st != "ok":
                        return st, doc
        else:
            return "err_invalid_patch", doc
    return "ok", doc


def ref_merge(target, patch):
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    t = target if isinstance(target, dict) else {}
    out = {}
    for k, v in t.items():
        if k in patch:
            pv = patch[k]
            if pv is None:
                continue
            if isinstance(pv, dict):
                out[k] = ref_merge(v, pv)
            else:
                out[k] = copy.deepcopy(pv)
        else:
            out[k] = copy.deepcopy(v)
    for k, pv in patch.items():
        if k in t:
            continue
        if pv is None:
            continue
        if isinstance(pv, dict):
            out[k] = ref_merge(None, pv)
        else:
            out[k] = copy.deepcopy(pv)
    return out


# ------------------------- AnLang program synthesis -------------------------

def render_cases_program(name, cases, fnames):
    names = " ".join(JSON_NAMES)
    lines = [
        f'(anl 1 (module {name})',
        f'  (import "{ROOT}/lib/std/json.anl" (only {names}))',
        f'  (import "{ROOT}/lib/std/codec.anl" (only hex_encode))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
        HELPERS,
    ]
    for fname, code in zip(fnames, cases):
        lines.append(f'  (fn {fname} (params) (ret unit) (effects io alloc)')
        lines.extend(code)
        lines.append('    (return (const unit)))')
    lines.append('  (fn main (params) (ret u32) (effects io alloc)')
    for fname in fnames:
        lines.append(f'    (call {fname})')
    lines.append('    (return (const u32 0))))')
    return "\n".join(lines) + "\n"


def split_lines(stdout, strip_return):
    text = stdout.decode("utf-8", "replace")
    lines = text.splitlines()
    if strip_return and lines and lines[-1] == "0":
        lines = lines[:-1]
    return lines


def match_expected(actual, expected, label="case"):
    if len(actual) != len(expected):
        print("line count", len(actual), "expected", len(expected))
        for i in range(min(len(actual), len(expected), 10)):
            print(i, repr(actual[i]), "expected", repr(expected[i]))
        raise SystemExit(f"{label}: output line count mismatch")
    for i, (a, e) in enumerate(zip(actual, expected)):
        if isinstance(e, tuple):
            kind = e[0]
            if kind == "jsonhex":
                try:
                    raw = bytes.fromhex(a)
                    got = load_json_strict(raw.decode("utf-8"))
                except Exception as exc:
                    raise SystemExit(f"{label} line {i}: invalid JSON output {a!r}: {exc}")
                if not json_equal(got, e[1]):
                    raise SystemExit(
                        f"{label} line {i}: JSON mismatch\n got={got!r}\n want={e[1]!r}")
            elif kind == "rawhex":
                try:
                    raw = bytes.fromhex(a)
                except Exception as exc:
                    raise SystemExit(f"{label} line {i}: bad hex {a!r}: {exc}")
                if raw != e[1]:
                    raise SystemExit(
                        f"{label} line {i}: raw JSON mismatch len={len(raw)} want={len(e[1])}")
            elif kind == "fixed":
                if a != e[1]:
                    raise SystemExit(
                        f"{label} line {i}: {a!r} != {e[1]!r}")
            else:
                raise SystemExit(f"unknown expected kind {e!r}")
        elif a != e:
            raise SystemExit(f"{label} line {i}: {a!r} != {e!r}")


def run_source(name, src, expected, asan=True, interp=True):
    srcp = TMP / (name + ".anl")
    srcp.write_text(src, encoding="utf-8")
    exe = TMP / name
    rb = subprocess.run([str(ANLANG), "build", str(srcp), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print((rb.stdout + rb.stderr).decode("utf-8", "replace")[:5000])
        raise SystemExit(f"native build failed for {name}")
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, timeout=600)
    if rn.returncode != 0:
        print(rn.stderr.decode("utf-8", "replace")[:3000])
        raise SystemExit(f"native run failed for {name}")
    native_lines = split_lines(rn.stdout, False)
    if expected is not None:
        match_expected(native_lines, expected, name)
    if interp:
        ri = subprocess.run([str(ANLANG), "run", str(srcp)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
        if ri.returncode != 0:
            print(ri.stderr.decode("utf-8", "replace")[:3000])
            raise SystemExit(f"interpreter run failed for {name}")
        interp_lines = split_lines(ri.stdout, True)
        if interp_lines != native_lines:
            print("interp head", interp_lines[:10])
            print("native head", native_lines[:10])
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
                                stderr=subprocess.PIPE, env=env, timeout=600)
            err = ra.stderr.decode("utf-8", "replace")
            if (ra.returncode != 0 or ra.stdout != rn.stdout
                    or "LeakSanitizer" in err or "AddressSanitizer" in err):
                print(err[:4000])
                raise SystemExit(f"ASan/LSan failed for {name}")
    return native_lines


def jhex(obj):
    return ("jsonhex", obj)


def json_text(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def patch_case(target_text, patch_text, expected_status=None, expected_doc=None,
               method="patch"):
    """Build one case's AnLang lines and expected output specs."""
    try:
        target = load_json_strict(target_text)
    except Exception as exc:
        raise AssertionError(f"bad target fixture {target_text!r}: {exc}")
    original = copy.deepcopy(target)
    if method == "patch":
        try:
            patch = load_json_strict(patch_text)
        except Exception:
            status = "err_invalid_patch"
            result = original
        else:
            status, result = ref_patch(target, patch)
        if status != "ok":
            result = original
        if expected_status is not None:
            assert status == expected_status, (target_text, patch_text, status, expected_status)
        if expected_doc is not None:
            assert json_equal(result, expected_doc), (target_text, patch_text, result, expected_doc)
        patch_fn = "patch_apply"
    else:
        try:
            patch = load_json_strict(patch_text)
        except Exception:
            status = "err_invalid_patch"
            result = original
        else:
            status = "ok"
            result = ref_merge(target, patch)
        if status != "ok":
            result = original
        if expected_status is not None:
            assert status == expected_status, (target_text, patch_text, status, expected_status)
        if expected_doc is not None:
            assert json_equal(result, expected_doc), (target_text, patch_text, result, expected_doc)
        patch_fn = "merge_patch_apply"
    code = [
        f'    (let d (call parse_result {anl_lit(target_text)}))',
        '    (match d',
        '      (ok h) (do',
        f'        (let st (call {patch_fn} h {anl_lit(patch_text)}))',
        '        (call println_string (call status_fmt st))',
        '        (call println_string (call hex_encode (call dom_compact_or h "FB")))',
        '        (call free_handle h)',
        '        (const unit))',
        '      (err o) (do (drop o)',
        '        (call println_string "TARGET_PARSE_FAIL")',
        '        (call println_string "")',
        '        (const unit)))',
    ]
    return code, [status, jhex(result)]


def build_vector_cases():
    cases = []

    def add(target, patch, **kw):
        cases.append(patch_case(target, patch, **kw))

    # RFC 6902 Appendix A examples and basic add/remove/replace.
    add('{"foo":"bar"}', '[{"op":"add","path":"/baz","value":"qux"}]',
        expected_doc={"foo": "bar", "baz": "qux"})
    add('{"foo":["bar","baz"]}', '[{"op":"add","path":"/foo/1","value":"qux"}]',
        expected_doc={"foo": ["bar", "qux", "baz"]})
    add('{"foo":["bar","baz"]}', '[{"op":"add","path":"/foo/-","value":"qux"}]',
        expected_doc={"foo": ["bar", "baz", "qux"]})
    add('{"foo":"bar"}', '[{"op":"add","path":"/baz","value":"qux"},{"op":"add","path":"/baz","value":"quux"}]',
        expected_doc={"foo": "bar", "baz": "quux"})
    add('{"baz":"qux","foo":"bar"}', '[{"op":"remove","path":"/baz"}]',
        expected_doc={"foo": "bar"})
    add('{"foo":["bar","qux","baz"]}', '[{"op":"remove","path":"/foo/1"}]',
        expected_doc={"foo": ["bar", "baz"]})
    add('{"file":"foo.txt"}', '[{"op":"add","path":"/file","value":"bar.txt"}]',
        expected_doc={"file": "bar.txt"})
    add('{"file":"foo.txt"}', '[{"op":"remove","path":"/file"}]',
        expected_doc={})
    add('{"foo":"bar"}', '[{"op":"add","path":"/","value":1}]',
        expected_doc={"foo": "bar", "": 1})
    add('{"":1}', '[{"op":"replace","path":"/","value":2}]',
        expected_doc={"": 2})
    add('{"a":[1,2,3]}', '[{"op":"add","path":"/a/0","value":0}]',
        expected_doc={"a": [0, 1, 2, 3]})
    add('{"a":[1,2,3]}', '[{"op":"add","path":"/a/3","value":4}]',
        expected_doc={"a": [1, 2, 3, 4]})
    add('{"a":[1,2,3]}', '[{"op":"remove","path":"/a/0"}]',
        expected_doc={"a": [2, 3]})
    add('{"a":[1,2,3]}', '[{"op":"remove","path":"/a/2"}]',
        expected_doc={"a": [1, 2]})

    # root add/replace, values of every JSON type.
    add('{"a":1}', '[{"op":"add","path":"","value":[1,{"b":true},null,1.5,"x"]}]',
        expected_doc=[1, {"b": True}, None, 1.5, "x"])
    add('{"a":1}', '[{"op":"replace","path":"","value":null}]',
        expected_doc=None)
    add('[1,2]', '[{"op":"replace","path":"","value":{"k":"v"}}]',
        expected_doc={"k": "v"})
    add('{"a":1}', '[{"op":"replace","path":"/a","value":{"x":[1,2,{"y":-3}]}}]',
        expected_doc={"a": {"x": [1, 2, {"y": -3}]}})
    add('{}', '[{"op":"add","path":"/n","value":null},{"op":"add","path":"/b","value":false},'
               '{"op":"add","path":"/t","value":true},{"op":"add","path":"/i","value":-5},'
               '{"op":"add","path":"/u","value":18446744073709551615},'
               '{"op":"add","path":"/r","value":1.25e2},{"op":"add","path":"/s","value":"a\\"b\\\\c\\n\\u00e9"}]',
        expected_doc={"n": None, "b": False, "t": True, "i": -5,
                      "u": 18446744073709551615, "r": 125.0,
                      "s": 'a"b\\c\né'})

    # escaped keys and unicode.
    add('{"a/b":1,"m~n":2,"":3,"é😀":4}',
        '[{"op":"add","path":"/a~1b","value":10},{"op":"replace","path":"/m~0n","value":20},'
        '{"op":"replace","path":"/","value":30},{"op":"add","path":"/é😀","value":40},'
        '{"op":"add","path":"/x~01y","value":50}]',
        expected_doc={"a/b": 10, "m~n": 20, "": 30, "é😀": 40, "x~1y": 50})
    add('{"a/b":[1,2]}', '[{"op":"test","path":"/a~1b/1","value":2},'
                         '{"op":"remove","path":"/a~1b/0"}]',
        expected_doc={"a/b": [2]})

    # move / copy semantics.
    add('{"foo":"bar","baz":"qux"}', '[{"op":"move","from":"/foo","path":"/qux"}]',
        expected_doc={"baz": "qux", "qux": "bar"})
    add('{"foo":["bar","qux","baz"]}', '[{"op":"move","from":"/foo/1","path":"/foo/2"}]',
        expected_doc={"foo": ["bar", "baz", "qux"]})
    add('{"foo":["bar","qux","baz"]}', '[{"op":"move","from":"/foo/2","path":"/foo/0"}]',
        expected_doc={"foo": ["baz", "bar", "qux"]})
    add('{"foo":["bar","qux"]}', '[{"op":"move","from":"/foo/0","path":"/foo/-"}]',
        expected_doc={"foo": ["qux", "bar"]})
    add('{"foo":"bar","baz":"qux"}', '[{"op":"copy","from":"/foo","path":"/baz"}]',
        expected_doc={"foo": "bar", "baz": "bar"})
    add('{"a":{"b":[1,2]}}', '[{"op":"copy","from":"/a","path":"/c"},'
                              '{"op":"add","path":"/c/b/-","value":3}]',
        expected_doc={"a": {"b": [1, 2]}, "c": {"b": [1, 2, 3]}})
    add('{"a":1}', '[{"op":"copy","from":"","path":"/self"}]',
        expected_doc={"a": 1, "self": {"a": 1}})
    add('{"a":{"b":1}}', '[{"op":"move","from":"/a","path":"/a/c"}]',
        expected_status="err_invalid_patch")
    add('{"a":{"b":1}}', '[{"op":"move","from":"","path":"/x"}]',
        expected_status="err_invalid_patch")
    add('{"a":1}', '[{"op":"move","from":"","path":""}]',
        expected_doc={"a": 1})
    add('{"a":1}', '[{"op":"move","from":"/a","path":"/a"}]',
        expected_doc={"a": 1})
    add('{"a":1}', '[{"op":"move","from":"/missing","path":"/missing"}]',
        expected_status="err_missing")
    add('{"a":[1,2]}', '[{"op":"copy","from":"/a/0","path":"/a/-"}]',
        expected_doc={"a": [1, 2, 1]})
    add('{"a":1,"b":{"c":2}}', '[{"op":"move","from":"/b/c","path":"/a"}]',
        expected_doc={"a": 2, "b": {}})

    # test numeric/object/array equality and failure.
    add('{"a":1,"o":{"x":1,"y":[true,null]},"s":"é"}',
        '[{"op":"test","path":"/a","value":1.0},'
        '{"op":"test","path":"/a","value":1e0},'
        '{"op":"test","path":"/o","value":{"y":[true,null],"x":1}},'
        '{"op":"test","path":"/s","value":"\\u00e9"},'
        '{"op":"test","path":"/o/y","value":[true,null]}]',
        expected_doc={"a": 1, "o": {"x": 1, "y": [True, None]}, "s": "é"})
    add('{"a":1}', '[{"op":"test","path":"/a","value":2}]',
        expected_status="err_test_failed")
    add('{"a":1}', '[{"op":"test","path":"/a","value":true}]',
        expected_status="err_test_failed")
    add('{"a":1}', '[{"op":"test","path":"/a","value":1},{"op":"add","path":"/b","value":2},'
                   '{"op":"test","path":"/b","value":3}]',
        expected_status="err_test_failed", expected_doc={"a": 1})
    add('{"a":1}', '[{"op":"add","path":"/b","value":2},{"op":"remove","path":"/nope"}]',
        expected_status="err_missing", expected_doc={"a": 1})
    add('{"a":1}', '[{"op":"add","path":"/b","value":2},{"op":"test","path":"/a","value":2}]',
        expected_status="err_test_failed", expected_doc={"a": 1})
    add('{"a":1}', '[]', expected_doc={"a": 1})
    add('{"a":1}', '[{"op":"add","path":"/b","value":2,"extra":true}]',
        expected_doc={"a": 1, "b": 2})

    # Merge Patch RFC 7396 Appendix A cases.
    def m(target, patch, **kw):
        cases.append(patch_case(target, patch, method="merge", **kw))

    m('{"a":"b"}', '{"a":"c"}', expected_doc={"a": "c"})
    m('{"a":"b"}', '{"b":"c"}', expected_doc={"a": "b", "b": "c"})
    m('{"a":"b"}', '{"a":null}', expected_doc={})
    m('{"a":"b","b":"c"}', '{"a":null}', expected_doc={"b": "c"})
    m('{"a":["b"]}', '{"a":"c"}', expected_doc={"a": "c"})
    m('{"a":"c"}', '{"a":["b"]}', expected_doc={"a": ["b"]})
    m('{"a":{"b":"c"}}', '{"a":{"b":"d","c":null}}', expected_doc={"a": {"b": "d"}})
    m('{"a":[{"b":"c"}]}', '{"a":[1]}', expected_doc={"a": [1]})
    m('["a","b"]', '["c","d"]', expected_doc=["c", "d"])
    m('{"a":"b"}', '["c"]', expected_doc=["c"])
    m('{"a":"foo"}', 'null', expected_doc=None)
    m('{"a":"foo"}', '"bar"', expected_doc="bar")
    m('{"e":null}', '{"a":1}', expected_doc={"e": None, "a": 1})
    m('[1,2]', '{"a":"b","c":null}', expected_doc={"a": "b"})
    m('{}', '{"a":{"bb":{"ccc":null}}}', expected_doc={"a": {"bb": {}}})
    m('{"a":{"b":1,"c":2},"d":3}', '{"a":{"b":null,"x":[1,2]},"d":4}',
      expected_doc={"a": {"c": 2, "x": [1, 2]}, "d": 4})
    m('{"a":1,"b":2}', '{"b":null,"c":{"d":null}}',
      expected_doc={"a": 1, "c": {}})
    m('{"a":1}', '{}', expected_doc={"a": 1})
    m('{"a":1}', '{"a":{"b":null}}', expected_doc={"a": {}})
    m('123', '{"a":1}', expected_doc={"a": 1})
    m('{"a":1}', '{"a":null}', expected_doc={})

    # Explicit error taxonomy vectors.
    add('{"a":1}', 'not json', expected_status="err_invalid_patch")
    add('{"a":1}', '{}', expected_status="err_invalid_patch")
    add('{"a":1}', '[1]', expected_status="err_invalid_patch")
    add('{"a":1}', '[{"op":"bogus","path":"/a"}]', expected_status="err_invalid_patch")
    add('{"a":1}', '[{"op":"add","path":"/b"}]', expected_status="err_invalid_patch")
    add('{"a":1}', '[{"op":"add","value":1}]', expected_status="err_invalid_patch")
    add('{"a":1}', '[{"op":1,"path":"/a","value":1}]', expected_status="err_invalid_patch")
    add('{"a":1}', '[{"op":"add","path":1,"value":1}]', expected_status="err_invalid_patch")
    add('{"a":1}', '[{"op":"test","path":"/a"}]', expected_status="err_invalid_patch")
    add('{"a":1}', '[{"op":"move","path":"/a"}]', expected_status="err_invalid_patch")
    add('{"a":1}', '[{"op":"copy","from":1,"path":"/b"}]', expected_status="err_invalid_patch")
    add('{"a":1}', '[{"op":"add","path":"bad","value":1}]', expected_status="err_invalid_pointer")
    add('{"a":1}', '[{"op":"add","path":"/a~2b","value":1}]', expected_status="err_invalid_pointer")
    add('{"a":1}', '[{"op":"add","path":"/a~","value":1}]', expected_status="err_invalid_pointer")
    add('{"a":1}', '[{"op":"add","path":"/a\\u0000b","value":1}]', expected_status="err_invalid_pointer")
    add('{"a":1}', '[{"op":"copy","from":"bad","path":"/b"}]', expected_status="err_invalid_pointer")
    add('{"a":1}', '[{"op":"move","from":"/a~2","path":"/b"}]', expected_status="err_invalid_pointer")
    add('{"a":1}', '[{"op":"replace","path":"","value":2}]', expected_doc=2)
    add('{"a":1}', '[{"op":"remove","path":""}]', expected_status="err_invalid_value")
    add('{"a":1}', '[{"op":"remove","path":"/missing"}]', expected_status="err_missing")
    add('{"a":1}', '[{"op":"replace","path":"/missing","value":2}]', expected_status="err_missing")
    add('{"a":1}', '[{"op":"test","path":"/missing","value":1}]', expected_status="err_missing")
    add('{"a":1}', '[{"op":"add","path":"/a/b","value":1}]', expected_status="err_type_mismatch")
    add('{"a":1}', '[{"op":"remove","path":"/a/b"}]', expected_status="err_type_mismatch")
    add('{"a":1}', '[{"op":"test","path":"/a/b","value":1}]', expected_status="err_type_mismatch")
    add('{"a":1}', '[{"op":"add","path":"/a/b/c","value":1}]', expected_status="err_type_mismatch")
    add('{"a":[1,2]}', '[{"op":"add","path":"/a/x","value":3}]', expected_status="err_invalid_index")
    add('{"a":[1,2]}', '[{"op":"add","path":"/a/","value":3}]', expected_status="err_invalid_index")
    add('{"a":[1,2]}', '[{"op":"add","path":"/a/01","value":3}]', expected_status="err_invalid_index")
    add('{"a":[1,2]}', '[{"op":"remove","path":"/a/01"}]', expected_status="err_invalid_index")
    add('{"a":[1,2]}', '[{"op":"replace","path":"/a/01","value":3}]', expected_status="err_invalid_index")
    add('{"a":[1,2]}', '[{"op":"test","path":"/a/x","value":1}]', expected_status="err_invalid_index")
    add('{"a":[1,2]}', '[{"op":"add","path":"/a/3","value":3}]', expected_status="err_index_out_of_range")
    add('{"a":[1,2]}', '[{"op":"remove","path":"/a/2"}]', expected_status="err_index_out_of_range")
    add('{"a":[1,2]}', '[{"op":"replace","path":"/a/2","value":3}]', expected_status="err_index_out_of_range")
    add('{"a":[1,2]}', '[{"op":"test","path":"/a/2","value":1}]', expected_status="err_index_out_of_range")
    add('{"a":[1,2]}', '[{"op":"add","path":"/a/99999999999999999999999999","value":1}]',
        expected_status="err_index_out_of_range")
    add('{"a":[1,2]}', '[{"op":"add","path":"/a/-","value":3},{"op":"remove","path":"/a/-"}]',
        expected_status="err_missing", expected_doc={"a": [1, 2]})
    add('{"a":[1,2]}', '[{"op":"replace","path":"/a/-","value":3}]',
        expected_status="err_missing")
    add('{"a":[1,2]}', '[{"op":"add","path":"/a/-","value":3},{"op":"test","path":"/a","value":[1,2,3]}]',
        expected_doc={"a": [1, 2, 3]})

    # Merge invalid JSON and nested nulls / arrays.
    m('{"a":1}', '{', expected_status="err_invalid_patch")
    m('{"a":1}', '{"a":', expected_status="err_invalid_patch")
    m('{"a":1}', 'nul', expected_status="err_invalid_patch")
    m('{"a":1}', '{"a":NaN}', expected_status="err_invalid_patch")
    m('{"a":1,"b":[1,2]}', '{"a":null,"b":{"x":1}}',
      expected_doc={"b": {"x": 1}})
    m('{"a":1,"b":[1,2]}', '{"a":2,"b":[3]}',
      expected_doc={"a": 2, "b": [3]})

    # Seeded differential random patches and merge patches.
    rng = random.Random(20261222)

    def gen_doc(depth=0):
        if depth > 2 or rng.random() < 0.35:
            k = rng.randrange(6)
            if k == 0:
                return rng.randrange(-1000, 1000)
            if k == 1:
                return round(rng.uniform(-50, 50), 3) or 1.25
            if k == 2:
                return rng.choice([True, False])
            if k == 3:
                return None
            if k == 4:
                return "".join(rng.choice("abXY01 _-/~é") for _ in range(rng.randrange(0, 8)))
            return rng.randrange(0, 2**60)
        if rng.random() < 0.5:
            return [gen_doc(depth + 1) for _ in range(rng.randrange(0, 4))]
        d = {}
        for _ in range(rng.randrange(0, 4)):
            key = "".join(rng.choice("abXY01 _-/~é") for _ in range(rng.randrange(0, 5)))
            d[key] = gen_doc(depth + 1)
        return d

    def gen_value(depth=0):
        if depth > 2 or rng.random() < 0.5:
            k = rng.randrange(5)
            if k == 0:
                return rng.randrange(-100, 100)
            if k == 1:
                return rng.choice([True, False])
            if k == 2:
                return None
            if k == 3:
                return rng.choice(["", "x", "a/b", "é"])
            return round(rng.uniform(-5, 5), 2)
        if rng.random() < 0.5:
            return [gen_value(depth + 1) for _ in range(rng.randrange(0, 3))]
        return {rng.choice(["a", "b", "c", "a/b", ""]): gen_value(depth + 1)
                for _ in range(rng.randrange(0, 3))}

    def esc_tok(t):
        return t.replace("~", "~0").replace("/", "~1")

    def sample_paths(doc, rng):
        out = [""]
        def walk(node, toks):
            if len(toks) > 4:
                return
            if isinstance(node, dict):
                for k in list(node.keys()):
                    nt = toks + [esc_tok(k)]
                    out.append("/" + "/".join(nt))
                    walk(node[k], nt)
            elif isinstance(node, list):
                for i in range(len(node)):
                    nt = toks + [str(i)]
                    out.append("/" + "/".join(nt))
                    walk(node[i], nt)
        walk(doc, [])
        out += ["/", "/missing", "/-", "/0", "/a~1b", "/x~/"]
        return out

    for _ in range(45):
        doc = gen_doc()
        target_text = json_text(doc)
        paths = sample_paths(doc, rng)
        ops = []
        for _ in range(rng.randrange(1, 4)):
            kind = rng.choice(["add", "remove", "replace", "test", "move", "copy"])
            p = rng.choice(paths)
            if kind == "add":
                ops.append({"op": "add", "path": p, "value": gen_value()})
            elif kind == "replace":
                ops.append({"op": "replace", "path": p, "value": gen_value()})
            elif kind == "remove":
                ops.append({"op": "remove", "path": p})
            elif kind == "test":
                if rng.random() < 0.5 and p != "":
                    st, got = ref_resolve(doc, p)
                    val = copy.deepcopy(got) if st == "ok" else gen_value()
                else:
                    val = gen_value()
                ops.append({"op": "test", "path": p, "value": val})
            else:
                frm = rng.choice(paths)
                ops.append({"op": kind, "from": frm, "path": p})
        cases.append(patch_case(target_text, json.dumps(ops, separators=(",", ":"))))

    for _ in range(25):
        doc = gen_doc()
        patch = gen_value()
        cases.append(patch_case(json_text(doc), json_text(patch), method="merge"))

    return cases


def build_deep_large_cases():
    cases = []
    # Deep nested arrays: replace deepest scalar via long pointer.
    depth = 400
    target = "[" * depth + "0" + "]" * depth
    path = "/0" * depth
    patch = json.dumps([{"op": "replace", "path": path, "value": 1}],
                       separators=(",", ":"))
    expected_compact = ("[" * depth + "1" + "]" * depth).encode("utf-8")
    code = [
        f'    (let d (call parse_result {anl_lit(target)}))',
        '    (match d',
        '      (ok h) (do',
        f'        (let st (call patch_apply h {anl_lit(patch)}))',
        '        (call println_string (call status_fmt st))',
        '        (call println_string (call hex_encode (call dom_compact_or h "FB")))',
        '        (call free_handle h)',
        '        (const unit))',
        '      (err o) (do (drop o) (call println_string "TARGET_PARSE_FAIL")'
        '        (call println_string "") (const unit)))',
    ]
    cases.append((code, ["ok", ("rawhex", expected_compact)]))

    # Deep nested arrays test + merge patch over deep nested object.
    depth2 = 300
    def nest_obj(depth, leaf):
        o = {"leaf": leaf}
        for _ in range(depth):
            o = {"a": o}
        return o
    t_obj = nest_obj(depth2, 1)
    p_obj = {"a": nest_obj(depth2 - 1, 2)} if depth2 > 0 else {"leaf": 2}
    expected_obj = nest_obj(depth2, 2)
    cases.append(patch_case(json_text(t_obj), json_text(p_obj), method="merge",
                            expected_status="ok", expected_doc=expected_obj))

    # Large array 600 elements with insert/remove/move operations.
    big = list(range(600))
    ops = [
        {"op": "add", "path": "/250", "value": "mid"},
        {"op": "remove", "path": "/0"},
        {"op": "move", "from": "/10", "path": "/500"},
        {"op": "replace", "path": "/-", "value": 99},
        {"op": "copy", "from": "/100", "path": "/0"},
        {"op": "test", "path": "/250", "value": "mid"},
    ]
    cases.append(patch_case(json_text(big), json_text(ops)))
    return cases


def build_lifecycle_case():
    """Return (code_lines, expected_lines) for a handle-lifecycle/forged-handle case."""
    code = [
        '    (let d (call parse_result "{\\"a\\":1,\\"arr\\":[10,20]}"))',
        '    (match d',
        '      (ok h) (do',
        '        (call println_string (call status_fmt (call patch_apply h "[{\\"op\\":\\"add\\",\\"path\\":\\"/b\\",\\"value\\":2}]")))',
        '        (call println_string (call hex_encode (call dom_compact_or h "FB")))',
        '        (call println_string (call status_fmt (call patch_apply h "[{\\"op\\":\\"test\\",\\"path\\":\\"/a\\",\\"value\\":99}]")))',
        '        (call println_string (call hex_encode (call dom_compact_or h "FB")))',
        '        (call println_string (call status_fmt (call merge_patch_apply h "{\\"a\\":null,\\"c\\":{\\"d\\":3}}")))',
        '        (call println_string (call hex_encode (call dom_compact_or h "FB")))',
        '        (call println_string (call status_fmt (call patch_apply h "[{\\"op\\":\\"replace\\",\\"path\\":\\"/missing\\",\\"value\\":1}]")))',
        '        (call println_string (call hex_encode (call dom_compact_or h "FB")))',
        '        (call println_string (call status_fmt (call patch_apply h "[]")))',
        '        (call println_string (call hex_encode (call dom_compact_or h "FB")))',
        '        (call free_handle h)',
        '        (let fh (vec.new_u32 (const u64 16)))',
        '        (let ffill (vec.fill_u32 fh (const u64 0) (const u32 0) (const u64 16)))',
        '        (drop ffill)',
        '        (call println_string (call status_fmt (call patch_apply fh "[]")))',
        '        (call println_string (call hex_encode (call dom_compact_or fh "FB")))',
        '        (call println_string (call status_fmt (call merge_patch_apply fh "{}")))',
        '        (call println_string (call hex_encode (call dom_compact_or fh "FB")))',
        '        (call free_handle fh)',
        '        (vec.free_u32 fh)',
        '        (call println_string (call status_fmt (call patch_apply (const i64 0) "[]")))',
        '        (call println_string (call hex_encode (call dom_compact_or (const i64 0) "FB")))',
        '        (call println_string (call status_fmt (call merge_patch_apply (const i64 4096) "{}")))',
        '        (call println_string (call hex_encode (call dom_compact_or (const i64 4096) "FB")))',
        '        (call println_string (call status_fmt (call patch_apply (const i64 -1) "[]")))',
        '        (call println_string (call hex_encode (call dom_compact_or (const i64 -1) "FB")))',
        '        (const unit))',
        '      (err o) (do (drop o) (call println_string "PARSE_FAIL") (const unit)))',
        '    (let d2 (call parse_result "{\\"x\\":[1,2,3]}"))',
        '    (match d2',
        '      (ok h2) (do',
        '        (call println_string (call status_fmt (call patch_apply h2',
        '          "[{\\"op\\":\\"move\\",\\"from\\":\\"/x/0\\",\\"path\\":\\"/x/2\\"}]")))',
        '        (call println_string (call hex_encode (call dom_compact_or h2 "FB")))',
        '        (call free_handle h2)',
        '        (const unit))',
        '      (err o2) (do (drop o2) (const unit)))',
    ]
    expected = []

    def add_case(st, obj):
        expected.append(st)
        if obj == "__FB__":
            expected.append(("fixed", "4642"))
        else:
            expected.append(("jsonhex", obj))

    add_case("ok", {"a": 1, "arr": [10, 20], "b": 2})
    add_case("err_test_failed", {"a": 1, "arr": [10, 20], "b": 2})
    add_case("ok", {"arr": [10, 20], "b": 2, "c": {"d": 3}})
    add_case("err_missing", {"arr": [10, 20], "b": 2, "c": {"d": 3}})
    add_case("ok", {"arr": [10, 20], "b": 2, "c": {"d": 3}})
    for _ in range(5):
        add_case("err_invalid_handle", "__FB__")
    expected.append("ok")
    expected.append(("jsonhex", {"x": [2, 3, 1]}))
    return code, expected


def main():
    try:
        cases = build_vector_cases()
        lcode, lexp = build_lifecycle_case()
        cases.append((lcode, lexp))
        all_fnames = [f"case_{i}" for i in range(len(cases))]
        src = render_cases_program("jsonpatchvectors", [c for c, _ in cases], all_fnames)
        # Interpreter chunking.
        all_expected = [e for _, ex in cases for e in ex]
        srcp = TMP / "jsonpatchvectors.anl"
        srcp.write_text(src, encoding="utf-8")
        exe = TMP / "jsonpatchvectors"
        rb = subprocess.run([str(ANLANG), "build", str(srcp), "-o", str(exe)],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode != 0:
            print((rb.stdout + rb.stderr).decode("utf-8", "replace")[:5000])
            raise SystemExit("vector native build failed")
        rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=600)
        if rn.returncode != 0:
            print(rn.stderr.decode("utf-8", "replace")[:3000])
            raise SystemExit("vector native run failed")
        native_lines = split_lines(rn.stdout, False)
        match_expected(native_lines, all_expected, "vectors")
        # Interpreter in chunks.
        interp_lines = []
        idx = 0
        ci = 0
        while idx < len(cases):
            chunk_idx = []
            cur_lines = 0
            while idx < len(cases) and len(chunk_idx) < 35 and cur_lines < 120:
                chunk_idx.append(idx)
                cur_lines += len(cases[idx][1])
                idx += 1
            cname = f"jsonpatchvec_i{ci}"
            ci += 1
            c_cases = [cases[i][0] for i in chunk_idx]
            c_fnames = [f"case_{j}" for j in range(len(c_cases))]
            csrc = render_cases_program(cname, c_cases, c_fnames)
            cpath = TMP / (cname + ".anl")
            cpath.write_text(csrc, encoding="utf-8")
            ri = subprocess.run([str(ANLANG), "run", str(cpath)], cwd=str(ROOT),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
            if ri.returncode != 0:
                print(ri.stderr.decode("utf-8", "replace")[:3000])
                raise SystemExit(f"interpreter run failed for {cname}")
            lines = split_lines(ri.stdout, True)
            chunk_expected = [e for i in chunk_idx for e in cases[i][1]]
            match_expected(lines, chunk_expected, cname)
            interp_lines.extend(lines)
        if interp_lines != native_lines:
            raise SystemExit("interpreter/native mismatch for vectors")

        libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                    "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                        if Path(p).exists()), None)
        if libasan:
            env = dict(os.environ)
            env["LD_PRELOAD"] = libasan
            env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
            ra = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env, timeout=600)
            err = ra.stderr.decode("utf-8", "replace")
            if (ra.returncode != 0 or ra.stdout != rn.stdout
                    or "LeakSanitizer" in err or "AddressSanitizer" in err):
                print(err[:4000])
                raise SystemExit("vectors ASan/LSan failed")

        # Deep / large vectors.
        deep_cases = build_deep_large_cases()
        d_fnames = [f"deep_{i}" for i in range(len(deep_cases))]
        dsrc = render_cases_program("jsonpatchdeep", [c for c, _ in deep_cases], d_fnames)
        deep_expected = [e for _, ex in deep_cases for e in ex]
        run_source("jsonpatchdeep", dsrc, deep_expected, asan=True, interp=False)

        print(f"json patch smoke ok: {len(cases)} vectors + deep/large + lifecycle")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
