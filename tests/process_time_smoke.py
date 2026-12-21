#!/usr/bin/env python3
"""Verify std.time/std.env/std.process system capabilities on interpreter and native."""
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

MAX_U64 = 18446744073709551615
MAX_SECONDS = 253402300799


def anl_str(s):
    out = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


tmp = Path(tempfile.mkdtemp(prefix="anlproctime-"))
tmp_resolved = str(tmp.resolve())
root_resolved = str(ROOT.resolve())
src = tmp / "process_time.anl"

CHILD_SCRIPT = (
    "import sys, os, signal\n"
    "args = sys.argv[1:]\n"
    "if args[:1] == ['__exit__']:\n"
    "    sys.stderr.write('CHILDERR\\n')\n"
    "    sys.exit(7)\n"
    "if args[:1] == ['__signal__']:\n"
    "    os.kill(os.getpid(), signal.SIGTERM)\n"
    "    sys.exit(0)\n"
    "if args[:1] == ['__timeout__']:\n"
    "    import time\n"
    "    time.sleep(5)\n"
    "    sys.exit(0)\n"
    "if args[:1] == ['__big__']:\n"
    "    sys.stdout.write('X' * 4096)\n"
    "    sys.exit(0)\n"
    "data = sys.stdin.buffer.read()\n"
    "sys.stdout.write('ARGS:' + '|'.join(args) + '\\n')\n"
    "sys.stdout.write('INLEN:' + str(len(data)) + '\\n')\n"
    "if len(data) <= 64:\n"
    "    sys.stdout.write('IN:' + data.decode('utf-8', 'replace') + '\\n')\n"
    "sys.stdout.write('ENV:' + os.environ.get('ANL_PROC_TIME_ENV', '') + '\\n')\n"
    "sys.stdout.write('CWD:' + os.getcwd() + '\\n')\n"
    "sys.stderr.write('ERR:' + str(len(args)) + '\\n')\n"
)


def expected_child_stdout(args, stdin_data, env_val, cwd):
    out = "ARGS:" + "|".join(args) + "\n"
    out += "INLEN:" + str(len(stdin_data)) + "\n"
    if len(stdin_data) <= 64:
        out += "IN:" + stdin_data.decode("utf-8") + "\n"
    out += "ENV:" + env_val + "\n"
    out += "CWD:" + cwd + "\n"
    return out


calls = []
expected_items = []
local_slots = 5


def emit_code(stmt):
    calls.append("    " + stmt)


def emit_out(stmt, want):
    calls.append("    " + stmt)
    if isinstance(want, list):
        expected_items.extend(want)
    else:
        expected_items.append(want)


def emit_local(stmt):
    calls.append("    " + stmt)
    expected_items.append("@LOCAL@")


def local_values(offset_minutes):
    sign = "+" if offset_minutes >= 0 else "-"
    a = abs(offset_minutes)
    suffix = f"{sign}{a // 60:02d}:{a % 60:02d}"
    local_dt = datetime.fromtimestamp(1700000000 + offset_minutes * 60, timezone.utc)
    iso = local_dt.strftime("%Y-%m-%dT%H:%M:%S") + suffix
    wd = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][local_dt.weekday()]
    mo = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul",
          "Aug", "Sep", "Oct", "Nov", "Dec"][local_dt.month - 1]
    rfc = (f"{wd}, {local_dt.day:02d} {mo} {local_dt.year:04d} "
           f"{local_dt.hour:02d}:{local_dt.minute:02d}:{local_dt.second:02d} "
           f"{sign}{a // 60:02d}{a % 60:02d}")
    return [str(offset_minutes), str(offset_minutes), iso, iso, rfc]


def build_expected(offset_minutes):
    vals = local_values(offset_minutes)
    lines = []
    li = 0
    for item in expected_items:
        if item == "@LOCAL@":
            lines.append(vals[li])
            li += 1
        else:
            lines.append(item)
    if li != local_slots:
        raise SystemExit(f"local vector count mismatch: {li}")
    return ("\n".join(lines) + "\n").encode()


# --- time: leap years, calendar validity, epoch, negative, round-trips ---
emit_out("(call println_bool (call is_leap_year (const i64 2000)))", "true")
emit_out("(call println_bool (call is_leap_year (const i64 1900)))", "false")
emit_out("(call println_bool (call is_leap_year (const i64 2024)))", "true")
emit_out("(call println_bool (call is_leap_year (const i64 2023)))", "false")
emit_out("(call println_bool (call is_leap_year (const i64 2100)))", "false")
emit_out("(call println_bool (call is_leap_year (const i64 2400)))", "true")
emit_out("(call println_i64 (call days_in_month (const i64 2024) (const i64 2)))", "29")
emit_out("(call println_i64 (call days_in_month (const i64 2023) (const i64 2)))", "28")
emit_out("(call println_i64 (call days_in_month (const i64 2023) (const i64 4)))", "30")
emit_out("(call println_i64 (call days_in_month (const i64 2023) (const i64 12)))", "31")
emit_out("(call println_i64 (call days_in_month (const i64 2023) (const i64 0)))", "0")

emit_out("(call println_string (call iso8601_utc (const i64 0)))", "1970-01-01T00:00:00Z")
emit_out("(call println_string (call iso8601_utc (const i64 -1)))", "1969-12-31T23:59:59Z")
emit_out(
    "(call println_string (call iso8601_utc (const i64 1700000000)))",
    "2023-11-14T22:13:20Z",
)
emit_out(
    "(call println_string (call format_iso8601_utc (const i64 1709164800)))",
    "2024-02-29T00:00:00Z",
)
emit_out(
    "(call println_string (call format_iso8601_offset (const i64 1700000000) (const i64 -300)))",
    "2023-11-14T17:13:20-05:00",
)
emit_out(
    "(call println_i64 (call parse_iso8601_utc_or \"1970-01-01T00:00:00Z\" (const i64 424242)))",
    "0",
)
emit_out(
    "(call println_i64 (call parse_iso8601_utc_or \"2023-11-14T22:13:20Z\" (const i64 424242)))",
    "1700000000",
)
emit_out(
    f"(call println_i64 (call parse_iso8601_utc_or \"9999-12-31T23:59:59Z\" (const i64 424242)))",
    str(MAX_SECONDS),
)
for bad in [
    "",
    "2023-02-29T00:00:00Z",
    "1900-02-29T00:00:00Z",
    "2023-13-01T00:00:00Z",
    "2023-11-14T24:00:00Z",
    "2023-11-14T22:13:60Z",
    "2023-11-14 22:13:20Z",
    "1969-12-31T23:59:59Z",
]:
    emit_out(
        f"(call println_i64 (call parse_iso8601_utc_or {anl_str(bad)} (const i64 424242)))",
        "424242",
    )
emit_out(
    "(call println_i64 (call parse_iso8601_offset_or \"2023-11-15T06:13:20+08:00\" (const i64 424242)))",
    "1700000000",
)
emit_out(
    "(call println_i64 (call parse_iso8601_offset_or \"2023-11-14T17:13:20-05:00\" (const i64 424242)))",
    "1700000000",
)
emit_out(
    "(call println_i64 (call parse_iso8601_offset_or \"2023-02-29T00:00:00+00:00\" (const i64 424242)))",
    "424242",
)
emit_out(
    "(call println_i64 (call parse_iso8601_offset (call format_iso8601_offset (const i64 1700000000) (const i64 480))))",
    "1700000000",
)
emit_out(
    "(call println_i64 (call parse_iso8601_utc (call format_iso8601_utc (const i64 1700000000))))",
    "1700000000",
)
emit_out(
    "(call println_i64 (call utc_from_parts_or (const i64 2024) (const i64 2) (const i64 29) (const i64 12) (const i64 0) (const i64 0) (const i64 424242)))",
    "1709208000",
)
emit_out(
    "(call println_i64 (call utc_from_parts_or (const i64 2023) (const i64 2) (const i64 29) (const i64 0) (const i64 0) (const i64 0) (const i64 424242)))",
    "424242",
)
emit_out(
    "(call println_string (call format_rfc2822 (const i64 1700000000) (const i64 480)))",
    "Wed, 15 Nov 2023 06:13:20 +0800",
)
emit_out(
    "(call println_i64 (call parse_rfc2822 \"Wed, 15 Nov 2023 06:13:20 +0800\"))",
    "1700000000",
)

# --- time: duration conversions, overflow/underflow, sleep, monotonic ---
emit_out("(call println_u64 (call ns_to_us (const u64 1999)))", "1")
emit_out("(call println_u64 (call ns_to_ms (const u64 1500000)))", "1")
emit_out("(call println_u64 (call ns_to_s (const u64 1999999999)))", "1")
emit_out("(call println_u64 (call ms_to_ns (const u64 5)))", "5000000")
emit_out(f"(call println_u64 (call ms_to_ns_or (const u64 {MAX_U64}) (const u64 9)))", "9")
emit_out("(call println_u64 (call us_to_ns_or (const u64 9) (const u64 9)))", "9000")
emit_out(f"(call println_u64 (call us_to_ns (const u64 {MAX_U64})))", str(MAX_U64))
emit_out("(call println_u64 (call s_to_ns_or (const u64 2) (const u64 9)))", "2000000000")
emit_out(f"(call println_u64 (call s_to_ns (const u64 {MAX_U64})))", str(MAX_U64))
emit_out("(call println_u64 (call duration_add_ns (const u64 1) (const u64 2)))", "3")
emit_out(f"(call println_u64 (call duration_add_ns (const u64 {MAX_U64}) (const u64 1)))",
         str(MAX_U64))
emit_out(f"(call println_u64 (call duration_add_ns_or (const u64 {MAX_U64}) (const u64 1) (const u64 7)))",
         "7")
emit_out("(call println_u64 (call duration_sub_ns (const u64 5) (const u64 6)))", "0")
emit_out("(call println_u64 (call duration_sub_ns_or (const u64 5) (const u64 6) (const u64 7)))",
         "7")
emit_out("(call println_u64 (call duration_sub_ns (const u64 10) (const u64 3)))", "7")
emit_out("(call println_u64 (call duration_ns_from_parts (const u64 1) (const u64 2) (const u64 3)))",
         "1002000003")
emit_out(f"(call println_u64 (call duration_ns_from_parts (const u64 {MAX_U64}) (const u64 0) (const u64 0)))",
         str(MAX_U64))
emit_out(f"(call println_u64 (call duration_ns_from_parts_or (const u64 {MAX_U64}) (const u64 0) (const u64 0) (const u64 7)))",
         "7")
emit_out("(call println_u64 (call duration_ns_from_parts_or (const u64 1) (const u64 2) (const u64 3) (const u64 7)))",
         "1002000003")
emit_code("(let t_m0 (call monotonic_ns))")
emit_code("(call sleep_ns (const u64 5000000))")
emit_code("(let t_m1 (call monotonic_elapsed_ns t_m0))")
emit_out("(call println_bool (ge t_m1 (const u64 5000000)))", "true")
emit_out("(call println_bool (gt (call monotonic_elapsed_ns (const u64 0)) (const u64 0)))", "true")
emit_code("(call sleep_ns (const u64 0))")
emit_code("(call sleep_ms (const u64 0))")

# --- time: local timezone offset and local formatting (TZ-dependent) ---
emit_local("(call println_i64 (call local_offset_minutes (const i64 1700000000)))")
emit_local("(call println_i64 (call local_offset_minutes_or (const i64 1700000000) (const i64 999)))")
emit_local("(call println_string (call format_iso8601_local_or (const i64 1700000000) \"BAD\"))")
emit_local("(call println_string (call format_iso8601_local (const i64 1700000000)))")
emit_local("(call println_string (call format_rfc2822_local_or (const i64 1700000000) \"BAD\"))")
emit_out("(call println_string (call format_iso8601_local_or (const i64 -1) \"BAD\"))", "BAD")
emit_out("(call println_string (call format_iso8601_local (const i64 253402300800)))", "")

# --- env: get/set/remove, iteration ---
emit_out("(call println_bool (call env_set \"ANL_PROC_TIME_ENV\" \"from-parent\"))", "true")
emit_out("(call println_string (call env_get \"ANL_PROC_TIME_ENV\"))", "from-parent")
emit_out("(call println_string (call env_get_or \"ANL_MISSING_PROC_TIME\" \"fallback\"))", "fallback")
emit_out("(call println_bool (call env_has \"ANL_PROC_TIME_ENV\"))", "true")
emit_out("(call println_bool (call env_has \"ANL_MISSING_PROC_TIME\"))", "false")
emit_out("(call println_bool (gt (call env_count) (const u64 0)))", "true")
emit_code("(let ecnt (call env_count))")
emit_code("(let ei (const u64 0))")
emit_out(
    "(while (lt ei ecnt) (do\n"
    "      (let enm (call env_name ei))\n"
    "      (if (str.eq enm \"ANL_PROC_TIME_ENV\") (do\n"
    "        (let evl (call env_value ei))\n"
    "        (call println_string (call concat \"ENVFOUND:\" evl)))\n"
    "        (do))\n"
    "      (set ei (add ei (const u64 1)))))",
    "ENVFOUND:from-parent",
)
emit_out("(call println_bool (call env_remove \"ANL_PROC_TIME_ENV\"))", "true")
emit_out("(call println_bool (call env_has \"ANL_PROC_TIME_ENV\"))", "false")
emit_out("(call println_string (call env_get_or \"ANL_PROC_TIME_ENV\" \"gone\"))", "gone")
emit_out("(call println_bool (call env_set \"ANL_PROC_TIME_ENV\" \"child-env\"))", "true")

# --- process: pid/cwd/chdir ---
emit_out("(call println_bool (gt (call proc_pid) (const u64 0)))", "true")
emit_out(f"(call println_bool (str.eq (call proc_cwd) {anl_str(root_resolved)}))", "true")
emit_out(f"(call println_bool (call proc_chdir {anl_str(tmp_resolved)}))", "true")
emit_out(f"(call println_bool (str.eq (call proc_cwd) {anl_str(tmp_resolved)}))", "true")
emit_out("(call println_bool (call proc_chdir \"/definitely/not/anlang-dir-xyz\"))", "false")
emit_out(f"(call println_bool (str.eq (call proc_cwd) {anl_str(tmp_resolved)}))", "true")

# --- process: argv exec with capture (no shell injection) ---
emit_code("(let ah (call argv_new))")
emit_out(f"(call println_bool (call argv_add ah {anl_str(sys.executable)}))", "true")
emit_out("(call println_bool (call argv_add ah \"-c\"))", "true")
emit_out(f"(call println_bool (call argv_add ah {anl_str(CHILD_SCRIPT)}))", "true")
arg_inject = "; echo INJECTED && $ANL_PROC_TIME_ENV `id`"
emit_out(f"(call println_bool (call argv_add ah {anl_str(arg_inject)}))", "true")
emit_code("(let ablob (call argv_finish ah))")
emit_code("(call argv_free ah)")

emit_out(
    "(call println_i64 (match (call proc_exec ablob \"hello stdin\\n\" (const u64 1048576) (const i64 0))\n"
    "      (ok child_out child_err child_ec child_sig) (do\n"
    "        (call println_string child_out)\n"
    "        (call println_string child_err)\n"
    "        (call println_i64 child_ec)\n"
    "        (call println_i64 child_sig)\n"
    "        (const i64 0))\n"
    "      (err ecode) (do\n"
    "        (call println_string (call error_name ecode))\n"
    "        (call println_i64 ecode)\n"
    "        (const i64 0))))",
    [
        expected_child_stdout([arg_inject], b"hello stdin\n", "child-env", tmp_resolved),
        "ERR:1\n",
        "0",
        "0",
        "0",
    ],
)

# exit code and stderr capture
emit_code("(let ah2 (call argv_new))")
emit_out(f"(call println_bool (call argv_add ah2 {anl_str(sys.executable)}))", "true")
emit_out("(call println_bool (call argv_add ah2 \"-c\"))", "true")
emit_out(f"(call println_bool (call argv_add ah2 {anl_str(CHILD_SCRIPT)}))", "true")
emit_out("(call println_bool (call argv_add ah2 \"__exit__\"))", "true")
emit_code("(let b2 (call argv_finish ah2))")
emit_code("(call argv_free ah2)")
emit_out(
    "(call println_i64 (match (call proc_exec b2 \"\" (const u64 4096) (const i64 0))\n"
    "      (ok o2 e2r ec2 sg2) (do\n"
    "        (call println_string e2r)\n"
    "        (call println_i64 ec2)\n"
    "        (call println_i64 sg2)\n"
    "        (const i64 0))\n"
    "      (err err2) (do\n"
    "        (call println_i64 err2)\n"
    "        (const i64 0))))",
    ["CHILDERR\n", "7", "0", "0"],
)

# signal termination
emit_code("(let ah3 (call argv_new))")
emit_out(f"(call println_bool (call argv_add ah3 {anl_str(sys.executable)}))", "true")
emit_out("(call println_bool (call argv_add ah3 \"-c\"))", "true")
emit_out(f"(call println_bool (call argv_add ah3 {anl_str(CHILD_SCRIPT)}))", "true")
emit_out("(call println_bool (call argv_add ah3 \"__signal__\"))", "true")
emit_code("(let b3 (call argv_finish ah3))")
emit_code("(call argv_free ah3)")
emit_out(
    "(call println_i64 (match (call proc_exec b3 \"\" (const u64 4096) (const i64 0))\n"
    "      (ok o3 e3r ec3 sg3) (do\n"
    "        (call println_i64 ec3)\n"
    "        (call println_i64 sg3)\n"
    "        (const i64 0))\n"
    "      (err err3) (do\n"
    "        (call println_i64 err3)\n"
    "        (const i64 0))))",
    ["-1", "15", "0"],
)

# missing executable
emit_code("(let ah4 (call argv_new))")
emit_out("(call println_bool (call argv_add ah4 \"/definitely/not/anlang-prog-xyz\"))", "true")
emit_code("(let b4 (call argv_finish ah4))")
emit_code("(call argv_free ah4)")
emit_out(
    "(call println_i64 (match (call proc_exec b4 \"\" (const u64 4096) (const i64 0))\n"
    "      (ok o4 e4r ec4 sg4) (do (call println_i64 ec4) (const i64 0))\n"
    "      (err err4) (do\n"
    "        (call println_string (call error_name err4))\n"
    "        (call println_i64 err4)\n"
    "        (const i64 0))))",
    ["ENOENT", "2", "0"],
)

# timeout kills child and returns ETIMEDOUT
emit_code("(let ah5 (call argv_new))")
emit_out(f"(call println_bool (call argv_add ah5 {anl_str(sys.executable)}))", "true")
emit_out("(call println_bool (call argv_add ah5 \"-c\"))", "true")
emit_out(f"(call println_bool (call argv_add ah5 {anl_str(CHILD_SCRIPT)}))", "true")
emit_out("(call println_bool (call argv_add ah5 \"__timeout__\"))", "true")
emit_code("(let b5 (call argv_finish ah5))")
emit_code("(call argv_free ah5)")
emit_out(
    "(call println_i64 (match (call proc_exec b5 \"\" (const u64 4096) (const i64 100))\n"
    "      (ok o5 e5r ec5 sg5) (do (call println_i64 ec5) (const i64 0))\n"
    "      (err err5) (do\n"
    "        (call println_string (call error_name err5))\n"
    "        (call println_i64 err5)\n"
    "        (const i64 0))))",
    ["ETIMEDOUT", "110", "0"],
)

# output limit error
emit_code("(let ah6 (call argv_new))")
emit_out(f"(call println_bool (call argv_add ah6 {anl_str(sys.executable)}))", "true")
emit_out("(call println_bool (call argv_add ah6 \"-c\"))", "true")
emit_out(f"(call println_bool (call argv_add ah6 {anl_str(CHILD_SCRIPT)}))", "true")
emit_out("(call println_bool (call argv_add ah6 \"__big__\"))", "true")
emit_code("(let b6 (call argv_finish ah6))")
emit_code("(call argv_free ah6)")
emit_out(
    "(call println_i64 (match (call proc_exec b6 \"\" (const u64 256) (const i64 0))\n"
    "      (ok o6 e6r ec6 sg6) (do (call println_i64 ec6) (const i64 0))\n"
    "      (err err6) (do\n"
    "        (call println_string (call error_name err6))\n"
    "        (call println_i64 err6)\n"
    "        (const i64 0))))",
    ["EFBIG", "27", "0"],
)

# large stdin/stdout polling without deadlock
emit_code("(let ah7 (call argv_new))")
emit_out(f"(call println_bool (call argv_add ah7 {anl_str(sys.executable)}))", "true")
emit_out("(call println_bool (call argv_add ah7 \"-c\"))", "true")
emit_out(f"(call println_bool (call argv_add ah7 {anl_str(CHILD_SCRIPT)}))", "true")
emit_code("(let b7 (call argv_finish ah7))")
emit_code("(call argv_free ah7)")
emit_code("(let big_in (call repeat \"ab\" (const u64 50000)))")
emit_out(
    "(call println_i64 (match (call proc_exec b7 big_in (const u64 1048576) (const i64 0))\n"
    "      (ok o7 e7r ec7 sg7) (do\n"
    "        (call println_string o7)\n"
    "        (call println_string e7r)\n"
    "        (call println_i64 ec7)\n"
    "        (const i64 0))\n"
    "      (err err7) (do\n"
    "        (call println_i64 err7)\n"
    "        (const i64 0))))",
    [
        expected_child_stdout([], b"ab" * 50000, "child-env", tmp_resolved),
        "ERR:0\n",
        "0",
        "0",
    ],
)
emit_code("(drop big_in)")

# env removes variable; child no longer sees it
emit_out("(call println_bool (call env_remove \"ANL_PROC_TIME_ENV\"))", "true")
emit_out("(call println_bool (call env_has \"ANL_PROC_TIME_ENV\"))", "false")

# raw handle lifecycle: double free and invalid access are safe
emit_code("(let rh (process.spawn_argv ablob \"\" (const u64 4096) (const i64 0)))")
emit_out("(call println_bool (gt rh (const i64 0)))", "true")
emit_out("(call println_i64 (process.result_error rh))", "0")
emit_code("(let rf1 (process.result_free rh))")
emit_out("(call println_bool rf1)", "true")
emit_code("(let rf2 (process.result_free rh))")
emit_out("(call println_bool rf2)", "false")
emit_out("(call println_i64 (process.result_error rh))", "-1")
emit_code("(let rdead (process.result_stdout rh))")
emit_out("(call println_string rdead)", "")

# drop locals holding allocated strings/buffers
for name in ["ablob", "b2", "b3", "b4", "b5", "b6", "b7", "rdead"]:
    emit_code(f"(drop {name})")

src.write_text(
    f'''(anl 1 (module processtimetest)
  (import "{ROOT}/lib/std/time.anl" (only is_leap_year days_in_month iso8601_utc
    format_iso8601_utc format_iso8601_offset parse_iso8601_utc_or parse_iso8601_utc
    parse_iso8601_offset_or parse_iso8601_offset utc_from_parts_or format_rfc2822 parse_rfc2822
    ns_to_us ns_to_ms ns_to_s ms_to_ns ms_to_ns_or us_to_ns us_to_ns_or s_to_ns s_to_ns_or
    duration_add_ns duration_add_ns_or duration_sub_ns duration_sub_ns_or
    duration_ns_from_parts duration_ns_from_parts_or sleep_ns sleep_ms monotonic_ns
    monotonic_elapsed_ns local_offset_minutes local_offset_minutes_or
    format_iso8601_local_or format_iso8601_local format_rfc2822_local_or))
  (import "{ROOT}/lib/std/env.anl" (only (get env_get) (get_or env_get_or) (has env_has)
    (set env_set) (remove env_remove) (count env_count) (entry env_entry)
    (name env_name) (value env_value)))
  (import "{ROOT}/lib/std/process.anl" (only argv_new argv_add argv_finish argv_free
    (chdir proc_chdir) (cwd proc_cwd) (pid proc_pid) (exec proc_exec) error_name))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64 println_u64))
  (import "{ROOT}/lib/std/string.anl" (only println_string concat repeat))
  (fn main (params) (ret u32) (effects io alloc)
{chr(10).join(calls)}
    (return (const u32 0))))
'''
)

exe = tmp / "process_time"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rb.returncode != 0:
    print(rb.stdout.decode("utf-8", "replace"))
    print(rb.stderr.decode("utf-8", "replace"))
    sys.exit(1)


def run_case(cmd, tz, offset_minutes, label):
    env = dict(os.environ)
    env["TZ"] = tz
    env.pop("ANL_PROC_TIME_ENV", None)
    start = time.monotonic()
    r = subprocess.run(cmd, cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=60)
    elapsed = time.monotonic() - start
    want = build_expected(offset_minutes)
    if r.returncode != 0:
        print(f"{label} failed rc={r.returncode}:", r.stderr.decode("utf-8", "replace"))
        sys.exit(1)
    out = r.stdout
    if out == want + b"0\n":
        out = want
    if out != want:
        got_lines = out.decode("utf-8", "replace").splitlines()
        want_lines = want.decode("utf-8", "replace").splitlines()
        for idx in range(max(len(got_lines), len(want_lines))):
            g = got_lines[idx] if idx < len(got_lines) else "<missing>"
            w = want_lines[idx] if idx < len(want_lines) else "<missing>"
            if g != w:
                print(f"{label} mismatch at line {idx + 1}:")
                print("  got :", repr(g))
                print("  want:", repr(w))
                break
        print(r.stderr.decode("utf-8", "replace"))
        sys.exit(1)
    if label.endswith("timeout") and elapsed > 4.0:
        print(f"{label} timeout took too long: {elapsed:.2f}s")
        sys.exit(1)


run_case([str(ANLANG), "run", str(src)], "UTC0", 0, "interpreter/UTC")
run_case([str(ANLANG), "run", str(src)], "EST5", -300, "interpreter/EST5")
run_case([str(exe)], "UTC0", 0, "native/UTC")
run_case([str(exe)], "IST-5:30", 330, "native/IST-5:30")

# Native leak/ASan pass when available.
libasan = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)
if libasan:
    env = dict(os.environ)
    env["TZ"] = "UTC0"
    env.pop("ANL_PROC_TIME_ENV", None)
    env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    r = subprocess.run([str(exe)], cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=60)
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 0 or "LeakSanitizer" in err or "ERROR: AddressSanitizer" in err:
        print("native sanitizer failure:", r.returncode, err)
        sys.exit(1)

print("process time smoke ok")
