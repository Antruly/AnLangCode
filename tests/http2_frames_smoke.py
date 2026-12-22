#!/usr/bin/env python3
"""Dual-backend smoke test for std.http2_h2c (h2c framing and connection layer).

Covers:
- strict frame encoding/decoding for DATA, HEADERS, PRIORITY, RST_STREAM,
  SETTINGS, PING, GOAWAY, WINDOW_UPDATE, CONTINUATION and unknown frames,
  including size limits, stream-id validation, padded/priority fields,
  SETTINGS ACK payload rules, PING opaque data and GOAWAY fields;
- error-code/limit helpers, header-blob helpers and invalid-handle behavior
  on both the interpreter and native backends;
- live loopback h2c exchanges (GET, POST with a >64 KiB body exercising
  flow-control WINDOW_UPDATE refill, trailers, SETTINGS ACK, GOAWAY,
  RST/invalid-stream handling) on the interpreter and native backends;
- raw-wire peer scenarios against a running h2c server: preface/SETTINGS
  exchange, SETTINGS ACK, PING echo, PING ACK, bad SETTINGS ACK payload,
  oversized frame, CONTINUATION stream ordering, stream-level and
  connection-level flow-control violations (RST_STREAM and GOAWAY).

Prints `http2 frames smoke ok` on success.
"""
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

PREFACE = b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n"

FT_DATA = 0
FT_HEADERS = 1
FT_RST_STREAM = 3
FT_SETTINGS = 4
FT_PING = 6
FT_GOAWAY = 7
FT_CONTINUATION = 9

FLAG_END_STREAM = 0x1
FLAG_ACK = 0x1
FLAG_END_HEADERS = 0x4

ERR_NO_ERROR = 0
ERR_PROTOCOL = 1
ERR_FLOW_CONTROL = 3
ERR_FRAME_SIZE = 6

REQ_BLOCK = "828684410f7777772e6578616d706c652e636f6d"


def fail(label, *details):
    print(label)
    for d in details:
        if isinstance(d, bytes):
            d = d.decode("utf-8", "replace")
        print(d)
    sys.exit(1)


def normalize(out, expected):
    if out == expected + b"0\n":
        return expected
    if out == expected:
        return expected
    return out


def clean_env():
    env = dict(__import__("os").environ)
    for key in ("ANLANG_ASYNC_BACKEND", "ANLANG_NET_BACKEND",
                "ANLANG_BACKENDS_FILE", "LD_PRELOAD", "ASAN_OPTIONS"):
        env.pop(key, None)
    return env


def run_dual_program(work: Path, name: str, src: str, expected: str):
    src_path = work / f"{name}.anl"
    src_path.write_text(src)
    expected_b = expected.encode()
    ri = subprocess.run([str(ANLANG), "run", str(src_path)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        env=clean_env(), timeout=600)
    if ri.returncode != 0 or normalize(ri.stdout, expected_b) != expected_b:
        fail(f"{name}: interpreter mismatch", f"rc={ri.returncode}",
             f"stdout={ri.stdout!r}", f"expected={expected_b!r}", ri.stderr)
    exe = work / name
    rb = subprocess.run([str(ANLANG), "build", str(src_path), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=clean_env(), timeout=600)
    if rb.returncode != 0:
        fail(f"{name}: native build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=clean_env(), timeout=600)
    if rn.returncode != 0 or normalize(rn.stdout, expected_b) != expected_b:
        fail(f"{name}: native mismatch", f"rc={rn.returncode}",
             f"stdout={rn.stdout!r}", f"expected={expected_b!r}", rn.stderr)
    print(f"ok: {name} interpreter+native")


# ---------------------------------------------------------------------------
# Part A: pure frame / helper / handle validation program
# ---------------------------------------------------------------------------

PURE_SRC = r'''(anl 1
  (module http2_frames_pure)

  (import "__ROOT__/lib/std/testing.anl"
    (only assert_eq_u64 assert_eq_i64 assert_eq_bool assert_eq_string
          assert_true assert_false))
  (import "__ROOT__/lib/std/http2.anl"
    (only frame_view ser_result
          fv_incomplete fv_frame fv_conn_error fv_stream_error
          ft_data ft_headers ft_priority ft_rst_stream ft_settings
          ft_ping ft_goaway ft_window_update ft_continuation
          flag_end_stream flag_ack flag_end_headers flag_padded flag_priority
          (err_protocol h2_err_protocol)
          (err_frame_size h2_err_frame_size)
          (err_flow_control h2_err_flow_control)
          hex_decode hex_encode))
  (import "__ROOT__/lib/std/http2_h2c.anl"
    (only err_ok err_invalid_arg err_connect err_timeout err_io err_eof
          err_protocol err_stream err_frame_size err_flow_control err_hpack
          err_invalid_handle err_limit err_closed err_headers
          error_message default_timeout_ms max_config_timeout_ms
          default_max_frame default_max_header_list default_max_streams
          default_initial_window max_initial_window max_header_block
          min_config_frame max_config_frame max_config_streams max_config_backlog
          stream_id_valid_client stream_id_valid_server
          frame_encode_data frame_encode_headers frame_encode_priority
          frame_encode_rst_stream frame_encode_settings frame_encode_ping
          frame_encode_goaway frame_encode_window_update
          frame_encode_continuation frame_encode_unknown frame_parse_strict
          hdr_blob_add headers_get
          server_listen server_port server_close
          conn_client_new_ex conn_client_new conn_free conn_close conn_valid
          conn_role conn_timeout_ms conn_socket conn_local_max_frame
          conn_peer_max_frame conn_peer_max_streams conn_peer_initial_window
          conn_peer_connection_window conn_stream_count conn_stream_send_window
          conn_stream_recv_window conn_stream_state conn_settings_acked
          conn_goaway_received conn_goaway_last conn_goaway_code
          conn_frames_sent conn_frames_received conn_last_error
          conn_send_ping conn_send_window_update conn_send_rst conn_send_goaway
          conn_shutdown conn_ping conn_send_headers conn_send_data
          conn_read_frame conn_read_frame_ex conn_open_stream
          conn_server_new_ex conn_server_new client_request server_read_request
          server_send_response server_send_trailers))
  (import "__ROOT__/lib/std/io.anl"
    (only println_i64 println_u64 println_bool))
  (import "__ROOT__/lib/std/string.anl" (only println_string))

  (fn ser_ok
    (params (r ser_result))
    (ret string)
    (effects alloc abort)
    (call assert_eq_bool (get r ok) (const bool true))
    (let data (get r data))
    (drop r)
    (return data))

  (fn expect_ser_fail
    (params (r ser_result) (want u64))
    (ret unit)
    (effects alloc abort)
    (call assert_eq_bool (get r ok) (const bool false))
    (call assert_eq_u64 (get r err_code) want)
    (drop r)
    (return (const unit)))

  (fn parse_strict_hex
    (params (hx string) (mx u64) (role u64))
    (ret frame_view)
    (effects alloc abort)
    (let b (call hex_decode hx))
    (let v (call frame_parse_strict b (const u64 0) (str.len b) mx role))
    (drop b)
    (return v))

  (fn test_constants
    (params)
    (ret unit)
    (effects io alloc abort)
    (call assert_eq_i64 (call err_ok) (const i64 0))
    (call assert_eq_i64 (call err_invalid_arg) (const i64 -1))
    (call assert_eq_i64 (call err_connect) (const i64 -2))
    (call assert_eq_i64 (call err_timeout) (const i64 -3))
    (call assert_eq_i64 (call err_io) (const i64 -4))
    (call assert_eq_i64 (call err_eof) (const i64 -5))
    (call assert_eq_i64 (call err_protocol) (const i64 -6))
    (call assert_eq_i64 (call err_stream) (const i64 -7))
    (call assert_eq_i64 (call err_frame_size) (const i64 -8))
    (call assert_eq_i64 (call err_flow_control) (const i64 -9))
    (call assert_eq_i64 (call err_hpack) (const i64 -10))
    (call assert_eq_i64 (call err_invalid_handle) (const i64 -11))
    (call assert_eq_i64 (call err_limit) (const i64 -12))
    (call assert_eq_i64 (call err_closed) (const i64 -13))
    (call assert_eq_i64 (call err_headers) (const i64 -14))
    (call assert_eq_string (call error_message (call err_protocol)) "err_protocol")
    (call assert_eq_string (call error_message (call err_headers)) "err_headers")
    (call assert_eq_string (call error_message (call err_ok)) "err_ok")
    (call assert_eq_string (call error_message (const i64 999)) "err_unknown")
    (call assert_eq_i64 (call default_timeout_ms) (const i64 5000))
    (call assert_eq_i64 (call max_config_timeout_ms) (const i64 600000))
    (call assert_eq_u64 (call default_max_frame) (const u64 16384))
    (call assert_eq_u64 (call default_max_header_list) (const u64 65536))
    (call assert_eq_u64 (call default_max_streams) (const u64 100))
    (call assert_eq_u64 (call default_initial_window) (const u64 65535))
    (call assert_eq_u64 (call max_initial_window) (const u64 2147483647))
    (call assert_eq_u64 (call max_header_block) (const u64 1048576))
    (call assert_eq_u64 (call min_config_frame) (const u64 16384))
    (call assert_eq_u64 (call max_config_frame) (const u64 16777215))
    (call assert_eq_u64 (call max_config_streams) (const u64 4294967295))
    (call assert_eq_u64 (call max_config_backlog) (const u64 4096))
    (call println_string "ok: constants")
    (return (const unit)))

  (fn test_stream_ids_and_helpers
    (params)
    (ret unit)
    (effects io alloc abort)
    (call assert_true (call stream_id_valid_client (const u64 1)))
    (call assert_true (call stream_id_valid_client (const u64 2147483647)))
    (call assert_false (call stream_id_valid_client (const u64 0)))
    (call assert_false (call stream_id_valid_client (const u64 2)))
    (call assert_false (call stream_id_valid_client (const u64 2147483649)))
    (call assert_true (call stream_id_valid_server (const u64 2)))
    (call assert_true (call stream_id_valid_server (const u64 2147483646)))
    (call assert_false (call stream_id_valid_server (const u64 0)))
    (call assert_false (call stream_id_valid_server (const u64 1)))
    (call assert_false (call stream_id_valid_server (const u64 2147483648)))
    (let b1 (call hdr_blob_add "" ":method" "GET"))
    (let b2 (call hdr_blob_add b1 "x-a" "v1"))
    (let b3 (call hdr_blob_add b2 "x-a" "v2"))
    (call assert_eq_string (call headers_get b3 ":method") "GET")
    (call assert_eq_string (call headers_get b3 "x-a") "v1")
    (call assert_eq_string (call headers_get b3 "missing") "")
    (call assert_eq_string (call headers_get "" ":method") "")
    (drop b3) (drop b2) (drop b1)
    (call println_string "ok: stream ids and header helpers")
    (return (const unit)))

  (fn test_frame_encode_decode
    (params)
    (ret unit)
    (effects io alloc abort)
    ;; DATA encode: exact RFC 7540 frame and strict round-trip.
    (let d1 (call ser_ok (call frame_encode_data (const u64 1) (const bool true)
                (const bool false) (const u64 0) "hello" (const u64 16384))))
    (call assert_eq_string (call hex_encode d1) "00000500010000000168656c6c6f")
    (let v1 (call frame_parse_strict d1 (const u64 0) (str.len d1)
               (const u64 16384) (const u64 0)))
    (call assert_eq_i64 (get v1 status) (call fv_frame))
    (call assert_eq_u64 (get v1 frame_type) (call ft_data))
    (call assert_eq_u64 (get v1 flags) (call flag_end_stream))
    (call assert_eq_u64 (get v1 stream) (const u64 1))
    (call assert_eq_u64 (get v1 data_len) (const u64 5))
    (call assert_eq_string (str.slice d1 (get v1 data_off) (get v1 data_len)) "hello")
    (drop v1) (drop d1)
    ;; Padded DATA.
    (let d2 (call ser_ok (call frame_encode_data (const u64 3) (const bool false)
                (const bool true) (const u64 2) "abc" (const u64 16384))))
    (let v2 (call frame_parse_strict d2 (const u64 0) (str.len d2)
               (const u64 16384) (const u64 0)))
    (call assert_eq_i64 (get v2 status) (call fv_frame))
    (call assert_eq_u64 (get v2 pad_len) (const u64 2))
    (call assert_eq_string (str.slice d2 (get v2 data_off) (get v2 data_len)) "abc")
    (drop v2) (drop d2)
    ;; HEADERS with padding + priority.
    (let h1 (call ser_ok (call frame_encode_headers (const u64 3) (const bool true)
                (const bool true) (const bool true) (const u64 1)
                (const bool true) (const bool true) (const u64 1)
                (const u64 15) "xy" (const u64 16384))))
    (let hv1 (call frame_parse_strict h1 (const u64 0) (str.len h1)
                (const u64 16384) (const u64 0)))
    (call assert_eq_i64 (get hv1 status) (call fv_frame))
    (call assert_eq_u64 (get hv1 frame_type) (call ft_headers))
    (call assert_eq_u64 (get hv1 flags)
      (bor (call flag_end_stream)
        (bor (call flag_end_headers)
          (bor (call flag_padded) (call flag_priority)))))
    (call assert_eq_bool (get hv1 has_priority) (const bool true))
    (call assert_eq_bool (get hv1 exclusive) (const bool true))
    (call assert_eq_u64 (get hv1 dependency) (const u64 1))
    (call assert_eq_u64 (get hv1 weight) (const u64 15))
    (call assert_eq_u64 (get hv1 pad_len) (const u64 1))
    (call assert_eq_string (str.slice h1 (get hv1 data_off) (get hv1 data_len)) "xy")
    (drop hv1) (drop h1)
    ;; PRIORITY.
    (let p1 (call ser_ok (call frame_encode_priority (const u64 5) (const bool true)
                (const u64 2) (const u64 7))))
    (let pv1 (call frame_parse_strict p1 (const u64 0) (str.len p1)
                (const u64 16384) (const u64 0)))
    (call assert_eq_u64 (get pv1 frame_type) (call ft_priority))
    (call assert_eq_bool (get pv1 exclusive) (const bool true))
    (call assert_eq_u64 (get pv1 dependency) (const u64 2))
    (call assert_eq_u64 (get pv1 weight) (const u64 7))
    (drop pv1) (drop p1)
    ;; RST_STREAM.
    (let rs1 (call ser_ok (call frame_encode_rst_stream (const u64 5) (const u64 8))))
    (let rsv1 (call frame_parse_strict rs1 (const u64 0) (str.len rs1)
                 (const u64 16384) (const u64 0)))
    (call assert_eq_u64 (get rsv1 frame_type) (call ft_rst_stream))
    (call assert_eq_u64 (get rsv1 stream) (const u64 5))
    (call assert_eq_u64 (get rsv1 code) (const u64 8))
    (drop rsv1) (drop rs1)
    ;; SETTINGS with payload, and empty ACK.
    (let sp (call hex_decode "00040000ffff000500004000000300000064"))
    (let s1 (call ser_ok (call frame_encode_settings (const bool false) sp
                (const u64 16384) (const u64 1))))
    (let sv1 (call frame_parse_strict s1 (const u64 0) (str.len s1)
                (const u64 16384) (const u64 0)))
    (call assert_eq_i64 (get sv1 status) (call fv_frame))
    (call assert_eq_u64 (get sv1 frame_type) (call ft_settings))
    (call assert_eq_u64 (get sv1 setting_count) (const u64 3))
    (call assert_eq_u64 (get sv1 stream) (const u64 0))
    (drop sv1) (drop s1) (drop sp)
    (let sa (call ser_ok (call frame_encode_settings (const bool true) ""
                (const u64 16384) (const u64 1))))
    (let sav (call frame_parse_strict sa (const u64 0) (str.len sa)
                (const u64 16384) (const u64 0)))
    (call assert_eq_u64 (get sav flags) (call flag_ack))
    (call assert_eq_u64 (get sav setting_count) (const u64 0))
    (drop sav) (drop sa)
    ;; PING (and PING ACK) opaque data.
    (let pg1 (call ser_ok (call frame_encode_ping (const bool false)
                (const u64 72623859790382856))))
    (let pgv1 (call frame_parse_strict pg1 (const u64 0) (str.len pg1)
                 (const u64 16384) (const u64 0)))
    (call assert_eq_u64 (get pgv1 frame_type) (call ft_ping))
    (call assert_eq_u64 (get pgv1 opaque) (const u64 72623859790382856))
    (call assert_eq_u64 (get pgv1 flags) (const u64 0))
    (drop pgv1) (drop pg1)
    (let pga (call ser_ok (call frame_encode_ping (const bool true) (const u64 1))))
    (let pgav (call frame_parse_strict pga (const u64 0) (str.len pga)
                 (const u64 16384) (const u64 0)))
    (call assert_eq_u64 (get pgav flags) (call flag_ack))
    (call assert_eq_u64 (get pgav opaque) (const u64 1))
    (drop pgav) (drop pga)
    ;; GOAWAY.
    (let gw1 (call ser_ok (call frame_encode_goaway (const u64 5) (const u64 11)
                "bye" (const u64 16384))))
    (let gwv1 (call frame_parse_strict gw1 (const u64 0) (str.len gw1)
                 (const u64 16384) (const u64 0)))
    (call assert_eq_u64 (get gwv1 frame_type) (call ft_goaway))
    (call assert_eq_u64 (get gwv1 last_stream) (const u64 5))
    (call assert_eq_u64 (get gwv1 code) (const u64 11))
    (call assert_eq_string (str.slice gw1 (get gwv1 data_off) (get gwv1 data_len)) "bye")
    (drop gwv1) (drop gw1)
    ;; WINDOW_UPDATE.
    (let wu1 (call ser_ok (call frame_encode_window_update (const u64 0) (const u64 5))))
    (let wuv1 (call frame_parse_strict wu1 (const u64 0) (str.len wu1)
                 (const u64 16384) (const u64 0)))
    (call assert_eq_u64 (get wuv1 frame_type) (call ft_window_update))
    (call assert_eq_u64 (get wuv1 code) (const u64 5))
    (call assert_eq_u64 (get wuv1 stream) (const u64 0))
    (drop wuv1) (drop wu1)
    ;; CONTINUATION.
    (let c1 (call ser_ok (call frame_encode_continuation (const u64 5)
                (const bool true) "zz" (const u64 16384))))
    (let cv1 (call frame_parse_strict c1 (const u64 0) (str.len c1)
                (const u64 16384) (const u64 0)))
    (call assert_eq_u64 (get cv1 frame_type) (call ft_continuation))
    (call assert_eq_u64 (get cv1 flags) (call flag_end_headers))
    (call assert_eq_u64 (get cv1 data_len) (const u64 2))
    (drop cv1) (drop c1)
    ;; Unknown extension frame.
    (let u1 (call ser_ok (call frame_encode_unknown (const u64 250) (const u64 51)
                (const u64 0) "ext" (const u64 16384))))
    (let uv1 (call frame_parse_strict u1 (const u64 0) (str.len u1)
                (const u64 16384) (const u64 0)))
    (call assert_eq_u64 (get uv1 frame_type) (const u64 250))
    (call assert_eq_u64 (get uv1 flags) (const u64 51))
    (call assert_eq_u64 (get uv1 data_len) (const u64 3))
    (call assert_eq_string (str.slice u1 (get uv1 data_off) (get uv1 data_len)) "ext")
    (drop uv1) (drop u1)
    (call println_string "ok: frame encode/decode")
    (return (const unit)))

  (fn test_frame_negatives
    (params)
    (ret unit)
    (effects io alloc abort)
    ;; Strict config bounds for max_frame_size.
    (call expect_ser_fail (call frame_encode_data (const u64 1) (const bool false)
                (const bool false) (const u64 0) "a" (const u64 16383))
      (call h2_err_frame_size))
    (call expect_ser_fail (call frame_encode_data (const u64 1) (const bool false)
                (const bool false) (const u64 0) "a" (const u64 16777216))
      (call h2_err_frame_size))
    (call expect_ser_fail (call frame_encode_headers (const u64 1)
                (const bool false) (const bool true) (const bool false) (const u64 0)
                (const bool false) (const bool false) (const u64 0) (const u64 0)
                "x" (const u64 16383)) (call h2_err_frame_size))
    (call expect_ser_fail (call frame_encode_goaway (const u64 0) (const u64 0)
                "" (const u64 16383)) (call h2_err_frame_size))
    (call expect_ser_fail (call frame_encode_continuation (const u64 1)
                (const bool true) "x" (const u64 16383)) (call h2_err_frame_size))
    (call expect_ser_fail (call frame_encode_unknown (const u64 250) (const u64 0)
                (const u64 0) "x" (const u64 16383)) (call h2_err_frame_size))
    ;; Invalid stream ids, payload sizes and padding.
    (call expect_ser_fail (call frame_encode_data (const u64 0) (const bool false)
                (const bool false) (const u64 0) "a" (const u64 16384))
      (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_data (const u64 1) (const bool false)
                (const bool false) (const u64 0) "abcde" (const u64 4))
      (call h2_err_frame_size))
    (call expect_ser_fail (call frame_encode_data (const u64 1) (const bool false)
                (const bool true) (const u64 256) "a" (const u64 16384))
      (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_priority (const u64 5)
                (const bool false) (const u64 5) (const u64 0))
      (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_priority (const u64 5)
                (const bool false) (const u64 0) (const u64 256))
      (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_rst_stream (const u64 0) (const u64 0))
      (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_rst_stream (const u64 1)
                (const u64 4294967296)) (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_settings (const bool false) ""
                (const u64 16383) (const u64 1)) (call h2_err_frame_size))
    (call expect_ser_fail (call frame_encode_settings (const bool false) ""
                (const u64 16384) (const u64 2)) (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_goaway (const u64 2147483648)
                (const u64 0) "" (const u64 16384)) (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_window_update (const u64 1) (const u64 0))
      (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_window_update (const u64 1)
                (const u64 2147483648)) (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_window_update (const u64 2147483648)
                (const u64 1)) (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_continuation (const u64 0)
                (const bool true) "x" (const u64 16384)) (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_unknown (const u64 8) (const u64 0)
                (const u64 0) "x" (const u64 16384)) (call h2_err_protocol))
    (call expect_ser_fail (call frame_encode_unknown (const u64 256) (const u64 0)
                (const u64 0) "x" (const u64 16384)) (call h2_err_protocol))
    ;; Strict parse rejects invalid config/role.
    (let badmx (call parse_strict_hex "000000000000000001" (const u64 16383)
                  (const u64 0)))
    (call assert_eq_i64 (get badmx status) (call fv_conn_error))
    (call assert_eq_u64 (get badmx err_code) (call h2_err_protocol))
    (drop badmx)
    (let badrole (call parse_strict_hex "000000000000000001" (const u64 16384)
                    (const u64 2)))
    (call assert_eq_i64 (get badrole status) (call fv_conn_error))
    (call assert_eq_u64 (get badrole err_code) (call h2_err_protocol))
    (drop badrole)
    ;; Frame-level RFC 7540 errors.
    (let f0 (call parse_strict_hex "000000000000000000" (const u64 16384)
               (const u64 0)))
    (call assert_eq_i64 (get f0 status) (call fv_conn_error))
    (call assert_eq_u64 (get f0 err_code) (call h2_err_protocol))
    (drop f0)
    (let fpad (call parse_strict_hex "00000100080000000101" (const u64 16384)
                 (const u64 0)))
    (call assert_eq_i64 (get fpad status) (call fv_conn_error))
    (call assert_eq_u64 (get fpad err_code) (call h2_err_protocol))
    (drop fpad)
    (let fh (call parse_strict_hex "00000101280000000100" (const u64 16384)
               (const u64 0)))
    (call assert_eq_i64 (get fh status) (call fv_conn_error))
    (call assert_eq_u64 (get fh err_code) (call h2_err_frame_size))
    (drop fh)
    (let fack (call parse_strict_hex "000006040100000000000300000001"
                 (const u64 16384) (const u64 0)))
    (call assert_eq_i64 (get fack status) (call fv_conn_error))
    (call assert_eq_u64 (get fack err_code) (call h2_err_frame_size))
    (drop fack)
    (let fset (call parse_strict_hex "000006040000000000000500003fff"
                 (const u64 16384) (const u64 0)))
    (call assert_eq_i64 (get fset status) (call fv_conn_error))
    (call assert_eq_u64 (get fset err_code) (call h2_err_protocol))
    (drop fset)
    (let fp (call parse_strict_hex "0000080600000000010102030405060708"
                (const u64 16384) (const u64 0)))
    (call assert_eq_i64 (get fp status) (call fv_conn_error))
    (call assert_eq_u64 (get fp err_code) (call h2_err_protocol))
    (drop fp)
    (let fw (call parse_strict_hex "00000408000000000100000000"
                (const u64 16384) (const u64 0)))
    (call assert_eq_i64 (get fw status) (call fv_stream_error))
    (call assert_eq_u64 (get fw err_stream) (const u64 1))
    (call assert_eq_u64 (get fw err_code) (call h2_err_protocol))
    (drop fw)
    (let fc (call parse_strict_hex "000000090000000000" (const u64 16384)
                (const u64 0)))
    (call assert_eq_i64 (get fc status) (call fv_conn_error))
    (call assert_eq_u64 (get fc err_code) (call h2_err_protocol))
    (drop fc)
    ;; Incomplete frame and oversized declared payload.
    (let inc (call parse_strict_hex "000005000000000001aabb" (const u64 16384)
                (const u64 0)))
    (call assert_eq_i64 (get inc status) (call fv_incomplete))
    (call assert_eq_u64 (get inc need) (const u64 14))
    (drop inc)
    (let big (str.concat (call hex_decode "004001000000000001")
                (str.repeat "a" (const u64 16385))))
    (let bigv (call frame_parse_strict big (const u64 0) (str.len big)
                 (const u64 16384) (const u64 0)))
    (call assert_eq_i64 (get bigv status) (call fv_conn_error))
    (call assert_eq_u64 (get bigv err_code) (call h2_err_frame_size))
    (drop bigv) (drop big)
    (call println_string "ok: frame negatives")
    (return (const unit)))

  (fn test_handle_validation
    (params)
    (ret unit)
    (effects io alloc abort)
    (call assert_false (call conn_valid (const i64 -1)))
    (call assert_false (call conn_valid (const i64 0)))
    (call conn_free (const i64 0))
    (call conn_free (const i64 -1))
    (call conn_close (const i64 0))
    (call server_close (const i64 -1))
    (call server_close (const i64 0))
    (call assert_eq_i64 (call server_port (const i64 0)) (const i64 -1))
    (call assert_eq_i64 (call server_port (const i64 -7)) (const i64 -1))
    (call assert_eq_i64 (call server_listen "" (const u32 1) (const u32 1))
      (const i64 0))
    (call assert_eq_i64 (call server_listen "127.0.0.1" (const u32 1) (const u32 0))
      (const i64 0))
    (call assert_eq_i64 (call server_listen "127.0.0.1" (const u32 1) (const u32 4097))
      (const i64 0))
    (call assert_eq_i64 (call conn_client_new_ex "" (const u32 1) (const i64 100)
                (const u64 16384) (const u64 65536) (const u64 100)
                (const u64 65535) (const bool true)) (const i64 0))
    (call assert_eq_i64 (call conn_client_new_ex "127.0.0.1" (const u32 0)
                (const i64 100) (const u64 16384) (const u64 65536)
                (const u64 100) (const u64 65535) (const bool true)) (const i64 0))
    (call assert_eq_i64 (call conn_client_new_ex "127.0.0.1" (const u32 1)
                (const i64 0) (const u64 16384) (const u64 65536)
                (const u64 100) (const u64 65535) (const bool true)) (const i64 0))
    (call assert_eq_i64 (call conn_client_new_ex "127.0.0.1" (const u32 1)
                (const i64 100) (const u64 16383) (const u64 65536)
                (const u64 100) (const u64 65535) (const bool true)) (const i64 0))
    (call assert_eq_i64 (call conn_client_new_ex "127.0.0.1" (const u32 1)
                (const i64 100) (const u64 16384) (const u64 0)
                (const u64 100) (const u64 65535) (const bool true)) (const i64 0))
    (call assert_eq_i64 (call conn_client_new_ex "127.0.0.1" (const u32 1)
                (const i64 100) (const u64 16384) (const u64 65536)
                (const u64 100) (const u64 2147483648) (const bool true)) (const i64 0))
    (call assert_eq_i64 (call conn_client_new "127.0.0.1" (const u32 1)
                (const i64 0)) (const i64 0))
    (call assert_eq_i64 (call conn_server_new_ex (const i64 0) (const i64 100)
                (const u64 16384) (const u64 65536) (const u64 100)
                (const u64 65535) (const bool true)) (const i64 0))
    (call assert_eq_i64 (call conn_server_new (const i64 -1) (const i64 100))
      (const i64 0))
    ;; Accessors and operations on invalid handles.
    (call assert_eq_i64 (call conn_role (const i64 0)) (const i64 -1))
    (call assert_eq_i64 (call conn_timeout_ms (const i64 0)) (const i64 0))
    (call assert_eq_i64 (call conn_socket (const i64 0)) (const i64 0))
    (call assert_eq_u64 (call conn_local_max_frame (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call conn_peer_max_frame (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call conn_peer_max_streams (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call conn_peer_initial_window (const i64 0)) (const u64 0))
    (call assert_eq_i64 (call conn_peer_connection_window (const i64 0))
      (const i64 0))
    (call assert_eq_u64 (call conn_stream_count (const i64 0)) (const u64 0))
    (call assert_eq_i64 (call conn_stream_send_window (const i64 0) (const u64 1))
      (const i64 0))
    (call assert_eq_i64 (call conn_stream_recv_window (const i64 0) (const u64 1))
      (const i64 0))
    (call assert_eq_i64 (call conn_stream_state (const i64 0) (const u64 1))
      (const i64 -1))
    (call assert_false (call conn_settings_acked (const i64 0)))
    (call assert_false (call conn_goaway_received (const i64 0)))
    (call assert_eq_u64 (call conn_goaway_last (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call conn_goaway_code (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call conn_frames_sent (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call conn_frames_received (const i64 0)) (const u64 0))
    (call assert_eq_i64 (call conn_last_error (const i64 0))
      (call err_invalid_handle))
    (call assert_eq_i64 (call conn_send_ping (const i64 0) (const bool false)
                (const u64 1)) (call err_invalid_handle))
    (call assert_eq_i64 (call conn_send_window_update (const i64 0)
                (const u64 0) (const u64 1)) (call err_invalid_handle))
    (call assert_eq_i64 (call conn_send_rst (const i64 0) (const u64 1)
                (const u64 8)) (call err_invalid_handle))
    (call assert_eq_i64 (call conn_send_goaway (const i64 0) (const u64 0)
                (const u64 0) "") (call err_invalid_handle))
    (call assert_eq_i64 (call conn_shutdown (const i64 0))
      (call err_invalid_handle))
    (call assert_eq_i64 (call conn_ping (const i64 0) (const u64 1))
      (call err_invalid_handle))
    (call assert_eq_i64 (call conn_send_headers (const i64 0) (const u64 1)
                "" (const bool true)) (call err_invalid_handle))
    (call assert_eq_i64 (call conn_send_data (const i64 0) (const u64 1)
                "x" (const bool true)) (call err_invalid_handle))
    (call assert_eq_u64 (call conn_open_stream (const i64 0)) (const u64 0))
    (let fev (call conn_read_frame (const i64 0)))
    (call assert_eq_i64 (get fev error) (call err_invalid_handle))
    (drop fev)
    (let fex (call conn_read_frame_ex (const i64 0) (const i64 100)))
    (call assert_eq_i64 (get fex error) (call err_invalid_handle))
    (drop fex)
    (let cr (call client_request (const i64 0) "GET" "http" "127.0.0.1" "/" "" ""))
    (call assert_eq_i64 (get cr error) (call err_invalid_handle))
    (drop cr)
    (let sr (call server_read_request (const i64 0)))
    (call assert_eq_i64 (get sr error) (call err_invalid_handle))
    (drop sr)
    (call assert_eq_i64 (call server_send_response (const i64 0) (const u64 1)
                (const u64 200) "" "") (call err_invalid_handle))
    (call assert_eq_i64 (call server_send_trailers (const i64 0) (const u64 1) "")
      (call err_invalid_handle))
    (call conn_close (const i64 0))
    (call println_string "ok: handle validation")
    (return (const unit)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call test_constants)
    (call test_stream_ids_and_helpers)
    (call test_frame_encode_decode)
    (call test_frame_negatives)
    (call test_handle_validation)
    (call println_string "http2 frames pure ok")
    (return (const u32 0)))
)
'''


# ---------------------------------------------------------------------------
# Part B: loopback client/server exchange (interpreter and native)
# ---------------------------------------------------------------------------

LOOP_SRV_SRC = r'''(anl 1
  (module h2loop_srv)

  (import "__ROOT__/lib/std/testing.anl"
    (only assert_eq_u64 assert_eq_i64 assert_eq_bool assert_eq_string))
  (import "__ROOT__/lib/std/http2_h2c.anl"
    (only server_listen server_port server_close conn_server_new_ex
          server_read_request server_send_response server_send_trailers
          conn_send_headers conn_send_data conn_shutdown conn_open_stream
          conn_free conn_settings_acked conn_frames_sent conn_frames_received
          hdr_blob_add err_ok))
  (import "__ROOT__/lib/std/args.anl" (only (count acount) (get aget)))
  (import "__ROOT__/lib/std/fs.anl" (only write_file))
  (import "__ROOT__/lib/std/io.anl" (only println_u64 println_i64 println_bool))
  (import "__ROOT__/lib/std/string.anl" (only println_string parse_u64_or))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let port (cast wrap u32 (call parse_u64_or (call aget (const u64 0))
                             (const u64 0))))
    (let ready (call aget (const u64 1)))
    (let lis (call server_listen "127.0.0.1" port (const u32 8)))
    (if (eq lis (const i64 0))
      (do (call println_string "S:LISTENFAIL") (return (const u32 1))) (do))
    (let wok (call write_file ready "ready"))
    (if (not wok)
      (do (call println_string "S:READYFAIL") (call server_close lis)
          (return (const u32 1))) (do))
    (if (ne (call server_port lis) (cast wrap i64 port))
      (do (call println_string "S:PORTMISMATCH") (call server_close lis)
          (return (const u32 1))) (do))
    (let h (call conn_server_new_ex lis (const i64 60000)
             (const u64 16384) (const u64 131072) (const u64 100)
             (const u64 65535) (const bool true)))
    (if (eq h (const i64 0))
      (do (call println_string "S:ACCEPTFAIL") (call server_close lis)
          (return (const u32 2))) (do))
    (call println_string "S:ACCEPTED")
    (let go (const bool true))
    (let count (const u64 0))
    (while (and go (lt count (const u64 3)))
      (do
        (let req (call server_read_request h))
        (let er (get req error))
        (if (ne er (call err_ok))
          (do
            (call println_string "S:READERR")
            (call println_i64 er)
            (drop req)
            (set go (const bool false)))
          (do
            (let sid (get req stream))
            (let method (get req method))
            (let path (get req path))
            (let body (get req body))
            (let blen (str.len body))
            (drop req)
            (call println_string (str.concat "S:REQ "
              (str.concat method (str.concat " " (str.concat path " ")))))
            (call println_u64 blen)
            (if (str.eq path "/hello")
              (do
                (let hdrs (call hdr_blob_add "" "x-reply" "ok"))
                (let ehello (call server_send_response h sid (const u64 200)
                              hdrs "hello-back"))
                (call println_string "S:RESP")
                (call println_i64 ehello))
              (do))
            (if (str.eq path "/echo")
              (do
                (let eecho (call server_send_response h sid (const u64 200) "" body))
                (call println_string "S:RESP")
                (call println_i64 eecho))
              (do))
            (if (str.eq path "/trailers")
              (do
                (let hb (call hdr_blob_add "" ":status" "200"))
                (let e1 (call conn_send_headers h sid hb (const bool false)))
                (let e2 (call conn_send_data h sid "body-text" (const bool false)))
                (let tb (call hdr_blob_add "" "x-trailer" "done"))
                (let e3 (call server_send_trailers h sid tb))
                (call println_string "S:RESP3")
                (call println_i64 e1)
                (call println_i64 e2)
                (call println_i64 e3))
              (do))
            (set count (add count (const u64 1)))))))
    (call assert_eq_bool (call conn_settings_acked h) (const bool true))
    (let g (call conn_shutdown h))
    (call println_string "S:GOAWAY")
    (call println_i64 g)
    (let sid2 (call conn_open_stream h))
    (call println_string "S:OPENAFTER")
    (call println_u64 sid2)
    (call println_string "S:COUNTS")
    (call println_u64 (call conn_frames_sent h))
    (call println_u64 (call conn_frames_received h))
    (call conn_free h)
    (call server_close lis)
    (call println_string "S:DONE")
    (return (const u32 0)))
)
'''

LOOP_CLI_SRC = r'''(anl 1
  (module h2loop_cli)

  (import "__ROOT__/lib/std/testing.anl"
    (only assert_eq_u64 assert_eq_i64 assert_eq_bool assert_eq_string
          assert_true assert_false))
  (import "__ROOT__/lib/std/http2.anl"
    (only (err_protocol h2_err_protocol)))
  (import "__ROOT__/lib/std/http2_h2c.anl"
    (only conn_client_new_ex conn_free conn_close conn_role conn_timeout_ms
          conn_socket conn_local_max_frame conn_peer_max_frame
          conn_peer_max_streams conn_peer_initial_window
          conn_peer_connection_window conn_stream_count conn_stream_send_window
          conn_stream_recv_window conn_stream_state conn_settings_acked
          conn_goaway_received conn_goaway_last conn_goaway_code
          conn_frames_sent conn_frames_received conn_last_error
          conn_send_headers conn_send_data conn_send_rst conn_send_ping
          conn_send_window_update conn_open_stream conn_read_frame_ex
          client_request server_read_request hdr_blob_add headers_get
          err_ok err_invalid_arg err_invalid_handle err_headers err_protocol
          err_closed ek_goaway))
  (import "__ROOT__/lib/std/args.anl" (only (count acount) (get aget)))
  (import "__ROOT__/lib/std/io.anl" (only println_u64 println_i64 println_bool))
  (import "__ROOT__/lib/std/string.anl" (only println_string parse_u64_or))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let port (cast wrap u32 (call parse_u64_or (call aget (const u64 0))
                             (const u64 0))))
    (let h (call conn_client_new_ex "127.0.0.1" port (const i64 60000)
             (const u64 16384) (const u64 131072) (const u64 100)
             (const u64 65535) (const bool true)))
    (if (eq h (const i64 0))
      (do (call println_string "C:CONNECTFAIL") (return (const u32 1))) (do))
    (call assert_eq_i64 (call conn_role h) (const i64 0))
    (call assert_eq_i64 (call conn_timeout_ms h) (const i64 60000))
    (call assert_true (gt (call conn_socket h) (const i64 0)))
    (call assert_eq_u64 (call conn_local_max_frame h) (const u64 16384))
    (call assert_eq_u64 (call conn_peer_max_frame h) (const u64 16384))
    (call assert_eq_u64 (call conn_peer_max_streams h) (const u64 4294967295))
    (call assert_eq_u64 (call conn_peer_initial_window h) (const u64 65535))
    (call assert_eq_i64 (call conn_peer_connection_window h) (const i64 65535))
    (call assert_eq_u64 (call conn_stream_count h) (const u64 0))
    ;; Invalid local arguments / roles before doing real I/O.
    (let badarg (call client_request h "" "http" "127.0.0.1" "/x" "" ""))
    (call assert_eq_i64 (get badarg error) (call err_invalid_arg))
    (drop badarg)
    (let badrole (call server_read_request h))
    (call assert_eq_i64 (get badrole error) (call err_invalid_arg))
    (drop badrole)
    ;; 1. GET /hello.
    (let hb1 (call hdr_blob_add "" "x-client" "hi"))
    (let r1 (call client_request h "GET" "http" "127.0.0.1" "/hello" hb1 ""))
    (call assert_eq_i64 (get r1 error) (call err_ok))
    (call assert_eq_u64 (get r1 status) (const u64 200))
    (call assert_eq_string (get r1 body) "hello-back")
    (call assert_eq_string (call headers_get (get r1 headers) ":status") "200")
    (call assert_eq_string (call headers_get (get r1 headers) "x-reply") "ok")
    (call assert_eq_string (call headers_get (get r1 headers) "missing") "")
    (call assert_eq_string (get r1 trailers) "")
    (let r1s (get r1 stream))
    (let r1f (get r1 frames))
    (call assert_true (gt r1f (const u64 0)))
    (drop r1) (drop hb1)
    (call println_string "C:R1")
    (call println_u64 r1s)
    (call println_u64 r1f)
    ;; 2. POST /echo with a body larger than the initial 65535-byte window.
    (let big (str.repeat "0123456789abcdef" (const u64 4375)))
    (let biglen (str.len big))
    (call assert_eq_u64 biglen (const u64 70000))
    (let r2 (call client_request h "POST" "http" "127.0.0.1" "/echo" "" big))
    (call assert_eq_i64 (get r2 error) (call err_ok))
    (call assert_eq_u64 (get r2 status) (const u64 200))
    (call assert_eq_u64 (str.len (get r2 body)) biglen)
    (call assert_eq_bool (str.eq (get r2 body) big) (const bool true))
    (let r2s (get r2 stream))
    (call assert_eq_u64 r2s (const u64 3))
    (drop r2) (drop big)
    (call println_string "C:R2")
    (call println_u64 biglen)
    ;; 3. GET /trailers.
    (let r3 (call client_request h "GET" "http" "127.0.0.1" "/trailers" "" ""))
    (call assert_eq_i64 (get r3 error) (call err_ok))
    (call assert_eq_u64 (get r3 status) (const u64 200))
    (call assert_eq_string (get r3 body) "body-text")
    (call assert_eq_string (get r3 trailers)
      (call hdr_blob_add "" "x-trailer" "done"))
    (call assert_eq_string (call headers_get (get r3 trailers) "x-trailer") "done")
    (call assert_eq_u64 (get r3 stream) (const u64 5))
    (drop r3)
    (call println_string "C:R3")
    (call assert_true (call conn_settings_acked h))
    (call assert_eq_u64 (call conn_stream_count h) (const u64 3))
    (call assert_true (ne (call conn_stream_state h (const u64 1)) (const i64 -1)))
    ;; Local validation before reading the server GOAWAY.
    (let sid7 (call conn_open_stream h))
    (call assert_eq_u64 sid7 (const u64 7))
    (let ehdr (call conn_send_headers h sid7
                (call hdr_blob_add "" ":method" "GET") (const bool true)))
    (call assert_eq_i64 ehdr (call err_headers))
    (call assert_eq_i64 (call conn_send_headers h (const u64 999) "" (const bool true))
      (call err_invalid_arg))
    (call assert_eq_i64 (call conn_send_data h (const u64 999) "x" (const bool true))
      (call err_invalid_arg))
    (call assert_eq_i64 (call conn_send_rst h (const u64 999) (const u64 8))
      (call err_invalid_arg))
    (call assert_eq_i64 (call conn_send_rst h (const u64 0) (const u64 8))
      (call err_protocol))
    (call assert_eq_i64 (call conn_send_window_update h (const u64 0) (const u64 0))
      (call err_protocol))
    (call assert_eq_i64 (call conn_send_window_update h (const u64 999)
                (const u64 10)) (call err_invalid_arg))
    (call println_string "C:INVALID")
    ;; Read the server GOAWAY.
    (let ev (call conn_read_frame_ex h (const i64 60000)))
    (let ev_err (get ev error))
    (let ev_kind (get ev kind))
    (let ev_code (get ev code))
    (let ev_aux (get ev aux))
    (drop ev)
    (call assert_eq_i64 ev_err (call err_ok))
    (call assert_eq_i64 ev_kind (call ek_goaway))
    (call assert_eq_u64 ev_code (const u64 0))
    (call assert_eq_u64 ev_aux (const u64 0))
    (call assert_true (call conn_goaway_received h))
    (call assert_eq_u64 (call conn_goaway_last h) (const u64 0))
    (call assert_eq_u64 (call conn_goaway_code h) (const u64 0))
    (call assert_eq_u64 (call conn_open_stream h) (const u64 0))
    (call assert_true (gt (call conn_frames_sent h) (const u64 0)))
    (call assert_true (gt (call conn_frames_received h) (const u64 0)))
    (call assert_eq_i64 (call conn_last_error h) (call err_ok))
    (call println_string "C:GOAWAY")
    (call println_u64 (call conn_frames_sent h))
    (call println_u64 (call conn_frames_received h))
    (call conn_close h)
    (call assert_eq_i64 (call conn_socket h) (const i64 0))
    (call conn_free h)
    (call println_string "C:DONE")
    (return (const u32 0)))
)
'''


# ---------------------------------------------------------------------------
# Part C: raw-wire server scenarios
# ---------------------------------------------------------------------------

RAW_SRV_SRC = r'''(anl 1
  (module h2raw_srv)

  (import "__ROOT__/lib/std/http2_h2c.anl"
    (only server_listen server_close conn_server_new_ex conn_read_frame_ex
          conn_free conn_frames_received ek_goaway))
  (import "__ROOT__/lib/std/args.anl" (only (count acount) (get aget)))
  (import "__ROOT__/lib/std/fs.anl" (only write_file))
  (import "__ROOT__/lib/std/fmt.anl" (only decimal_u64 decimal_i64))
  (import "__ROOT__/lib/std/string.anl" (only println_string parse_u64_or))

  (fn add_field
    (params (line string) (v string))
    (ret string)
    (effects alloc)
    (return (str.concat line (str.concat " " v))))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let port (cast wrap u32 (call parse_u64_or (call aget (const u64 0))
                             (const u64 0))))
    (let ready (call aget (const u64 1)))
    (let initw (call parse_u64_or (call aget (const u64 2)) (const u64 65535)))
    (let auto (ne (call parse_u64_or (call aget (const u64 3)) (const u64 0))
                  (const u64 0)))
    (let maxev (call parse_u64_or (call aget (const u64 4)) (const u64 8)))
    (let lis (call server_listen "127.0.0.1" port (const u32 8)))
    (if (eq lis (const i64 0))
      (do (call println_string "S:LISTENFAIL") (return (const u32 1))) (do))
    (let wok (call write_file ready "ready"))
    (if (not wok)
      (do (call println_string "S:READYFAIL") (call server_close lis)
          (return (const u32 1))) (do))
    (let h (call conn_server_new_ex lis (const i64 5000)
             (const u64 16384) (const u64 65536) (const u64 100) initw auto))
    (if (eq h (const i64 0))
      (do (call println_string "S:ACCEPTFAIL") (call server_close lis)
          (return (const u32 2))) (do))
    (call println_string "S:ACCEPTED")
    (let go (const bool true))
    (let n (const u64 0))
    (while (and go (lt n maxev))
      (do
        (let ev (call conn_read_frame_ex h (const i64 5000)))
        (let er (get ev error))
        (let kind (get ev kind))
        (let stream (get ev stream))
        (let flags (get ev flags))
        (let code (get ev code))
        (let aux (get ev aux))
        (let flen (get ev length))
        (let dlen (str.len (get ev data)))
        (let hlen (str.len (get ev headers)))
        (drop ev)
        (let line (call add_field "EV" (call decimal_i64 er)))
        (set line (call add_field line (call decimal_i64 kind)))
        (set line (call add_field line (call decimal_u64 stream)))
        (set line (call add_field line (call decimal_u64 flags)))
        (set line (call add_field line (call decimal_u64 code)))
        (set line (call add_field line (call decimal_u64 aux)))
        (set line (call add_field line (call decimal_u64 flen)))
        (set line (call add_field line (call decimal_u64 dlen)))
        (set line (call add_field line (call decimal_u64 hlen)))
        (call println_string line)
        (set n (add n (const u64 1)))
        (if (or (ne er (const i64 0)) (eq kind (call ek_goaway)))
          (do (set go (const bool false))) (do))))
    (call println_string "S:FRAMES")
    (call println_string (call decimal_u64 (call conn_frames_received h)))
    (call conn_free h)
    (call server_close lis)
    (call println_string "S:DONE")
    (return (const u32 0)))
)
'''


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_ready(proc, ready: Path, timeout=180.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if ready.exists():
            return
        if proc.poll() is not None:
            out, err = proc.communicate()
            fail("server exited before ready", out, err)
        time.sleep(0.01)
    proc.kill()
    out, err = proc.communicate()
    fail("server did not become ready", out, err)


def make_proc(backend: str, src: Path, exe: Path, args: list[str]):
    if backend == "interp":
        return [str(ANLANG), "run", str(src), "--"] + args
    return [str(exe)] + args


def rooted(src: str) -> str:
    return src.replace("__ROOT__", str(ROOT))


def build_native(work: Path, name: str, src: str) -> Path:
    src_path = work / f"{name}.anl"
    src_path.write_text(rooted(src))
    exe = work / name
    rb = subprocess.run([str(ANLANG), "build", str(src_path), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=clean_env(), timeout=600)
    if rb.returncode != 0:
        fail(f"{name}: native build failed", rb.stdout, rb.stderr)
    return exe


def run_loopback(work: Path, backend: str):
    srv_src = work / "h2loop_srv.anl"
    cli_src = work / "h2loop_cli.anl"
    srv_src.write_text(rooted(LOOP_SRV_SRC))
    cli_src.write_text(rooted(LOOP_CLI_SRC))
    srv_exe = build_native(work, "h2loop_srv", LOOP_SRV_SRC) if backend == "native" else None
    cli_exe = build_native(work, "h2loop_cli", LOOP_CLI_SRC) if backend == "native" else None
    port = free_port()
    ready = work / f"loop_{backend}.ready"
    if ready.exists():
        ready.unlink()
    srv_cmd = make_proc(backend, srv_src, srv_exe, [str(port), str(ready)])
    srv = subprocess.Popen(srv_cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=clean_env())
    try:
        wait_ready(srv, ready)
        cli_cmd = make_proc(backend, cli_src, cli_exe, [str(port)])
        rc = subprocess.run(cli_cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=clean_env(), timeout=600)
        if rc.returncode != 0:
            fail(f"loopback {backend}: client failed", f"rc={rc.returncode}",
                 rc.stdout, rc.stderr)
        out_s, err_s = srv.communicate(timeout=180)
        if srv.returncode != 0:
            fail(f"loopback {backend}: server failed", f"rc={srv.returncode}",
                 out_s, err_s)
    finally:
        if srv.poll() is None:
            srv.kill()
            srv.communicate()
    cout = rc.stdout.decode("utf-8", "replace").splitlines()
    if "C:R1" not in cout or "C:DONE" not in cout:
        fail(f"loopback {backend}: missing client markers", rc.stdout, rc.stderr)
    sout = out_s.decode("utf-8", "replace").splitlines()
    if "S:ACCEPTED" not in sout or "S:DONE" not in sout:
        fail(f"loopback {backend}: missing server markers", out_s, err_s)
    for method, path, blen in (("GET", "/hello", "0"),
                               ("POST", "/echo", "70000"),
                               ("GET", "/trailers", "0")):
        found = any(
            sout[i] == f"S:REQ {method} {path} " and i + 1 < len(sout)
            and sout[i + 1] == blen
            for i in range(len(sout)))
        if not found:
            fail(f"loopback {backend}: missing {path} request marker", out_s)
    if "S:OPENAFTER\n0" not in "\n".join(sout):
        fail(f"loopback {backend}: conn_open_stream after GOAWAY did not return 0", out_s)
    # S:RESP markers are followed by 0 (two for /hello,/echo and three for /trailers).
    resp_errs = []
    for i, line in enumerate(sout):
        if line == "S:RESP" and i + 1 < len(sout):
            resp_errs.append(sout[i + 1])
        if line == "S:RESP3" and i + 3 < len(sout):
            resp_errs.extend(sout[i + 1:i + 4])
    if resp_errs != ["0"] * 5:
        fail(f"loopback {backend}: response send errors {resp_errs}", out_s)
    print(f"ok: loopback {backend}")


def frame(ftype: int, flags: int, stream: int, payload: bytes = b"") -> bytes:
    return (len(payload).to_bytes(3, "big") + bytes([ftype, flags]) +
            (stream & 0x7fffffff).to_bytes(4, "big") + payload)


def recv_exact(sock: socket.socket, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise EOFError(f"peer closed with {len(data)}/{n} bytes")
        data += chunk
    return data


def recv_frame(sock: socket.socket):
    hdr = recv_exact(sock, 9)
    length = int.from_bytes(hdr[0:3], "big")
    ftype = hdr[3]
    flags = hdr[4]
    stream = int.from_bytes(hdr[5:9], "big") & 0x7fffffff
    payload = recv_exact(sock, length) if length else b""
    return ftype, flags, stream, payload


def recv_until(sock: socket.socket, pred, limit: int = 32):
    seen = []
    for _ in range(limit):
        fr = recv_frame(sock)
        seen.append(fr)
        if pred(fr):
            return fr, seen
    raise AssertionError(f"frame not found in {seen}")


def parse_settings(payload: bytes):
    assert len(payload) % 6 == 0
    out = {}
    for i in range(0, len(payload), 6):
        sid, val = struct.unpack(">HI", payload[i:i + 6])
        out[sid] = val
    return out


def parse_events(stdout: bytes):
    events = []
    for line in stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("EV "):
            parts = line.split()[1:]
            vals = [int(x) for x in parts]
            if len(vals) != 9:
                raise AssertionError(f"bad EV line: {line}")
            events.append({
                "error": vals[0], "kind": vals[1], "stream": vals[2],
                "flags": vals[3], "code": vals[4], "aux": vals[5],
                "length": vals[6], "data_len": vals[7], "headers_len": vals[8],
            })
    return events


def run_raw_scenario(work: Path, name: str, backend: str, scenario,
                     initw=65535, auto=0, maxev=12):
    raw_src = work / "h2raw_srv.anl"
    raw_exe = work / "h2raw_srv"
    if not raw_src.exists():
        raw_src.write_text(rooted(RAW_SRV_SRC))
    if backend == "native" and not raw_exe.exists():
        build_native(work, "h2raw_srv", RAW_SRV_SRC)
    port = free_port()
    ready = work / f"raw_{name}_{backend}.ready"
    if ready.exists():
        ready.unlink()
    cmd = make_proc(backend, raw_src, raw_exe,
                    [str(port), str(ready), str(initw), str(auto), str(maxev)])
    srv = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=clean_env())
    sock = None
    try:
        wait_ready(srv, ready)
        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        sock.settimeout(5)
        scenario(sock)
        sock.close()
        sock = None
        out, err = srv.communicate(timeout=180)
        if srv.returncode != 0:
            fail(f"raw {name} {backend}: server failed", f"rc={srv.returncode}",
                 out, err)
        if b"S:DONE" not in out:
            fail(f"raw {name} {backend}: server did not finish", out, err)
        events = parse_events(out)
        if not events:
            fail(f"raw {name} {backend}: no events", out, err)
        return events, out
    finally:
        if sock is not None:
            sock.close()
        if srv.poll() is None:
            srv.kill()
            srv.communicate()


def sent_preface_settings(sock: socket.socket):
    sock.sendall(PREFACE + frame(FT_SETTINGS, 0, 0, b""))


def scenario_basic(sock):
    sent_preface_settings(sock)
    f0 = recv_frame(sock)
    assert f0[0] == FT_SETTINGS and f0[1] == 0 and f0[2] == 0, f0
    settings = parse_settings(f0[3])
    assert settings.get(3) == 100, settings
    assert settings.get(6) == 65536, settings
    assert len(f0[3]) == 12, f0
    sock.sendall(frame(FT_SETTINGS, FLAG_ACK, 0, b""))
    f1 = recv_frame(sock)
    assert f1[0] == FT_SETTINGS and f1[1] == FLAG_ACK and f1[3] == b"", f1
    opaque = 0x1122334455667788
    sock.sendall(frame(FT_PING, 0, 0, struct.pack(">Q", opaque)))
    fr, _ = recv_until(sock, lambda x: x[0] == FT_PING and (x[1] & FLAG_ACK) != 0)
    assert fr[3] == struct.pack(">Q", opaque), fr
    sock.sendall(frame(FT_GOAWAY, 0, 0, struct.pack(">II", 0, ERR_NO_ERROR)))


def scenario_bad_settings_ack(sock):
    sent_preface_settings(sock)
    sock.sendall(frame(FT_SETTINGS, FLAG_ACK, 0, struct.pack(">HI", 5, 16384)))
    fr, _ = recv_until(sock, lambda x: x[0] == FT_GOAWAY)
    last, code = struct.unpack(">II", fr[3][:8])
    assert code == ERR_FRAME_SIZE, (last, code)


def scenario_continuation_order(sock):
    sent_preface_settings(sock)
    first = bytes.fromhex(REQ_BLOCK[:24])
    sock.sendall(frame(FT_HEADERS, 0, 1, first))
    sock.sendall(frame(FT_CONTINUATION, FLAG_END_HEADERS, 3, b"ab"))
    fr, _ = recv_until(sock, lambda x: x[0] == FT_GOAWAY)
    _, code = struct.unpack(">II", fr[3][:8])
    assert code == ERR_PROTOCOL, code


def scenario_oversized_frame(sock):
    sent_preface_settings(sock)
    payload = b"a" * 16385
    sock.sendall(frame(FT_DATA, 0, 1, payload))
    fr, _ = recv_until(sock, lambda x: x[0] == FT_GOAWAY)
    _, code = struct.unpack(">II", fr[3][:8])
    assert code == ERR_FRAME_SIZE, code


def scenario_stream_flow_control(sock):
    sent_preface_settings(sock)
    block = bytes.fromhex(REQ_BLOCK)
    sock.sendall(frame(FT_HEADERS, FLAG_END_HEADERS, 1, block))
    sock.sendall(frame(FT_DATA, 0, 1, b"0123456789A"))
    fr, _ = recv_until(sock, lambda x: x[0] == FT_RST_STREAM and x[2] == 1)
    code = struct.unpack(">I", fr[3])[0]
    assert code == ERR_FLOW_CONTROL, code


def scenario_conn_flow_control(sock):
    sent_preface_settings(sock)
    block = bytes.fromhex(REQ_BLOCK)
    sock.sendall(frame(FT_HEADERS, FLAG_END_HEADERS, 1, block))
    remaining = 65535
    for chunk in (16384, 16384, 16384, 16383):
        remaining -= chunk
        sock.sendall(frame(FT_DATA, 0, 1, b"a" * chunk))
    assert remaining == 0
    sock.sendall(frame(FT_HEADERS, FLAG_END_HEADERS, 3, block))
    sock.sendall(frame(FT_DATA, 0, 3, b"x"))
    fr, _ = recv_until(sock, lambda x: x[0] == FT_GOAWAY)
    _, code = struct.unpack(">II", fr[3][:8])
    assert code == ERR_FLOW_CONTROL, code


def run_raw_tests(work: Path, backend: str):
    events, _ = run_raw_scenario(work, "basic", backend, scenario_basic)
    if [e["kind"] for e in events] != [1, 2, 3, 8]:
        fail(f"raw basic {backend}: event kinds", [e["kind"] for e in events])
    if events[2]["aux"] != 0x1122334455667788:
        fail(f"raw basic {backend}: ping aux", events[2])
    if events[2]["error"] != 0 or events[2]["stream"] != 0:
        fail(f"raw basic {backend}: ping event", events[2])
    print(f"ok: raw basic/preface/ping {backend}")

    events, _ = run_raw_scenario(work, "bad_ack", backend, scenario_bad_settings_ack)
    if events[-1]["error"] != -8 or events[-1]["kind"] != 13:
        fail(f"raw bad settings ack {backend}: event", events)
    print(f"ok: raw bad settings ack {backend}")

    events, _ = run_raw_scenario(work, "cont_order", backend,
                                 scenario_continuation_order)
    if events[-1]["error"] != -6 or events[-1]["kind"] != 13:
        fail(f"raw continuation order {backend}: event", events)
    print(f"ok: raw continuation order {backend}")

    events, _ = run_raw_scenario(work, "big_frame", backend,
                                 scenario_oversized_frame)
    if events[-1]["error"] != -8 or events[-1]["kind"] != 13:
        fail(f"raw oversized frame {backend}: event", events)
    print(f"ok: raw oversized frame {backend}")

    events, _ = run_raw_scenario(work, "stream_flow", backend,
                                 scenario_stream_flow_control,
                                 initw=10, auto=0, maxev=16)
    if events[-1]["error"] != -7 or events[-1]["kind"] != 12:
        fail(f"raw stream flow-control {backend}: event", events)
    print(f"ok: raw stream flow-control {backend}")

    events, _ = run_raw_scenario(work, "conn_flow", backend,
                                 scenario_conn_flow_control,
                                 initw=65535, auto=0, maxev=32)
    if events[-1]["error"] != -9 or events[-1]["kind"] != 13:
        fail(f"raw connection flow-control {backend}: event", events)
    print(f"ok: raw connection flow-control {backend}")


def main():
    work = Path(tempfile.mkdtemp(prefix="anlhttp2frames-"))
    try:
        pure_src = rooted(PURE_SRC)
        pure_expected = "\n".join([
            "ok: constants",
            "ok: stream ids and header helpers",
            "ok: frame encode/decode",
            "ok: frame negatives",
            "ok: handle validation",
            "http2 frames pure ok",
        ]) + "\n"
        run_dual_program(work, "pure", pure_src, pure_expected)
        for backend in ("interp", "native"):
            run_loopback(work, backend)
            run_raw_tests(work, backend)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("http2 frames smoke ok")


if __name__ == "__main__":
    main()
