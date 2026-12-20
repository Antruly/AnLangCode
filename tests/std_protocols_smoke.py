#!/usr/bin/env python3
"""Verify std.http1 / std.http2 adapter modules on interpreter and native backends."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

HTTP1_SRC = r'''(anl 1 (module std_http1_smoke)
  (import "../../lib/std/http1.anl"
    (only parse_request parse_request_with default_options parse_options parse_result
          status_complete status_error status_partial err_header_name
          error_is_framing error_message header_count header_name header_value
          chunked_decode_at chunked_decode chunked_new chunked_free
          chunked_result chunked_done chunked_more sha256_hex))
  (import "../../lib/std/vec.anl" (only (new vnew) (free vfree)))
  (import "../../lib/std/io.anl" (only println_i64 println_u64 println_bool))
  (import "../../lib/std/string.anl" (only println_string))

  (fn main (params) (ret u32) (effects io alloc abort)
    (let h (call vnew (const u64 32)))
    (let req "GET /hello HTTP/1.1\r\nHost: example.com\r\nX-Test: v\r\n\r\nBODY")
    (let r (call parse_request req h))
    (call println_i64 (get r status))
    (call println_i64 (get r err))
    (call println_u64 (get r method_len))
    (call println_u64 (get r target_len))
    (call println_u64 (get r header_count))
    (call println_u64 (call header_count h))
    (call println_string (call header_name req h (const u64 0)))
    (call println_string (call header_value req h (const u64 0)))
    (call println_string (call header_name req h (const u64 1)))
    (call println_string (call header_value req h (const u64 1)))
    (call println_bool (eq (get r status) (call status_complete)))
    (drop r)
    ;; default_options() is a vendor function returning the vendor parse_options
    ;; struct; passing it into parse_request_with exercises both adapter
    ;; conversion directions.
    (let opts (call default_options))
    (let r2 (call parse_request_with "POST /x HTTP/1.1\r\nHost: h\r\nContent-Length: 2\r\n\r\nok" h opts))
    (call println_i64 (get r2 status))
    (call println_u64 (get r2 body_len))
    (drop r2)
    (let er (call parse_request "GET / HTTP/1.1\r\nBad Header: x\r\n\r\n" h))
    (call println_i64 (get er status))
    (call println_i64 (get er err))
    (call println_bool (call error_is_framing (get er err)))
    (call println_string (call error_message (get er err)))
    (drop er)
    ;; chunked_decode_at: input at offset 16, output at offset 0 (non-overlapping).
    (let body (bytes.new (const u64 64)))
    (let pad (bytes.append_str body "XXXXXXXXXXXXXXXX"))
    (let chunked "5\r\nhello\r\n0\r\n\r\n")
    (let ap (bytes.append_str body chunked))
    (let cr (call chunked_decode_at body (const u64 16) (str.len chunked) (const u64 0)))
    (call println_i64 (get cr status))
    (call println_u64 (get cr out))
    (call println_u64 (get cr rest))
    (call println_string (bytes.slice_to_string body (const u64 0) (get cr out)))
    (drop cr) (drop ap) (drop pad)
    (bytes.free body)
    (call println_string (call sha256_hex "abc"))
    (call vfree h)
    (return (const u32 0))))
'''

HTTP1_EXPECTED = (
    "1\n"
    "0\n"
    "3\n"
    "6\n"
    "2\n"
    "2\n"
    "Host\n"
    "example.com\n"
    "X-Test\n"
    "v\n"
    "true\n"
    "1\n"
    "2\n"
    "2\n"
    "6\n"
    "false\n"
    "invalid field name\n"
    "1\n"
    "5\n"
    "0\n"
    "hello\n"
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\n"
).encode()

HTTP2_SRC = r'''(anl 1 (module std_http2_smoke)
  (import "../../lib/std/http2.anl"
    (only hpack_dec_new hpack_dec_free hpack_dec_decode hpack_result
          hp_status_ok hdr_name hdr_value
          frame_parse frame_view fv_frame fv_incomplete
          frame_ser_settings frame_ser_headers frame_ser_data ser_result
          conn_new_ex conn_free conn_feed feed_result feed_ok
          conn_ev_count conn_ev_type conn_ev_stream conn_ev_flags
          conn_ev_hdr_count conn_ev_hdr_name conn_ev_hdr_value conn_ev_data
          hex_decode hex_encode huffman_encode huffman_decode))
  (import "../../lib/std/vec.anl" (only (new vnew) (free vfree)))
  (import "../../lib/std/io.anl" (only println_i64 println_u64 println_bool))
  (import "../../lib/std/string.anl" (only println_string))

  (fn main (params) (ret u32) (effects io alloc abort)
    ; HPACK decode of RFC 7541 C.3 first request without Huffman.
    (let dec (call hpack_dec_new (const u64 4096)))
    (let spans (call vnew (const u64 64)))
    (let blk (call hex_decode "828684410f7777772e6578616d706c652e636f6d"))
    (let hr (call hpack_dec_decode dec blk (const u64 0) (str.len blk) spans))
    (call println_i64 (get hr status))
    (call println_u64 (get hr hdr_count))
    (let pool (get hr body))
    (call println_string (call hdr_name pool spans (const u64 0)))
    (call println_string (call hdr_value pool spans (const u64 0)))
    (call println_string (call hdr_name pool spans (const u64 3)))
    (call println_string (call hdr_value pool spans (const u64 3)))
    (drop hr) (drop blk)
    (call hpack_dec_free dec)
    (call vfree spans)

    ; Frame parse: DATA stream=1 END_STREAM payload "hello".
    (let ds (call frame_ser_data (const u64 1) (const bool true) (const bool false) (const u64 0) "hello" (const u64 16384)))
    (call println_bool (get ds ok))
    (let dframe (get ds data))
    (drop ds)
    (let fr (call frame_parse dframe (const u64 0) (str.len dframe) (const u64 16384)))
    (call println_i64 (get fr status))
    (call println_u64 (get fr frame_type))
    (call println_u64 (get fr flags))
    (call println_u64 (get fr stream))
    (call println_u64 (get fr data_len))
    (call println_string (str.slice dframe (get fr data_off) (get fr data_len)))
    (drop fr)
    (let inc (call frame_parse "abc" (const u64 0) (const u64 3) (const u64 16384)))
    (call println_i64 (get inc status))
    (call println_u64 (get inc need))
    (drop inc)

    ; Connection create + feed: preface, SETTINGS, HEADERS (RFC huffman), DATA.
    (let sor (call frame_ser_settings (const bool false) "" (const u64 16384) (const u64 1)))
    (call println_bool (get sor ok))
    (let settings (get sor data))
    (drop sor)
    (let hb (call hex_decode "828684418cf1e3c2e5f23a6ba0ab90f4ff"))
    (let hor (call frame_ser_headers (const u64 1) (const bool false) (const bool true)
                (const bool false) (const u64 0) (const bool false) (const bool false)
                (const u64 0) (const u64 0) hb (const u64 16384)))
    (call println_bool (get hor ok))
    (let headers (get hor data))
    (drop hor) (drop hb)
    (let pref "PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n")
    (let all (str.concat (str.concat (str.concat pref settings) headers) dframe))
    (let ch (call conn_new_ex (const u64 1) (const u64 16384) (const u64 65536)
              (const u64 100) (const u64 65535)))
    (let res (call conn_feed ch all (const u64 0) (str.len all)))
    (call println_i64 (get res status))
    (drop res)
    (call println_u64 (call conn_ev_count ch))
    (call println_i64 (call conn_ev_type ch (const u64 0)))
    (call println_i64 (call conn_ev_type ch (const u64 1)))
    (call println_u64 (call conn_ev_stream ch (const u64 1)))
    (call println_u64 (call conn_ev_hdr_count ch (const u64 1)))
    (call println_string (call conn_ev_hdr_name ch (const u64 1) (const u64 0)))
    (call println_string (call conn_ev_hdr_value ch (const u64 1) (const u64 3)))
    (call println_i64 (call conn_ev_type ch (const u64 2)))
    (call println_string (call conn_ev_data ch (const u64 2) all))
    (call println_u64 (call conn_ev_flags ch (const u64 2)))
    (call conn_free ch)

    ; Huffman round-trip via vendor helpers.
    (let hx (call huffman_encode "abc" (const u64 0) (const u64 3)))
    (call println_string (call hex_encode hx))
    (let dec2 (call huffman_decode (call hex_decode "1c64") (const u64 0) (const u64 2)))
    (call println_bool (get dec2 ok))
    (call println_string (get dec2 data))
    (drop dec2)
    (return (const u32 0))))
'''

HTTP2_EXPECTED = (
    "0\n"
    "4\n"
    ":method\n"
    "GET\n"
    ":authority\n"
    "www.example.com\n"
    "true\n"
    "1\n"
    "0\n"
    "1\n"
    "1\n"
    "5\n"
    "hello\n"
    "0\n"
    "9\n"
    "true\n"
    "true\n"
    "0\n"
    "3\n"
    "5\n"
    "2\n"
    "1\n"
    "4\n"
    ":method\n"
    "www.example.com\n"
    "1\n"
    "hello\n"
    "1\n"
    "1c64\n"
    "true\n"
    "abc\n"
).encode()

MINI_HTTP1_SRC = r'''(anl 1 (module only_http1)
  (import "../../lib/std/http1.anl"
    (only parse_request parse_result status_complete parse_options default_options))
  (fn main (params) (ret u32) (effects alloc)
    (let opts (call default_options))
    (drop opts)
    (let r (call parse_request "GET / HTTP/1.1\r\nHost: x\r\n\r\n" (const i64 0)))
    (let st (get r status))
    (drop r)
    (return (cast wrap u32 st))))
'''

INCLUDE_SRC = r'''(anl 1 (module include_http_smoke)
  (import "http1.anl" (only parse_request status_complete))
  (import "http2.anl" (only huffman_encode hex_encode))
  (import "io.anl" (only println_bool))
  (import "string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let r (call parse_request "GET / HTTP/1.1\r\nHost: x\r\n\r\n" (const i64 0)))
    (call println_bool (eq (get r status) (call status_complete)))
    (let hx (call huffman_encode "abc" (const u64 0) (const u64 3)))
    (call println_string (call hex_encode hx))
    (return (const u32 0))))
'''

INCLUDE_EXPECTED = b"true\n1c64\n"


def check_program(src_path: Path, expected: bytes, build: bool = True,
                  env=None, cwd=ROOT):
    rc = subprocess.run([str(ANLANG), "check", str(src_path)], cwd=str(cwd),
                        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rc.returncode != 0 or rc.stderr:
        print("check stderr:", rc.stderr.decode("utf-8", "replace"))
        sys.exit(1)
    ri = subprocess.run([str(ANLANG), "run", str(src_path)], cwd=str(cwd),
                        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    interp_out = ri.stdout
    if interp_out == expected + b"0\n":
        interp_out = expected
    if ri.returncode != 0 or interp_out != expected:
        print("interp rc:", ri.returncode)
        print("interp stdout:", ri.stdout)
        print("interp stderr:", ri.stderr.decode("utf-8", "replace"))
        print("expected:", expected)
        sys.exit(1)
    if not build:
        return
    tmp = Path(tempfile.mkdtemp(prefix="anlproto-"))
    try:
        exe = tmp / "prog"
        rb = subprocess.run([str(ANLANG), "build", str(src_path), "-o", str(exe)],
                            cwd=str(cwd), env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        if rb.returncode != 0 or rb.stderr:
            print("build stderr:", rb.stderr.decode("utf-8", "replace"))
            sys.exit(1)
        rn = subprocess.run([str(exe)], cwd=str(cwd), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        if rn.returncode != 0 or rn.stdout != expected:
            print("native rc:", rn.returncode)
            print("native stdout:", rn.stdout)
            print("native stderr:", rn.stderr.decode("utf-8", "replace"))
            sys.exit(1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    work = Path(tempfile.mkdtemp(prefix="_smoke_", dir=ROOT / "tests"))
    try:
        h1 = work / "http1_smoke.anl"
        h1.write_text(HTTP1_SRC)
        check_program(h1, HTTP1_EXPECTED)

        h2 = work / "http2_smoke.anl"
        h2.write_text(HTTP2_SRC)
        check_program(h2, HTTP2_EXPECTED)

        mini = work / "only_http1.anl"
        mini.write_text(MINI_HTTP1_SRC)
        # Direct relative import of lib/std/http1.anl without
        # ANLANG_INCLUDE_PATH; status_complete is 1.
        rc = subprocess.run([str(ANLANG), "check", str(mini)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rc.returncode != 0 or rc.stderr:
            print("only_http1 check stderr:", rc.stderr.decode("utf-8", "replace"))
            sys.exit(1)
        ri = subprocess.run([str(ANLANG), "run", str(mini)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if ri.returncode != 0 or ri.stdout != b"1\n":
            print("only_http1 stdout:", ri.stdout)
            print("only_http1 stderr:", ri.stderr.decode("utf-8", "replace"))
            sys.exit(1)

        inc_tmp = Path(tempfile.mkdtemp(prefix="anlhttp-inc-"))
        try:
            inc = inc_tmp / "include_smoke.anl"
            inc.write_text(INCLUDE_SRC)
            env = dict(os.environ)
            env["ANLANG_INCLUDE_PATH"] = "anlang/lib/std"
            check_program(inc, INCLUDE_EXPECTED, build=True, env=env, cwd=ROOT)
        finally:
            shutil.rmtree(inc_tmp, ignore_errors=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    sync = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_sync.py")],
                          cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    expected_modules = f"{len(list((ROOT / 'anlang' / 'lib' / 'std').glob('*.anl')))} stdlib modules".encode()
    if sync.returncode != 0 or expected_modules not in sync.stdout:
        print("sync check stdout:", sync.stdout.decode("utf-8", "replace"))
        print("sync check stderr:", sync.stderr.decode("utf-8", "replace"))
        sys.exit(1)

    print("std protocols smoke ok")


if __name__ == "__main__":
    main()
