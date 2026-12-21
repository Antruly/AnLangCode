#!/usr/bin/env python3
"""Agent-Native vertical slice smoke test (std.agent).

Verifies typed tool schema canonicalization + argument validation, least
privilege permission policies, deterministic canonical serialization, and the
tamper-evident replayable HMAC audit journal on both the reference interpreter
and the native backend (with ASan/LSan).

Expected outputs are produced by an independent Python reference model
(including HMAC-SHA256 chaining) and compared byte-for-byte.
"""
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anlagent-"))
AGENT = ROOT / "anlang" / "lib" / "std" / "agent.anl"

CODES = {
    "ok": 0,
    "invalid_json": 1,
    "invalid_argument": 2,
    "invalid_schema": 3,
    "unknown_field": 4,
    "missing_field": 5,
    "type_mismatch": 6,
    "range": 7,
    "denied_tool": 8,
    "denied_effect": 9,
    "budget_exceeded": 10,
    "audit_format": 11,
    "audit_tampered": 12,
    "replay_mismatch": 13,
    "limit_exceeded": 14,
    "invalid_policy": 15,
}
ZERO = "0" * 64
U64MAX = (1 << 64) - 1


def jq(s):
    """JSON string literal matching std.json.quote for ASCII/UTF-8 text."""
    return json.dumps(s, ensure_ascii=False, separators=(",", ":"))


def anl_lit(s):
    """Encode a string as an AnLang literal preserving raw UTF-8 bytes."""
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


def canon_field(f):
    t = f["type"]
    req = "true" if f["required"] else "false"
    name = jq(f["name"])
    if t == "string":
        mn = f.get("min_len", 0)
        mx = f.get("max_len", 4096)
        return (f'{{"max_len":{mx},"min_len":{mn},"name":{name},'
                f'"required":{req},"type":"string"}}')
    if t == "u64":
        mn = f.get("min", 0)
        mx = f.get("max", U64MAX)
        return (f'{{"max":{mx},"min":{mn},"name":{name},'
                f'"required":{req},"type":"u64"}}')
    return f'{{"name":{name},"required":{req},"type":"bool"}}'


def canon_schema(spec):
    fields = ",".join(canon_field(f) for f in spec["fields"])
    return (f'{{"effect":{jq(spec["effect"])},"fields":[{fields}],'
            f'"name":{jq(spec["name"])},"schema":"anlang.tool/1",'
            f'"version":{spec["version"]}}}')


def canon_args(spec, provided):
    parts = []
    for f in spec["fields"]:
        name = f["name"]
        if name not in provided:
            continue
        v = provided[name]
        t = f["type"]
        if t == "string":
            val = jq(v)
        elif t == "u64":
            val = str(v)
        else:
            val = "true" if v else "false"
        parts.append(f"{jq(name)}:{val}")
    return "{" + ",".join(parts) + "}"


def validate_args(spec, args_text):
    if len(args_text.encode("utf-8")) > 65536:
        return ("err", CODES["limit_exceeded"], "args")
    try:
        obj = json.loads(args_text)
    except Exception:
        return ("err", CODES["invalid_json"], "args")
    if not isinstance(obj, dict):
        return ("err", CODES["type_mismatch"], "args")
    provided = {}
    for f in spec["fields"]:
        name = f["name"]
        t = f["type"]
        if name in obj:
            v = obj[name]
            if t == "string":
                if not isinstance(v, str):
                    return ("err", CODES["type_mismatch"], name)
                mn = f.get("min_len", 0)
                mx = f.get("max_len", 4096)
                ln = len(v.encode("utf-8"))
                if ln < mn or ln > mx:
                    return ("err", CODES["range"], name)
            elif t == "u64":
                if type(v) is not int or v < 0:
                    return ("err", CODES["type_mismatch"], name)
                if v < f.get("min", 0) or v > f.get("max", U64MAX):
                    return ("err", CODES["range"], name)
            else:
                if type(v) is not bool:
                    return ("err", CODES["type_mismatch"], name)
            provided[name] = v
        elif f["required"]:
            return ("err", CODES["missing_field"], name)
    if len(obj) > len(provided):
        return ("err", CODES["unknown_field"], "args")
    return ("ok", canon_args(spec, provided))


def canon_policy(policy):
    rules = []
    for r in policy["allow"]:
        rules.append(f'{{"effect":{jq(r["effect"])},"tool":{jq(r["tool"])}}}')
    return (f'{{"allow":[{",".join(rules)}],"max_calls":{policy["max_calls"]},'
            f'"policy":"anlang.policy/1"}}')


def ref_decide(policy, spec, calls):
    if calls >= policy["max_calls"]:
        return ("deny", CODES["budget_exceeded"], "budget")
    matched = False
    for r in policy["allow"]:
        if r["tool"] == spec["name"]:
            matched = True
            if r["effect"] == spec["effect"]:
                return ("allow", 0, "")
    if matched:
        return ("deny", CODES["denied_effect"], spec["name"])
    return ("deny", CODES["denied_tool"], spec["name"])


def fmt_decision(d):
    if d[0] == "allow":
        return "allow"
    return f"deny|{d[1]}|{d[2]}"


def event_body(actor, args, code, decision, detail, effect, seq, tool, version):
    return ("{" + f'"actor":{jq(actor)},"args":{jq(args)},"code":{code},'
            f'"decision":{jq(decision)},"detail":{jq(detail)},'
            f'"effect":{jq(effect)},"seq":{seq},"tool":{jq(tool)},'
            f'"version":{version}' + "}")


def chain_hash(key, prev, body):
    msg = (prev + "\n" + body).encode("utf-8")
    return hmac.new(key.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def make_line(key, prev, body):
    return body + "\t" + chain_hash(key, prev, body)


def ref_gate(log, key, actor, policy, spec, args_text):
    d = ref_decide(policy, spec, log.count("\n"))
    seq = log.count("\n") + 1
    decision = "allow" if d[0] == "allow" else "deny"
    body = event_body(actor, args_text, d[1], decision, d[2],
                      spec["effect"], seq, spec["name"], spec["version"])
    prev = ZERO if not log else log.rstrip("\n").split("\t")[-1]
    line = make_line(key, prev, body)
    newlog = log + line + "\n"
    if d[0] == "allow":
        return f"allow|{newlog.encode('utf-8').hex()}", newlog
    return f"deny|{d[1]}|{d[2]}|{newlog.encode('utf-8').hex()}", newlog


def ref_verify_result(log_lines, events, head):
    return f"ok|{events}|{head}"


class Harness:
    def __init__(self):
        self.stmts = []
        self.expected = []

    def add(self, stmt, expected):
        self.stmts.append(stmt)
        self.expected.append(expected)

    def fmt_result(self, fmt, expr, expected):
        self.add(f"(call println_string (call {fmt} {expr}))", expected)


H = Harness()

# Shared fixtures ---------------------------------------------------------

SPEC_MAIN = {
    "name": "fs.read",
    "version": 1,
    "effect": "fs.read",
    "fields": [
        {"name": "path", "type": "string", "required": True,
         "min_len": 1, "max_len": 16},
        {"name": "limit", "type": "u64", "required": False,
         "min": 1, "max": 100},
        {"name": "raw", "type": "bool", "required": False},
    ],
}
SCHEMA_CANON = canon_schema(SPEC_MAIN)
# Input with shuffled keys and omitted defaults.
SCHEMA_SHUFFLED = (
    '{"version":1,"effect":"fs.read","name":"fs.read","fields":['
    '{"required":true,"max_len":16,"min_len":1,"type":"string","name":"path"},'
    '{"required":false,"max":100,"type":"u64","name":"limit","min":1},'
    '{"type":"bool","required":false,"name":"raw"}]}'
)
SPEC_PING = {"name": "ping", "version": 2, "effect": "pure", "fields": []}
SCHEMA_PING = canon_schema(SPEC_PING)
SPEC_EXEC = {"name": "exec", "version": 1, "effect": "process.exec",
             "fields": []}
SCHEMA_EXEC = canon_schema(SPEC_EXEC)
SPEC_NET = {"name": "net", "version": 1, "effect": "net.post",
            "fields": []}
SCHEMA_NET = canon_schema(SPEC_NET)
POLICY_MAIN = {
    "allow": [{"tool": "fs.read", "effect": "fs.read"}],
    "max_calls": 2,
}
POLICY_MAIN_CANON = canon_policy(POLICY_MAIN)
POLICY_MAIN_SHUFFLED = (
    '{"max_calls":2,"allow":[{"effect":"fs.read","tool":"fs.read"}]}'
)
POLICY_OPEN = {
    "allow": [{"tool": "fs.read", "effect": "fs.read"},
              {"tool": "ping", "effect": "pure"}],
    "max_calls": 10,
}
POLICY_OPEN_CANON = canon_policy(POLICY_OPEN)
POLICY_EFFECT = {
    "allow": [{"tool": "net", "effect": "net.get"}],
    "max_calls": 5,
}
POLICY_EFFECT_CANON = canon_policy(POLICY_EFFECT)
KEY = "journal-secret"
ACTOR = "agent-1"


def lit(s):
    return anl_lit(s)


# Schema cases ------------------------------------------------------------
H.fmt_result("fmt_schema", f"(call tool_schema_canonical {lit(SCHEMA_SHUFFLED)})",
             "ok|" + SCHEMA_CANON)
H.fmt_result("fmt_schema", f"(call tool_schema_canonical {lit(SCHEMA_CANON)})",
             "ok|" + SCHEMA_CANON)
H.fmt_result("fmt_schema", f"(call tool_schema_canonical {lit(json.dumps(SPEC_PING, separators=(',', ':')))})",
             "ok|" + SCHEMA_PING)
H.fmt_result("fmt_schema", f"(call tool_schema_canonical {lit('{')})",
             f"err|{CODES['invalid_json']}|schema")
H.fmt_result("fmt_schema",
             f"(call tool_schema_canonical {lit('{\"name\":\"a\",\"version\":1,\"effect\":\"pure\",\"fields\":[],\"extra\":1}')})",
             f"err|{CODES['unknown_field']}|schema")
H.fmt_result("fmt_schema",
             f"(call tool_schema_canonical {lit('{\"name\":\"a\",\"version\":1,\"effect\":\"pure\",\"fields\":[],\"schema\":\"bad\"}')})",
             f"err|{CODES['invalid_schema']}|schema")
H.fmt_result("fmt_schema",
             f"(call tool_schema_canonical {lit('{\"name\":\"a\",\"version\":0,\"effect\":\"pure\",\"fields\":[]}')})",
             f"err|{CODES['range']}|version")
dup_schema = (
    '{"name":"a","version":1,"effect":"pure","fields":['
    '{"name":"x","type":"bool","required":true},'
    '{"name":"x","type":"bool","required":true}]}'
)
H.fmt_result("fmt_schema", f"(call tool_schema_canonical {lit(dup_schema)})",
             f"err|{CODES['invalid_schema']}|x")
bounds_schema = (
    '{"name":"a","version":1,"effect":"pure","fields":['
    '{"name":"x","type":"string","required":true,"min_len":5,"max_len":4}]}'
)
H.fmt_result("fmt_schema", f"(call tool_schema_canonical {lit(bounds_schema)})",
             f"err|{CODES['range']}|fields[0]")
too_many_fields = {
    "name": "many", "version": 1, "effect": "pure",
    "fields": [{"name": f"f{i}", "type": "bool", "required": False}
               for i in range(33)],
}
H.fmt_result("fmt_schema",
             f"(call tool_schema_canonical {lit(json.dumps(too_many_fields, separators=(',', ':')))})",
             f"err|{CODES['limit_exceeded']}|fields")

# Argument validation cases ----------------------------------------------
A_BOUND = '{"raw":true,"limit":100,"path":"0123456789abcdef"}'
H.fmt_result("fmt_args",
             f"(call tool_args_validate {lit(SCHEMA_CANON)} {lit(A_BOUND)})",
             "ok|" + canon_args(SPEC_MAIN, {"path": "0123456789abcdef", "limit": 100, "raw": True}))
A_MIN = '{"path":"a"}'
H.fmt_result("fmt_args",
             f"(call tool_args_validate {lit(SCHEMA_CANON)} {lit(A_MIN)})",
             "ok|" + canon_args(SPEC_MAIN, {"path": "a"}))
A_MISS = '{"limit":1}'
H.fmt_result("fmt_args",
             f"(call tool_args_validate {lit(SCHEMA_CANON)} {lit(A_MISS)})",
             f"err|{CODES['missing_field']}|path")
A_UNKNOWN = '{"path":"a","bogus":1}'
H.fmt_result("fmt_args",
             f"(call tool_args_validate {lit(SCHEMA_CANON)} {lit(A_UNKNOWN)})",
             f"err|{CODES['unknown_field']}|args")
A_RANGE = '{"path":"0123456789abcdefg"}'
H.fmt_result("fmt_args",
             f"(call tool_args_validate {lit(SCHEMA_CANON)} {lit(A_RANGE)})",
             f"err|{CODES['range']}|path")
A_TYPE = '{"path":"a","raw":"yes"}'
H.fmt_result("fmt_args",
             f"(call tool_args_validate {lit(SCHEMA_CANON)} {lit(A_TYPE)})",
             f"err|{CODES['type_mismatch']}|raw")
A_URANGE = '{"path":"a","limit":101}'
H.fmt_result("fmt_args",
             f"(call tool_args_validate {lit(SCHEMA_CANON)} {lit(A_URANGE)})",
             f"err|{CODES['range']}|limit")
A_JSON = '{'
H.fmt_result("fmt_args",
             f"(call tool_args_validate {lit(SCHEMA_CANON)} {lit(A_JSON)})",
             f"err|{CODES['invalid_json']}|args")
A_OBJ = '[]'
H.fmt_result("fmt_args",
             f"(call tool_args_validate {lit(SCHEMA_CANON)} {lit(A_OBJ)})",
             f"err|{CODES['type_mismatch']}|args")
H.add(
    f"(call println_string (call fmt_args (call tool_args_validate {lit(SCHEMA_CANON)} "
    f"(str.concat {lit('{\"path\":\"a\"}')} (call repeat \" \" (const u64 70000))))))",
    f"err|{CODES['limit_exceeded']}|args")
A_ESC_SPEC = {
    "name": "echo", "version": 1, "effect": "pure",
    "fields": [{"name": "text", "type": "string", "required": True,
                "max_len": 64}],
}
A_ESC_VAL = 'a"b\\c\ncafé'
A_ESC_TEXT = '{"text":' + jq(A_ESC_VAL) + '}'
H.fmt_result(
    "fmt_args",
    f"(call tool_args_validate {lit(canon_schema(A_ESC_SPEC))} {lit(A_ESC_TEXT)})",
    "ok|" + canon_args(A_ESC_SPEC, {"text": A_ESC_VAL}))

# Policy cases -----------------------------------------------------------
H.fmt_result("fmt_policy",
             f"(call policy_canonical {lit(POLICY_MAIN_SHUFFLED)})",
             "ok|" + POLICY_MAIN_CANON)
H.fmt_result("fmt_policy",
             f"(call policy_canonical {lit(POLICY_MAIN_CANON)})",
             "ok|" + POLICY_MAIN_CANON)
H.fmt_result("fmt_policy", f"(call policy_canonical {lit('{')})",
             f"err|{CODES['invalid_json']}|policy")
dup_policy = ('{"allow":[{"tool":"a","effect":"b"},'
              '{"tool":"a","effect":"b"}],"max_calls":1}')
H.fmt_result("fmt_policy", f"(call policy_canonical {lit(dup_policy)})",
             f"err|{CODES['invalid_policy']}|duplicate rule")
bad_rule = '{"allow":[{"tool":"a","effect":"b","x":1}],"max_calls":1}'
H.fmt_result("fmt_policy", f"(call policy_canonical {lit(bad_rule)})",
             f"err|{CODES['unknown_field']}|allow[0]")
too_many_rules = {
    "allow": [{"tool": f"t{i}", "effect": "e"} for i in range(65)],
    "max_calls": 1,
}
H.fmt_result("fmt_policy",
             f"(call policy_canonical {lit(json.dumps(too_many_rules, separators=(',', ':')))})",
             f"err|{CODES['limit_exceeded']}|allow")
bad_calls = '{"allow":[],"max_calls":1000001}'
H.fmt_result("fmt_policy", f"(call policy_canonical {lit(bad_calls)})",
             f"err|{CODES['range']}|max_calls")

# Authorization cases ----------------------------------------------------
H.fmt_result(
    "fmt_dec",
    f"(call policy_authorize {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_CANON)} (const u64 0))",
    "allow")
H.fmt_result(
    "fmt_dec",
    f"(call policy_authorize {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_EXEC)} (const u64 0))",
    fmt_decision(("deny", CODES["denied_tool"], "exec")))
H.fmt_result(
    "fmt_dec",
    f"(call policy_authorize {lit(POLICY_EFFECT_CANON)} {lit(SCHEMA_NET)} (const u64 0))",
    fmt_decision(("deny", CODES["denied_effect"], "net")))
H.fmt_result(
    "fmt_dec",
    f"(call policy_authorize {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_CANON)} (const u64 2))",
    fmt_decision(("deny", CODES["budget_exceeded"], "budget")))
H.fmt_result(
    "fmt_dec",
    f"(call policy_authorize {lit(POLICY_OPEN_CANON)} {lit(SCHEMA_PING)} (const u64 0))",
    "allow")
H.fmt_result(
    "fmt_dec",
    f"(call policy_authorize {lit(POLICY_MAIN_CANON)} {lit('{}')} (const u64 0))",
    fmt_decision(("deny", CODES["missing_field"], "schema")))

# Audit journal reference chains ----------------------------------------
SPEC_EVENT = SPEC_MAIN
ARGS_EVENT = canon_args(SPEC_MAIN, {"path": "a"})
log1 = ""
res_e1, log1 = ref_gate(log1, KEY, ACTOR, POLICY_MAIN, SPEC_EVENT, ARGS_EVENT)
res_e2, log2 = ref_gate(log1, KEY, ACTOR, POLICY_MAIN, SPEC_EVENT, ARGS_EVENT)
res_e3, log3 = ref_gate(log2, KEY, ACTOR, POLICY_MAIN, SPEC_EVENT, ARGS_EVENT)
assert res_e1.startswith("allow|") and res_e2.startswith("allow|")
assert res_e3.startswith("deny|10|budget|")
head3 = log3.rstrip("\n").split("\t")[-1]

res_tool, log_tool = ref_gate("", KEY, ACTOR, POLICY_MAIN, SPEC_EXEC, "{}")
res_effect, log_effect = ref_gate("", KEY, ACTOR, POLICY_EFFECT, SPEC_NET, "{}")

# Empty journal and basic checks.
H.fmt_result("fmt_replay", f'(call audit_verify "" {lit(KEY)})',
             f"ok|0|{ZERO}")
H.fmt_result("fmt_replay",
             f'(call audit_replay "" {lit(KEY)} {lit(POLICY_MAIN_CANON)})',
             f"ok|0|{ZERO}")
H.add(f'(call println_u64 (call audit_count ""))', "0")
H.fmt_result("fmt_replay",
             f"(call audit_replay \"\" {lit(KEY)} {lit('{\"allow\":[],\"max_calls\":1,\"policy\":\"bad\"}')})",
             f"err|{CODES['invalid_policy']}|0|policy")

# Gate allow/allow/budget sequence.
H.fmt_result(
    "fmt_gate",
    f"(call audit_gate \"\" {lit(KEY)} {lit(ACTOR)} {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_CANON)} {lit(ARGS_EVENT)})",
    res_e1)
H.fmt_result(
    "fmt_gate",
    f"(call audit_gate {lit(log1)} {lit(KEY)} {lit(ACTOR)} {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_CANON)} {lit(ARGS_EVENT)})",
    res_e2)
H.fmt_result(
    "fmt_gate",
    f"(call audit_gate {lit(log2)} {lit(KEY)} {lit(ACTOR)} {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_CANON)} {lit(ARGS_EVENT)})",
    res_e3)
# Gate denials for tool/effect.
H.fmt_result(
    "fmt_gate",
    f"(call audit_gate \"\" {lit(KEY)} {lit(ACTOR)} {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_EXEC)} {lit('{}')})",
    res_tool)
H.fmt_result(
    "fmt_gate",
    f"(call audit_gate \"\" {lit(KEY)} {lit(ACTOR)} {lit(POLICY_EFFECT_CANON)} {lit(SCHEMA_NET)} {lit('{}')})",
    res_effect)
# Gate input validation.
H.fmt_result(
    "fmt_gate",
    f'(call audit_gate "" {lit(KEY)} {lit(ACTOR)} {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_CANON)} "{{")',
    f"err|{CODES['invalid_json']}|args")
H.fmt_result(
    "fmt_gate",
    f'(call audit_gate "" "" {lit(ACTOR)} {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_CANON)} {lit(ARGS_EVENT)})',
    f"err|{CODES['invalid_argument']}|key")
H.fmt_result(
    "fmt_gate",
    f'(call audit_gate "" {lit(KEY)} "" {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_CANON)} {lit(ARGS_EVENT)})',
    f"err|{CODES['invalid_argument']}|actor")
H.fmt_result(
    "fmt_gate",
    f'(call audit_gate "" {lit(KEY)} {lit("a" * 129)} {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_CANON)} {lit(ARGS_EVENT)})',
    f"err|{CODES['invalid_argument']}|actor")
# Boundary: 1024-byte key accepted, 1025 rejected.
KEY_1024 = "k" * 1024
H.fmt_result(
    "fmt_replay",
    f"(call audit_verify \"\" {lit(KEY_1024)})",
    f"ok|0|{ZERO}")
H.fmt_result(
    "fmt_replay",
    f'(call audit_verify "" {lit("k" * 1025)})',
    f"err|{CODES['invalid_argument']}|0|key")

# Verify/replay valid chain and count/head.
H.fmt_result("fmt_replay", f"(call audit_verify {lit(log3)} {lit(KEY)})",
             f"ok|3|{head3}")
H.fmt_result(
    "fmt_replay",
    f"(call audit_replay {lit(log3)} {lit(KEY)} {lit(POLICY_MAIN_CANON)})",
    f"ok|3|{head3}")
H.add(f"(call println_u64 (call audit_count {lit(log3)}))", "3")
H.add(f"(call println_string (call audit_head {lit(log3)}))", head3)

# Negative journal verification.
H.fmt_result("fmt_replay", f"(call audit_verify {lit(log3)} {lit('wrong-key')})",
             f"err|{CODES['audit_tampered']}|1|hash")
wrong_policy = canon_policy({"allow": [], "max_calls": 10})
H.fmt_result(
    "fmt_replay",
    f"(call audit_replay {lit(log3)} {lit(KEY)} {lit(wrong_policy)})",
    f"err|{CODES['replay_mismatch']}|1|policy")
# Tamper second event body without updating its hash.
lines3 = log3.splitlines(keepends=True)
assert len(lines3) == 3
tampered_body = lines3[1].replace('"decision":"allow"', '"decision":"deny"', 1)
if tampered_body == lines3[1]:
    tampered_body = lines3[1].replace('"seq":2', '"seq":2 ', 1)
tampered2 = lines3[0] + tampered_body + lines3[2]
H.fmt_result("fmt_replay", f"(call audit_verify {lit(tampered2)} {lit(KEY)})",
             f"err|{CODES['audit_tampered']}|2|hash")
# Non-canonical event body but valid HMAC chain.
body1 = event_body(ACTOR, ARGS_EVENT, 0, "allow", "", SPEC_MAIN["effect"],
                   1, SPEC_MAIN["name"], SPEC_MAIN["version"])
noncanon_body = body1.replace('"actor":', '"actor" :', 1)
assert noncanon_body != body1
noncanon_log = make_line(KEY, ZERO, noncanon_body) + "\n"
H.fmt_result("fmt_replay", f"(call audit_verify {lit(noncanon_log)} {lit(KEY)})",
             f"err|{CODES['audit_format']}|1|canonical")
# Decision flipped with recomputed valid HMAC chain: verify passes, replay rejects.
flip_body = event_body(ACTOR, ARGS_EVENT, CODES["denied_tool"], "deny",
                       SPEC_MAIN["name"], SPEC_MAIN["effect"], 1,
                       SPEC_MAIN["name"], SPEC_MAIN["version"])
flip_log = make_line(KEY, ZERO, flip_body) + "\n"
flip_head = chain_hash(KEY, ZERO, flip_body)
H.fmt_result("fmt_replay", f"(call audit_verify {lit(flip_log)} {lit(KEY)})",
             f"ok|1|{flip_head}")
H.fmt_result(
    "fmt_replay",
    f"(call audit_replay {lit(flip_log)} {lit(KEY)} {lit(POLICY_MAIN_CANON)})",
    f"err|{CODES['replay_mismatch']}|1|policy")
# Malformed journals.
H.fmt_result("fmt_replay", f"(call audit_verify {lit(log1.rstrip(chr(10)))} {lit(KEY)})",
             f"err|{CODES['audit_format']}|1|unterminated")
H.fmt_result("fmt_replay", f'(call audit_verify "garbage\\n" {lit(KEY)})',
             f"err|{CODES['audit_format']}|1|tab")
H.fmt_result("fmt_replay", f'(call audit_verify "\\n" {lit(KEY)})',
             f"err|{CODES['audit_format']}|1|empty")
# Gate rejects an existing tampered journal without appending.
H.fmt_result(
    "fmt_gate",
    f"(call audit_gate {lit(tampered2)} {lit(KEY)} {lit(ACTOR)} {lit(POLICY_MAIN_CANON)} {lit(SCHEMA_CANON)} {lit(ARGS_EVENT)})",
    f"err|{CODES['audit_tampered']}|hash")
# Error names.
H.add(f"(call println_string (call error_name (const u64 {CODES['denied_tool']})))",
      "denied_tool")
H.add(f"(call println_string (call error_name (const u64 {CODES['audit_tampered']})))",
      "audit_tampered")
H.add(f"(call println_string (call error_name (const u64 99)))", "unknown")

FORMAT_HELPERS = r'''
  (fn fmt_schema (params (r schema_result)) (ret string) (effects alloc)
    (return (match r
      (ok c) (str.concat "ok|" c)
      (err code detail) (str.concat "err|" (str.concat (str.from_u64 code) (str.concat "|" detail))))))

  (fn fmt_args (params (r args_result)) (ret string) (effects alloc)
    (return (match r
      (ok c) (str.concat "ok|" c)
      (err code detail) (str.concat "err|" (str.concat (str.from_u64 code) (str.concat "|" detail))))))

  (fn fmt_policy (params (r policy_result)) (ret string) (effects alloc)
    (return (match r
      (ok c) (str.concat "ok|" c)
      (err code detail) (str.concat "err|" (str.concat (str.from_u64 code) (str.concat "|" detail))))))

  (fn fmt_dec (params (d decision)) (ret string) (effects alloc)
    (return (match d
      (allow) "allow"
      (deny code detail) (str.concat "deny|" (str.concat (str.from_u64 code) (str.concat "|" detail))))))

  (fn fmt_gate (params (g gate_result)) (ret string) (effects alloc)
    (return (match g
      (allow log) (str.concat "allow|" (call hex_encode log))
      (deny log code detail) (str.concat "deny|" (str.concat (str.from_u64 code) (str.concat "|" (str.concat detail (str.concat "|" (call hex_encode log))))))
      (err code detail) (str.concat "err|" (str.concat (str.from_u64 code) (str.concat "|" detail))))))

  (fn fmt_replay (params (r replay_result)) (ret string) (effects alloc)
    (return (match r
      (ok events head) (str.concat "ok|" (str.concat (str.from_u64 events) (str.concat "|" head)))
      (err code seq detail) (str.concat "err|" (str.concat (str.from_u64 code) (str.concat "|" (str.concat (str.from_u64 seq) (str.concat "|" detail))))))))
'''

IMPORTS = f'''
  (import "{AGENT}" (only
    tool_schema_canonical tool_args_validate policy_canonical policy_authorize
    audit_gate audit_verify audit_replay audit_count audit_head error_name
    schema_result args_result policy_result decision gate_result replay_result))
  (import "{ROOT / 'anlang' / 'lib' / 'std' / 'string.anl'}" (only println_string repeat))
  (import "{ROOT / 'anlang' / 'lib' / 'std' / 'io.anl'}" (only println_u64))
  (import "{ROOT / 'anlang' / 'lib' / 'std' / 'codec.anl'}" (only hex_encode))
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
    """Return ("ok", lines), ("split", None) on step limit, or fail."""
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
    """Run independent chunks in parallel; bisect chunks that hit the step limit."""
    next_id = [0]

    def make_node(sub_stmts, sub_exp):
        node = {"id": f"chunk{next_id[0]}", "stmts": sub_stmts,
                "expected": sub_exp, "lines": None, "children": None}
        next_id[0] += 1
        return node

    chunk_size = 3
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
        # Source hygiene check.
        source_text = AGENT.read_text(encoding="utf-8")
        for forbidden in ("unsafe", "ptr."):
            if forbidden in source_text:
                raise SystemExit(f"agent.anl contains forbidden token {forbidden!r}")
        print("agent.anl source check: no unsafe/ptr.* tokens")

        expected = H.expected
        exp_bytes = [e.encode("utf-8") for e in expected]

        # Interpreter: independent chunks in parallel, auto-bisect on step limit.
        interp_lines = run_interpreter_all(H.stmts, expected)

        # Native: one build, one run, plus ASan/LSan.
        full_src = TMP / "agent_native_full.anl"
        full_src.write_bytes(render_program("agent_native_full", H.stmts).encode("latin-1"))
        exe = TMP / "agent_native_full"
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

        # Determinism: a second native run must produce identical bytes.
        rn2 = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=300)
        if rn2.stdout != rn.stdout:
            raise SystemExit("non-deterministic native output across runs")

        print(f"agent native smoke ok: {len(expected)} checks "
              "(schema/args/policy/audit/replay) interpreter+native parity, "
              "deterministic serialization, ASan/LSan clean")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
