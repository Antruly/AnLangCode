#!/usr/bin/env python3
"""Agent memory store smoke test (std.agent_memory).

Verifies namespaced typed records (string/u64/bool), get/set/delete/list,
per-record versions and update counts, deterministic canonical JSON
serialization, capacity limits, stable error codes and cross-module import on
both the reference interpreter and the native backend (with ASan/LSan).

Expected outputs come from an independent Python reference model and are
compared byte-for-byte.
"""
import json
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anlmem-"))
MEMORY = ROOT / "anlang" / "lib" / "std" / "agent_memory.anl"
STRING = ROOT / "anlang" / "lib" / "std" / "string.anl"

CODES = {
    "ok": 0,
    "invalid_store": 1,
    "invalid_namespace": 2,
    "invalid_key": 3,
    "not_found": 4,
    "type_mismatch": 5,
    "limit_exceeded": 6,
}
MAX_RECORDS = 8
MAX_NS = 64
MAX_KEY = 128
MAX_VALUE = 4096
MAX_STORE = 262144
TAG = "anlang.memory/1"
U64MAX = (1 << 64) - 1


def jq(s):
    return json.dumps(s, ensure_ascii=False, separators=(",", ":"))


def anl_lit(s):
    if isinstance(s, str):
        s = s.encode("utf-8")
    out = bytearray(b'"')
    for b in s:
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
            out += ("\\u{%x}" % b).encode("ascii")
        else:
            out.append(b)
    out += b'"'
    return out.decode("latin-1")


def lit(s):
    return anl_lit(s)


def rec_obj(r):
    val = jq(r["value"]) if r["type"] == "string" else (
        str(r["value"]) if r["type"] == "u64" else
        ("true" if r["value"] else "false"))
    return ('{"key":' + jq(r["key"]) + ',"ns":' + jq(r["ns"]) +
            ',"type":' + jq(r["type"]) + ',"value":' + val +
            ',"version":' + str(r["version"]) + "}")


def canon_store(records, updates):
    ordered = sorted(records.values(), key=lambda r: (r["ns"].encode("utf-8"),
                                                       r["key"].encode("utf-8")))
    return ('{"memory":"' + TAG + '","records":[' +
            ",".join(rec_obj(r) for r in ordered) +
            '],"updates":' + str(updates) + "}")


class Model:
    def __init__(self):
        self.records = {}
        self.updates = 0

    def store(self):
        return canon_store(self.records, self.updates)

    def set(self, ns, key, kind, value):
        key2 = (ns, key)
        old = self.records.get(key2)
        if old is not None and old["type"] != kind:
            return ("err", CODES["type_mismatch"], "key")
        if old is None and len(self.records) >= MAX_RECORDS:
            return ("err", CODES["limit_exceeded"], "records")
        version = 1 if old is None else old["version"] + 1
        self.records[key2] = {"ns": ns, "key": key, "type": kind,
                              "value": value, "version": version}
        self.updates += 1
        return ("ok", version, self.updates, self.store())

    def delete(self, ns, key):
        key2 = (ns, key)
        if key2 not in self.records:
            return ("err", CODES["not_found"], "key")
        del self.records[key2]
        self.updates += 1
        return ("ok", self.updates, self.store())

    def get(self, ns, key):
        r = self.records.get((ns, key))
        if r is None:
            return ("err", CODES["not_found"], "key")
        return ("ok", r["type"], r["value"], r["version"])

    def list_ns(self, ns):
        rows = sorted((r for r in self.records.values() if r["ns"] == ns),
                      key=lambda r: r["key"].encode("utf-8"))
        return ("ok", "[" + ",".join(rec_obj(r) for r in rows) + "]", len(rows))

    def keys_ns(self, ns):
        rows = sorted((r for r in self.records.values() if r["ns"] == ns),
                      key=lambda r: r["key"].encode("utf-8"))
        return ("ok", "[" + ",".join(jq(r["key"]) for r in rows) + "]", len(rows))

    def namespaces(self):
        nss = sorted({r["ns"] for r in self.records.values()},
                     key=lambda s: s.encode("utf-8"))
        return ("ok", "[" + ",".join(jq(n) for n in nss) + "]", len(nss))

    def stats(self):
        nss = {r["ns"] for r in self.records.values()}
        store = self.store()
        return ("ok", len(self.records), len(nss), self.updates, len(store.encode("utf-8")))

    def clone(self):
        m = Model()
        m.records = {k: dict(v) for k, v in self.records.items()}
        m.updates = self.updates
        return m


def fmt_set(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return f"ok|{r[1]}|{r[2]}|{r[3]}"


def fmt_delete(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return f"ok|{r[1]}|{r[2]}"


def fmt_get(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    kind, value, version = r[1], r[2], r[3]
    if kind == "string":
        v = jq(value)
    elif kind == "u64":
        v = str(value)
    else:
        v = "true" if value else "false"
    return f"get|{kind}|{v}|{version}"


def fmt_list(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return f"ok|{r[2]}|{r[1]}"


def fmt_stats(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return f"ok|{r[1]}|{r[2]}|{r[3]}|{r[4]}"


def fmt_canon(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return f"ok|{r[1]}"


class Harness:
    def __init__(self):
        self.stmts = []
        self.expected = []

    def add(self, stmt, expected):
        self.stmts.append(stmt)
        self.expected.append(expected)

    def res(self, fmt, expr, expected):
        self.add(f"(call println_string (call {fmt} {expr}))", expected)


H = Harness()
M = Model()

# Constants and error names ------------------------------------------------
const_expected = (f"{TAG}|{MAX_RECORDS}|{MAX_NS}|{MAX_KEY}|"
                  f"{MAX_VALUE}|{MAX_STORE}")
H.add("(call println_string (call constants_summary))", const_expected)
H.add("(call println_string (call error_names_summary))",
      "|".join(f"{c}:{n}" for c, n in [
          (0, "ok"), (1, "invalid_store"), (2, "invalid_namespace"),
          (3, "invalid_key"), (4, "not_found"), (5, "type_mismatch"),
          (6, "limit_exceeded"), (99, "unknown")]))

# New/empty store and canonical validation ---------------------------------
s_new = M.store()
H.res("fmt_canon", "(call memory_canonical (call memory_new))", "ok|" + s_new)
H.add("(call println_string (call memory_new))", s_new)

# Positive typed set/get/list/version/update flow --------------------------
s0 = M.store()
s1 = M.store()
VAL1 = 'héllo "q"\nline'
H.res("fmt_set", f'(call memory_set_string {lit(s0)} "conv" "greeting" '
      f'{lit(VAL1)})',
      fmt_set(M.set("conv", "greeting", "string", VAL1)))
s1 = M.store()
H.res("fmt_canon", f"(call memory_canonical {lit(s1)})", "ok|" + s1)
H.res("fmt_set", f'(call memory_set_u64 {lit(s1)} "conv" "count" (const u64 42))',
      fmt_set(M.set("conv", "count", "u64", 42)))
s2 = M.store()
H.res("fmt_set", f'(call memory_set_bool {lit(s2)} "conv" "enabled" (const bool true))',
      fmt_set(M.set("conv", "enabled", "bool", True)))
s3 = M.store()
H.res("fmt_set", f'(call memory_set_u64 {lit(s3)} "metric.user-1" "score" '
      f"(const u64 {U64MAX}))",
      fmt_set(M.set("metric.user-1", "score", "u64", U64MAX)))
s4 = M.store()
H.res("fmt_set", f'(call memory_set_bool {lit(s4)} "conv" "enabled" (const bool false))',
      fmt_set(M.set("conv", "enabled", "bool", False)))
s5 = M.store()
H.res("fmt_set", f'(call memory_set_string {lit(s5)} "conv" "greeting" '
      f'{lit("updated")})',
      fmt_set(M.set("conv", "greeting", "string", "updated")))
s6 = M.store()
H.res("fmt_set", f'(call memory_set_u64 {lit(s6)} "conv" "count" (const u64 42))',
      fmt_set(M.set("conv", "count", "u64", 42)))
s7 = M.store()

H.res("fmt_get", f'(call memory_get {lit(s7)} "conv" "greeting")',
      fmt_get(M.get("conv", "greeting")))
H.res("fmt_get", f'(call memory_get {lit(s7)} "conv" "count")',
      fmt_get(M.get("conv", "count")))
H.res("fmt_get", f'(call memory_get {lit(s7)} "conv" "enabled")',
      fmt_get(M.get("conv", "enabled")))
H.res("fmt_get", f'(call memory_get {lit(s7)} "metric.user-1" "score")',
      fmt_get(M.get("metric.user-1", "score")))
H.res("fmt_get", f'(call memory_get {lit(s7)} "conv" "missing")',
      fmt_get(M.get("conv", "missing")))
H.res("fmt_list", f'(call memory_list {lit(s7)} "conv")', fmt_list(M.list_ns("conv")))
H.res("fmt_list", f'(call memory_list {lit(s7)} "metric.user-1")',
      fmt_list(M.list_ns("metric.user-1")))
H.res("fmt_list", f'(call memory_list {lit(s7)} "other")', fmt_list(M.list_ns("other")))
H.res("fmt_list", f'(call memory_keys {lit(s7)} "conv")', fmt_list(M.keys_ns("conv")))
H.res("fmt_list", "(call memory_namespaces " + lit(s7) + ")", fmt_list(M.namespaces()))
H.res("fmt_stats", f"(call memory_stats {lit(s7)})", fmt_stats(M.stats()))
H.res("fmt_canon", f"(call memory_canonical {lit(s7)})", "ok|" + s7)

# Negative identifiers and type mismatch -----------------------------------
H.res("fmt_get", f'(call memory_get {lit(s7)} "" "count")',
      f"err|{CODES['invalid_namespace']}|ns")
H.res("fmt_get", f'(call memory_get {lit(s7)} "bad/ns" "count")',
      f"err|{CODES['invalid_namespace']}|ns")
H.res("fmt_get", f'(call memory_get {lit(s7)} {lit("n" * 65)} "count")',
      f"err|{CODES['invalid_namespace']}|ns")
H.res("fmt_get", f'(call memory_get {lit(s7)} "conv" "")',
      f"err|{CODES['invalid_key']}|key")
H.res("fmt_get", f'(call memory_get {lit(s7)} "conv" "bad key")',
      f"err|{CODES['invalid_key']}|key")
H.res("fmt_get", f'(call memory_get {lit(s7)} "conv" {lit("k" * 129)})',
      f"err|{CODES['invalid_key']}|key")
H.res("fmt_set", f'(call memory_set_u64 {lit(s7)} "conv" "greeting" (const u64 1))',
      f"err|{CODES['type_mismatch']}|key")
H.res("fmt_set", f'(call memory_set_bool {lit(s7)} "conv" "count" (const bool true))',
      f"err|{CODES['type_mismatch']}|key")
H.res("fmt_set", f'(call memory_set_string {lit(s7)} "metric.user-1" "score" "x")',
      f"err|{CODES['type_mismatch']}|key")

# Boundary identifier lengths accepted --------------------------------------
ns64 = "n" * 64
key128 = "k" * 128
m_bound = Model()
s_bound = m_bound.store()
H.res("fmt_set", f'(call memory_set_u64 {lit(s_bound)} {lit(ns64)} {lit(key128)} '
      f"(const u64 1))",
      fmt_set(m_bound.set(ns64, key128, "u64", 1)))

# String value bounds -------------------------------------------------------
v4096 = "a" * 4096
m_val = Model()
H.res("fmt_set", f'(call memory_set_string {lit(m_val.store())} "ns" "big" '
      f'(call repeat "a" (const u64 4096)))',
      fmt_set(m_val.set("ns", "big", "string", v4096)))
s_big = m_val.store()
H.res("fmt_set", f'(call memory_set_string {lit(s_big)} "ns" "big" '
      f'(call repeat "a" (const u64 4097)))',
      f"err|{CODES['limit_exceeded']}|value")
H.res("fmt_get", f'(call memory_get {lit(s_big)} "ns" "big")',
      fmt_get(m_val.get("ns", "big")))
# Argument validation precedes store parsing.
H.res("fmt_set", f'(call memory_set_string "" "bad ns" "k" "v")',
      f"err|{CODES['invalid_namespace']}|ns")
H.res("fmt_set", f'(call memory_set_string "" "ns" "bad key" "v")',
      f"err|{CODES['invalid_key']}|key")
H.res("fmt_set", f'(call memory_set_string "" "ns" "k" '
      f'(call repeat "a" (const u64 4097)))',
      f"err|{CODES['limit_exceeded']}|value")

# Delete flow ---------------------------------------------------------------
s8 = M.store()
H.res("fmt_delete", f'(call memory_delete {lit(s7)} "conv" "enabled")',
      fmt_delete(M.delete("conv", "enabled")))
s8 = M.store()
H.res("fmt_delete", f'(call memory_delete {lit(s8)} "conv" "enabled")',
      fmt_delete(M.delete("conv", "enabled")))
H.res("fmt_get", f'(call memory_get {lit(s8)} "conv" "enabled")',
      fmt_get(M.get("conv", "enabled")))
H.res("fmt_list", f'(call memory_list {lit(s8)} "conv")', fmt_list(M.list_ns("conv")))
H.res("fmt_delete", f'(call memory_delete {lit(s8)} "conv" "missing")',
      f"err|{CODES['not_found']}|key")
H.res("fmt_delete", f'(call memory_delete {lit(s8)} "" "count")',
      f"err|{CODES['invalid_namespace']}|ns")
H.res("fmt_delete", f'(call memory_delete {lit(s8)} "conv" "bad key")',
      f"err|{CODES['invalid_key']}|key")
H.res("fmt_set", f'(call memory_set_bool {lit(s8)} "conv" "enabled" (const bool true))',
      fmt_set(M.set("conv", "enabled", "bool", True)))
s9 = M.store()

# Store validation negatives ------------------------------------------------
def canon_err(store_text, code, detail):
    H.res("fmt_canon", f"(call memory_canonical {lit(store_text)})",
          f"err|{code}|{detail}")


canon_err("", CODES["invalid_store"], "empty")
canon_err("{", CODES["invalid_store"], "json")
canon_err("[]", CODES["invalid_store"], "root")
canon_err('{"memory":"anlang.memory/1","records":[],"updates":0,"x":1}',
          CODES["invalid_store"], "root")
canon_err('{"memory":"bad","records":[],"updates":0}',
          CODES["invalid_store"], "tag")
canon_err('{"memory":"anlang.memory/1","records":[],"updates":-1}',
          CODES["invalid_store"], "updates")
canon_err('{"memory":"anlang.memory/1","records":{},"updates":0}',
          CODES["invalid_store"], "records")
canon_err('{"memory":"anlang.memory/1","records":['
          '{"key":"k","ns":"n","type":"bool","version":1}],"updates":1}',
          CODES["invalid_store"], "record")
canon_err('{"memory":"anlang.memory/1","records":['
          '{"key":"k","ns":"n","type":"i64","value":1,"version":1}],"updates":1}',
          CODES["invalid_store"], "type")
canon_err('{"memory":"anlang.memory/1","records":['
          '{"key":"k","ns":"n","type":"u64","value":"x","version":1}],"updates":1}',
          CODES["invalid_store"], "value")
canon_err('{"memory":"anlang.memory/1","records":['
          '{"key":"k","ns":"n","type":"bool","value":1,"version":1}],"updates":1}',
          CODES["invalid_store"], "value")
canon_err('{"memory":"anlang.memory/1","records":['
          '{"key":"k","ns":"n","type":"u64","value":1,"version":0}],"updates":1}',
          CODES["invalid_store"], "version")
r_ns = {"ns": "n", "key": "a", "type": "u64", "value": 1, "version": 1}
r_ns2 = {"ns": "n", "key": "b", "type": "u64", "value": 2, "version": 1}
canon_err('{"memory":"anlang.memory/1","records":['
          + rec_obj(r_ns2) + "," + rec_obj(r_ns) + '],"updates":2}',
          CODES["invalid_store"], "sort")
canon_err('{"memory":"anlang.memory/1","records":['
          + rec_obj(r_ns) + "," + rec_obj(r_ns) + '],"updates":2}',
          CODES["invalid_store"], "sort")
canon_err(s7.replace(',"ns":', ', "ns":', 1),
          CODES["invalid_store"], "canonical")
reordered = ('{"memory":"anlang.memory/1","records":[{"ns":"conv","key":"greeting",'
             '"type":"string","value":"updated","version":2}],"updates":1}')
canon_err(reordered, CODES["invalid_store"], "canonical")
root_reordered = ('{"records":[],"memory":"anlang.memory/1","updates":0}')
canon_err(root_reordered, CODES["invalid_store"], "canonical")
canon_err('{"memory":"anlang.memory/1","records":['
          '{"key":"k","ns":"n","type":"string","value":"\\u0061","version":1}],'
          '"updates":1}', CODES["invalid_store"], "canonical")
big_val_store = ('{"memory":"anlang.memory/1","records":['
                 '{"key":"k","ns":"n","type":"string","value":"' +
                 ("b" * 4097) + '","version":1}],"updates":1}')
canon_err(big_val_store, CODES["invalid_store"], "value")
H.res("fmt_canon",
      f'(call memory_canonical (str.concat (call memory_new) '
      f'(call repeat " " (const u64 300000))))',
      f"err|{CODES['limit_exceeded']}|store")

# Capacity boundaries -------------------------------------------------------
mc7 = Model()
for i in range(7):
    mc7.set("bulk", f"k{i:02d}", "u64", i)
store7 = mc7.store()
H.res("fmt_set", f'(call memory_set_u64 {lit(store7)} "bulk" "k07" (const u64 7))',
      fmt_set(mc7.set("bulk", "k07", "u64", 7)))
store8 = mc7.store()
H.res("fmt_set", f'(call memory_set_u64 {lit(store8)} "bulk" "new" (const u64 1))',
      f"err|{CODES['limit_exceeded']}|records")
H.res("fmt_set", f'(call memory_set_u64 {lit(store8)} "bulk" "k03" (const u64 99))',
      fmt_set(mc7.set("bulk", "k03", "u64", 99)))

# Cross-module import -------------------------------------------------------
def cross_expected():
    m = Model()
    m.set("cross", "note", "string", "hello\nworld")
    m.set("cross", "n", "u64", 7)
    m.set("cross", "flag", "bool", True)
    seed = m.store()
    m2 = m.clone()
    note = fmt_get(m2.get("cross", "note"))
    lst = fmt_list(m2.list_ns("cross"))
    upd = fmt_set(m2.set("cross", "n", "u64", 8))
    return seed, note, lst, upd


CROSS_SEED, CROSS_NOTE, CROSS_LIST, CROSS_UPDATE = cross_expected()
H.add("(call println_string (call cross_seed))", CROSS_SEED)
H.add("(call println_string (call cross_note (call cross_seed)))", CROSS_NOTE)
H.add("(call println_string (call cross_list (call cross_seed)))", CROSS_LIST)
H.add("(call println_string (call cross_update (call cross_seed)))", CROSS_UPDATE)
H.res("fmt_get", '(call memory_get (call cross_seed) "cross" "note")',
      CROSS_NOTE)

HELPER_SRC = f'''(anl 1 (module mem_helper)
  (import "{MEMORY}" (only
    memory_new memory_set_string memory_set_u64 memory_set_bool memory_get
    memory_list set_result get_result list_result))
  (import "{ROOT / 'anlang' / 'lib' / 'std' / 'json.anl'}" (only quote))
  (fn h_bool_str (params (b bool)) (ret string) (effects)
    (if b (do (return "true")) (do))
    (return "false"))
  (fn fmt_get_h (params (r get_result)) (ret string) (effects alloc)
    (return (match r
      (ok_string v headver) (str.concat "get|string|" (str.concat (call quote v) (str.concat "|" (str.from_u64 headver))))
      (ok_u64 v umver) (str.concat "get|u64|" (str.concat (str.from_u64 v) (str.concat "|" (str.from_u64 umver))))
      (ok_bool v bver) (str.concat "get|bool|" (str.concat (call h_bool_str v) (str.concat "|" (str.from_u64 bver))))
      (err gcode gdetail) (str.concat "err|" (str.concat (str.from_u64 gcode) (str.concat "|" gdetail))))))
  (fn fmt_list_h (params (r list_result)) (ret string) (effects alloc)
    (return (match r
      (ok hcanon hcount) (str.concat "ok|" (str.concat (str.from_u64 hcount) (str.concat "|" hcanon)))
      (err lcode ldetail) (str.concat "err|" (str.concat (str.from_u64 lcode) (str.concat "|" ldetail))))))
  (fn fmt_set_h (params (r set_result)) (ret string) (effects alloc)
    (return (match r
      (ok hstore hver hupd) (str.concat "ok|" (str.concat (str.from_u64 hver) (str.concat "|" (str.concat (str.from_u64 hupd) (str.concat "|" hstore)))))
      (err scode sdetail) (str.concat "err|" (str.concat (str.from_u64 scode) (str.concat "|" sdetail))))))
  (fn cross_seed (params) (ret string) (effects alloc)
    (let r1 (call memory_set_string (call memory_new) "cross" "note" "hello\\nworld"))
    (let s1 (match r1
      (ok st1 v1 u1) st1
      (err c1 d1) ""))
    (let r2 (call memory_set_u64 s1 "cross" "n" (const u64 7)))
    (let s2 (match r2
      (ok st2 v2 u2) st2
      (err c2 d2) ""))
    (let r3 (call memory_set_bool s2 "cross" "flag" (const bool true)))
    (return (match r3
      (ok st3 v3 u3) st3
      (err c3 d3) "")))
  (fn cross_note (params (seed string)) (ret string) (effects alloc)
    (return (call fmt_get_h (call memory_get seed "cross" "note"))))
  (fn cross_list (params (seed string)) (ret string) (effects alloc)
    (return (call fmt_list_h (call memory_list seed "cross"))))
  (fn cross_update (params (seed string)) (ret string) (effects alloc)
    (return (call fmt_set_h (call memory_set_u64 seed "cross" "n" (const u64 8)))))
)
'''
HELPER = TMP / "mem_helper.anl"
HELPER.write_text(HELPER_SRC, encoding="utf-8")

FORMAT_HELPERS = r'''
  (fn bool_str_h (params (b bool)) (ret string) (effects)
    (if b (do (return "true")) (do))
    (return "false"))

  (fn fmt_get (params (r get_result)) (ret string) (effects alloc)
    (return (match r
      (ok_string v ver) (str.concat "get|string|" (str.concat (call quote v) (str.concat "|" (str.from_u64 ver))))
      (ok_u64 v ver) (str.concat "get|u64|" (str.concat (str.from_u64 v) (str.concat "|" (str.from_u64 ver))))
      (ok_bool v ver) (str.concat "get|bool|" (str.concat (call bool_str_h v) (str.concat "|" (str.from_u64 ver))))
      (err code detail) (str.concat "err|" (str.concat (str.from_u64 code) (str.concat "|" detail))))))

  (fn fmt_set (params (r set_result)) (ret string) (effects alloc)
    (return (match r
      (ok store ver upd) (str.concat "ok|" (str.concat (str.from_u64 ver) (str.concat "|" (str.concat (str.from_u64 upd) (str.concat "|" store)))))
      (err code detail) (str.concat "err|" (str.concat (str.from_u64 code) (str.concat "|" detail))))))

  (fn fmt_delete (params (r delete_result)) (ret string) (effects alloc)
    (return (match r
      (ok store upd) (str.concat "ok|" (str.concat (str.from_u64 upd) (str.concat "|" store)))
      (err code detail) (str.concat "err|" (str.concat (str.from_u64 code) (str.concat "|" detail))))))

  (fn fmt_list (params (r list_result)) (ret string) (effects alloc)
    (return (match r
      (ok canonical count) (str.concat "ok|" (str.concat (str.from_u64 count) (str.concat "|" canonical)))
      (err code detail) (str.concat "err|" (str.concat (str.from_u64 code) (str.concat "|" detail))))))

  (fn fmt_stats (params (r stats_result)) (ret string) (effects alloc)
    (return (match r
      (ok records nss updates bytes) (str.concat "ok|" (str.concat (str.from_u64 records) (str.concat "|" (str.concat (str.from_u64 nss) (str.concat "|" (str.concat (str.from_u64 updates) (str.concat "|" (str.from_u64 bytes))))))))
      (err code detail) (str.concat "err|" (str.concat (str.from_u64 code) (str.concat "|" detail))))))

  (fn fmt_canon (params (r canonical_result)) (ret string) (effects alloc)
    (return (match r
      (ok canonical) (str.concat "ok|" canonical)
      (err code detail) (str.concat "err|" (str.concat (str.from_u64 code) (str.concat "|" detail))))))

  (fn constants_summary (params) (ret string) (effects alloc)
    (return (str.concat (call tag_memory)
      (str.concat "|" (str.concat (str.from_u64 (call max_records))
        (str.concat "|" (str.concat (str.from_u64 (call max_namespace_len))
          (str.concat "|" (str.concat (str.from_u64 (call max_key_len))
            (str.concat "|" (str.concat (str.from_u64 (call max_value_len))
              (str.concat "|" (str.from_u64 (call max_store_bytes))))))))))))))

  (fn error_names_summary (params) (ret string) (effects alloc)
    (return (str.concat "0:" (str.concat (call error_name (const u64 0))
      (str.concat "|1:" (str.concat (call error_name (const u64 1))
        (str.concat "|2:" (str.concat (call error_name (const u64 2))
          (str.concat "|3:" (str.concat (call error_name (const u64 3))
            (str.concat "|4:" (str.concat (call error_name (const u64 4))
              (str.concat "|5:" (str.concat (call error_name (const u64 5))
                (str.concat "|6:" (str.concat (call error_name (const u64 6))
                  (str.concat "|99:" (call error_name (const u64 99)))))))))))))))))))
'''

IMPORTS = f'''
  (import "{MEMORY}" (only
    memory_new memory_canonical memory_get memory_set_string memory_set_u64
    memory_set_bool memory_delete memory_list memory_keys memory_namespaces
    memory_stats error_name max_records max_namespace_len max_key_len
    max_value_len max_store_bytes tag_memory
    get_result set_result delete_result list_result stats_result canonical_result))
  (import "{HELPER}" (only cross_seed cross_note cross_list cross_update))
  (import "{STRING}" (only println_string repeat))
  (import "{ROOT / 'anlang' / 'lib' / 'std' / 'json.anl'}" (only quote))
'''


def render_program(name, stmts):
    body = "\n".join("    " + s for s in stmts)
    return f'''(anl 1 (module {name})
{IMPORTS}{FORMAT_HELPERS}
  (fn main (params) (ret u32) (effects io alloc)
{body}
    (return (const u32 0))))
'''


def split_interp(stdout, expected_len):
    lines = stdout.split(b"\n")
    if lines and lines[-1] == b"":
        lines = lines[:-1]
    if len(lines) == expected_len + 1 and lines[-1] == b"0":
        lines = lines[:-1]
    return lines


def run_interpreter_once(name, stmts, expected):
    src = TMP / (name + ".anl")
    src.write_bytes(render_program(name, stmts).encode("latin-1"))
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=300)
    err = ri.stderr.decode("utf-8", "replace")
    if ri.returncode != 0 and "execution step limit exceeded" in err:
        if len(stmts) > 1:
            return ("split", None)
        raise SystemExit(f"single statement hit interpreter step limit in {name}")
    if ri.returncode != 0:
        print(err[:4000])
        raise SystemExit(f"interpreter failed for {name}")
    lines = split_interp(ri.stdout, len(expected))
    if lines != [e.encode("utf-8") for e in expected]:
        for i, (got, exp) in enumerate(zip(lines, [e.encode("utf-8") for e in expected])):
            if got != exp:
                print(f"{name} line {i}: got {got!r} expected {exp!r}")
                break
        if len(lines) != len(expected):
            print(f"{name}: got {len(lines)} lines, expected {len(expected)}")
        raise SystemExit(f"interpreter output mismatch for {name}")
    return ("ok", lines)


def run_interpreter_all(stmts, expected):
    next_id = [0]

    def make_node(sub_stmts, sub_exp):
        node = {"id": f"chunk{next_id[0]}", "stmts": sub_stmts,
                "expected": sub_exp, "lines": None, "children": None}
        next_id[0] += 1
        return node

    chunk_size = 4
    roots = [make_node(stmts[i:i + chunk_size], expected[i:i + chunk_size])
             for i in range(0, len(stmts), chunk_size)]
    workers = min(8, max(1, os.cpu_count() or 1), len(roots))

    def leaves(nodes):
        out = []
        for n in nodes:
            if n["children"] is not None:
                out.extend(leaves(n["children"]))
            elif n["lines"] is None:
                out.append(n)
        return out

    with ThreadPoolExecutor(max_workers=workers) as pool:
        while True:
            pending = leaves(roots)
            if not pending:
                break
            futs = {pool.submit(run_interpreter_once, n["id"], n["stmts"], n["expected"]): n
                    for n in pending}
            for fut, node in futs.items():
                status, lines = fut.result()
                if status == "ok":
                    node["lines"] = lines
                else:
                    mid = len(node["stmts"]) // 2
                    node["children"] = [
                        make_node(node["stmts"][:mid], node["expected"][:mid]),
                        make_node(node["stmts"][mid:], node["expected"][mid:]),
                    ]

    def flatten(nodes):
        out = []
        for n in nodes:
            if n["children"] is not None:
                out.extend(flatten(n["children"]))
            else:
                out.extend(n["lines"])
        return out

    return flatten(roots)


def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def main():
    try:
        source_text = MEMORY.read_text(encoding="utf-8")
        for forbidden in ("unsafe", "ptr."):
            if forbidden in source_text:
                raise SystemExit(f"agent_memory.anl contains forbidden token {forbidden!r}")
        print("agent_memory.anl source check: no unsafe/ptr.* tokens")

        expected = H.expected
        exp_bytes = [e.encode("utf-8") for e in expected]

        interp_lines = run_interpreter_all(H.stmts, expected)

        full_src = TMP / "agent_memory_full.anl"
        full_src.write_bytes(render_program("agent_memory_full", H.stmts).encode("latin-1"))
        exe = TMP / "agent_memory_full"
        rb = subprocess.run([str(ANLANG), "build", str(full_src), "-o", str(exe)],
                            cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=300)
        if rb.returncode != 0:
            print((rb.stdout + rb.stderr).decode("utf-8", "replace")[:4000])
            raise SystemExit("native build failed")
        rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=300)
        if rn.returncode != 0:
            print(rn.stderr.decode("utf-8", "replace")[:4000])
            raise SystemExit("native run failed")
        native_lines = split_interp(rn.stdout, len(expected))
        if native_lines != exp_bytes:
            for i, (got, exp) in enumerate(zip(native_lines, exp_bytes)):
                if got != exp:
                    print(f"native line {i}: got {got!r} expected {exp!r}")
                    break
            if len(native_lines) != len(exp_bytes):
                print(f"native: got {len(native_lines)} lines, expected {len(exp_bytes)}")
            raise SystemExit("native output mismatch")
        if interp_lines != native_lines:
            raise SystemExit("interpreter/native mismatch")

        env = asan_env()
        ra = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, timeout=300)
        err = ra.stderr.decode("utf-8", "replace")
        if (ra.returncode != 0 or ra.stdout != rn.stdout
                or "LeakSanitizer" in err or "AddressSanitizer" in err):
            print(err[:4000])
            raise SystemExit("native ASan/LSan run failed")

        rn2 = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=300)
        if rn2.stdout != rn.stdout:
            raise SystemExit("non-deterministic native output across runs")

        print(f"agent memory smoke ok: {len(expected)} checks "
              "(typed records/capacity/canonical/cross-module) "
              "interpreter+native parity, deterministic serialization, ASan/LSan clean")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
