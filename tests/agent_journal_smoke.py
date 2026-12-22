#!/usr/bin/env python3
"""Agent journal deterministic replay smoke test (std.agent_journal).

Verifies typed numbered events (model_call/tool_call/io/time/random with
string/u64/bool payloads), frozen time and deterministic random cursor,
record and replay phases (replay returns recorded effect values), canonical
JSON serialization ``anlang.journal/1`` with digest, tamper detection,
capacity/boundary/negative cases, statistics and cross-module import on both
the reference interpreter and the native backend (with ASan/LSan).

Expected outputs come from an independent Python reference model and are
compared byte-for-byte.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anljournal-"))
JOURNAL = ROOT / "anlang" / "lib" / "std" / "agent_journal.anl"
STRING = ROOT / "anlang" / "lib" / "std" / "string.anl"

CODES = {
    "ok": 0,
    "invalid_journal": 1,
    "invalid_kind": 2,
    "invalid_name": 3,
    "invalid_type": 4,
    "invalid_value": 5,
    "limit_exceeded": 6,
    "invalid_phase": 7,
    "replay_mismatch": 8,
    "tampered": 9,
}
MAX_EVENTS = 16
MAX_JOURNAL = 65536
MAX_NAME = 64
MAX_VALUE = 4096
TAG = "anlang.journal/1"
PHASE_RECORD = "record"
PHASE_REPLAY = "replay"
KINDS = ["model_call", "tool_call", "io", "time", "random"]
EFFECT_KINDS = ["model_call", "tool_call", "io"]
TYPES = ["string", "u64", "bool"]
ZERO_DIGEST = "0" * 64
U64MAX = (1 << 64) - 1
MASK64 = U64MAX
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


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


def bool_str(b):
    return "true" if b else "false"


def mix64(x):
    z = (x + 11400714819323198485) & MASK64
    z = ((z ^ (z >> 30)) * 13787848793156543929) & MASK64
    z = ((z ^ (z >> 27)) * 10723151780598845931) & MASK64
    return (z ^ (z >> 31)) & MASK64


def random_at(seed, cursor):
    return mix64((seed + cursor) & MASK64)


def valid_name(s):
    return bool(NAME_RE.match(s))


def is_u64(v):
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= U64MAX


def event_obj(ev):
    if ev["type"] == "string":
        val = jq(ev["sval"])
    elif ev["type"] == "u64":
        val = str(ev["uval"])
    else:
        val = bool_str(ev["bval"])
    return ('{"kind":' + jq(ev["kind"]) + ',"name":' + jq(ev["name"]) +
            ',"seq":' + str(ev["seq"]) + ',"type":' + jq(ev["type"]) +
            ',"value":' + val + "}")


def events_json(events):
    return "[" + ",".join(event_obj(e) for e in events) + "]"


def body_json(cursor, events, phase, pos, seed, time):
    return ('{"cursor":' + str(cursor) + ',"events":' + events_json(events) +
            ',"journal":' + jq(TAG) + ',"phase":' + jq(phase) +
            ',"pos":' + str(pos) + ',"seed":' + str(seed) +
            ',"time":' + str(time) + "}")


def full_json(cursor, digest, events, phase, pos, seed, time):
    return ('{"cursor":' + str(cursor) + ',"digest":' + jq(digest) +
            ',"events":' + events_json(events) + ',"journal":' + jq(TAG) +
            ',"phase":' + jq(phase) + ',"pos":' + str(pos) +
            ',"seed":' + str(seed) + ',"time":' + str(time) + "}")


def digest_of_body(body):
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class Journal:
    def __init__(self, seed=0, time=0, phase=PHASE_RECORD, pos=0, cursor=0,
                 events=None, digest_override=None):
        self.seed = seed
        self.time = time
        self.phase = phase
        self.pos = pos
        self.cursor = cursor
        self.events = [dict(e) for e in (events or [])]
        self.digest_override = digest_override

    def clone(self):
        return Journal(self.seed, self.time, self.phase, self.pos, self.cursor,
                       self.events, self.digest_override)

    def canonical(self):
        body = body_json(self.cursor, self.events, self.phase, self.pos,
                         self.seed, self.time)
        dig = (self.digest_override if self.digest_override is not None
               else digest_of_body(body))
        return full_json(self.cursor, dig, self.events, self.phase, self.pos,
                         self.seed, self.time)

    def append_event(self, kind, name, vtype, sval="", uval=0, bval=False):
        seq = len(self.events) + 1
        self.events.append({"kind": kind, "name": name, "seq": seq,
                            "type": vtype, "sval": sval, "uval": uval,
                            "bval": bval})
        return seq


def validate(text):
    """Mirror the module's strict canonical journal validation."""
    raw_len = len(text.encode("utf-8"))
    if raw_len == 0:
        return ("err", CODES["invalid_journal"], "empty")
    if raw_len > MAX_JOURNAL:
        return ("err", CODES["limit_exceeded"], "journal")
    try:
        obj = json.loads(text)
    except Exception:
        return ("err", CODES["invalid_journal"], "json")
    if not isinstance(obj, dict) or len(obj) != 8:
        return ("err", CODES["invalid_journal"], "root")
    tag = obj.get("journal")
    if not isinstance(tag, str) or tag != TAG:
        return ("err", CODES["invalid_journal"], "tag")
    phase = obj.get("phase")
    if not isinstance(phase, str) or phase not in (PHASE_RECORD, PHASE_REPLAY):
        return ("err", CODES["invalid_journal"], "phase")
    seed = obj.get("seed")
    if not is_u64(seed):
        return ("err", CODES["invalid_journal"], "seed")
    time = obj.get("time")
    if not is_u64(time):
        return ("err", CODES["invalid_journal"], "time")
    cursor = obj.get("cursor")
    if not is_u64(cursor):
        return ("err", CODES["invalid_journal"], "cursor")
    pos = obj.get("pos")
    if not is_u64(pos):
        return ("err", CODES["invalid_journal"], "pos")
    digest = obj.get("digest")
    if not isinstance(digest, str) or not HEX64_RE.match(digest):
        return ("err", CODES["invalid_journal"], "digest")
    raw_events = obj.get("events")
    if not isinstance(raw_events, list):
        return ("err", CODES["invalid_journal"], "events")
    n = len(raw_events)
    if n > MAX_EVENTS:
        return ("err", CODES["limit_exceeded"], "events")
    if phase == PHASE_RECORD and pos != 0:
        return ("err", CODES["invalid_journal"], "pos")
    if phase == PHASE_REPLAY and pos > n:
        return ("err", CODES["invalid_journal"], "pos")
    events = []
    rand_total = 0
    rand_prefix = 0
    for i, ev in enumerate(raw_events):
        if not isinstance(ev, dict) or len(ev) != 5:
            return ("err", CODES["invalid_journal"], "event")
        kind = ev.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            return ("err", CODES["invalid_journal"], "kind")
        name = ev.get("name")
        if not isinstance(name, str) or not valid_name(name):
            return ("err", CODES["invalid_journal"], "name")
        seq = ev.get("seq")
        if not is_u64(seq) or seq != i + 1:
            return ("err", CODES["invalid_journal"], "seq")
        vtype = ev.get("type")
        if not isinstance(vtype, str) or vtype not in TYPES:
            return ("err", CODES["invalid_journal"], "type")
        if kind in ("time", "random") and vtype != "u64":
            return ("err", CODES["invalid_journal"], "type")
        sval, uval, bval = "", 0, False
        if vtype == "string":
            v = ev.get("value")
            if not isinstance(v, str) or len(v.encode("utf-8")) > MAX_VALUE:
                return ("err", CODES["invalid_journal"], "value")
            sval = v
        elif vtype == "u64":
            v = ev.get("value")
            if not is_u64(v):
                return ("err", CODES["invalid_journal"], "value")
            uval = v
        else:
            v = ev.get("value")
            if not isinstance(v, bool):
                return ("err", CODES["invalid_journal"], "value")
            bval = v
        if kind == "random":
            rand_total += 1
            if i < pos:
                rand_prefix += 1
        events.append({"kind": kind, "name": name, "seq": seq, "type": vtype,
                       "sval": sval, "uval": uval, "bval": bval})
    if phase == PHASE_RECORD and cursor != rand_total:
        return ("err", CODES["invalid_journal"], "cursor")
    if phase == PHASE_REPLAY and cursor != rand_prefix:
        return ("err", CODES["invalid_journal"], "cursor")
    canonical = full_json(cursor, digest, events, phase, pos, seed, time)
    if canonical != text:
        return ("err", CODES["invalid_journal"], "canonical")
    body = body_json(cursor, events, phase, pos, seed, time)
    if digest_of_body(body) != digest:
        return ("err", CODES["tampered"], "digest")
    return ("ok", Journal(seed, time, phase, pos, cursor, events))


def model_canonical(text):
    r = validate(text)
    if r[0] == "ok":
        return ("ok", text)
    return ("err", r[1], r[2])


def parse_ok(jstr):
    r = validate(jstr)
    if r[0] != "ok":
        raise AssertionError(f"model journal invalid: {r} for {jstr[:200]}")
    return r[1]


def model_record(jstr, kind, name, vtype, value):
    if kind not in EFFECT_KINDS:
        return ("err", CODES["invalid_kind"], "kind", 0)
    if not valid_name(name):
        return ("err", CODES["invalid_name"], "name", 0)
    if vtype == "string" and len(value.encode("utf-8")) > MAX_VALUE:
        return ("err", CODES["limit_exceeded"], "value", 0)
    r = validate(jstr)
    if r[0] != "ok":
        return ("err", r[1], r[2], 0)
    j = r[1]
    if j.phase != PHASE_RECORD:
        return ("err", CODES["invalid_phase"], "phase", 0)
    if len(j.events) >= MAX_EVENTS:
        return ("err", CODES["limit_exceeded"], "events", 0)
    sval, uval, bval = "", 0, False
    if vtype == "string":
        sval = value
    elif vtype == "u64":
        uval = value
    else:
        bval = value
    seq = j.append_event(kind, name, vtype, sval, uval, bval)
    out = j.canonical()
    if len(out.encode("utf-8")) > MAX_JOURNAL:
        return ("err", CODES["limit_exceeded"], "journal", 0)
    return ("ok", out, seq, kind, name, vtype, value)


def model_record_time(jstr, name):
    if not valid_name(name):
        return ("err", CODES["invalid_name"], "name", 0)
    r = validate(jstr)
    if r[0] != "ok":
        return ("err", r[1], r[2], 0)
    j = r[1]
    if j.phase != PHASE_RECORD:
        return ("err", CODES["invalid_phase"], "phase", 0)
    if len(j.events) >= MAX_EVENTS:
        return ("err", CODES["limit_exceeded"], "events", 0)
    seq = j.append_event("time", name, "u64", uval=j.time)
    out = j.canonical()
    if len(out.encode("utf-8")) > MAX_JOURNAL:
        return ("err", CODES["limit_exceeded"], "journal", 0)
    return ("ok", out, seq, "time", name, "u64", j.time)


def model_record_random(jstr, name):
    if not valid_name(name):
        return ("err", CODES["invalid_name"], "name", 0)
    r = validate(jstr)
    if r[0] != "ok":
        return ("err", r[1], r[2], 0)
    j = r[1]
    if j.phase != PHASE_RECORD:
        return ("err", CODES["invalid_phase"], "phase", 0)
    if len(j.events) >= MAX_EVENTS:
        return ("err", CODES["limit_exceeded"], "events", 0)
    val = random_at(j.seed, j.cursor)
    j.cursor += 1
    seq = j.append_event("random", name, "u64", uval=val)
    out = j.canonical()
    if len(out.encode("utf-8")) > MAX_JOURNAL:
        return ("err", CODES["limit_exceeded"], "journal", 0)
    return ("ok", out, seq, "random", name, "u64", val)


def model_begin_replay(jstr):
    r = validate(jstr)
    if r[0] != "ok":
        return ("err", r[1], r[2])
    j = r[1]
    if j.phase != PHASE_RECORD:
        return ("err", CODES["invalid_phase"], "phase")
    j2 = j.clone()
    j2.phase = PHASE_REPLAY
    j2.pos = 0
    j2.cursor = 0
    out = j2.canonical()
    if len(out.encode("utf-8")) > MAX_JOURNAL:
        return ("err", CODES["limit_exceeded"], "journal")
    return ("ok", out)


def model_replay_event(jstr, kind, name, vtype):
    if kind not in KINDS:
        return ("err", CODES["invalid_kind"], "kind", 0)
    if not valid_name(name):
        return ("err", CODES["invalid_name"], "name", 0)
    if vtype not in TYPES:
        return ("err", CODES["invalid_type"], "type", 0)
    r = validate(jstr)
    if r[0] != "ok":
        return ("err", r[1], r[2], 0)
    j = r[1]
    if j.phase != PHASE_REPLAY:
        return ("err", CODES["invalid_phase"], "phase", 0)
    seq = j.pos + 1
    if j.pos >= len(j.events):
        return ("err", CODES["replay_mismatch"], "end", seq)
    ev = j.events[j.pos]
    if ev["kind"] != kind:
        return ("err", CODES["replay_mismatch"], "kind", seq)
    if ev["name"] != name:
        return ("err", CODES["replay_mismatch"], "name", seq)
    if ev["type"] != vtype:
        return ("err", CODES["replay_mismatch"], "type", seq)
    if kind == "time" and ev["uval"] != j.time:
        return ("err", CODES["tampered"], "value", seq)
    if kind == "random":
        if ev["uval"] != random_at(j.seed, j.cursor):
            return ("err", CODES["tampered"], "value", seq)
        j.cursor += 1
    j.pos += 1
    out = j.canonical()
    if len(out.encode("utf-8")) > MAX_JOURNAL:
        return ("err", CODES["limit_exceeded"], "journal", 0)
    val = (ev["sval"] if vtype == "string" else
           ev["uval"] if vtype == "u64" else ev["bval"])
    return ("ok", out, seq, kind, name, vtype, val)


def model_verify(jstr):
    r = validate(jstr)
    if r[0] != "ok":
        return ("err", r[1], r[2], 0)
    j = r[1]
    rseen = 0
    for i, ev in enumerate(j.events):
        if ev["kind"] == "time" and ev["uval"] != j.time:
            return ("err", CODES["tampered"], "value", i + 1)
        if ev["kind"] == "random":
            if ev["uval"] != random_at(j.seed, rseen):
                return ("err", CODES["tampered"], "value", i + 1)
            rseen += 1
    return ("ok", len(j.events), rseen, j.digest_override if
            j.digest_override is not None else
            digest_of_body(body_json(j.cursor, j.events, j.phase, j.pos,
                                     j.seed, j.time)))


def model_stats(jstr):
    r = validate(jstr)
    if r[0] != "ok":
        return ("err", r[1], r[2])
    j = r[1]
    counts = {k: 0 for k in KINDS}
    for ev in j.events:
        counts[ev["kind"]] += 1
    return ("ok", len(j.events), counts["model_call"], counts["tool_call"],
            counts["io"], counts["time"], counts["random"], j.cursor, j.pos,
            len(jstr.encode("utf-8")))


def fmt_canon(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return f"ok|{r[1]}"


def fmt_journal(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return f"ok|{r[1]}"


def fmt_step(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}|{r[3]}"
    _, j, seq, kind, name, vtype, val = r
    if vtype == "string":
        v = jq(val)
    elif vtype == "u64":
        v = str(val)
    else:
        v = bool_str(val)
    return f"ok|{seq}|{kind}|{name}|{vtype}|{v}|{j}"


def fmt_verify(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}|{r[3]}"
    return f"ok|{r[1]}|{r[2]}|{r[3]}"


def fmt_stats(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return "ok|" + "|".join(str(x) for x in r[1:])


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

# Constants and error names ------------------------------------------------
H.add("(call println_string (call constants_summary))",
      f"{TAG}|{MAX_EVENTS}|{MAX_JOURNAL}|{MAX_NAME}|{MAX_VALUE}|"
      f"{PHASE_RECORD}|{PHASE_REPLAY}|" + "|".join(KINDS) + "|" + "|".join(TYPES))
H.add("(call println_string (call error_names_summary))",
      "|".join(f"{c}:{n}" for c, n in [
          (0, "ok"), (1, "invalid_journal"), (2, "invalid_kind"),
          (3, "invalid_name"), (4, "invalid_type"), (5, "invalid_value"),
          (6, "limit_exceeded"), (7, "invalid_phase"),
          (8, "replay_mismatch"), (9, "tampered"), (99, "unknown")]))

# New/canonical baseline ---------------------------------------------------
J0 = Journal(42, 1000).canonical()
H.add(f"(call println_string (call journal_new (const u64 42) (const u64 1000)))",
      J0)
H.res("fmt_canon", f"(call journal_canonical {lit(J0)})", "ok|" + J0)
J_EDGE0 = Journal(0, 0).canonical()
H.add("(call println_string (call journal_new (const u64 0) (const u64 0)))",
      J_EDGE0)
J_EDGE_MAX = Journal(U64MAX, U64MAX).canonical()
H.add(f"(call println_string (call journal_new (const u64 {U64MAX}) "
      f"(const u64 {U64MAX})))", J_EDGE_MAX)

# Positive record flow -----------------------------------------------------
M = Journal(42, 1000)
REC_TEXT = 'hello "world"\nline'
r = model_record(M.canonical(), "model_call", "m1", "string", REC_TEXT)
H.res("fmt_step", f'(call journal_record_string {lit(M.canonical())} '
      f'(call kind_model_call) "m1" {lit(REC_TEXT)})', fmt_step(r))
rec_j = r[1]
M = parse_ok(rec_j)
r = model_record(rec_j, "tool_call", "t1", "string", "ok")
H.res("fmt_step", f'(call journal_record_string {lit(rec_j)} '
      f'(call kind_tool_call) "t1" "ok")', fmt_step(r))
rec_j = r[1]; M = parse_ok(rec_j)
r = model_record(rec_j, "io", "read", "u64", 42)
H.res("fmt_step", f'(call journal_record_u64 {lit(rec_j)} '
      f'(call kind_io) "read" (const u64 42))', fmt_step(r))
rec_j = r[1]; M = parse_ok(rec_j)
r = model_record(rec_j, "tool_call", "flag", "bool", True)
H.res("fmt_step", f'(call journal_record_bool {lit(rec_j)} '
      f'(call kind_tool_call) "flag" (const bool true))', fmt_step(r))
rec_j = r[1]; M = parse_ok(rec_j)
r = model_record_time(rec_j, "clock")
H.res("fmt_step", f'(call journal_record_time {lit(rec_j)} "clock")',
      fmt_step(r))
rec_j = r[1]; M = parse_ok(rec_j)
r = model_record_random(rec_j, "rng1")
H.res("fmt_step", f'(call journal_record_random {lit(rec_j)} "rng1")',
      fmt_step(r))
rec_j = r[1]; M = parse_ok(rec_j)
r = model_record_random(rec_j, "rng2")
H.res("fmt_step", f'(call journal_record_random {lit(rec_j)} "rng2")',
      fmt_step(r))
rec_j = r[1]; M = parse_ok(rec_j)
r = model_record_time(rec_j, "clock2")
H.res("fmt_step", f'(call journal_record_time {lit(rec_j)} "clock2")',
      fmt_step(r))
rec_j = r[1]; M = parse_ok(rec_j)

H.res("fmt_canon", f"(call journal_canonical {lit(rec_j)})", "ok|" + rec_j)
H.res("fmt_verify", f"(call journal_verify {lit(rec_j)})",
      fmt_verify(model_verify(rec_j)))
H.res("fmt_stats", f"(call journal_stats {lit(rec_j)})",
      fmt_stats(model_stats(rec_j)))
H.res("fmt_canon", f"(call journal_canonical {lit(rec_j)})", "ok|" + rec_j)

# Record-side validation negatives ----------------------------------------
H.res("fmt_step", f'(call journal_record_string {lit(rec_j)} (call kind_time) '
      f'"x" "v")', "err|2|kind|0")
H.res("fmt_step", f'(call journal_record_string {lit(rec_j)} "bogus" "x" "v")',
      "err|2|kind|0")
H.res("fmt_step", f'(call journal_record_string {lit(rec_j)} (call kind_io) '
      f'"" "v")', "err|3|name|0")
H.res("fmt_step", f'(call journal_record_string {lit(rec_j)} (call kind_io) '
      f'"bad/name" "v")', "err|3|name|0")
H.res("fmt_step", f'(call journal_record_string {lit(rec_j)} (call kind_io) '
      f'{lit("n" * 65)} "v")', "err|3|name|0")
H.res("fmt_step", f'(call journal_record_string {lit(rec_j)} (call kind_io) '
      f'"big" (call repeat "a" (const u64 4097)))', "err|6|value|0")
H.res("fmt_step", f'(call journal_record_time {lit(rec_j)} "bad name")',
      "err|3|name|0")
H.res("fmt_step", f'(call journal_record_random "" "")', "err|3|name|0")

# Replay phase flow --------------------------------------------------------
br = model_begin_replay(rec_j)
H.res("fmt_journal", f"(call journal_begin_replay {lit(rec_j)})",
      fmt_journal(br))
rep_j = br[1]
H.res("fmt_journal", f"(call journal_begin_replay {lit(rep_j)})",
      "err|7|phase")
H.res("fmt_stats", f"(call journal_stats {lit(rep_j)})",
      fmt_stats(model_stats(rep_j)))
H.res("fmt_canon", f"(call journal_canonical {lit(rep_j)})", "ok|" + rep_j)

expect_seq = [
    ("model_call", "m1", "string"),
    ("tool_call", "t1", "string"),
    ("io", "read", "u64"),
    ("tool_call", "flag", "bool"),
    ("time", "clock", "u64"),
    ("random", "rng1", "u64"),
    ("random", "rng2", "u64"),
    ("time", "clock2", "u64"),
]
for kind, name, vtype in expect_seq:
    rr = model_replay_event(rep_j, kind, name, vtype)
    H.res("fmt_step", f'(call journal_replay_event {lit(rep_j)} '
          f'(call kind_{kind}) "{name}" (call type_{vtype}))', fmt_step(rr))
    rep_j = rr[1]
H.res("fmt_stats", f"(call journal_stats {lit(rep_j)})",
      fmt_stats(model_stats(rep_j)))
H.res("fmt_canon", f"(call journal_canonical {lit(rep_j)})", "ok|" + rep_j)
H.res("fmt_verify", f"(call journal_verify {lit(rep_j)})",
      fmt_verify(model_verify(rep_j)))
H.res("fmt_step", f'(call journal_replay_event {lit(rep_j)} '
      f'(call kind_io) "x" (call type_u64))', "err|8|end|9")
# Record in replay phase and replay in record phase.
H.res("fmt_step", f'(call journal_record_u64 {lit(rep_j)} (call kind_io) '
      f'"x" (const u64 1))', "err|7|phase|0")
H.res("fmt_step", f'(call journal_replay_event {lit(rec_j)} '
      f'(call kind_model_call) "m1" (call type_string))', "err|7|phase|0")
# Expected-kind/name/type mismatches on fresh replay state.
rep0 = model_begin_replay(rec_j)[1]
H.res("fmt_step", f'(call journal_replay_event {lit(rep0)} '
      f'(call kind_io) "m1" (call type_string))', "err|8|kind|1")
H.res("fmt_step", f'(call journal_replay_event {lit(rep0)} '
      f'(call kind_model_call) "other" (call type_string))', "err|8|name|1")
H.res("fmt_step", f'(call journal_replay_event {lit(rep0)} '
      f'(call kind_model_call) "m1" (call type_u64))', "err|8|type|1")
H.res("fmt_step", f'(call journal_replay_event {lit(rep0)} '
      f'"bogus" "m1" (call type_string))', "err|2|kind|0")
H.res("fmt_step", f'(call journal_replay_event {lit(rep0)} '
      f'(call kind_model_call) "bad/na" (call type_string))', "err|3|name|0")
H.res("fmt_step", f'(call journal_replay_event {lit(rep0)} '
      f'(call kind_model_call) "m1" "bogus")', "err|4|type|0")

# Frozen time and random cursor -------------------------------------------
MF = Journal(7, 0)
fj = MF.canonical()
r = model_record_time(fj, "t0")
H.res("fmt_step", f'(call journal_record_time {lit(fj)} "t0")', fmt_step(r))
fj = r[1]
r = model_record_time(fj, "t1")
H.res("fmt_step", f'(call journal_record_time {lit(fj)} "t1")', fmt_step(r))
fj = r[1]
r = model_record_random(fj, "r0")
H.res("fmt_step", f'(call journal_record_random {lit(fj)} "r0")', fmt_step(r))
fj = r[1]
r = model_record_random(fj, "r1")
H.res("fmt_step", f'(call journal_record_random {lit(fj)} "r1")', fmt_step(r))
fj = r[1]
r = model_record_random(fj, "r2")
H.res("fmt_step", f'(call journal_record_random {lit(fj)} "r2")', fmt_step(r))
fj = r[1]
H.res("fmt_stats", f"(call journal_stats {lit(fj)})", fmt_stats(model_stats(fj)))
H.res("fmt_verify", f"(call journal_verify {lit(fj)})",
      fmt_verify(model_verify(fj)))
# Time frozen at u64 max.
MT = Journal(1, U64MAX)
tj = MT.canonical()
r = model_record_time(tj, "max")
H.res("fmt_step", f'(call journal_record_time {lit(tj)} "max")', fmt_step(r))
tj = r[1]
H.res("fmt_verify", f"(call journal_verify {lit(tj)})",
      fmt_verify(model_verify(tj)))

# Tamper detection ---------------------------------------------------------
simple = Journal(123, 500)
sj = simple.canonical()
r = model_record(sj, "model_call", "a", "string", "v")
sj = r[1]
r = model_record_time(sj, "tm")
sj = r[1]
r = model_record_random(sj, "rn")
sj = r[1]
r = model_record(sj, "io", "ok", "bool", True)
sj = r[1]
tj2 = parse_ok(sj)


def raw_event(ev):
    return event_obj(ev)


def tamper_time_value(obj, newval=999):
    j = parse_ok(obj)
    j2 = j.clone()
    for ev in j2.events:
        if ev["kind"] == "time":
            ev["uval"] = newval
            break
    return j2.canonical()


def tamper_random_value(obj, newval=1):
    j = parse_ok(obj)
    j2 = j.clone()
    for ev in j2.events:
        if ev["kind"] == "random":
            ev["uval"] = newval
            break
    return j2.canonical()


def tamper_kind_name(obj):
    j = parse_ok(obj)
    j2 = j.clone()
    j2.events[0]["kind"] = "io"
    j2.events[0]["name"] = "renamed"
    return j2.canonical()


def tamper_cursor(obj):
    j = parse_ok(obj)
    j2 = j.clone()
    j2.cursor = (j2.cursor + 1) & MASK64
    return j2.canonical()


def tamper_seq(obj):
    j = parse_ok(obj)
    j2 = j.clone()
    j2.events[0]["seq"] = 2
    return j2.canonical()


def tamper_digest(obj):
    j = parse_ok(obj)
    dig = digest_of_body(body_json(j.cursor, j.events, j.phase, j.pos,
                                   j.seed, j.time))
    other = ("1" if dig[0] != "1" else "2") + dig[1:]
    return full_json(j.cursor, other, j.events, j.phase, j.pos, j.seed, j.time)


t_time = tamper_time_value(sj)
H.res("fmt_canon", f"(call journal_canonical {lit(t_time)})", "ok|" + t_time)
H.res("fmt_verify", f"(call journal_verify {lit(t_time)})",
      fmt_verify(model_verify(t_time)))
# Replay of tampered journal reaches time event at seq 2.
t_time_rep = model_begin_replay(t_time)[1]
H.res("fmt_step", f'(call journal_replay_event {lit(t_time_rep)} '
      f'(call kind_model_call) "a" (call type_string))', fmt_step(
          model_replay_event(t_time_rep, "model_call", "a", "string")))
t_time_rep2 = model_replay_event(t_time_rep, "model_call", "a", "string")[1]
H.res("fmt_step", f'(call journal_replay_event {lit(t_time_rep2)} '
      f'(call kind_time) "tm" (call type_u64))', "err|9|value|2")

t_rand = tamper_random_value(sj)
H.res("fmt_canon", f"(call journal_canonical {lit(t_rand)})", "ok|" + t_rand)
H.res("fmt_verify", f"(call journal_verify {lit(t_rand)})",
      fmt_verify(model_verify(t_rand)))
t_rand_rep = model_begin_replay(t_rand)[1]
# Advance through model_call/time, then hit random at seq 3.
steps = [("model_call", "a", "string"), ("time", "tm", "u64")]
cur = t_rand_rep
for kind, name, vtype in steps:
    rr = model_replay_event(cur, kind, name, vtype)
    cur = rr[1]
H.res("fmt_step", f'(call journal_replay_event {lit(cur)} '
      f'(call kind_random) "rn" (call type_u64))', "err|9|value|3")

t_kn = tamper_kind_name(sj)
H.res("fmt_canon", f"(call journal_canonical {lit(t_kn)})", "ok|" + t_kn)
H.res("fmt_verify", f"(call journal_verify {lit(t_kn)})",
      fmt_verify(model_verify(t_kn)))
t_kn_rep = model_begin_replay(t_kn)[1]
H.res("fmt_step", f'(call journal_replay_event {lit(t_kn_rep)} '
      f'(call kind_model_call) "a" (call type_string))', "err|8|kind|1")
H.res("fmt_step", f'(call journal_replay_event {lit(t_kn_rep)} '
      f'(call kind_io) "a" (call type_string))', "err|8|name|1")

t_cur = tamper_cursor(sj)
H.res("fmt_canon", f"(call journal_canonical {lit(t_cur)})",
      "err|1|cursor")
t_seq = tamper_seq(sj)
H.res("fmt_canon", f"(call journal_canonical {lit(t_seq)})", "err|1|seq")

t_dig = tamper_digest(sj)
H.res("fmt_canon", f"(call journal_canonical {lit(t_dig)})",
      "err|9|digest")
H.res("fmt_verify", f"(call journal_verify {lit(t_dig)})", "err|9|digest|0")

# Whitespace / key-order / truncated raw tampering.
ws_tamper = sj.replace('"events":', '"events": ', 1)
H.res("fmt_canon", f"(call journal_canonical {lit(ws_tamper)})",
      "err|1|canonical")
obj_for_reorder = json.loads(sj)
ordered = [
    ("journal", obj_for_reorder["journal"]),
    ("time", obj_for_reorder["time"]),
    ("seed", obj_for_reorder["seed"]),
    ("cursor", obj_for_reorder["cursor"]),
    ("digest", obj_for_reorder["digest"]),
    ("phase", obj_for_reorder["phase"]),
    ("pos", obj_for_reorder["pos"]),
    ("events", obj_for_reorder["events"]),
]
reorder_txt = "{" + ",".join(jq(k) + ":" + json.dumps(v, ensure_ascii=False,
                                                    separators=(",", ":"))
                              for k, v in ordered) + "}"
H.res("fmt_canon", f"(call journal_canonical {lit(reorder_txt)})",
      "err|1|canonical")
H.res("fmt_canon", f"(call journal_canonical {lit(sj[:-1])})",
      "err|1|json")
# Raw value tamper without digest recomputation is caught by digest check.
raw_val_tamper = sj.replace('"value":"v"', '"value":"w"', 1)
H.res("fmt_canon", f"(call journal_canonical {lit(raw_val_tamper)})",
      "err|9|digest")

# Capacity and bounds ------------------------------------------------------
nm64 = "n" * 64
m64 = Journal(5, 55)
nm_j = m64.canonical()
r = model_record(nm_j, "tool_call", nm64, "bool", False)
H.res("fmt_step", f'(call journal_record_bool {lit(nm_j)} '
      f'(call kind_tool_call) {lit(nm64)} (const bool false))', fmt_step(r))

b4096 = "a" * 4096
mbig = Journal(8, 88)
bg_j = mbig.canonical()
r = model_record(bg_j, "model_call", "big", "string", b4096)
H.res("fmt_step", f'(call journal_record_string {lit(bg_j)} '
      f'(call kind_model_call) "big" (call repeat "a" (const u64 4096)))',
      fmt_step(r))

mcap = Journal(9, 99)
cap_j = mcap.canonical()
for i in range(MAX_EVENTS):
    rr = model_record(cap_j, "io", f"e{i:02d}", "u64", i)
    cap_j = rr[1]
full16 = cap_j
H.res("fmt_verify", f"(call journal_verify {lit(full16)})",
      fmt_verify(model_verify(full16)))
H.res("fmt_stats", f"(call journal_stats {lit(full16)})",
      fmt_stats(model_stats(full16)))
H.res("fmt_step", f'(call journal_record_u64 {lit(full16)} (call kind_io) '
      f'"overflow" (const u64 16))', "err|6|events|0")
# Replay state near end of capacity: pos 15 -> last event replays, next ends.
full16_rep = model_begin_replay(full16)[1]
full16_rep15 = full16_rep
# Build model state at pos 15 by applying 15 replay steps.
for i in range(MAX_EVENTS - 1):
    rr = model_replay_event(full16_rep15, "io", f"e{i:02d}", "u64")
    full16_rep15 = rr[1]
H.res("fmt_canon", f"(call journal_canonical {lit(full16_rep15)})",
      "ok|" + full16_rep15)
rr = model_replay_event(full16_rep15, "io", "e15", "u64")
H.res("fmt_step", f'(call journal_replay_event {lit(full16_rep15)} '
      f'(call kind_io) "e15" (call type_u64))', fmt_step(rr))
full16_rep16 = rr[1]
H.res("fmt_step", f'(call journal_replay_event {lit(full16_rep16)} '
      f'(call kind_io) "e15" (call type_u64))', "err|8|end|17")

# Journal byte-size limit: 15 large events then a 16th overflows 64 KiB.
mlim = Journal(11, 111)
lim_j = mlim.canonical()
for i in range(MAX_EVENTS - 1):
    rr = model_record(lim_j, "model_call", "n" * MAX_NAME, "string", b4096)
    assert rr[0] == "ok", rr
    lim_j = rr[1]
r = model_record(lim_j, "model_call", "n" * MAX_NAME, "string", b4096)
assert r[0] == "err" and r[2] == "journal", r
H.res("fmt_step", f'(call journal_record_string {lit(lim_j)} '
      f'(call kind_model_call) {lit("n" * MAX_NAME)} '
      f'(call repeat "a" (const u64 4096)))', "err|6|journal|0")
# Oversized input journal is rejected before parsing.
H.res("fmt_canon", f'(call journal_canonical (str.concat {lit(J0)} '
      f'(call repeat " " (const u64 70000))))', "err|6|journal")

# Journal validation negatives --------------------------------------------
def raw_full(cursor, digest, events_raw, phase, pos, seed, time):
    return ('{"cursor":' + str(cursor) + ',"digest":' + jq(digest) +
            ',"events":' + events_raw + ',"journal":' + jq(TAG) +
            ',"phase":' + jq(phase) + ',"pos":' + str(pos) +
            ',"seed":' + str(seed) + ',"time":' + str(time) + "}")


def raw_body(cursor, events_raw, phase, pos, seed, time):
    return ('{"cursor":' + str(cursor) + ',"events":' + events_raw +
            ',"journal":' + jq(TAG) + ',"phase":' + jq(phase) +
            ',"pos":' + str(pos) + ',"seed":' + str(seed) +
            ',"time":' + str(time) + "}")


def raw_journal(events_inner="", cursor=0, phase=PHASE_RECORD, pos=0,
                seed=1, time=2):
    events_raw = "[" + events_inner + "]"
    body = raw_body(cursor, events_raw, phase, pos, seed, time)
    return raw_full(cursor, digest_of_body(body), events_raw, phase, pos,
                    seed, time)


def canon_err(text):
    expected = fmt_canon(model_canonical(text))
    H.res("fmt_canon", f"(call journal_canonical {lit(text)})", expected)


canon_err("")
# The helper above uses model_canonical directly for exact detail matching.
canon_err("{")
canon_err("[]")
canon_err('{"journal":"anlang.journal/1"}')
canon_err('{"cursor":0,"digest":"' + ZERO_DIGEST + '","events":[],'
          '"journal":"bad","phase":"record","pos":0,"seed":0,"time":0}')
canon_err(raw_journal(phase="idle"))
canon_err(raw_journal(seed=-1))
canon_err(raw_journal(time=-1))
canon_err(raw_journal(cursor=-1))
canon_err(raw_journal(pos=-1))
bad_digest = raw_journal().replace(ZERO_DIGEST, "XYZ")
canon_err(bad_digest)
canon_err('{"cursor":0,"digest":"' + ZERO_DIGEST + '","events":{},'
          '"journal":"anlang.journal/1","phase":"record","pos":0,'
          '"seed":0,"time":0}')
# Event-level defects with valid framing/digest.
def event_raw(kind="io", name="x", seq=1, vtype="u64", value="1"):
    return ('{"kind":' + jq(kind) + ',"name":' + jq(name) + ',"seq":' +
            str(seq) + ',"type":' + jq(vtype) + ',"value":' + value + "}")


canon_err(raw_journal(event_raw(kind="bogus")))
canon_err(raw_journal(event_raw(name="bad/name")))
canon_err(raw_journal(event_raw(seq=2)))
canon_err(raw_journal(event_raw(vtype="f64")))
canon_err(raw_journal(event_raw(kind="time", vtype="string", value='"x"')))
canon_err(raw_journal(event_raw(vtype="string", value="1")))
canon_err(raw_journal(event_raw(vtype="u64", value='"x"')))
canon_err(raw_journal(event_raw(vtype="bool", value="1")))
canon_err(raw_journal(event_raw(kind="time", vtype="u64", value='"1"')))
canon_err(raw_journal(event_raw(vtype="string",
                                value=jq("b" * (MAX_VALUE + 1)))))
canon_err(raw_journal('{"kind":"io","name":"x","seq":1,"type":"u64"}'))
# 17 events canonical -> limit_exceeded.
ev17 = ",".join(event_raw(seq=i + 1) for i in range(MAX_EVENTS + 1))
canon_err(raw_journal(ev17))
# Phase invariants.
canon_err(raw_journal(phase=PHASE_RECORD, pos=1))
canon_err(raw_journal(phase=PHASE_RECORD, cursor=1))
canon_err(raw_journal(phase=PHASE_REPLAY, pos=2))
canon_err(raw_journal(event_raw(kind="random"), phase=PHASE_REPLAY,
                      cursor=1, pos=0))
canon_err(raw_journal(event_raw(kind="random"), phase=PHASE_REPLAY,
                      cursor=0, pos=1))
# Valid replay state at pos 0 with one random event needs cursor 0.
ok_rep_rand = raw_journal(event_raw(kind="random"), phase=PHASE_REPLAY,
                          cursor=0, pos=0)
H.res("fmt_canon", f"(call journal_canonical {lit(ok_rep_rand)})",
      "ok|" + ok_rep_rand)

# Cross-module import ------------------------------------------------------
def cross_expected():
    m = Journal(99, 2024)
    cj = m.canonical()
    r1 = model_record(cj, "tool_call", "ping", "string", "pong\n")
    cj = r1[1]
    r2 = model_record_time(cj, "now")
    cj = r2[1]
    r3 = model_record_random(cj, "coin")
    cj = r3[1]
    rep = model_begin_replay(cj)[1]
    s = []
    cur = rep
    for kind, name, vtype in [("tool_call", "ping", "string"),
                              ("time", "now", "u64"),
                              ("random", "coin", "u64")]:
        rr = model_replay_event(cur, kind, name, vtype)
        cur = rr[1]
        val = rr[6]
        if vtype == "string":
            s.append(jq(val))
        elif vtype == "u64":
            s.append(str(val))
        else:
            s.append(bool_str(val))
    v = model_verify(cj)
    return cj, "|".join(s), fmt_verify(v), fmt_stats(model_stats(cj))


CROSS_SEED, CROSS_REPLAY, CROSS_VERIFY, CROSS_STATS = cross_expected()
H.add("(call println_string (call cross_build))", CROSS_SEED)
H.add("(call println_string (call cross_replay (call cross_build)))",
      CROSS_REPLAY)
H.add("(call println_string (call cross_verify (call cross_build)))",
      CROSS_VERIFY)
H.add("(call println_string (call cross_stats (call cross_build)))",
      CROSS_STATS)

HELPER_SRC = f'''(anl 1 (module journal_helper)
  (import "{JOURNAL}" (only
    journal_new journal_begin_replay journal_record_string journal_record_time
    journal_record_random journal_replay_event journal_verify journal_stats
    kind_tool_call kind_time kind_random type_string type_u64
    step_result journal_result verify_result stats_result))
  (import "{ROOT / 'anlang' / 'lib' / 'std' / 'json.anl'}" (only quote))
  (fn h_bool_str (params (b bool)) (ret string) (effects)
    (if b (do (return "true")) (do))
    (return "false"))
  (fn cross_build (params) (ret string) (effects alloc)
    (let r1 (call journal_record_string
      (call journal_new (const u64 99) (const u64 2024))
      (call kind_tool_call) "ping" "pong\\n"))
    (let j1 (match r1
      (ok j1v s1 k1 n1 t1 sv1 uv1 bv1) j1v
      (err c1 d1 q1) ""))
    (let r2 (call journal_record_time j1 "now"))
    (let j2 (match r2
      (ok j2v s2 k2 n2 t2 sv2 uv2 bv2) j2v
      (err c2 d2 q2) ""))
    (let r3 (call journal_record_random j2 "coin"))
    (return (match r3
      (ok j3v s3 k3 n3 t3 sv3 uv3 bv3) j3v
      (err c3 d3 q3) "")))
  (fn cross_replay (params (seed string)) (ret string) (effects alloc)
    (let b (call journal_begin_replay seed))
    (let j0 (match b
      (ok bj) bj
      (err bc bd) ""))
    (let r1 (call journal_replay_event j0 (call kind_tool_call) "ping" (call type_string)))
    (let j1 (match r1 (ok j1a s1 k1 n1 t1 sv1 uv1 bv1) j1a (err c1 d1 q1) ""))
    (let r1v (call journal_replay_event j0 (call kind_tool_call) "ping" (call type_string)))
    (let v1 (match r1v
      (ok j1b s1b k1b n1b t1b sv1b uv1b bv1b) (call quote sv1b)
      (err c1b d1b q1b) "ERR"))
    (let r2 (call journal_replay_event j1 (call kind_time) "now" (call type_u64)))
    (let j2 (match r2 (ok j2a s2 k2 n2 t2 sv2 uv2 bv2) j2a (err c2 d2 q2) ""))
    (let r2v (call journal_replay_event j1 (call kind_time) "now" (call type_u64)))
    (let v2 (match r2v
      (ok j2b s2b k2b n2b t2b sv2b uv2b bv2b) (str.from_u64 uv2b)
      (err c2b d2b q2b) "ERR"))
    (let r3 (call journal_replay_event j2 (call kind_random) "coin" (call type_u64)))
    (let j3 (match r3
      (ok j3a s3 k3 n3 t3 sv3 uv3 bv3) j3a
      (err c3 d3 q3) ""))
    (let r3v (call journal_replay_event j2 (call kind_random) "coin" (call type_u64)))
    (let v3 (match r3v
      (ok j3b s3b k3b n3b t3b sv3b uv3b bv3b) (str.from_u64 uv3b)
      (err c3b d3b q3b) "ERR"))
    (return (str.concat v1 (str.concat "|" (str.concat v2 (str.concat "|" v3))))))
  (fn cross_verify (params (seed string)) (ret string) (effects alloc)
    (let v (call journal_verify seed))
    (return (match v
      (ok ev ra dg) (str.concat "ok|" (str.concat (str.from_u64 ev) (str.concat "|" (str.concat (str.from_u64 ra) (str.concat "|" dg)))))
      (err vc vd vs) (str.concat "err|" (str.concat (str.from_u64 vc) (str.concat "|" vd))))))
  (fn cross_stats (params (seed string)) (ret string) (effects alloc)
    (let s (call journal_stats seed))
    (return (match s
      (ok ev mc tc io te ra cu po by) (str.concat "ok|" (str.concat (str.from_u64 ev) (str.concat "|" (str.concat (str.from_u64 mc) (str.concat "|" (str.concat (str.from_u64 tc) (str.concat "|" (str.concat (str.from_u64 io) (str.concat "|" (str.concat (str.from_u64 te) (str.concat "|" (str.concat (str.from_u64 ra) (str.concat "|" (str.concat (str.from_u64 cu) (str.concat "|" (str.concat (str.from_u64 po) (str.concat "|" (str.from_u64 by))))))))))))))))))
      (err sc sd) (str.concat "err|" (str.concat (str.from_u64 sc) (str.concat "|" sd))))))
)
'''
HELPER = TMP / "journal_helper.anl"
HELPER.write_text(HELPER_SRC, encoding="utf-8")

FORMAT_HELPERS = r'''
  (fn bool_str_h (params (b bool)) (ret string) (effects)
    (if b (do (return "true")) (do))
    (return "false"))

  (fn h_err2 (params (code u64) (detail string)) (ret string) (effects alloc)
    (let out "err|")
    (set out (str.concat out (str.from_u64 code)))
    (set out (str.concat out "|"))
    (set out (str.concat out detail))
    (return out))

  (fn h_err3 (params (code u64) (detail string) (seq u64)) (ret string) (effects alloc)
    (let out (call h_err2 code detail))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 seq)))
    (return out))

  (fn fmt_canon (params (r canonical_result)) (ret string) (effects alloc)
    (return (match r
      (ok canonical) (str.concat "ok|" canonical)
      (err code detail) (call h_err2 code detail))))

  (fn fmt_journal (params (r journal_result)) (ret string) (effects alloc)
    (return (match r
      (ok journal) (str.concat "ok|" journal)
      (err code detail) (call h_err2 code detail))))

  (fn h_step_ok (params (journal string) (seq u64) (kind string) (name string)
                        (vtype string) (sval string) (uval u64) (bval bool))
    (ret string) (effects alloc)
    (let v "")
    (if (str.eq vtype "string") (do (set v (call quote sval))) (do))
    (if (str.eq vtype "u64") (do (set v (str.from_u64 uval))) (do))
    (if (str.eq vtype "bool") (do (set v (call bool_str_h bval))) (do))
    (let out "ok|")
    (set out (str.concat out (str.from_u64 seq)))
    (set out (str.concat out "|"))
    (set out (str.concat out kind))
    (set out (str.concat out "|"))
    (set out (str.concat out name))
    (set out (str.concat out "|"))
    (set out (str.concat out vtype))
    (set out (str.concat out "|"))
    (set out (str.concat out v))
    (set out (str.concat out "|"))
    (set out (str.concat out journal))
    (return out))

  (fn fmt_step (params (r step_result)) (ret string) (effects alloc)
    (return (match r
      (ok journal seq kind name vtype sval uval bval)
        (call h_step_ok journal seq kind name vtype sval uval bval)
      (err code detail seq)
        (call h_err3 code detail seq))))

  (fn h_verify_ok (params (events u64) (random_events u64) (digest string))
    (ret string) (effects alloc)
    (let out "ok|")
    (set out (str.concat out (str.from_u64 events)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 random_events)))
    (set out (str.concat out "|"))
    (set out (str.concat out digest))
    (return out))

  (fn fmt_verify (params (r verify_result)) (ret string) (effects alloc)
    (return (match r
      (ok events random_events digest)
        (call h_verify_ok events random_events digest)
      (err code detail seq)
        (call h_err3 code detail seq))))

  (fn h_stats_ok (params (events u64) (model_calls u64) (tool_calls u64)
                         (io_events u64) (time_events u64) (random_events u64)
                         (cursor u64) (pos u64) (bytes u64))
    (ret string) (effects alloc)
    (let out "ok|")
    (set out (str.concat out (str.from_u64 events)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 model_calls)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 tool_calls)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 io_events)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 time_events)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 random_events)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 cursor)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 pos)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 bytes)))
    (return out))

  (fn fmt_stats (params (r stats_result)) (ret string) (effects alloc)
    (return (match r
      (ok events model_calls tool_calls io_events time_events random_events cursor pos bytes)
        (call h_stats_ok events model_calls tool_calls io_events time_events
          random_events cursor pos bytes)
      (err code detail)
        (call h_err2 code detail))))

  (fn h_append_piece (params (out string) (piece string)) (ret string) (effects alloc)
    (return (str.concat out (str.concat "|" piece))))

  (fn constants_summary (params) (ret string) (effects alloc)
    (let out (call tag_journal))
    (set out (call h_append_piece out (str.from_u64 (call max_events))))
    (set out (call h_append_piece out (str.from_u64 (call max_journal_bytes))))
    (set out (call h_append_piece out (str.from_u64 (call max_name_len))))
    (set out (call h_append_piece out (str.from_u64 (call max_value_len))))
    (set out (call h_append_piece out (call phase_record)))
    (set out (call h_append_piece out (call phase_replay)))
    (set out (call h_append_piece out (call kind_model_call)))
    (set out (call h_append_piece out (call kind_tool_call)))
    (set out (call h_append_piece out (call kind_io)))
    (set out (call h_append_piece out (call kind_time)))
    (set out (call h_append_piece out (call kind_random)))
    (set out (call h_append_piece out (call type_string)))
    (set out (call h_append_piece out (call type_u64)))
    (set out (call h_append_piece out (call type_bool)))
    (return out))

  (fn error_names_summary (params) (ret string) (effects alloc)
    (let out (str.concat "0:" (call error_name (const u64 0))))
    (set out (call h_append_piece out (str.concat "1:" (call error_name (const u64 1)))))
    (set out (call h_append_piece out (str.concat "2:" (call error_name (const u64 2)))))
    (set out (call h_append_piece out (str.concat "3:" (call error_name (const u64 3)))))
    (set out (call h_append_piece out (str.concat "4:" (call error_name (const u64 4)))))
    (set out (call h_append_piece out (str.concat "5:" (call error_name (const u64 5)))))
    (set out (call h_append_piece out (str.concat "6:" (call error_name (const u64 6)))))
    (set out (call h_append_piece out (str.concat "7:" (call error_name (const u64 7)))))
    (set out (call h_append_piece out (str.concat "8:" (call error_name (const u64 8)))))
    (set out (call h_append_piece out (str.concat "9:" (call error_name (const u64 9)))))
    (set out (call h_append_piece out (str.concat "99:" (call error_name (const u64 99)))))
    (return out))
'''

IMPORTS = f'''
  (import "{JOURNAL}" (only
    journal_new journal_canonical journal_begin_replay
    journal_record_string journal_record_u64 journal_record_bool
    journal_record_time journal_record_random journal_replay_event
    journal_verify journal_stats error_name
    max_events max_journal_bytes max_name_len max_value_len tag_journal
    phase_record phase_replay kind_model_call kind_tool_call kind_io kind_time
    kind_random type_string type_u64 type_bool
    canonical_result journal_result step_result stats_result verify_result))
  (import "{HELPER}" (only
    cross_build cross_replay cross_verify cross_stats))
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
        source_text = JOURNAL.read_text(encoding="utf-8")
        for forbidden in ("unsafe", "ptr."):
            if forbidden in source_text:
                raise SystemExit(f"agent_journal.anl contains forbidden token {forbidden!r}")
        print("agent_journal.anl source check: no unsafe/ptr.* tokens")

        expected = H.expected
        exp_bytes = [e.encode("utf-8") for e in expected]

        interp_lines = run_interpreter_all(H.stmts, expected)

        full_src = TMP / "agent_journal_full.anl"
        full_src.write_bytes(render_program("agent_journal_full", H.stmts).encode("latin-1"))
        exe = TMP / "agent_journal_full"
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

        print(f"agent journal smoke ok: {len(expected)} checks "
              "(typed events/frozen time/random cursor/replay/tamper/capacity/canonical/cross-module) "
              "interpreter+native parity, deterministic serialization, ASan/LSan clean")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
