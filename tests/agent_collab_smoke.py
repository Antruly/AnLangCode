#!/usr/bin/env python3
"""Agent collaboration smoke test (std.agent_collab).

Verifies named bounded channels, typed messages (string/u64/bool), controlled
request/accept/reject handoffs, a shared task queue with owner/status/priority
and deterministic ordering, backpressure, canonical `anlang.collab/1`
serialization, sequence-addressable history and statistics on both the
reference interpreter and the native backend (with ASan/LSan).

Expected outputs come from an independent Python reference model and are
compared byte-for-byte.
"""
import copy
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

TMP = Path(tempfile.mkdtemp(prefix="anlcollab-"))
COLLAB = ROOT / "anlang" / "lib" / "std" / "agent_collab.anl"
STRING = ROOT / "anlang" / "lib" / "std" / "string.anl"
JSONLIB = ROOT / "anlang" / "lib" / "std" / "json.anl"

CODES = {
    "ok": 0,
    "invalid_state": 1,
    "invalid_argument": 2,
    "invalid_channel": 3,
    "invalid_task": 4,
    "not_found": 5,
    "backpressure": 6,
    "denied": 7,
    "conflict": 8,
    "limit_exceeded": 9,
    "invalid_status": 10,
}
MAX_CHANNELS = 8
MAX_TASKS = 8
MAX_CHANNEL_CAP = 8
MAX_HISTORY = 64
MAX_MSG_LEN = 4096
MAX_NAME = 64
MAX_AGENT = 64
MAX_TASK = 64
MAX_STATE = 262144
TAG = "anlang.collab/1"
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


def valid_name(s, maxlen):
    if not s or len(s.encode("utf-8")) > maxlen:
        return False
    allowed = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-")
    return all(b in allowed for b in s.encode("utf-8"))


def bool_lit(b):
    return "true" if b else "false"


def msg_obj(m):
    t = m["kind"]
    if t == "string":
        body = jq(m["value"])
    elif t == "u64":
        body = str(m["value"])
    else:
        body = bool_lit(m["value"])
    return ('{"body":' + body + ',"channel":' + jq(m["channel"]) +
            ',"kind":' + jq(t) + ',"seq":' + str(m["seq"]) +
            ',"sender":' + jq(m["sender"]) + "}")


def channel_obj(c):
    return ('{"cap":' + str(c["cap"]) + ',"messages":[' +
            ",".join(msg_obj(m) for m in c["messages"]) +
            '],"name":' + jq(c["name"]) + "}")


def event_obj(e):
    return ('{"agent":' + jq(e["agent"]) + ',"channel":' + jq(e["channel"]) +
            ',"detail":' + jq(e["detail"]) + ',"kind":' + jq(e["kind"]) +
            ',"seq":' + str(e["seq"]) + ',"task":' + jq(e["task"]) + "}")


def task_obj(t):
    return ('{"handoff":' + jq(t["handoff"]) + ',"id":' + jq(t["id"]) +
            ',"owner":' + jq(t["owner"]) + ',"priority":' + str(t["priority"]) +
            ',"status":' + jq(t["status"]) + ',"version":' + str(t["version"]) + "}")


def payload_of(kind, value):
    if kind == "string":
        return value
    if kind == "u64":
        return str(value)
    return bool_lit(value)


class Model:
    def __init__(self):
        self.channels = {}
        self.tasks = {}
        self.history = []

    def clone(self):
        m = Model()
        m.channels = copy.deepcopy(self.channels)
        m.tasks = copy.deepcopy(self.tasks)
        m.history = copy.deepcopy(self.history)
        return m

    def commit(self, c):
        self.channels = c.channels
        self.tasks = c.tasks
        self.history = c.history

    def ordered_channels(self):
        return sorted(self.channels.values(), key=lambda c: c["name"].encode("utf-8"))

    def ordered_tasks(self):
        return sorted(self.tasks.values(),
                      key=lambda t: (-t["priority"], t["id"].encode("utf-8")))

    def state(self):
        return ('{"channels":[' +
                ",".join(channel_obj(c) for c in self.ordered_channels()) +
                '],"format":"' + TAG + '","history":[' +
                ",".join(event_obj(e) for e in self.history) +
                '],"tasks":[' +
                ",".join(task_obj(t) for t in self.ordered_tasks()) + "]}")

    def _event(self, c, agent, channel, detail, kind, task):
        seq = len(c.history) + 1
        c.history.append({
            "agent": agent, "channel": channel, "detail": detail,
            "kind": kind, "seq": seq, "task": task,
        })
        return seq

    def channel_create(self, channel, cap, agent):
        if not valid_name(channel, MAX_NAME):
            return ("err", CODES["invalid_channel"], "name")
        if not valid_name(agent, MAX_AGENT):
            return ("err", CODES["invalid_argument"], "agent")
        if cap == 0:
            return ("err", CODES["invalid_channel"], "cap")
        if cap > MAX_CHANNEL_CAP:
            return ("err", CODES["limit_exceeded"], "cap")
        if channel in self.channels:
            return ("err", CODES["conflict"], "channel")
        if len(self.channels) >= MAX_CHANNELS:
            return ("err", CODES["limit_exceeded"], "channels")
        if len(self.history) >= MAX_HISTORY:
            return ("err", CODES["limit_exceeded"], "history")
        c = self.clone()
        c.channels[channel] = {"name": channel, "cap": cap, "messages": []}
        seq = c._event(c, agent, channel, str(cap), "channel_created", "")
        out = c.state()
        if len(out.encode("utf-8")) > MAX_STATE:
            return ("err", CODES["limit_exceeded"], "state")
        self.commit(c)
        return ("ok", out, seq)

    def send(self, channel, sender, kind, value):
        if not valid_name(channel, MAX_NAME):
            return ("err", CODES["invalid_channel"], "name")
        if not valid_name(sender, MAX_AGENT):
            return ("err", CODES["invalid_argument"], "sender")
        if kind == "string" and len(value.encode("utf-8")) > MAX_MSG_LEN:
            return ("err", CODES["limit_exceeded"], "body")
        if channel not in self.channels:
            return ("err", CODES["not_found"], "channel")
        ch = self.channels[channel]
        if len(ch["messages"]) >= ch["cap"]:
            return ("err", CODES["backpressure"], "channel")
        if len(self.history) >= MAX_HISTORY:
            return ("err", CODES["limit_exceeded"], "history")
        c = self.clone()
        seq = len(c.history) + 1
        c.channels[channel]["messages"].append({
            "kind": kind, "value": value, "channel": channel,
            "seq": seq, "sender": sender,
        })
        c._event(c, sender, channel, payload_of(kind, value), "message_sent", "")
        out = c.state()
        if len(out.encode("utf-8")) > MAX_STATE:
            return ("err", CODES["limit_exceeded"], "state")
        self.commit(c)
        return ("ok", out, seq)

    def recv(self, channel, receiver):
        if not valid_name(channel, MAX_NAME):
            return ("err", CODES["invalid_channel"], "name")
        if not valid_name(receiver, MAX_AGENT):
            return ("err", CODES["invalid_argument"], "receiver")
        if channel not in self.channels:
            return ("err", CODES["not_found"], "channel")
        ch = self.channels[channel]
        if not ch["messages"]:
            return ("err", CODES["not_found"], "message")
        if len(self.history) >= MAX_HISTORY:
            return ("err", CODES["limit_exceeded"], "history")
        c = self.clone()
        m = c.channels[channel]["messages"].pop(0)
        seq = len(c.history) + 1
        c._event(c, receiver, channel, payload_of(m["kind"], m["value"]),
                 "message_received", "")
        out = c.state()
        if len(out.encode("utf-8")) > MAX_STATE:
            return ("err", CODES["limit_exceeded"], "state")
        self.commit(c)
        variant = {"string": "ok_string", "u64": "ok_u64", "bool": "ok_bool"}[m["kind"]]
        return (variant, out, seq, m["seq"], m["sender"], m["value"])

    def task_create(self, task, priority, agent):
        if not valid_name(task, MAX_TASK):
            return ("err", CODES["invalid_task"], "id")
        if not valid_name(agent, MAX_AGENT):
            return ("err", CODES["invalid_argument"], "agent")
        if task in self.tasks:
            return ("err", CODES["conflict"], "task")
        if len(self.tasks) >= MAX_TASKS:
            return ("err", CODES["limit_exceeded"], "tasks")
        if len(self.history) >= MAX_HISTORY:
            return ("err", CODES["limit_exceeded"], "history")
        c = self.clone()
        c.tasks[task] = {
            "handoff": "", "id": task, "owner": "", "priority": priority,
            "status": "open", "version": 1,
        }
        seq = c._event(c, agent, "", str(priority), "task_created", task)
        out = c.state()
        if len(out.encode("utf-8")) > MAX_STATE:
            return ("err", CODES["limit_exceeded"], "state")
        self.commit(c)
        return ("ok", out, seq)

    def task_claim(self, task, agent):
        if not valid_name(task, MAX_TASK):
            return ("err", CODES["invalid_task"], "id")
        if not valid_name(agent, MAX_AGENT):
            return ("err", CODES["invalid_argument"], "agent")
        if task not in self.tasks:
            return ("err", CODES["not_found"], "task")
        t = self.tasks[task]
        if t["status"] != "open":
            return ("err", CODES["invalid_status"], "transition")
        if len(self.history) >= MAX_HISTORY:
            return ("err", CODES["limit_exceeded"], "history")
        c = self.clone()
        ct = c.tasks[task]
        ct["status"] = "active"
        ct["owner"] = agent
        ct["version"] += 1
        seq = c._event(c, agent, "", "active", "task_claimed", task)
        out = c.state()
        if len(out.encode("utf-8")) > MAX_STATE:
            return ("err", CODES["limit_exceeded"], "state")
        self.commit(c)
        return ("ok", out, seq)

    def task_set_status(self, task, agent, status):
        if not valid_name(task, MAX_TASK):
            return ("err", CODES["invalid_task"], "id")
        if not valid_name(agent, MAX_AGENT):
            return ("err", CODES["invalid_argument"], "owner")
        if status not in ("open", "active", "blocked", "done"):
            return ("err", CODES["invalid_status"], "status")
        if task not in self.tasks:
            return ("err", CODES["not_found"], "task")
        t = self.tasks[task]
        if t["owner"] != agent:
            return ("err", CODES["denied"], "owner")
        if t["handoff"] != "":
            return ("err", CODES["conflict"], "handoff")
        allowed = (t["status"] == "active" and status in ("blocked", "done")) or \
                  (t["status"] == "blocked" and status in ("active", "done"))
        if not allowed:
            return ("err", CODES["invalid_status"], "transition")
        if len(self.history) >= MAX_HISTORY:
            return ("err", CODES["limit_exceeded"], "history")
        c = self.clone()
        ct = c.tasks[task]
        ct["status"] = status
        ct["version"] += 1
        seq = c._event(c, agent, "", status, "task_status_changed", task)
        out = c.state()
        if len(out.encode("utf-8")) > MAX_STATE:
            return ("err", CODES["limit_exceeded"], "state")
        self.commit(c)
        return ("ok", out, seq)

    def handoff_request(self, task, from_agent, to_agent):
        if not valid_name(task, MAX_TASK):
            return ("err", CODES["invalid_task"], "id")
        if not valid_name(from_agent, MAX_AGENT):
            return ("err", CODES["invalid_argument"], "from")
        if not valid_name(to_agent, MAX_AGENT):
            return ("err", CODES["invalid_argument"], "to")
        if from_agent == to_agent:
            return ("err", CODES["invalid_argument"], "to")
        if task not in self.tasks:
            return ("err", CODES["not_found"], "task")
        t = self.tasks[task]
        if t["owner"] != from_agent:
            return ("err", CODES["denied"], "owner")
        if t["handoff"] != "":
            return ("err", CODES["conflict"], "handoff")
        if t["status"] not in ("active", "blocked"):
            return ("err", CODES["invalid_status"], "transition")
        if len(self.history) >= MAX_HISTORY:
            return ("err", CODES["limit_exceeded"], "history")
        c = self.clone()
        ct = c.tasks[task]
        ct["handoff"] = to_agent
        ct["version"] += 1
        seq = c._event(c, from_agent, "", to_agent, "handoff_requested", task)
        out = c.state()
        if len(out.encode("utf-8")) > MAX_STATE:
            return ("err", CODES["limit_exceeded"], "state")
        self.commit(c)
        return ("ok", out, seq)

    def handoff_accept(self, task, agent):
        if not valid_name(task, MAX_TASK):
            return ("err", CODES["invalid_task"], "id")
        if not valid_name(agent, MAX_AGENT):
            return ("err", CODES["invalid_argument"], "agent")
        if task not in self.tasks:
            return ("err", CODES["not_found"], "task")
        t = self.tasks[task]
        if t["handoff"] == "":
            return ("err", CODES["conflict"], "handoff")
        if t["handoff"] != agent:
            return ("err", CODES["denied"], "handoff")
        if len(self.history) >= MAX_HISTORY:
            return ("err", CODES["limit_exceeded"], "history")
        c = self.clone()
        ct = c.tasks[task]
        prev_owner = ct["owner"]
        ct["owner"] = agent
        ct["handoff"] = ""
        ct["version"] += 1
        seq = c._event(c, agent, "", prev_owner, "handoff_accepted", task)
        out = c.state()
        if len(out.encode("utf-8")) > MAX_STATE:
            return ("err", CODES["limit_exceeded"], "state")
        self.commit(c)
        return ("ok", out, seq)

    def handoff_reject(self, task, agent):
        if not valid_name(task, MAX_TASK):
            return ("err", CODES["invalid_task"], "id")
        if not valid_name(agent, MAX_AGENT):
            return ("err", CODES["invalid_argument"], "agent")
        if task not in self.tasks:
            return ("err", CODES["not_found"], "task")
        t = self.tasks[task]
        if t["handoff"] == "":
            return ("err", CODES["conflict"], "handoff")
        if t["handoff"] != agent:
            return ("err", CODES["denied"], "handoff")
        if len(self.history) >= MAX_HISTORY:
            return ("err", CODES["limit_exceeded"], "history")
        c = self.clone()
        ct = c.tasks[task]
        owner = ct["owner"]
        ct["handoff"] = ""
        ct["version"] += 1
        seq = c._event(c, agent, "", owner, "handoff_rejected", task)
        out = c.state()
        if len(out.encode("utf-8")) > MAX_STATE:
            return ("err", CODES["limit_exceeded"], "state")
        self.commit(c)
        return ("ok", out, seq)

    def channel_get(self, channel):
        if not valid_name(channel, MAX_NAME):
            return ("err", CODES["invalid_channel"], "name")
        if channel not in self.channels:
            return ("err", CODES["not_found"], "channel")
        return ("ok", channel_obj(self.channels[channel]))

    def channel_list(self):
        rows = self.ordered_channels()
        return ("ok", "[" + ",".join(channel_obj(c) for c in rows) + "]", len(rows))

    def task_get(self, task):
        if not valid_name(task, MAX_TASK):
            return ("err", CODES["invalid_task"], "id")
        if task not in self.tasks:
            return ("err", CODES["not_found"], "task")
        return ("ok", task_obj(self.tasks[task]))

    def task_list(self):
        rows = self.ordered_tasks()
        return ("ok", "[" + ",".join(task_obj(t) for t in rows) + "]", len(rows))

    def task_list_status(self, status):
        if status not in ("open", "active", "blocked", "done"):
            return ("err", CODES["invalid_status"], "status")
        rows = [t for t in self.ordered_tasks() if t["status"] == status]
        return ("ok", "[" + ",".join(task_obj(t) for t in rows) + "]", len(rows))

    def history_get(self, seq):
        if seq < 1 or seq > len(self.history):
            return ("err", CODES["not_found"], "seq")
        return ("ok", event_obj(self.history[seq - 1]))

    def history_list(self):
        return ("ok", "[" + ",".join(event_obj(e) for e in self.history) + "]",
                len(self.history))

    def history_count(self):
        return ("ok", len(self.history))

    def stats(self):
        msgs = sum(len(c["messages"]) for c in self.channels.values())
        counts = {s: 0 for s in ("open", "active", "blocked", "done")}
        pending = 0
        for t in self.tasks.values():
            counts[t["status"]] += 1
            if t["handoff"] != "":
                pending += 1
        return ("ok", len(self.channels), msgs, len(self.tasks),
                counts["open"], counts["active"], counts["blocked"],
                counts["done"], pending, len(self.history),
                len(self.state().encode("utf-8")))


def fmt_col(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return f"ok|{r[2]}|{r[1]}"


def fmt_recv(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    kind = r[0]
    _, state, seq, msg_seq, sender, value = r
    if kind == "ok_string":
        v = jq(value)
    elif kind == "ok_u64":
        v = str(value)
    else:
        v = bool_lit(value)
    return f"{kind}|{seq}|{msg_seq}|{sender}|{v}|{state}"


def fmt_item(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return f"ok|{r[1]}"


def fmt_list(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return f"ok|{r[2]}|{r[1]}"


# stats tuple starts with "ok" at r[0]
def fmt_stats_ok(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return "ok|" + "|".join(str(x) for x in r[1:])


def fmt_count(r):
    if r[0] == "err":
        return f"err|{r[1]}|{r[2]}"
    return f"ok|{r[1]}"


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
const_expected = (f"{TAG}|{MAX_CHANNELS}|{MAX_TASKS}|{MAX_CHANNEL_CAP}|"
                  f"{MAX_HISTORY}|{MAX_MSG_LEN}|{MAX_NAME}|{MAX_AGENT}|"
                  f"{MAX_TASK}|{MAX_STATE}")
H.add("(call println_string (call constants_summary))", const_expected)
H.add("(call println_string (call error_names_summary))",
      "|".join(f"{c}:{n}" for c, n in [
          (0, "ok"), (1, "invalid_state"), (2, "invalid_argument"),
          (3, "invalid_channel"), (4, "invalid_task"), (5, "not_found"),
          (6, "backpressure"), (7, "denied"), (8, "conflict"),
          (9, "limit_exceeded"), (10, "invalid_status"), (99, "unknown")]))

# New state and canonical validation --------------------------------------
s0 = M.state()
H.res("fmt_canon", "(call collab_canonical (call collab_new))", "ok|" + s0)
H.add("(call println_string (call collab_new))", s0)
H.res("fmt_count", f"(call history_count {lit(s0)})", "ok|0")
H.res("fmt_stats", f"(call collab_stats {lit(s0)})", fmt_stats_ok(M.stats()))
H.res("fmt_list", f"(call channel_list {lit(s0)})", fmt_list(M.channel_list()))
H.res("fmt_list", f"(call task_list {lit(s0)})", fmt_list(M.task_list()))
H.res("fmt_list", f"(call history_list {lit(s0)})", fmt_list(M.history_list()))

# Positive channel/message/queue/handoff flow ------------------------------
s = M.state()
r = M.channel_create("jobs", 2, "alice")
H.res("fmt_col", f'(call channel_create {lit(s)} "jobs" (const u64 2) "alice")',
      fmt_col(r))
s1 = M.state()
H.res("fmt_canon", f"(call collab_canonical {lit(s1)})", "ok|" + s1)
H.res("fmt_item", f'(call channel_get {lit(s1)} "jobs")', fmt_item(M.channel_get("jobs")))
H.res("fmt_list", f"(call channel_list {lit(s1)})", fmt_list(M.channel_list()))
H.res("fmt_stats", f"(call collab_stats {lit(s1)})", fmt_stats_ok(M.stats()))

s = M.state()
r = M.send("jobs", "alice", "string", "hello")
H.res("fmt_col", f'(call message_send_string {lit(s)} "jobs" "alice" "hello")',
      fmt_col(r))
s2 = M.state()
s = M.state()
r = M.send("jobs", "bob", "u64", 42)
H.res("fmt_col", f'(call message_send_u64 {lit(s)} "jobs" "bob" (const u64 42))',
      fmt_col(r))
s3 = M.state()
H.res("fmt_col", f'(call message_send_bool {lit(s3)} "jobs" "bob" (const bool true))',
      f"err|{CODES['backpressure']}|channel")
H.res("fmt_item", f'(call channel_get {lit(s3)} "jobs")', fmt_item(M.channel_get("jobs")))

s = M.state()
r = M.task_create("tiger", 5, "alice")
H.res("fmt_col", f'(call task_create {lit(s)} "tiger" (const u64 5) "alice")',
      fmt_col(r))
s = M.state()
r = M.task_create("alpha", 5, "bob")
H.res("fmt_col", f'(call task_create {lit(s)} "alpha" (const u64 5) "bob")',
      fmt_col(r))
s = M.state()
r = M.task_create("urgent", 9, "alice")
H.res("fmt_col", f'(call task_create {lit(s)} "urgent" (const u64 9) "alice")',
      fmt_col(r))
s = M.state()
H.res("fmt_list", f"(call task_list {lit(s)})", fmt_list(M.task_list()))
H.res("fmt_item", f'(call task_get {lit(s)} "alpha")', fmt_item(M.task_get("alpha")))
H.res("fmt_list", f'(call task_list_status {lit(s)} "open")',
      fmt_list(M.task_list_status("open")))

s = M.state()
r = M.task_claim("alpha", "alice")
H.res("fmt_col", f'(call task_claim {lit(s)} "alpha" "alice")', fmt_col(r))
s = M.state()
r = M.task_set_status("alpha", "alice", "blocked")
H.res("fmt_col", f'(call task_set_status {lit(s)} "alpha" "alice" "blocked")',
      fmt_col(r))
s = M.state()
r = M.task_set_status("alpha", "alice", "active")
H.res("fmt_col", f'(call task_set_status {lit(s)} "alpha" "alice" "active")',
      fmt_col(r))
s = M.state()
r = M.handoff_request("alpha", "alice", "bob")
H.res("fmt_col", f'(call handoff_request {lit(s)} "alpha" "alice" "bob")',
      fmt_col(r))
s = M.state()
H.res("fmt_col", f'(call handoff_request {lit(s)} "alpha" "alice" "bob")',
      f"err|{CODES['conflict']}|handoff")
H.res("fmt_col", f'(call task_set_status {lit(s)} "alpha" "alice" "blocked")',
      f"err|{CODES['conflict']}|handoff")
H.res("fmt_col", f'(call handoff_reject {lit(s)} "alpha" "carol")',
      f"err|{CODES['denied']}|handoff")
r = M.handoff_reject("alpha", "bob")
H.res("fmt_col", f'(call handoff_reject {lit(s)} "alpha" "bob")', fmt_col(r))
s = M.state()
r = M.handoff_request("alpha", "alice", "bob")
H.res("fmt_col", f'(call handoff_request {lit(s)} "alpha" "alice" "bob")',
      fmt_col(r))
s = M.state()
H.res("fmt_col", f'(call handoff_accept {lit(s)} "alpha" "alice")',
      f"err|{CODES['denied']}|handoff")
r = M.handoff_accept("alpha", "bob")
H.res("fmt_col", f'(call handoff_accept {lit(s)} "alpha" "bob")', fmt_col(r))
s = M.state()
H.res("fmt_col", f'(call task_set_status {lit(s)} "alpha" "alice" "blocked")',
      f"err|{CODES['denied']}|owner")
H.res("fmt_col", f'(call task_set_status {lit(s)} "alpha" "bob" "active")',
      f"err|{CODES['invalid_status']}|transition")
r = M.task_set_status("alpha", "bob", "done")
H.res("fmt_col", f'(call task_set_status {lit(s)} "alpha" "bob" "done")',
      fmt_col(r))
s = M.state()
H.res("fmt_col", f'(call task_set_status {lit(s)} "alpha" "bob" "active")',
      f"err|{CODES['invalid_status']}|transition")
r = M.task_claim("tiger", "bob")
H.res("fmt_col", f'(call task_claim {lit(s)} "tiger" "bob")', fmt_col(r))
s = M.state()
H.res("fmt_col", f'(call handoff_request {lit(s)} "tiger" "bob" "bob")',
      f"err|{CODES['invalid_argument']}|to")
H.res("fmt_col", f'(call handoff_request {lit(s)} "tiger" "alice" "bob")',
      f"err|{CODES['denied']}|owner")
H.res("fmt_item", f'(call task_get {lit(s)} "urgent")', fmt_item(M.task_get("urgent")))
H.res("fmt_list", f'(call task_list_status {lit(s)} "active")',
      fmt_list(M.task_list_status("active")))
H.res("fmt_list", f'(call task_list_status {lit(s)} "done")',
      fmt_list(M.task_list_status("done")))
H.res("fmt_list", f'(call task_list_status {lit(s)} "bogus")',
      f"err|{CODES['invalid_status']}|status")
H.res("fmt_list", f"(call task_list {lit(s)})", fmt_list(M.task_list()))
H.res("fmt_stats", f"(call collab_stats {lit(s)})", fmt_stats_ok(M.stats()))

# Receive typed messages in FIFO order and reuse freed capacity -------------
s = M.state()
r = M.recv("jobs", "carol")
H.res("fmt_recv", f'(call message_recv {lit(s)} "jobs" "carol")', fmt_recv(r))
s = M.state()
r = M.recv("jobs", "carol")
H.res("fmt_recv", f'(call message_recv {lit(s)} "jobs" "carol")', fmt_recv(r))
s = M.state()
H.res("fmt_recv", f'(call message_recv {lit(s)} "jobs" "carol")',
      f"err|{CODES['not_found']}|message")
r = M.send("jobs", "dave", "bool", False)
H.res("fmt_col", f'(call message_send_bool {lit(s)} "jobs" "dave" (const bool false))',
      fmt_col(r))
s = M.state()
r = M.recv("jobs", "dave")
H.res("fmt_recv", f'(call message_recv {lit(s)} "jobs" "dave")', fmt_recv(r))
s = M.state()
H.res("fmt_item", f'(call channel_get {lit(s)} "jobs")', fmt_item(M.channel_get("jobs")))

# History by sequence number and statistics --------------------------------
s = M.state()
last_seq = len(M.history)
for seq in (1, 2, 3, last_seq):
    H.res("fmt_item", f"(call history_get {lit(s)} (const u64 {seq}))",
          fmt_item(M.history_get(seq)))
H.res("fmt_item", f"(call history_get {lit(s)} (const u64 0))",
      f"err|{CODES['not_found']}|seq")
H.res("fmt_item", f"(call history_get {lit(s)} (const u64 {last_seq + 1}))",
      f"err|{CODES['not_found']}|seq")
H.res("fmt_list", f"(call history_list {lit(s)})", fmt_list(M.history_list()))
H.res("fmt_count", f"(call history_count {lit(s)})", fmt_count(M.history_count()))
H.res("fmt_stats", f"(call collab_stats {lit(s)})", fmt_stats_ok(M.stats()))

# Negative argument validation ---------------------------------------------
s = M.state()
H.res("fmt_col", f'(call channel_create {lit(s)} "jobs" (const u64 1) "alice")',
      f"err|{CODES['conflict']}|channel")
H.res("fmt_col", f'(call channel_create {lit(s)} "" (const u64 1) "alice")',
      f"err|{CODES['invalid_channel']}|name")
H.res("fmt_col", f'(call channel_create {lit(s)} "bad chan" (const u64 1) "alice")',
      f"err|{CODES['invalid_channel']}|name")
H.res("fmt_col", f'(call channel_create {lit(s)} {lit("n" * 65)} (const u64 1) "alice")',
      f"err|{CODES['invalid_channel']}|name")
H.res("fmt_col", f'(call channel_create {lit(s)} "c2" (const u64 1) "")',
      f"err|{CODES['invalid_argument']}|agent")
H.res("fmt_col", f'(call channel_create {lit(s)} "c2" (const u64 1) "bad agent")',
      f"err|{CODES['invalid_argument']}|agent")
H.res("fmt_col", f'(call channel_create {lit(s)} "c2" (const u64 1) {lit("a" * 65)})',
      f"err|{CODES['invalid_argument']}|agent")
H.res("fmt_col", f'(call channel_create {lit(s)} "c2" (const u64 0) "alice")',
      f"err|{CODES['invalid_channel']}|cap")
H.res("fmt_col", f'(call channel_create {lit(s)} "c2" (const u64 9) "alice")',
      f"err|{CODES['limit_exceeded']}|cap")
H.res("fmt_col", f'(call message_send_string {lit(s)} "missing" "alice" "x")',
      f"err|{CODES['not_found']}|channel")
H.res("fmt_col", f'(call message_send_string {lit(s)} "bad name" "alice" "x")',
      f"err|{CODES['invalid_channel']}|name")
H.res("fmt_col", f'(call message_send_string {lit(s)} "jobs" "bad agent" "x")',
      f"err|{CODES['invalid_argument']}|sender")
H.add(f'(call println_string (call fmt_col (call message_send_string {lit(s)} '
      f'"jobs" "alice" (call repeat "a" (const u64 4097)))))',
      f"err|{CODES['limit_exceeded']}|body")
H.res("fmt_recv", f'(call message_recv {lit(s)} "missing" "alice")',
      f"err|{CODES['not_found']}|channel")
H.res("fmt_recv", f'(call message_recv {lit(s)} "bad name" "alice")',
      f"err|{CODES['invalid_channel']}|name")
H.res("fmt_recv", f'(call message_recv {lit(s)} "jobs" "bad receiver")',
      f"err|{CODES['invalid_argument']}|receiver")
H.res("fmt_col", f'(call task_create {lit(s)} "tiger" (const u64 1) "alice")',
      f"err|{CODES['conflict']}|task")
H.res("fmt_col", f'(call task_create {lit(s)} "" (const u64 1) "alice")',
      f"err|{CODES['invalid_task']}|id")
H.res("fmt_col", f'(call task_create {lit(s)} "new" (const u64 1) "")',
      f"err|{CODES['invalid_argument']}|agent")
H.res("fmt_col", f'(call task_claim {lit(s)} "missing" "alice")',
      f"err|{CODES['not_found']}|task")
H.res("fmt_col", f'(call task_claim {lit(s)} "tiger" "bob")',
      f"err|{CODES['invalid_status']}|transition")
H.res("fmt_col", f'(call task_set_status {lit(s)} "" "bob" "done")',
      f"err|{CODES['invalid_task']}|id")
H.res("fmt_col", f'(call task_set_status {lit(s)} "tiger" "bad owner" "done")',
      f"err|{CODES['invalid_argument']}|owner")
H.res("fmt_col", f'(call task_set_status {lit(s)} "tiger" "bob" "bogus")',
      f"err|{CODES['invalid_status']}|status")
H.res("fmt_col", f'(call task_set_status {lit(s)} "missing" "bob" "done")',
      f"err|{CODES['not_found']}|task")
H.res("fmt_col", f'(call task_set_status {lit(s)} "tiger" "alice" "done")',
      f"err|{CODES['denied']}|owner")
H.res("fmt_col", f'(call handoff_request {lit(s)} "missing" "bob" "alice")',
      f"err|{CODES['not_found']}|task")
H.res("fmt_col", f'(call handoff_request {lit(s)} "" "bob" "alice")',
      f"err|{CODES['invalid_task']}|id")
H.res("fmt_col", f'(call handoff_request {lit(s)} "tiger" "bad agent" "alice")',
      f"err|{CODES['invalid_argument']}|from")
H.res("fmt_col", f'(call handoff_request {lit(s)} "tiger" "bob" "bad agent")',
      f"err|{CODES['invalid_argument']}|to")
H.res("fmt_col", f'(call handoff_request {lit(s)} "urgent" "alice" "bob")',
      f"err|{CODES['denied']}|owner")
H.res("fmt_col", f'(call handoff_accept {lit(s)} "tiger" "bob")',
      f"err|{CODES['conflict']}|handoff")
H.res("fmt_col", f'(call handoff_reject {lit(s)} "tiger" "bob")',
      f"err|{CODES['conflict']}|handoff")
H.res("fmt_item", f'(call channel_get {lit(s)} "")',
      f"err|{CODES['invalid_channel']}|name")
H.res("fmt_item", f'(call channel_get {lit(s)} "missing")',
      f"err|{CODES['not_found']}|channel")
H.res("fmt_item", f'(call task_get {lit(s)} "")',
      f"err|{CODES['invalid_task']}|id")
H.res("fmt_item", f'(call task_get {lit(s)} "missing")',
      f"err|{CODES['not_found']}|task")

# Unicode/escaping, u64 max and false bool round-trips ----------------------
MU = Model()
MU.channel_create("unicode", 3, "agent-1")
su = MU.state()
VAL = 'héllo "q"\nline'
r = MU.send("unicode", "agent-1", "string", VAL)
H.res("fmt_col", f'(call message_send_string {lit(su)} "unicode" "agent-1" '
      f'{lit(VAL)})', fmt_col(r))
su = MU.state()
r = MU.send("unicode", "agent-2", "u64", U64MAX)
H.res("fmt_col", f'(call message_send_u64 {lit(su)} "unicode" "agent-2" '
      f'(const u64 {U64MAX}))', fmt_col(r))
su = MU.state()
r = MU.send("unicode", "agent-3", "bool", False)
H.res("fmt_col", f'(call message_send_bool {lit(su)} "unicode" "agent-3" '
      f'(const bool false))', fmt_col(r))
su = MU.state()
for recv_agent in ("agent-1", "agent-2", "agent-3"):
    r = MU.recv("unicode", recv_agent)
    H.res("fmt_recv", f'(call message_recv {lit(su)} "unicode" "{recv_agent}")',
          fmt_recv(r))
    su = MU.state()

# Identifier boundary lengths accepted --------------------------------------
MB = Model()
s = MB.state()
name64 = "n" * 64
agent64 = "a" * 64
r = MB.channel_create(name64, 1, agent64)
H.res("fmt_col", f'(call channel_create {lit(s)} {lit(name64)} (const u64 1) '
      f'{lit(agent64)})', fmt_col(r))
s = MB.state()
task64 = "t" * 64
r = MB.task_create(task64, 0, agent64)
H.res("fmt_col", f'(call task_create {lit(s)} {lit(task64)} (const u64 0) '
      f'{lit(agent64)})', fmt_col(r))
s = MB.state()
H.res("fmt_item", f"(call task_get {lit(s)} {lit(task64)})",
      fmt_item(MB.task_get(task64)))

# Capacity boundaries -------------------------------------------------------
MC = Model()
for i in range(7):
    MC.channel_create(f"c{i}", 1, "a")
s = MC.state()
r = MC.channel_create("c07", 1, "a")
H.res("fmt_col", f'(call channel_create {lit(s)} "c07" (const u64 1) "a")',
      fmt_col(r))
s = MC.state()
H.res("fmt_col", f'(call channel_create {lit(s)} "c08" (const u64 1) "a")',
      f"err|{CODES['limit_exceeded']}|channels")
H.res("fmt_canon", f"(call collab_canonical {lit(s)})", "ok|" + s)

MT = Model()
for i in range(7):
    MT.task_create(f"t{i}", i, "a")
s = MT.state()
r = MT.task_create("t07", 7, "a")
H.res("fmt_col", f'(call task_create {lit(s)} "t07" (const u64 7) "a")',
      fmt_col(r))
s = MT.state()
H.res("fmt_col", f'(call task_create {lit(s)} "t08" (const u64 8) "a")',
      f"err|{CODES['limit_exceeded']}|tasks")
H.res("fmt_list", f"(call task_list {lit(s)})", fmt_list(MT.task_list()))

MK = Model()
s = MK.state()
r = MK.channel_create("cap8", 8, "a")
H.res("fmt_col", f'(call channel_create {lit(s)} "cap8" (const u64 8) "a")',
      fmt_col(r))

ML = Model()
ML.channel_create("big", 1, "a")
s = ML.state()
body4096 = "x" * 4096
r = ML.send("big", "a", "string", body4096)
H.res("fmt_col", f'(call message_send_string {lit(s)} "big" "a" '
      f'(call repeat "x" (const u64 4096)))', fmt_col(r))
s = ML.state()
H.add(f'(call println_string (call fmt_col (call message_send_string {lit(s)} '
      f'"big" "a" (call repeat "x" (const u64 4097)))))',
      f"err|{CODES['limit_exceeded']}|body")

MH = Model()
MH.channel_create("h", 1, "a")
for _ in range(31):
    MH.send("h", "a", "bool", True)
    MH.recv("h", "a")
MH.task_create("last", 1, "a")
assert len(MH.history) == MAX_HISTORY
s = MH.state()
H.res("fmt_canon", f"(call collab_canonical {lit(s)})", "ok|" + s)
H.res("fmt_col", f'(call message_send_bool {lit(s)} "h" "a" (const bool true))',
      f"err|{CODES['limit_exceeded']}|history")
H.res("fmt_col", f'(call task_create {lit(s)} "extra" (const u64 1) "a")',
      f"err|{CODES['limit_exceeded']}|history")
H.res("fmt_stats", f"(call collab_stats {lit(s)})", fmt_stats_ok(MH.stats()))

# Canonical state validation negatives -------------------------------------
def canon_err(state_text, code, detail):
    H.res("fmt_canon", f"(call collab_canonical {lit(state_text)})",
          f"err|{code}|{detail}")


def simple_state(channels="[]", history="[]", tasks="[]", tag=TAG):
    return ('{"channels":' + channels + ',"format":"' + tag +
            '","history":' + history + ',"tasks":' + tasks + "}")


canon_err("", CODES["invalid_state"], "empty")
canon_err("{", CODES["invalid_state"], "json")
canon_err("[]", CODES["invalid_state"], "root")
canon_err(simple_state(tag="bad"), CODES["invalid_state"], "tag")
canon_err('{"channels":[],"format":"anlang.collab/1","history":[],"tasks":[],"x":1}',
          CODES["invalid_state"], "root")
canon_err('{"channels":{},"format":"anlang.collab/1","history":[],"tasks":[]}',
          CODES["invalid_state"], "channels")
canon_err(simple_state(
    channels='[{"cap":1,"messages":[],"name":"b"},'
             '{"cap":1,"messages":[],"name":"a"}]'),
    CODES["invalid_state"], "sort")
canon_err(simple_state(channels='[{"cap":0,"messages":[],"name":"a"}]'),
          CODES["invalid_state"], "cap")
canon_err(simple_state(channels='[{"cap":9,"messages":[],"name":"a"}]'),
          CODES["limit_exceeded"], "cap")
canon_err(simple_state(
    channels='[{"cap":1,"messages":[{},{}],"name":"a"}]'),
    CODES["invalid_state"], "messages")
bad_kind_msg = ('[{"body":"x","channel":"a","kind":"i64","seq":1,"sender":"s"}]')
canon_err(simple_state(
    channels='[{"cap":1,"messages":' + bad_kind_msg + ',"name":"a"}]'),
    CODES["invalid_state"], "kind")
bad_body_msg = ('[{"body":"x","channel":"a","kind":"u64","seq":1,"sender":"s"}]')
canon_err(simple_state(
    channels='[{"cap":1,"messages":' + bad_body_msg + ',"name":"a"}]'),
    CODES["invalid_state"], "body")
bad_chan_msg = ('[{"body":"x","channel":"b","kind":"string","seq":1,"sender":"s"}]')
canon_err(simple_state(
    channels='[{"cap":1,"messages":' + bad_chan_msg + ',"name":"a"}]'),
    CODES["invalid_state"], "channel")
orphan_msg = ('[{"body":"x","channel":"a","kind":"string","seq":1,"sender":"s"}]')
canon_err(simple_state(
    channels='[{"cap":1,"messages":' + orphan_msg + ',"name":"a"}]'),
    CODES["invalid_state"], "seq")
sort_msg = ('[{"body":"","channel":"a","kind":"string","seq":2,"sender":"s"},'
            '{"body":"","channel":"a","kind":"string","seq":1,"sender":"s"}]')
canon_err(simple_state(
    channels='[{"cap":2,"messages":' + sort_msg + ',"name":"a"}]'),
    CODES["invalid_state"], "sort")
t_open_owner = '{"handoff":"","id":"t","owner":"a","priority":1,"status":"open","version":1}'
canon_err(simple_state(tasks="[" + t_open_owner + "]"),
          CODES["invalid_state"], "owner")
t_active_no_owner = '{"handoff":"","id":"t","owner":"","priority":1,"status":"active","version":1}'
canon_err(simple_state(tasks="[" + t_active_no_owner + "]"),
          CODES["invalid_state"], "owner")
t_handoff_self = '{"handoff":"a","id":"t","owner":"a","priority":1,"status":"active","version":1}'
canon_err(simple_state(tasks="[" + t_handoff_self + "]"),
          CODES["invalid_state"], "handoff")
t_done_handoff = '{"handoff":"b","id":"t","owner":"a","priority":1,"status":"done","version":1}'
canon_err(simple_state(tasks="[" + t_done_handoff + "]"),
          CODES["invalid_state"], "handoff")
t_ver0 = '{"handoff":"","id":"t","owner":"","priority":1,"status":"open","version":0}'
canon_err(simple_state(tasks="[" + t_ver0 + "]"),
          CODES["invalid_state"], "version")
t_bad_id = '{"handoff":"","id":"","owner":"","priority":1,"status":"open","version":1}'
canon_err(simple_state(tasks="[" + t_bad_id + "]"),
          CODES["invalid_state"], "id")
t_a = '{"handoff":"","id":"a","owner":"","priority":1,"status":"open","version":1}'
t_b = '{"handoff":"","id":"b","owner":"","priority":1,"status":"open","version":1}'
canon_err(simple_state(tasks="[" + t_b + "," + t_a + "]"),
          CODES["invalid_state"], "sort")
ev_gap = '{"agent":"a","channel":"","detail":"","kind":"channel_created","seq":2,"task":""}'
canon_err(simple_state(history="[" + ev_gap + "]"),
          CODES["invalid_state"], "seq")
ev_bad_kind = '{"agent":"a","channel":"","detail":"","kind":"bogus","seq":1,"task":""}'
canon_err(simple_state(history="[" + ev_bad_kind + "]"),
          CODES["invalid_state"], "kind")
ev_bad_agent = '{"agent":"bad agent","channel":"","detail":"","kind":"task_created","seq":1,"task":"t"}'
canon_err(simple_state(history="[" + ev_bad_agent + "]"),
          CODES["invalid_state"], "agent")
ev_chan_mismatch = '{"agent":"a","channel":"c","detail":"3","kind":"channel_created","seq":1,"task":""}'
canon_err(simple_state(
    channels='[{"cap":2,"messages":[],"name":"c"}]', history="[" + ev_chan_mismatch + "]"),
    CODES["invalid_state"], "detail")
ev_chan_missing = '{"agent":"a","channel":"c","detail":"2","kind":"channel_created","seq":1,"task":""}'
canon_err(simple_state(history="[" + ev_chan_missing + "]"),
          CODES["invalid_state"], "channel")
t_prio5 = '{"handoff":"","id":"t","owner":"","priority":5,"status":"open","version":1}'
ev_task_mismatch = '{"agent":"a","channel":"","detail":"6","kind":"task_created","seq":1,"task":"t"}'
canon_err(simple_state(tasks="[" + t_prio5 + "]", history="[" + ev_task_mismatch + "]"),
          CODES["invalid_state"], "detail")
ev_task_missing = '{"agent":"a","channel":"","detail":"5","kind":"task_created","seq":1,"task":"t"}'
canon_err(simple_state(history="[" + ev_task_missing + "]"),
          CODES["invalid_state"], "task")
t_active = '{"handoff":"","id":"t","owner":"a","priority":5,"status":"active","version":2}'
ev_tc = '{"agent":"a","channel":"","detail":"5","kind":"task_created","seq":1,"task":"t"}'
ev_claim_bad = '{"agent":"a","channel":"","detail":"blocked","kind":"task_claimed","seq":2,"task":"t"}'
canon_err(simple_state(tasks="[" + t_active + "]",
                       history="[" + ev_tc + "," + ev_claim_bad + "]"),
          CODES["invalid_state"], "detail")
ev_handoff_self = '{"agent":"a","channel":"","detail":"a","kind":"handoff_requested","seq":2,"task":"t"}'
canon_err(simple_state(tasks="[" + t_active + "]",
                       history="[" + ev_tc + "," + ev_handoff_self + "]"),
          CODES["invalid_state"], "detail")
ev_msg_missing = '{"agent":"a","channel":"c","detail":"x","kind":"message_sent","seq":1,"task":""}'
canon_err(simple_state(history="[" + ev_msg_missing + "]"),
          CODES["invalid_state"], "channel")
msg_a = '[{"body":"hi","channel":"c","kind":"string","seq":1,"sender":"s"}]'
ev_msg_mismatch = '{"agent":"s","channel":"c","detail":"bye","kind":"message_sent","seq":1,"task":""}'
canon_err(simple_state(
    channels='[{"cap":1,"messages":' + msg_a + ',"name":"c"}]',
    history="[" + ev_msg_mismatch + "]"),
    CODES["invalid_state"], "message")
ev_msg_ok = '{"agent":"s","channel":"c","detail":"hi","kind":"message_sent","seq":1,"task":""}'
valid_msg_state = simple_state(
    channels='[{"cap":1,"messages":' + msg_a + ',"name":"c"}]',
    history="[" + ev_msg_ok + "]")
canon_err(valid_msg_state.replace('"body":"hi"', '"body": "hi"'),
          CODES["invalid_state"], "canonical")
canon_err('{"format":"anlang.collab/1","channels":[],"history":[],"tasks":[]}',
          CODES["invalid_state"], "canonical")
canon_err(valid_msg_state.replace('"body":"hi"', '"body":"\\u0068i"'),
          CODES["invalid_state"], "canonical")
big_body = ('[{"body":"' + ("b" * 4097) + '","channel":"c","kind":"string",'
            '"seq":1,"sender":"s"}]')
canon_err(simple_state(
    channels='[{"cap":2,"messages":' + big_body + ',"name":"c"}]'),
    CODES["invalid_state"], "body")
ch9 = ",".join('{"cap":1,"messages":[],"name":"c%d"}' % i for i in range(9))
canon_err(simple_state(channels="[" + ch9 + "]"),
          CODES["limit_exceeded"], "channels")
t9 = ",".join('{"handoff":"","id":"t%d","owner":"","priority":0,"status":"open","version":1}' % i
              for i in range(9))
canon_err(simple_state(tasks="[" + t9 + "]"),
          CODES["limit_exceeded"], "tasks")
canon_err(simple_state(history="[" + ",".join("{}" for _ in range(65)) + "]"),
          CODES["limit_exceeded"], "history")
H.res("fmt_canon",
      f'(call collab_canonical (str.concat (call collab_new) '
      f'(call repeat " " (const u64 300000))))',
      f"err|{CODES['limit_exceeded']}|state")
H.res("fmt_canon", f"(call collab_canonical {lit(valid_msg_state)})",
      "ok|" + valid_msg_state)

# Cross-module import -------------------------------------------------------
def cross_expected():
    m = Model()
    m.channel_create("cross", 3, "a")
    m.send("cross", "a", "string", "hello\nworld")
    m.send("cross", "b", "u64", 7)
    m.send("cross", "b", "bool", True)
    seed = m.state()
    m2 = m.clone()
    rr = m2.recv("cross", "c")
    recv_out = fmt_recv(rr)
    after = m2.state()
    m3 = Model()
    m3.task_create("t", 4, "a")
    m3.task_claim("t", "a")
    h1 = m3.handoff_request("t", "a", "b")
    h2 = m3.handoff_accept("t", "b")
    task_state = m3.state()
    hist = fmt_item(m3.history_get(len(m3.history)))
    return seed, recv_out, after, task_state, hist


CROSS_SEED, CROSS_RECV, CROSS_AFTER, CROSS_TASK, CROSS_HIST = cross_expected()
H.add("(call println_string (call cross_seed))", CROSS_SEED)
H.add("(call println_string (call cross_recv (call cross_seed)))", CROSS_RECV)
H.add("(call println_string (call cross_after_recv (call cross_seed)))", CROSS_AFTER)
H.add("(call println_string (call cross_task_flow))", CROSS_TASK)
H.add("(call println_string (call cross_history (call cross_task_flow)))", CROSS_HIST)
H.res("fmt_recv", '(call message_recv (call cross_seed) "cross" "c")', CROSS_RECV)

HELPER_SRC = f'''(anl 1 (module collab_helper)
  (import "{COLLAB}" (only
    collab_new channel_create message_send_string message_send_u64
    message_send_bool message_recv task_create task_claim handoff_request
    handoff_accept history_get collab_result recv_result item_result))
  (import "{STRING}" (only println_string))
  (import "{JSONLIB}" (only quote))
  (fn h_bool_str (params (b bool)) (ret string) (effects)
    (if b (do (return "true")) (do))
    (return "false"))
  (fn h_fmt_recv (params (r recv_result)) (ret string) (effects alloc)
    (return (match r
      (ok_string st sq ms sn v) (str.concat "ok_string|" (str.concat (str.from_u64 sq) (str.concat "|" (str.concat (str.from_u64 ms) (str.concat "|" (str.concat sn (str.concat "|" (str.concat (call quote v) (str.concat "|" st)))))))))
      (ok_u64 st sq ms sn v) (str.concat "ok_u64|" (str.concat (str.from_u64 sq) (str.concat "|" (str.concat (str.from_u64 ms) (str.concat "|" (str.concat sn (str.concat "|" (str.concat (str.from_u64 v) (str.concat "|" st)))))))))
      (ok_bool st sq ms sn v) (str.concat "ok_bool|" (str.concat (str.from_u64 sq) (str.concat "|" (str.concat (str.from_u64 ms) (str.concat "|" (str.concat sn (str.concat "|" (str.concat (call h_bool_str v) (str.concat "|" st)))))))))
      (err c d) (str.concat "err|" (str.concat (str.from_u64 c) (str.concat "|" d))))))
  (fn h_fmt_item (params (r item_result)) (ret string) (effects alloc)
    (return (match r
      (ok c) (str.concat "ok|" c)
      (err c d) (str.concat "err|" (str.concat (str.from_u64 c) (str.concat "|" d))))))
  (fn h_take (params (s string) (r collab_result)) (ret string) (effects)
    (return (match r
      (ok st sq) st
      (err c d) s)))
  (fn cross_seed (params) (ret string) (effects alloc)
    (let r1 (call channel_create (call collab_new) "cross" (const u64 3) "a"))
    (let s1 (match r1
      (ok st1 q1) st1
      (err c1 d1) ""))
    (let r2 (call message_send_string s1 "cross" "a" "hello\\nworld"))
    (let s2 (match r2
      (ok st2 q2) st2
      (err c2 d2) ""))
    (let r3 (call message_send_u64 s2 "cross" "b" (const u64 7)))
    (let s3 (match r3
      (ok st3 q3) st3
      (err c3 d3) ""))
    (let r4 (call message_send_bool s3 "cross" "b" (const bool true)))
    (return (match r4
      (ok st4 q4) st4
      (err c4 d4) "")))
  (fn cross_recv (params (seed string)) (ret string) (effects alloc)
    (return (call h_fmt_recv (call message_recv seed "cross" "c"))))
  (fn cross_after_recv (params (seed string)) (ret string) (effects alloc)
    (let r (call message_recv seed "cross" "c"))
    (return (match r
      (ok_string st1 q1 m1 s1 v1) st1
      (ok_u64 st2 q2 m2 s2 v2) st2
      (ok_bool st3 q3 m3 s3 v3) st3
      (err c4 d4) "")))
  (fn cross_task_flow (params) (ret string) (effects alloc)
    (let r1 (call task_create (call collab_new) "t" (const u64 4) "a"))
    (let s1 (match r1
      (ok st1 q1) st1
      (err c1 d1) ""))
    (let r2 (call task_claim s1 "t" "a"))
    (let s2 (match r2
      (ok st2 q2) st2
      (err c2 d2) ""))
    (let r3 (call handoff_request s2 "t" "a" "b"))
    (let s3 (match r3
      (ok st3 q3) st3
      (err c3 d3) ""))
    (let r4 (call handoff_accept s3 "t" "b"))
    (return (match r4
      (ok st4 q4) st4
      (err c4 d4) "")))
  (fn cross_history (params (state string)) (ret string) (effects alloc)
    (return (call h_fmt_item (call history_get state (const u64 4)))))
)
'''
HELPER = TMP / "collab_helper.anl"
HELPER.write_text(HELPER_SRC, encoding="utf-8")

FORMAT_HELPERS = r'''
  (fn bool_str_h (params (b bool)) (ret string) (effects)
    (if b (do (return "true")) (do))
    (return "false"))

  (fn fmt_col (params (r collab_result)) (ret string) (effects alloc)
    (return (match r
      (ok st sq) (str.concat "ok|" (str.concat (str.from_u64 sq) (str.concat "|" st)))
      (err c d) (str.concat "err|" (str.concat (str.from_u64 c) (str.concat "|" d))))))

  (fn fmt_recv (params (r recv_result)) (ret string) (effects alloc)
    (return (match r
      (ok_string st sq ms sn v) (str.concat "ok_string|" (str.concat (str.from_u64 sq) (str.concat "|" (str.concat (str.from_u64 ms) (str.concat "|" (str.concat sn (str.concat "|" (str.concat (call quote v) (str.concat "|" st)))))))))
      (ok_u64 st sq ms sn v) (str.concat "ok_u64|" (str.concat (str.from_u64 sq) (str.concat "|" (str.concat (str.from_u64 ms) (str.concat "|" (str.concat sn (str.concat "|" (str.concat (str.from_u64 v) (str.concat "|" st)))))))))
      (ok_bool st sq ms sn v) (str.concat "ok_bool|" (str.concat (str.from_u64 sq) (str.concat "|" (str.concat (str.from_u64 ms) (str.concat "|" (str.concat sn (str.concat "|" (str.concat (call bool_str_h v) (str.concat "|" st)))))))))
      (err c d) (str.concat "err|" (str.concat (str.from_u64 c) (str.concat "|" d))))))

  (fn fmt_item (params (r item_result)) (ret string) (effects alloc)
    (return (match r
      (ok c) (str.concat "ok|" c)
      (err c d) (str.concat "err|" (str.concat (str.from_u64 c) (str.concat "|" d))))))

  (fn fmt_list (params (r list_result)) (ret string) (effects alloc)
    (return (match r
      (ok canonical count) (str.concat "ok|" (str.concat (str.from_u64 count) (str.concat "|" canonical)))
      (err c d) (str.concat "err|" (str.concat (str.from_u64 c) (str.concat "|" d))))))

  (fn stats_fmt (params (ch u64) (msg u64) (tk u64) (op u64) (ac u64)
                        (bl u64) (dn u64) (pend u64) (hi u64) (by u64))
    (ret string) (effects alloc)
    (let out "ok|")
    (set out (str.concat out (str.from_u64 ch)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 msg)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 tk)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 op)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 ac)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 bl)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 dn)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 pend)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 hi)))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 by)))
    (return out))

  (fn fmt_stats (params (r stats_result)) (ret string) (effects alloc)
    (return (match r
      (ok ch msg tk op ac bl dn pend hi by)
        (call stats_fmt ch msg tk op ac bl dn pend hi by)
      (err c d) (str.concat "err|" (str.concat (str.from_u64 c) (str.concat "|" d))))))

  (fn fmt_count (params (r count_result)) (ret string) (effects alloc)
    (return (match r
      (ok n) (str.concat "ok|" (str.from_u64 n))
      (err c d) (str.concat "err|" (str.concat (str.from_u64 c) (str.concat "|" d))))))

  (fn fmt_canon (params (r canonical_result)) (ret string) (effects alloc)
    (return (match r
      (ok canonical) (str.concat "ok|" canonical)
      (err c d) (str.concat "err|" (str.concat (str.from_u64 c) (str.concat "|" d))))))

  (fn constants_summary (params) (ret string) (effects alloc)
    (let out (call tag_collab))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 (call max_channels))))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 (call max_tasks))))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 (call max_channel_cap))))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 (call max_history))))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 (call max_message_len))))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 (call max_name_len))))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 (call max_agent_len))))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 (call max_task_len))))
    (set out (str.concat out "|"))
    (set out (str.concat out (str.from_u64 (call max_state_bytes))))
    (return out))

  (fn error_names_summary (params) (ret string) (effects alloc)
    (let out "0:")
    (set out (str.concat out (call error_name (const u64 0))))
    (set out (str.concat out "|1:"))
    (set out (str.concat out (call error_name (const u64 1))))
    (set out (str.concat out "|2:"))
    (set out (str.concat out (call error_name (const u64 2))))
    (set out (str.concat out "|3:"))
    (set out (str.concat out (call error_name (const u64 3))))
    (set out (str.concat out "|4:"))
    (set out (str.concat out (call error_name (const u64 4))))
    (set out (str.concat out "|5:"))
    (set out (str.concat out (call error_name (const u64 5))))
    (set out (str.concat out "|6:"))
    (set out (str.concat out (call error_name (const u64 6))))
    (set out (str.concat out "|7:"))
    (set out (str.concat out (call error_name (const u64 7))))
    (set out (str.concat out "|8:"))
    (set out (str.concat out (call error_name (const u64 8))))
    (set out (str.concat out "|9:"))
    (set out (str.concat out (call error_name (const u64 9))))
    (set out (str.concat out "|10:"))
    (set out (str.concat out (call error_name (const u64 10))))
    (set out (str.concat out "|99:"))
    (set out (str.concat out (call error_name (const u64 99))))
    (return out))
'''

IMPORTS = f'''
  (import "{COLLAB}" (only
    collab_new collab_canonical channel_create channel_get channel_list
    message_send_string message_send_u64 message_send_bool message_recv
    task_create task_get task_list task_list_status task_claim
    task_set_status handoff_request handoff_accept handoff_reject
    history_get history_list history_count collab_stats error_name
    tag_collab max_channels max_tasks max_channel_cap max_history
    max_message_len max_name_len max_agent_len max_task_len max_state_bytes
    collab_result recv_result canonical_result list_result item_result
    stats_result count_result))
  (import "{HELPER}" (only
    cross_seed cross_recv cross_after_recv cross_task_flow cross_history))
  (import "{STRING}" (only println_string repeat))
  (import "{JSONLIB}" (only quote))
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
                print(f"{name} line {i}: got {got[:300]!r} expected {exp[:300]!r}")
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
        source_text = COLLAB.read_text(encoding="utf-8")
        for forbidden in ("unsafe", "ptr."):
            if forbidden in source_text:
                raise SystemExit(f"agent_collab.anl contains forbidden token {forbidden!r}")
        print("agent_collab.anl source check: no unsafe/ptr.* tokens")

        expected = H.expected
        exp_bytes = [e.encode("utf-8") for e in expected]

        interp_lines = run_interpreter_all(H.stmts, expected)

        full_src = TMP / "agent_collab_full.anl"
        full_src.write_bytes(render_program("agent_collab_full", H.stmts).encode("latin-1"))
        exe = TMP / "agent_collab_full"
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
                    print(f"native line {i}: got {got[:300]!r} expected {exp[:300]!r}")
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

        print(f"agent collab smoke ok: {len(expected)} checks "
              "(channels/messages/handoff/tasks/history/stats/canonical) "
              "interpreter+native parity, deterministic serialization, ASan/LSan clean")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()

