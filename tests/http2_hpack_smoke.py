#!/usr/bin/env python3
"""Dual-backend smoke test for std.http2 HPACK, frames and stream validation.

Covers RFC 7541 Huffman/static/dynamic table vectors (including all 61 static
entries), HPACK encoding/decoding round-trips, table size updates, eviction
and invalid-input errors, RFC 9113 frame parse/serialize validation for DATA,
HEADERS, PRIORITY, RST_STREAM, SETTINGS, PUSH_PROMISE, PING, GOAWAY,
WINDOW_UPDATE, CONTINUATION and unknown frame types, plus connection preface,
first-frame SETTINGS, connection events, flow control and the stream state
machine on both the interpreter and native backends.

Prints `http2 hpack smoke ok` on success.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

STATIC_TABLE = [
    (":authority", ""),
    (":method", "GET"),
    (":method", "POST"),
    (":path", "/"),
    (":path", "/index.html"),
    (":scheme", "http"),
    (":scheme", "https"),
    (":status", "200"),
    (":status", "204"),
    (":status", "206"),
    (":status", "304"),
    (":status", "400"),
    (":status", "404"),
    (":status", "500"),
    ("accept-charset", ""),
    ("accept-encoding", "gzip, deflate"),
    ("accept-language", ""),
    ("accept-ranges", ""),
    ("accept", ""),
    ("access-control-allow-origin", ""),
    ("age", ""),
    ("allow", ""),
    ("authorization", ""),
    ("cache-control", ""),
    ("content-disposition", ""),
    ("content-encoding", ""),
    ("content-language", ""),
    ("content-length", ""),
    ("content-location", ""),
    ("content-range", ""),
    ("content-type", ""),
    ("cookie", ""),
    ("date", ""),
    ("etag", ""),
    ("expect", ""),
    ("expires", ""),
    ("from", ""),
    ("host", ""),
    ("if-match", ""),
    ("if-modified-since", ""),
    ("if-none-match", ""),
    ("if-range", ""),
    ("if-unmodified-since", ""),
    ("last-modified", ""),
    ("link", ""),
    ("location", ""),
    ("max-forwards", ""),
    ("proxy-authenticate", ""),
    ("proxy-authorization", ""),
    ("range", ""),
    ("referer", ""),
    ("refresh", ""),
    ("retry-after", ""),
    ("server", ""),
    ("set-cookie", ""),
    ("strict-transport-security", ""),
    ("transfer-encoding", ""),
    ("user-agent", ""),
    ("vary", ""),
    ("via", ""),
    ("www-authenticate", ""),
]

HPACK_CALLS = [
    "test_huffman",
    "test_hpack_static_table",
    "test_hpack_decode_vectors",
    "test_hpack_encode_vectors",
    "test_hpack_roundtrip",
    "test_hpack_errors",
]

FRAME_CONN_CALLS = [
    "test_frames",
    "test_conn_preface_first_frame",
    "test_conn_events",
    "test_conn_stream_state",
    "test_conn_content_length",
    "test_conn_continuation",
    "test_conn_flow_and_window",
    "test_conn_client_push",
]

SOURCE_TEMPLATE = r'''(anl 1
  (module http2_hpack_smoke)

  (import "../../lib/std/testing.anl"
    (only assert assert_eq_u64 assert_eq_i64 assert_eq_bool assert_eq_string
          assert_true assert_false))
  (import "../../lib/std/http2.anl"
    (only frame_view hpack_result ser_result encode_result buf_result feed_result
          fv_incomplete fv_frame fv_conn_error fv_stream_error
          feed_ok feed_more feed_conn_error
          ev_data ev_headers ev_priority ev_rst_stream ev_settings ev_push_promise
          ev_ping ev_goaway ev_window_update ev_unknown ev_stream_error
          hp_status_ok hp_status_error
          hp_err_none hp_err_integer hp_err_index hp_err_string hp_err_huffman
          hp_err_table_update hp_err_list_size hp_err_semantics
          ft_data ft_headers ft_priority ft_rst_stream ft_settings ft_push_promise
          ft_ping ft_goaway ft_window_update ft_continuation
          flag_end_stream flag_ack flag_end_headers flag_padded flag_priority
          err_no_error err_protocol err_flow_control err_stream_closed
          err_refused_stream err_compression err_frame_size
          set_header_table_size set_enable_push set_max_concurrent_streams
          set_initial_window_size set_max_frame_size set_max_header_list_size
          max_window_size max_frame_size_min max_frame_size_max conn_preface
          role_client role_server
          st_idle st_reserved_local st_reserved_remote st_open
          st_half_closed_local st_half_closed_remote st_closed
          hpack_dec_new hpack_dec_free hpack_dec_decode
          hpack_dec_set_max_header_list_size hpack_dec_set_max_table_size
          hpack_dec_table_bytes
          hpack_enc_new hpack_enc_free hpack_enc_encode hpack_enc_set_huffman
          hpack_enc_set_table_size hpack_enc_set_table_size_now
          huffman_encode huffman_decode huffman_encoded_len
          hdr_name hdr_value
          frame_parse frame_parse_role frame_validate_settings
          frame_ser_data frame_ser_headers frame_ser_priority frame_ser_rst
          frame_ser_settings frame_ser_push_promise frame_ser_ping
          frame_ser_goaway frame_ser_window_update frame_ser_continuation
          frame_ser_unknown
          http_validate_request http_validate_response http_validate_trailer
          http_content_length
          conn_new_ex conn_new conn_free conn_feed conn_set_local_settings
          conn_begin_stream conn_window_update_local conn_stream_state
          conn_peer_window conn_ev_count conn_ev_type conn_ev_stream
          conn_ev_flags conn_ev_off conn_ev_len conn_ev_aux1 conn_ev_aux2
          conn_ev_aux3 conn_ev_data conn_ev_hdr_count conn_ev_hdr_start
          conn_ev_hdr_name conn_ev_hdr_value conn_ev_setting_count
          conn_ev_setting_id conn_ev_setting_value
          hex_decode hex_encode))
  (import "../../lib/std/io.anl"
    (only println_u64 println_i64 println_bool))
  (import "../../lib/std/string.anl" (only println_string))

  ;; ------------------------------------------------------------------
  ;; Shared helpers
  ;; ------------------------------------------------------------------

  (fn add_hdr
    (params (hb i64) (spans i64) (nm string) (vl string))
    (ret unit)
    (effects alloc abort)
    (let noff (bytes.len hb))
    (let nlen (str.len nm))
    (let a1 (bytes.append_str hb nm))
    (let voff (bytes.len hb))
    (let vlen (str.len vl))
    (let a2 (bytes.append_str hb vl))
    (let p1 (vec.push_u32 spans (cast wrap u32 noff)))
    (let p2 (vec.push_u32 spans (cast wrap u32 nlen)))
    (let p3 (vec.push_u32 spans (cast wrap u32 voff)))
    (let p4 (vec.push_u32 spans (cast wrap u32 vlen)))
    (drop a1) (drop a2) (drop p1) (drop p2) (drop p3) (drop p4)
    (return (const unit)))

  (fn expect_hdr
    (params (body string) (spans i64) (i u64) (nm string) (vl string))
    (ret unit)
    (effects alloc abort)
    (call assert_eq_string (call hdr_name body spans i) nm)
    (call assert_eq_string (call hdr_value body spans i) vl)
    (return (const unit)))

  (fn enc_block
    (params (enc i64) (body string) (spans i64))
    (ret string)
    (effects alloc abort)
    (let r (call hpack_enc_encode enc body spans))
    (call assert_eq_bool (get r ok) (const bool true))
    (let data (get r data))
    (drop r)
    (return data))

  (fn ser_ok
    (params (r ser_result))
    (ret string)
    (effects alloc abort)
    (call assert_eq_bool (get r ok) (const bool true))
    (let d (get r data))
    (drop r)
    (return d))

  (fn ser_fail_code
    (params (r ser_result))
    (ret u64)
    (effects alloc abort)
    (call assert_eq_bool (get r ok) (const bool false))
    (let c (get r err_code))
    (drop r)
    (return c))

  (fn parse_hex
    (params (hx string) (mx u64))
    (ret frame_view)
    (effects alloc abort)
    (let b (call hex_decode hx))
    (let v (call frame_parse b (const u64 0) (str.len b) mx))
    (drop b)
    (return v))

  (fn parse_hex_role
    (params (hx string) (mx u64) (role u64))
    (ret frame_view)
    (effects alloc abort)
    (let b (call hex_decode hx))
    (let v (call frame_parse_role b (const u64 0) (str.len b) mx role))
    (drop b)
    (return v))

  (fn decode_block
    (params (dec i64) (spans i64) (hx string))
    (ret hpack_result)
    (effects alloc abort)
    (let b (call hex_decode hx))
    (let r (call hpack_dec_decode dec b (const u64 0) (str.len b) spans))
    (drop b)
    (return r))

  ;; ------------------------------------------------------------------
  ;; 1. Huffman coding (RFC 7541 Appendix B)
  ;; ------------------------------------------------------------------

  (fn test_huffman
    (params)
    (ret unit)
    (effects io alloc abort)
    ;; RFC 7541 Appendix C Huffman string vectors.
    (let e1 (call huffman_encode "www.example.com" (const u64 0) (const u64 15)))
    (call assert_eq_string (call hex_encode e1) "f1e3c2e5f23a6ba0ab90f4ff")
    (let d1 (call huffman_decode (call hex_decode "f1e3c2e5f23a6ba0ab90f4ff")
               (const u64 0) (const u64 12)))
    (call assert_eq_bool (get d1 ok) (const bool true))
    (call assert_eq_string (get d1 data) "www.example.com")
    (drop d1) (drop e1)
    (let e2 (call huffman_encode "no-cache" (const u64 0) (const u64 8)))
    (call assert_eq_string (call hex_encode e2) "a8eb10649cbf")
    (let d2 (call huffman_decode (call hex_decode "a8eb10649cbf") (const u64 0) (const u64 6)))
    (call assert_eq_bool (get d2 ok) (const bool true))
    (call assert_eq_string (get d2 data) "no-cache")
    (drop d2) (drop e2)
    (let e3 (call huffman_encode "custom-key" (const u64 0) (const u64 10)))
    (call assert_eq_string (call hex_encode e3) "25a849e95ba97d7f")
    (let e4 (call huffman_encode "custom-value" (const u64 0) (const u64 12)))
    (call assert_eq_string (call hex_encode e4) "25a849e95bb8e8b4bf")
    (let e5 (call huffman_encode "302" (const u64 0) (const u64 3)))
    (call assert_eq_string (call hex_encode e5) "6402")
    (let e6 (call huffman_encode "private" (const u64 0) (const u64 7)))
    (call assert_eq_string (call hex_encode e6) "aec3771a4b")
    (let e7 (call huffman_encode "Mon, 21 Oct 2013 20:13:21 GMT" (const u64 0) (const u64 29)))
    (call assert_eq_string (call hex_encode e7) "d07abe941054d444a8200595040b8166e082a62d1bff")
    (let e8 (call huffman_encode "https://www.example.com" (const u64 0) (const u64 23)))
    (call assert_eq_string (call hex_encode e8) "9d29ad171863c78f0b97c8e9ae82ae43d3")
    (let e9 (call huffman_encode "307" (const u64 0) (const u64 3)))
    (call assert_eq_string (call hex_encode e9) "640eff")
    (let e10 (call huffman_encode "Mon, 21 Oct 2013 20:13:22 GMT" (const u64 0) (const u64 29)))
    (call assert_eq_string (call hex_encode e10) "d07abe941054d444a8200595040b8166e084a62d1bff")
    (let e11 (call huffman_encode "gzip" (const u64 0) (const u64 4)))
    (call assert_eq_string (call hex_encode e11) "9bd9ab")
    (let e12 (call huffman_encode "abc" (const u64 0) (const u64 3)))
    (call assert_eq_string (call hex_encode e12) "1c64")
    (let e13 (call huffman_encode "foo=ASDJKHQKBZXOQWEOPIUAXQWEOIU; max-age=3600; version=1"
                (const u64 0) (const u64 56)))
    (call assert_eq_string (call hex_encode e13)
      "94e7821dd7f2e6c7b335dfdfcd5b3960d5af27087f3672c1ab270fb5291f9587316065c003ed4ee5b1063d5007")
    (call assert_eq_u64 (call huffman_encoded_len "www.example.com" (const u64 0) (const u64 15)) (const u64 12))
    ;; Empty string and subrange encode/decode.
    (let e0 (call huffman_encode "" (const u64 0) (const u64 0)))
    (call assert_eq_u64 (str.len e0) (const u64 0))
    (let d0 (call huffman_decode "" (const u64 0) (const u64 0)))
    (call assert_eq_bool (get d0 ok) (const bool true))
    (call assert_eq_string (get d0 data) "")
    (drop d0)
    (let src "xxwww.example.comyy")
    (let es (call huffman_encode src (const u64 2) (const u64 15)))
    (call assert_eq_string (call hex_encode es) "f1e3c2e5f23a6ba0ab90f4ff")
    (drop es) (drop src)
    ;; Invalid padding: zero bits, >7 padding bits, EOS symbol.
    (let bad1 (call huffman_decode (call hex_decode "18") (const u64 0) (const u64 1)))
    (call assert_eq_bool (get bad1 ok) (const bool false))
    (drop bad1)
    (let bad2 (call huffman_decode (call hex_decode "1fff") (const u64 0) (const u64 2)))
    (call assert_eq_bool (get bad2 ok) (const bool false))
    (drop bad2)
    (let bad3 (call huffman_decode (call hex_decode "ffffffff") (const u64 0) (const u64 4)))
    (call assert_eq_bool (get bad3 ok) (const bool false))
    (drop bad3)
    (let bad4 (call huffman_decode (call hex_decode "3fffffff") (const u64 0) (const u64 4)))
    (call assert_eq_bool (get bad4 ok) (const bool false))
    (drop bad4)
    ;; Valid one-symbol 'a' with 3-bit EOS padding.
    (let gooda (call huffman_decode (call hex_decode "1f") (const u64 0) (const u64 1)))
    (call assert_eq_bool (get gooda ok) (const bool true))
    (call assert_eq_string (get gooda data) "a")
    (drop gooda)
    ;; Every byte value round-trips, plus a long mixed string for the fast loop.
    (let all (bytes.new (const u64 256)))
    (let bi (const u64 0))
    (while (lt bi (const u64 256))
      (do
        (let ap (bytes.append_u8 all (cast wrap u32 bi)))
        (drop ap)
        (set bi (add bi (const u64 1)))))
    (let alls (bytes.take_string all))
    (bytes.free all)
    (let alle (call huffman_encode alls (const u64 0) (const u64 256)))
    (let alld (call huffman_decode alle (const u64 0) (str.len alle)))
    (call assert_eq_bool (get alld ok) (const bool true))
    (call assert_eq_string (get alld data) alls)
    (drop alld) (drop alle) (drop alls)
    (let long (str.repeat "0123456789abcdef" (const u64 20)))
    (let longe (call huffman_encode long (const u64 0) (str.len long)))
    (let longd (call huffman_decode longe (const u64 0) (str.len longe)))
    (call assert_eq_bool (get longd ok) (const bool true))
    (call assert_eq_string (get longd data) long)
    (drop longd) (drop longe) (drop long)
    (call println_string "ok: huffman"))

  ;; ------------------------------------------------------------------
  ;; 2. HPACK static table (RFC 7541 Appendix A, all 61 entries)
  ;; ------------------------------------------------------------------

  (fn test_hpack_static_table
    (params)
    (ret unit)
    (effects io alloc abort)
    (let dec (call hpack_dec_new (const u64 4096)))
    (let spans (vec.new_u32 (const u64 64)))
    (call println_string "STATIC-TABLE")
    (let idx (const u64 1))
    (while (le idx (const u64 61))
      (do
        (let hb (bytes.new (const u64 4)))
        (let ap (bytes.append_u8 hb (cast wrap u32 (bor (const u64 128) idx))))
        (drop ap)
        (let blk (bytes.take_string hb))
        (bytes.free hb)
        (let r (call hpack_dec_decode dec blk (const u64 0) (str.len blk) spans))
        (call assert_eq_i64 (get r status) (call hp_status_ok))
        (call assert_eq_u64 (get r hdr_count) (const u64 1))
        (call println_string (call hdr_name (get r body) spans (const u64 0)))
        (call println_string (call hdr_value (get r body) spans (const u64 0)))
        (drop r) (drop blk)
        (set idx (add idx (const u64 1)))))
    (call println_string "END-STATIC")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 0))
    (vec.free_u32 spans)
    (call hpack_dec_free dec)
    (call println_string "ok: hpack static table"))

  ;; ------------------------------------------------------------------
  ;; 3. HPACK RFC 7541 Appendix C decode vectors (static + dynamic + Huffman)
  ;; ------------------------------------------------------------------

  (fn check_c3_requests
    (params)
    (ret unit)
    (effects io alloc abort)
    (let dec (call hpack_dec_new (const u64 4096)))
    (let spans (vec.new_u32 (const u64 64)))
    (let r1 (call decode_block dec spans "828684410f7777772e6578616d706c652e636f6d"))
    (call assert_eq_i64 (get r1 status) (call hp_status_ok))
    (call assert_eq_u64 (get r1 hdr_count) (const u64 4))
    (call expect_hdr (get r1 body) spans (const u64 0) ":method" "GET")
    (call expect_hdr (get r1 body) spans (const u64 1) ":scheme" "http")
    (call expect_hdr (get r1 body) spans (const u64 2) ":path" "/")
    (call expect_hdr (get r1 body) spans (const u64 3) ":authority" "www.example.com")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 57))
    (drop r1)
    (let r2 (call decode_block dec spans "828684be58086e6f2d6361636865"))
    (call assert_eq_i64 (get r2 status) (call hp_status_ok))
    (call assert_eq_u64 (get r2 hdr_count) (const u64 5))
    (call expect_hdr (get r2 body) spans (const u64 4) "cache-control" "no-cache")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 110))
    (drop r2)
    (let r3 (call decode_block dec spans "828785bf408825a849e95ba97d7f8925a849e95bb8e8b4bf"))
    (call assert_eq_i64 (get r3 status) (call hp_status_ok))
    (call assert_eq_u64 (get r3 hdr_count) (const u64 5))
    (call expect_hdr (get r3 body) spans (const u64 1) ":scheme" "https")
    (call expect_hdr (get r3 body) spans (const u64 2) ":path" "/index.html")
    (call expect_hdr (get r3 body) spans (const u64 4) "custom-key" "custom-value")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 164))
    (drop r3)
    (vec.free_u32 spans)
    (call hpack_dec_free dec)
    (return (const unit)))

  (fn check_c4_requests_huffman
    (params)
    (ret unit)
    (effects io alloc abort)
    (let dec (call hpack_dec_new (const u64 4096)))
    (let spans (vec.new_u32 (const u64 64)))
    (let r1 (call decode_block dec spans "828684418cf1e3c2e5f23a6ba0ab90f4ff"))
    (call assert_eq_i64 (get r1 status) (call hp_status_ok))
    (call assert_eq_u64 (get r1 hdr_count) (const u64 4))
    (call expect_hdr (get r1 body) spans (const u64 3) ":authority" "www.example.com")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 57))
    (drop r1)
    (let r2 (call decode_block dec spans "828684be5886a8eb10649cbf"))
    (call assert_eq_i64 (get r2 status) (call hp_status_ok))
    (call assert_eq_u64 (get r2 hdr_count) (const u64 5))
    (call expect_hdr (get r2 body) spans (const u64 4) "cache-control" "no-cache")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 110))
    (drop r2)
    (let r3 (call decode_block dec spans "828785bf408825a849e95ba97d7f8925a849e95bb8e8b4bf"))
    (call assert_eq_i64 (get r3 status) (call hp_status_ok))
    (call assert_eq_u64 (get r3 hdr_count) (const u64 5))
    (call expect_hdr (get r3 body) spans (const u64 2) ":path" "/index.html")
    (call expect_hdr (get r3 body) spans (const u64 4) "custom-key" "custom-value")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 164))
    (drop r3)
    (vec.free_u32 spans)
    (call hpack_dec_free dec)
    (return (const unit)))

  (fn check_c5_responses
    (params)
    (ret unit)
    (effects io alloc abort)
    (let dec (call hpack_dec_new (const u64 256)))
    (let spans (vec.new_u32 (const u64 64)))
    (let r1 (call decode_block dec spans "4803333032580770726976617465611d4d6f6e2c203231204f637420323031332032303a31333a323120474d546e1768747470733a2f2f7777772e6578616d706c652e636f6d"))
    (call assert_eq_i64 (get r1 status) (call hp_status_ok))
    (call assert_eq_u64 (get r1 hdr_count) (const u64 4))
    (call expect_hdr (get r1 body) spans (const u64 0) ":status" "302")
    (call expect_hdr (get r1 body) spans (const u64 2) "date" "Mon, 21 Oct 2013 20:13:21 GMT")
    (call expect_hdr (get r1 body) spans (const u64 3) "location" "https://www.example.com")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 222))
    (drop r1)
    (let r2 (call decode_block dec spans "4803333037c1c0bf"))
    (call assert_eq_i64 (get r2 status) (call hp_status_ok))
    (call assert_eq_u64 (get r2 hdr_count) (const u64 4))
    (call expect_hdr (get r2 body) spans (const u64 0) ":status" "307")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 222))
    (drop r2)
    (let r3 (call decode_block dec spans "88c1611d4d6f6e2c203231204f637420323031332032303a31333a323220474d54c05a04677a69707738666f6f3d4153444a4b48514b425a584f5157454f50495541585157454f49553b206d61782d6167653d333630303b2076657273696f6e3d31"))
    (call assert_eq_i64 (get r3 status) (call hp_status_ok))
    (call assert_eq_u64 (get r3 hdr_count) (const u64 6))
    (call expect_hdr (get r3 body) spans (const u64 0) ":status" "200")
    (call expect_hdr (get r3 body) spans (const u64 4) "content-encoding" "gzip")
    (call expect_hdr (get r3 body) spans (const u64 5) "set-cookie" "foo=ASDJKHQKBZXOQWEOPIUAXQWEOIU; max-age=3600; version=1")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 215))
    (drop r3)
    (vec.free_u32 spans)
    (call hpack_dec_free dec)
    (return (const unit)))

  (fn check_c6_responses_huffman
    (params)
    (ret unit)
    (effects io alloc abort)
    (let dec (call hpack_dec_new (const u64 256)))
    (let spans (vec.new_u32 (const u64 64)))
    (let r1 (call decode_block dec spans "488264025885aec3771a4b6196d07abe941054d444a8200595040b8166e082a62d1bff6e919d29ad171863c78f0b97c8e9ae82ae43d3"))
    (call assert_eq_i64 (get r1 status) (call hp_status_ok))
    (call assert_eq_u64 (get r1 hdr_count) (const u64 4))
    (call expect_hdr (get r1 body) spans (const u64 0) ":status" "302")
    (call expect_hdr (get r1 body) spans (const u64 1) "cache-control" "private")
    (call expect_hdr (get r1 body) spans (const u64 2) "date" "Mon, 21 Oct 2013 20:13:21 GMT")
    (call expect_hdr (get r1 body) spans (const u64 3) "location" "https://www.example.com")
    (drop r1)
    (let r2 (call decode_block dec spans "4883640effc1c0bf"))
    (call assert_eq_i64 (get r2 status) (call hp_status_ok))
    (call assert_eq_u64 (get r2 hdr_count) (const u64 4))
    (call expect_hdr (get r2 body) spans (const u64 0) ":status" "307")
    (drop r2)
    (let r3 (call decode_block dec spans "88c16196d07abe941054d444a8200595040b8166e084a62d1bffc05a839bd9ab77ad94e7821dd7f2e6c7b335dfdfcd5b3960d5af27087f3672c1ab270fb5291f9587316065c003ed4ee5b1063d5007"))
    (call assert_eq_i64 (get r3 status) (call hp_status_ok))
    (call assert_eq_u64 (get r3 hdr_count) (const u64 6))
    (call expect_hdr (get r3 body) spans (const u64 0) ":status" "200")
    (call expect_hdr (get r3 body) spans (const u64 4) "content-encoding" "gzip")
    (call expect_hdr (get r3 body) spans (const u64 5) "set-cookie" "foo=ASDJKHQKBZXOQWEOPIUAXQWEOIU; max-age=3600; version=1")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 215))
    (drop r3)
    (vec.free_u32 spans)
    (call hpack_dec_free dec)
    (return (const unit)))

  (fn test_hpack_decode_vectors
    (params)
    (ret unit)
    (effects io alloc abort)
    (call check_c3_requests)
    (call check_c4_requests_huffman)
    (call check_c5_responses)
    (call check_c6_responses_huffman)
    ;; Empty block and leading dynamic table size updates.
    (let dec (call hpack_dec_new (const u64 4096)))
    (let spans (vec.new_u32 (const u64 32)))
    (let r0 (call hpack_dec_decode dec "" (const u64 0) (const u64 0) spans))
    (call assert_eq_i64 (get r0 status) (call hp_status_ok))
    (call assert_eq_u64 (get r0 hdr_count) (const u64 0))
    (drop r0)
    (let ru1 (call decode_block dec spans "3fe10120"))
    (call assert_eq_i64 (get ru1 status) (call hp_status_ok))
    (call assert_eq_u64 (get ru1 hdr_count) (const u64 0))
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 0))
    (drop ru1)
    (let ru2 (call decode_block dec spans "3fe101"))
    (call assert_eq_i64 (get ru2 status) (call hp_status_ok))
    (drop ru2)
    (vec.free_u32 spans)
    (call hpack_dec_free dec)
    (call println_string "ok: hpack decode vectors"))

  ;; ------------------------------------------------------------------
  ;; 4. HPACK RFC 7541 Appendix C encode vectors
  ;; ------------------------------------------------------------------

  ;; Finish an encode-vector block: take the pool, encode it and clear spans.
  (fn finish_encode_block
    (params (enc i64) (hb i64) (spans i64))
    (ret string)
    (effects alloc abort)
    (let body (bytes.take_string hb))
    (bytes.free hb)
    (let data (call enc_block enc body spans))
    (vec.clear_u32 spans)
    (return data))

  (fn encode_req_block
    (params (enc i64) (spans i64) (hb i64) (scheme string) (path string)
            (auth string) (extra_nm string) (extra_vl string) (with_extra bool))
    (ret string)
    (effects alloc abort)
    (call add_hdr hb spans ":method" "GET")
    (call add_hdr hb spans ":scheme" scheme)
    (call add_hdr hb spans ":path" path)
    (call add_hdr hb spans ":authority" auth)
    (if with_extra
      (do (call add_hdr hb spans extra_nm extra_vl)) (do))
    (return (call finish_encode_block enc hb spans)))

  (fn test_hpack_encode_vectors
    (params)
    (ret unit)
    (effects io alloc abort)
    ;; C.3 requests without Huffman.
    (let enc (call hpack_enc_new (const u64 4096)))
    (call hpack_enc_set_huffman enc (const bool false))
    (let spans (vec.new_u32 (const u64 64)))
    (let hb1 (bytes.new (const u64 256)))
    (let e1 (call encode_req_block enc spans hb1 "http" "/" "www.example.com" "" "" (const bool false)))
    (call assert_eq_string (call hex_encode e1) "828684410f7777772e6578616d706c652e636f6d")
    (drop e1)
    (vec.clear_u32 spans)
    (let hb2 (bytes.new (const u64 256)))
    (let e2 (call encode_req_block enc spans hb2 "http" "/" "www.example.com" "cache-control" "no-cache" (const bool true)))
    (call assert_eq_string (call hex_encode e2) "828684be58086e6f2d6361636865")
    (drop e2)
    (vec.clear_u32 spans)
    (let hb3 (bytes.new (const u64 256)))
    (let e3 (call encode_req_block enc spans hb3 "https" "/index.html" "www.example.com" "custom-key" "custom-value" (const bool true)))
    (call assert_eq_string (call hex_encode e3) "828785bf400a637573746f6d2d6b65790c637573746f6d2d76616c7565")
    (drop e3)
    (call hpack_enc_free enc)
    ;; C.4 requests with Huffman.
    (let enc2 (call hpack_enc_new (const u64 4096)))
    (vec.clear_u32 spans)
    (let hb4 (bytes.new (const u64 256)))
    (let e4 (call encode_req_block enc2 spans hb4 "http" "/" "www.example.com" "" "" (const bool false)))
    (call assert_eq_string (call hex_encode e4) "828684418cf1e3c2e5f23a6ba0ab90f4ff")
    (drop e4)
    (vec.clear_u32 spans)
    (let hb5 (bytes.new (const u64 256)))
    (let e5 (call encode_req_block enc2 spans hb5 "http" "/" "www.example.com" "cache-control" "no-cache" (const bool true)))
    (call assert_eq_string (call hex_encode e5) "828684be5886a8eb10649cbf")
    (drop e5)
    (vec.clear_u32 spans)
    (let hb6 (bytes.new (const u64 256)))
    (let e6 (call encode_req_block enc2 spans hb6 "https" "/index.html" "www.example.com" "custom-key" "custom-value" (const bool true)))
    (call assert_eq_string (call hex_encode e6) "828785bf408825a849e95ba97d7f8925a849e95bb8e8b4bf")
    (drop e6)
    (call hpack_enc_free enc2)
    ;; C.6 responses with Huffman (table max 256).
    (let enc3 (call hpack_enc_new (const u64 4096)))
    (call hpack_enc_set_table_size_now enc3 (const u64 256))
    (let rhb1 (bytes.new (const u64 512)))
    (call add_hdr rhb1 spans ":status" "302")
    (call add_hdr rhb1 spans "cache-control" "private")
    (call add_hdr rhb1 spans "date" "Mon, 21 Oct 2013 20:13:21 GMT")
    (call add_hdr rhb1 spans "location" "https://www.example.com")
    (let re1 (call enc_block enc3 (bytes.take_string rhb1) spans))
    (bytes.free rhb1)
    (call assert_eq_string (call hex_encode re1) "488264025885aec3771a4b6196d07abe941054d444a8200595040b8166e082a62d1bff6e919d29ad171863c78f0b97c8e9ae82ae43d3")
    (drop re1)
    (vec.clear_u32 spans)
    (let rhb2 (bytes.new (const u64 512)))
    (call add_hdr rhb2 spans ":status" "307")
    (call add_hdr rhb2 spans "cache-control" "private")
    (call add_hdr rhb2 spans "date" "Mon, 21 Oct 2013 20:13:21 GMT")
    (call add_hdr rhb2 spans "location" "https://www.example.com")
    (let re2 (call enc_block enc3 (bytes.take_string rhb2) spans))
    (bytes.free rhb2)
    (call assert_eq_string (call hex_encode re2) "4803333037c1c0bf")
    (drop re2)
    (vec.clear_u32 spans)
    (let rhb3 (bytes.new (const u64 512)))
    (call add_hdr rhb3 spans ":status" "200")
    (call add_hdr rhb3 spans "cache-control" "private")
    (call add_hdr rhb3 spans "date" "Mon, 21 Oct 2013 20:13:22 GMT")
    (call add_hdr rhb3 spans "location" "https://www.example.com")
    (call add_hdr rhb3 spans "content-encoding" "gzip")
    (call add_hdr rhb3 spans "set-cookie" "foo=ASDJKHQKBZXOQWEOPIUAXQWEOIU; max-age=3600; version=1")
    (let re3 (call enc_block enc3 (bytes.take_string rhb3) spans))
    (bytes.free rhb3)
    (call assert_eq_string (call hex_encode re3) "88c16196d07abe941054d444a8200595040b8166e084a62d1bffc05a839bd9ab77ad94e7821dd7f2e6c7b335dfdfcd5b3960d5af27087f3672c1ab270fb5291f9587316065c003ed4ee5b1063d5007")
    (drop re3)
    (vec.free_u32 spans)
    (call hpack_enc_free enc3)
    (call println_string "ok: hpack encode vectors"))

  ;; ------------------------------------------------------------------
  ;; 5. HPACK round-trip, dynamic table eviction and size updates
  ;; ------------------------------------------------------------------

  (fn encode_roundtrip_block
    (params (enc i64) (dec i64) (body string) (spans i64))
    (ret hpack_result)
    (effects alloc abort)
    (let data (call enc_block enc body spans))
    (let r (call hpack_dec_decode dec data (const u64 0) (str.len data) spans))
    (drop data)
    (return r))

  (fn test_hpack_roundtrip
    (params)
    (ret unit)
    (effects io alloc abort)
    (let enc (call hpack_enc_new (const u64 4096)))
    (let dec (call hpack_dec_new (const u64 4096)))
    (let spans (vec.new_u32 (const u64 256)))
    (let big (str.repeat "0123456789abcdef" (const u64 16)))
    ;; First block stores a large entry and exercises Huffman >=127 lengths.
    (let hb1 (bytes.new (const u64 1024)))
    (call add_hdr hb1 spans ":method" "GET")
    (call add_hdr hb1 spans ":scheme" "https")
    (call add_hdr hb1 spans ":path" "/api/v1/items?x=1")
    (call add_hdr hb1 spans ":authority" "example.com")
    (call add_hdr hb1 spans "x-big" big)
    (let b1 (bytes.take_string hb1))
    (bytes.free hb1)
    (let r1 (call encode_roundtrip_block enc dec b1 spans))
    (call assert_eq_i64 (get r1 status) (call hp_status_ok))
    (call assert_eq_u64 (get r1 hdr_count) (const u64 5))
    (call expect_hdr (get r1 body) spans (const u64 4) "x-big" big)
    (drop r1)
    (drop b1)
    ;; Second identical block should reuse dynamic entries and stay in sync.
    (vec.clear_u32 spans)
    (let hb2 (bytes.new (const u64 1024)))
    (call add_hdr hb2 spans ":method" "GET")
    (call add_hdr hb2 spans ":scheme" "https")
    (call add_hdr hb2 spans ":path" "/api/v1/items?x=1")
    (call add_hdr hb2 spans ":authority" "example.com")
    (call add_hdr hb2 spans "x-big" big)
    (let b2 (bytes.take_string hb2))
    (bytes.free hb2)
    (let r2 (call encode_roundtrip_block enc dec b2 spans))
    (call assert_eq_i64 (get r2 status) (call hp_status_ok))
    (call assert_eq_u64 (get r2 hdr_count) (const u64 5))
    (call expect_hdr (get r2 body) spans (const u64 3) ":authority" "example.com")
    (call expect_hdr (get r2 body) spans (const u64 4) "x-big" big)
    (drop r2)
    (drop b2)
    (call assert_true (gt (call hpack_dec_table_bytes dec) (const u64 0)))
    ;; Shrink the encoder table to 0; the next block emits a size update and evicts.
    (call hpack_enc_set_table_size enc (const u64 0))
    (vec.clear_u32 spans)
    (let hb3 (bytes.new (const u64 256)))
    (call add_hdr hb3 spans ":method" "GET")
    (call add_hdr hb3 spans "x-small" "v")
    (let b3 (bytes.take_string hb3))
    (bytes.free hb3)
    (let e3 (call enc_block enc b3 spans))
    (call assert_eq_u64 (cast wrap u64 (str.byte_at e3 (const u64 0))) (const u64 32))
    (let r3 (call hpack_dec_decode dec e3 (const u64 0) (str.len e3) spans))
    (call assert_eq_i64 (get r3 status) (call hp_status_ok))
    (call assert_eq_u64 (get r3 hdr_count) (const u64 2))
    (call expect_hdr (get r3 body) spans (const u64 1) "x-small" "v")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec) (const u64 0))
    (drop r3) (drop e3) (drop b3)
    ;; Grow back to 128; pending update is emitted and indexed entries return.
    (call hpack_enc_set_table_size enc (const u64 128))
    (vec.clear_u32 spans)
    (let hb4 (bytes.new (const u64 256)))
    (call add_hdr hb4 spans ":method" "GET")
    (call add_hdr hb4 spans "x-small" "v")
    (let b4 (bytes.take_string hb4))
    (bytes.free hb4)
    (let e4 (call enc_block enc b4 spans))
    (let r4 (call hpack_dec_decode dec e4 (const u64 0) (str.len e4) spans))
    (call assert_eq_i64 (get r4 status) (call hp_status_ok))
    (call assert_eq_u64 (get r4 hdr_count) (const u64 2))
    (call assert_true (gt (call hpack_dec_table_bytes dec) (const u64 0)))
    (drop r4) (drop e4) (drop b4)
    ;; Two pending updates (minimum then final) at the start of one block.
    (call hpack_enc_set_table_size enc (const u64 32))
    (call hpack_enc_set_table_size enc (const u64 64))
    (vec.clear_u32 spans)
    (let hb5 (bytes.new (const u64 256)))
    (call add_hdr hb5 spans "x-tiny" "v")
    (let b5 (bytes.take_string hb5))
    (bytes.free hb5)
    (let e5 (call enc_block enc b5 spans))
    (call assert_eq_string (call hex_encode (str.slice e5 (const u64 0) (const u64 4))) "3f013f21")
    (let r5 (call hpack_dec_decode dec e5 (const u64 0) (str.len e5) spans))
    (call assert_eq_i64 (get r5 status) (call hp_status_ok))
    (call assert_eq_u64 (get r5 hdr_count) (const u64 1))
    (call expect_hdr (get r5 body) spans (const u64 0) "x-tiny" "v")
    (drop r5) (drop e5) (drop b5)
    ;; Explicit (non-Huffman) literal mode.
    (call hpack_enc_set_huffman enc (const bool false))
    (vec.clear_u32 spans)
    (let hb6 (bytes.new (const u64 1024)))
    (call add_hdr hb6 spans ":method" "POST")
    (call add_hdr hb6 spans "x-plain" "plain value with spaces")
    (call add_hdr hb6 spans "x-big2" big)
    (let b6 (bytes.take_string hb6))
    (bytes.free hb6)
    (let r6 (call encode_roundtrip_block enc dec b6 spans))
    (call assert_eq_i64 (get r6 status) (call hp_status_ok))
    (call assert_eq_u64 (get r6 hdr_count) (const u64 3))
    (call expect_hdr (get r6 body) spans (const u64 1) "x-plain" "plain value with spaces")
    (call expect_hdr (get r6 body) spans (const u64 2) "x-big2" big)
    (drop r6) (drop b6)
    ;; set_table_size_now must not emit a dynamic table size update.
    (let enc2 (call hpack_enc_new (const u64 4096)))
    (call hpack_enc_set_table_size_now enc2 (const u64 64))
    (let dec2 (call hpack_dec_new (const u64 64)))
    (vec.clear_u32 spans)
    (vec.clear_u32 spans)
    (let hb7 (bytes.new (const u64 128)))
    (call add_hdr hb7 spans ":method" "GET")
    (let b7 (bytes.take_string hb7))
    (bytes.free hb7)
    (let e7 (call enc_block enc2 b7 spans))
    (call assert_eq_u64 (cast wrap u64 (str.byte_at e7 (const u64 0))) (const u64 130))
    (let r7 (call hpack_dec_decode dec2 e7 (const u64 0) (str.len e7) spans))
    (call assert_eq_i64 (get r7 status) (call hp_status_ok))
    (call assert_eq_u64 (get r7 hdr_count) (const u64 1))
    (drop r7) (drop e7) (drop b7)
    (call hpack_enc_free enc2)
    (call hpack_dec_free dec2)
    ;; Entries larger than the table limit are not indexed; the table stays empty.
    (let enc3 (call hpack_enc_new (const u64 64)))
    (let dec3 (call hpack_dec_new (const u64 64)))
    (vec.clear_u32 spans)
    (vec.clear_u32 spans)
    (let hb8 (bytes.new (const u64 256)))
    (call add_hdr hb8 spans "x-huge" big)
    (let b8 (bytes.take_string hb8))
    (bytes.free hb8)
    (let r8 (call encode_roundtrip_block enc3 dec3 b8 spans))
    (call assert_eq_i64 (get r8 status) (call hp_status_ok))
    (call assert_eq_u64 (get r8 hdr_count) (const u64 1))
    (call expect_hdr (get r8 body) spans (const u64 0) "x-huge" big)
    (call assert_eq_u64 (call hpack_dec_table_bytes dec3) (const u64 0))
    (drop r8) (drop b8)
    (call hpack_enc_free enc3)
    (call hpack_dec_free dec3)
    (vec.free_u32 spans)
    (call hpack_enc_free enc)
    (call hpack_dec_free dec)
    (call println_string "ok: hpack roundtrip"))

  ;; ------------------------------------------------------------------
  ;; 6. HPACK decoding errors and limits
  ;; ------------------------------------------------------------------

  (fn expect_decode_err
    (params (dec i64) (spans i64) (hx string) (err i64))
    (ret unit)
    (effects alloc abort)
    (let r (call decode_block dec spans hx))
    (call assert_eq_i64 (get r status) (call hp_status_error))
    (call assert_eq_i64 (get r err) err)
    (drop r)
    (return (const unit)))

  (fn test_hpack_errors
    (params)
    (ret unit)
    (effects io alloc abort)
    (let dec (call hpack_dec_new (const u64 4096)))
    (let spans (vec.new_u32 (const u64 64)))
    (call expect_decode_err dec spans "80" (call hp_err_index))
    (call expect_decode_err dec spans "be" (call hp_err_index))
    (call expect_decode_err dec spans "ff00" (call hp_err_index))
    (call expect_decode_err dec spans "7f00" (call hp_err_index))
    (call expect_decode_err dec spans "3f" (call hp_err_integer))
    (call expect_decode_err dec spans "ff80" (call hp_err_integer))
    (call expect_decode_err dec spans "3fffffffffff7f" (call hp_err_integer))
    (call expect_decode_err dec spans "0005616263" (call hp_err_string))
    (call expect_decode_err dec spans "0001618118" (call hp_err_huffman))
    (call expect_decode_err dec spans "8220" (call hp_err_table_update))
    ;; Size update larger than the decoder's maximum.
    (let dec2 (call hpack_dec_new (const u64 255)))
    (call expect_decode_err dec2 spans "3fe101" (call hp_err_table_update))
    (call hpack_dec_free dec2)
    ;; Two leading updates are allowed; an update after a header is not.
    (let rup (call decode_block dec spans "2020"))
    (call assert_eq_i64 (get rup status) (call hp_status_ok))
    (call assert_eq_u64 (get rup hdr_count) (const u64 0))
    (drop rup)
    (let rup2 (call decode_block dec spans "3fe1013f21"))
    (call assert_eq_i64 (get rup2 status) (call hp_status_ok))
    (drop rup2)
    ;; Header list size: exact 38 (32 + ":path" + "/") passes, 37 fails.
    (let dec3 (call hpack_dec_new (const u64 4096)))
    (call hpack_dec_set_max_header_list_size dec3 (const u64 38))
    (let rls (call decode_block dec3 spans "84"))
    (call assert_eq_i64 (get rls status) (call hp_status_ok))
    (call assert_eq_u64 (get rls hdr_count) (const u64 1))
    (drop rls)
    (call hpack_dec_set_max_header_list_size dec3 (const u64 37))
    (call expect_decode_err dec3 spans "84" (call hp_err_list_size))
    (call hpack_dec_free dec3)
    ;; Eviction via an explicit size update and via decoder reconfiguration.
    (let dec4 (call hpack_dec_new (const u64 64)))
    (let hb0 (bytes.new (const u64 16)))
    (let a0 (bytes.append_u8 hb0 (const u32 65)))
    (let a1 (bytes.append_u8 hb0 (const u32 1)))
    (let a2 (bytes.append_str hb0 "x"))
    (drop a0) (drop a1) (drop a2)
    (let blk0 (bytes.take_string hb0))
    (bytes.free hb0)
    (let rb0 (call hpack_dec_decode dec4 blk0 (const u64 0) (str.len blk0) spans))
    (call assert_eq_i64 (get rb0 status) (call hp_status_ok))
    (call assert_eq_u64 (get rb0 hdr_count) (const u64 1))
    (call expect_hdr (get rb0 body) spans (const u64 0) ":authority" "x")
    (call assert_eq_u64 (call hpack_dec_table_bytes dec4) (const u64 43))
    (drop rb0) (drop blk0)
    (let rb1 (call decode_block dec4 spans "be"))
    (call assert_eq_i64 (get rb1 status) (call hp_status_ok))
    (call expect_hdr (get rb1 body) spans (const u64 0) ":authority" "x")
    (drop rb1)
    (let ru (call decode_block dec4 spans "20"))
    (call assert_eq_i64 (get ru status) (call hp_status_ok))
    (call assert_eq_u64 (call hpack_dec_table_bytes dec4) (const u64 0))
    (drop ru)
    (call expect_decode_err dec4 spans "be" (call hp_err_index))
    ;; Reconfiguration via hpack_dec_set_max_table_size evicts immediately.
    (call hpack_dec_free dec4)
    (let dec6 (call hpack_dec_new (const u64 4096)))
    (let hb1 (bytes.new (const u64 16)))
    (let b0 (bytes.append_u8 hb1 (const u32 65)))
    (let b1 (bytes.append_u8 hb1 (const u32 1)))
    (let b2 (bytes.append_str hb1 "x"))
    (drop b0) (drop b1) (drop b2)
    (let blk1 (bytes.take_string hb1))
    (bytes.free hb1)
    (let rb2 (call hpack_dec_decode dec6 blk1 (const u64 0) (str.len blk1) spans))
    (call assert_eq_i64 (get rb2 status) (call hp_status_ok))
    (call assert_eq_u64 (call hpack_dec_table_bytes dec6) (const u64 43))
    (drop rb2) (drop blk1)
    (call hpack_dec_set_max_table_size dec6 (const u64 0))
    (call assert_eq_u64 (call hpack_dec_table_bytes dec6) (const u64 0))
    (call expect_decode_err dec6 spans "be" (call hp_err_index))
    (call hpack_dec_free dec6)
    ;; A decoded literal entry larger than the table limit clears the table.
    (let dec5 (call hpack_dec_new (const u64 128)))
    (let val (str.repeat "a" (const u64 100)))
    (let hb2 (bytes.new (const u64 128)))
    (let c0 (bytes.append_u8 hb2 (const u32 65)))
    (let c1 (bytes.append_u8 hb2 (const u32 100)))
    (let c2 (bytes.append_str hb2 val))
    (drop c0) (drop c1) (drop c2)
    (let blk2 (bytes.take_string hb2))
    (bytes.free hb2)
    (let rb3 (call hpack_dec_decode dec5 blk2 (const u64 0) (str.len blk2) spans))
    (call assert_eq_i64 (get rb3 status) (call hp_status_ok))
    (call assert_eq_u64 (get rb3 hdr_count) (const u64 1))
    (call assert_eq_u64 (call hpack_dec_table_bytes dec5) (const u64 0))
    (drop rb3) (drop blk2) (drop val)
    (call expect_decode_err dec5 spans "be" (call hp_err_index))
    (call hpack_dec_free dec5)
    (vec.free_u32 spans)
    (call hpack_dec_free dec)
    (call println_string "ok: hpack errors"))

  ;; ------------------------------------------------------------------
  ;; 7. Frame parse/serialize validation (RFC 9113 section 6)
  ;; ------------------------------------------------------------------

  (fn expect_fv_conn
    (params (v frame_view) (code u64))
    (ret unit)
    (effects alloc abort)
    (call assert_eq_i64 (get v status) (call fv_conn_error))
    (call assert_eq_u64 (get v err_code) code)
    (drop v)
    (return (const unit)))

  (fn expect_fv_stream
    (params (v frame_view) (stream u64) (code u64))
    (ret unit)
    (effects alloc abort)
    (call assert_eq_i64 (get v status) (call fv_stream_error))
    (call assert_eq_u64 (get v err_stream) stream)
    (call assert_eq_u64 (get v err_code) code)
    (drop v)
    (return (const unit)))

  (fn test_frames
    (params)
    (ret unit)
    (effects io alloc abort)
    ;; DATA serialization, parsing, padding and exact frame-size boundary.
    (let d1 (call ser_ok (call frame_ser_data (const u64 1) (const bool true)
                (const bool false) (const u64 0) "hello" (const u64 16384))))
    (call assert_eq_string (call hex_encode d1) "00000500010000000168656c6c6f")
    (let v1 (call frame_parse d1 (const u64 0) (str.len d1) (const u64 16384)))
    (call assert_eq_i64 (get v1 status) (call fv_frame))
    (call assert_eq_u64 (get v1 frame_type) (call ft_data))
    (call assert_eq_u64 (get v1 flags) (call flag_end_stream))
    (call assert_eq_u64 (get v1 stream) (const u64 1))
    (call assert_eq_u64 (get v1 data_len) (const u64 5))
    (call assert_eq_string (str.slice d1 (get v1 data_off) (get v1 data_len)) "hello")
    (drop v1) (drop d1)
    (let d2 (call ser_ok (call frame_ser_data (const u64 3) (const bool false)
                (const bool true) (const u64 2) "abc" (const u64 16))))
    (let v2 (call frame_parse d2 (const u64 0) (str.len d2) (const u64 16)))
    (call assert_eq_i64 (get v2 status) (call fv_frame))
    (call assert_eq_u64 (get v2 pad_len) (const u64 2))
    (call assert_eq_u64 (get v2 data_len) (const u64 3))
    (call assert_eq_string (str.slice d2 (get v2 data_off) (get v2 data_len)) "abc")
    (drop v2) (drop d2)
    (let d3 (call ser_ok (call frame_ser_data (const u64 1) (const bool false)
                (const bool false) (const u64 0) "abcd" (const u64 4))))
    (call assert_eq_u64 (str.len d3) (const u64 13))
    (drop d3)
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_data (const u64 1)
                (const bool false) (const bool false) (const u64 0) "abcde"
                (const u64 4))) (call err_frame_size))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_data (const u64 0)
                (const bool false) (const bool false) (const u64 0) "a"
                (const u64 16))) (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_data (const u64 1)
                (const bool false) (const bool true) (const u64 256) "a"
                (const u64 16))) (call err_protocol))
    (call expect_fv_conn (call parse_hex "000000000000000000" (const u64 16384))
      (call err_protocol))
    (let d0 (call parse_hex "000000000000000001" (const u64 16384)))
    (call assert_eq_i64 (get d0 status) (call fv_frame))
    (call assert_eq_u64 (get d0 data_len) (const u64 0))
    (call assert_eq_u64 (get d0 stream) (const u64 1))
    (drop d0)
    ;; DATA stream id reserved high bit is ignored; padding >= payload fails.
    (let r1 (call parse_hex "00000100000000000161" (const u64 16384)))
    (call assert_eq_i64 (get r1 status) (call fv_frame))
    (call assert_eq_u64 (get r1 stream) (const u64 1))
    (call assert_eq_u64 (get r1 data_len) (const u64 1))
    (drop r1)
    (call expect_fv_conn (call parse_hex "000000000080000000" (const u64 16384))
      (call err_protocol))
    (call expect_fv_conn (call parse_hex "00000100080000000101" (const u64 16384))
      (call err_protocol))
    (call expect_fv_conn (call parse_hex "000000000800000001" (const u64 16384))
      (call err_protocol))
    ;; HEADERS all flags and fields; padded priority length error classification.
    (let h1 (call ser_ok (call frame_ser_headers (const u64 3) (const bool true)
                (const bool true) (const bool true) (const u64 1)
                (const bool true) (const bool true) (const u64 1)
                (const u64 15) "xy" (const u64 16384))))
    (let hv1 (call frame_parse h1 (const u64 0) (str.len h1) (const u64 16384)))
    (call assert_eq_i64 (get hv1 status) (call fv_frame))
    (call assert_eq_u64 (get hv1 frame_type) (call ft_headers))
    (call assert_eq_u64 (get hv1 flags)
      (bor (call flag_end_stream) (bor (call flag_end_headers)
        (bor (call flag_padded) (call flag_priority)))))
    (call assert_eq_bool (get hv1 has_priority) (const bool true))
    (call assert_eq_bool (get hv1 exclusive) (const bool true))
    (call assert_eq_u64 (get hv1 dependency) (const u64 1))
    (call assert_eq_u64 (get hv1 weight) (const u64 15))
    (call assert_eq_u64 (get hv1 pad_len) (const u64 1))
    (call assert_eq_string (str.slice h1 (get hv1 data_off) (get hv1 data_len)) "xy")
    (drop hv1) (drop h1)
    (call expect_fv_conn (call parse_hex "00000101280000000100" (const u64 16384))
      (call err_frame_size))
    (call expect_fv_conn (call parse_hex "00000101080000000101" (const u64 16384))
      (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_headers (const u64 1)
                (const bool false) (const bool true) (const bool false) (const u64 0)
                (const bool true) (const bool false) (const u64 1) (const u64 0)
                "x" (const u64 16384))) (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_headers (const u64 0)
                (const bool false) (const bool true) (const bool false) (const u64 0)
                (const bool false) (const bool false) (const u64 0) (const u64 0)
                "x" (const u64 16384))) (call err_protocol))
    ;; PRIORITY.
    (let p1 (call ser_ok (call frame_ser_priority (const u64 5) (const bool true)
                (const u64 2) (const u64 7))))
    (let pv1 (call frame_parse p1 (const u64 0) (str.len p1) (const u64 16384)))
    (call assert_eq_i64 (get pv1 status) (call fv_frame))
    (call assert_eq_u64 (get pv1 frame_type) (call ft_priority))
    (call assert_eq_bool (get pv1 exclusive) (const bool true))
    (call assert_eq_u64 (get pv1 dependency) (const u64 2))
    (call assert_eq_u64 (get pv1 weight) (const u64 7))
    (drop pv1) (drop p1)
    (call expect_fv_stream (call parse_hex "00000402000000000100000000" (const u64 16384))
      (const u64 1) (call err_frame_size))
    (call expect_fv_conn (call parse_hex "0000050200000000000000000001" (const u64 16384))
      (call err_protocol))
    (call expect_fv_stream (call parse_hex "0000050200000000010000000107" (const u64 16384))
      (const u64 1) (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_priority (const u64 5)
                (const bool false) (const u64 5) (const u64 0))) (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_priority (const u64 5)
                (const bool false) (const u64 0) (const u64 256))) (call err_protocol))
    ;; RST_STREAM.
    (let rs1 (call ser_ok (call frame_ser_rst (const u64 5) (const u64 8))))
    (let rsv1 (call frame_parse rs1 (const u64 0) (str.len rs1) (const u64 16384)))
    (call assert_eq_i64 (get rsv1 status) (call fv_frame))
    (call assert_eq_u64 (get rsv1 frame_type) (call ft_rst_stream))
    (call assert_eq_u64 (get rsv1 code) (const u64 8))
    (drop rsv1) (drop rs1)
    (call expect_fv_conn (call parse_hex "00000403000000000000000008" (const u64 16384))
      (call err_protocol))
    (call expect_fv_conn (call parse_hex "000003030000000001000008" (const u64 16384))
      (call err_frame_size))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_rst (const u64 0)
                (const u64 0))) (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_rst (const u64 1)
                (const u64 4294967296))) (call err_protocol))
    ;; SETTINGS values, ACK validation, role-dependent settings.
    (let sp (call hex_decode "00040000ffff000500004000000300000064"))
    (let s1 (call ser_ok (call frame_ser_settings (const bool false) sp
                (const u64 16384) (const u64 1))))
    (let sv1 (call frame_parse s1 (const u64 0) (str.len s1) (const u64 16384)))
    (call assert_eq_i64 (get sv1 status) (call fv_frame))
    (call assert_eq_u64 (get sv1 frame_type) (call ft_settings))
    (call assert_eq_u64 (get sv1 setting_count) (const u64 3))
    (drop sv1) (drop s1) (drop sp)
    (let sa (call ser_ok (call frame_ser_settings (const bool true) ""
                (const u64 16384) (const u64 1))))
    (let sav (call frame_parse sa (const u64 0) (str.len sa) (const u64 16384)))
    (call assert_eq_i64 (get sav status) (call fv_frame))
    (call assert_eq_u64 (get sav flags) (call flag_ack))
    (call assert_eq_u64 (get sav setting_count) (const u64 0))
    (drop sav) (drop sa)
    (call expect_fv_conn (call parse_hex "000006040100000000000300000001" (const u64 16384))
      (call err_frame_size))
    (call expect_fv_conn (call parse_hex "000000040000000001" (const u64 16384))
      (call err_protocol))
    (call expect_fv_conn (call parse_hex "0000050400000000000001000000" (const u64 16384))
      (call err_frame_size))
    (call expect_fv_conn (call parse_hex "000006040000000000000200000002" (const u64 16384))
      (call err_protocol))
    (call expect_fv_conn (call parse_hex "000006040000000000000480000000" (const u64 16384))
      (call err_flow_control))
    (call expect_fv_conn (call parse_hex "000006040000000000000500003fff" (const u64 16384))
      (call err_protocol))
    (let ssf (call parse_hex "000006040000000000000500004000" (const u64 16384)))
    (call assert_eq_i64 (get ssf status) (call fv_frame))
    (drop ssf)
    (call expect_fv_conn (call parse_hex "000006040000000000000800000002" (const u64 16384))
      (call err_protocol))
    ;; ENABLE_PUSH=1 is allowed from a client (server receiver) and rejected
    ;; from a server (client receiver).
    (let ep1 (call parse_hex_role "000006040000000000000200000001" (const u64 16384) (const u64 1)))
    (call assert_eq_i64 (get ep1 status) (call fv_frame))
    (drop ep1)
    (let ep0 (call parse_hex_role "000006040000000000000200000001" (const u64 16384) (const u64 0)))
    (call expect_fv_conn ep0 (call err_protocol))
    ;; Unknown settings identifiers are ignored; duplicate known ones accepted.
    (let ssu (call parse_hex "00000604000000000000ff00000007" (const u64 16384)))
    (call assert_eq_i64 (get ssu status) (call fv_frame))
    (drop ssu)
    (let ssd (call parse_hex "00000c040000000000000500004000000500008000" (const u64 16384)))
    (call assert_eq_i64 (get ssd status) (call fv_frame))
    (call assert_eq_u64 (get ssd setting_count) (const u64 2))
    (drop ssd)
    (call assert_eq_u64 (call frame_validate_settings (call hex_decode "00040000ffff")
                (const u64 0) (const u64 5) (const u64 1)) (call err_frame_size))
    ;; PUSH_PROMISE.
    (let pp1 (call ser_ok (call frame_ser_push_promise (const u64 1) (const bool true)
                (const bool true) (const u64 1) (const u64 2) "ab" (const u64 16384))))
    (let ppv1 (call frame_parse pp1 (const u64 0) (str.len pp1) (const u64 16384)))
    (call assert_eq_i64 (get ppv1 status) (call fv_frame))
    (call assert_eq_u64 (get ppv1 frame_type) (call ft_push_promise))
    (call assert_eq_u64 (get ppv1 promised) (const u64 2))
    (call assert_eq_u64 (get ppv1 pad_len) (const u64 1))
    (call assert_eq_u64 (get ppv1 data_len) (const u64 2))
    (drop ppv1) (drop pp1)
    (call expect_fv_conn (call parse_hex "00000405000000000100000000" (const u64 16384))
      (call err_protocol))
    (call expect_fv_conn (call parse_hex "00000405000000000000000002" (const u64 16384))
      (call err_protocol))
    (call expect_fv_conn (call parse_hex "000003050400000001000002" (const u64 16384))
      (call err_frame_size))
    (call expect_fv_conn (call parse_hex "00000405080000000100000000" (const u64 16384))
      (call err_frame_size))
    (call expect_fv_conn (call parse_hex "00000105080000000101" (const u64 16384))
      (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_push_promise (const u64 1)
                (const bool true) (const bool false) (const u64 0) (const u64 0)
                "x" (const u64 16384))) (call err_protocol))
    ;; PING.
    (let pg1 (call ser_ok (call frame_ser_ping (const bool false)
                (const u64 72623859790382856))))
    (let pgv1 (call frame_parse pg1 (const u64 0) (str.len pg1) (const u64 16384)))
    (call assert_eq_i64 (get pgv1 status) (call fv_frame))
    (call assert_eq_u64 (get pgv1 frame_type) (call ft_ping))
    (call assert_eq_u64 (get pgv1 opaque) (const u64 72623859790382856))
    (call assert_eq_u64 (get pgv1 flags) (const u64 0))
    (drop pgv1) (drop pg1)
    (let pga (call ser_ok (call frame_ser_ping (const bool true) (const u64 1))))
    (let pgav (call frame_parse pga (const u64 0) (str.len pga) (const u64 16384)))
    (call assert_eq_u64 (get pgav flags) (call flag_ack))
    (drop pgav) (drop pga)
    (call expect_fv_conn (call parse_hex "00000406000000000001020304" (const u64 16384))
      (call err_frame_size))
    (call expect_fv_conn (call parse_hex "0000080600000000010102030405060708" (const u64 16384))
      (call err_protocol))
    ;; GOAWAY.
    (let gw1 (call ser_ok (call frame_ser_goaway (const u64 5) (const u64 11) "bye"
                (const u64 16384))))
    (let gwv1 (call frame_parse gw1 (const u64 0) (str.len gw1) (const u64 16384)))
    (call assert_eq_i64 (get gwv1 status) (call fv_frame))
    (call assert_eq_u64 (get gwv1 frame_type) (call ft_goaway))
    (call assert_eq_u64 (get gwv1 last_stream) (const u64 5))
    (call assert_eq_u64 (get gwv1 code) (const u64 11))
    (call assert_eq_string (str.slice gw1 (get gwv1 data_off) (get gwv1 data_len)) "bye")
    (drop gwv1) (drop gw1)
    (let gwr (call parse_hex "00000b070000000000800000050000000b627965" (const u64 16384)))
    (call assert_eq_i64 (get gwr status) (call fv_frame))
    (call assert_eq_u64 (get gwr last_stream) (const u64 5))
    (call assert_eq_u64 (get gwr code) (const u64 11))
    (drop gwr)
    (call expect_fv_conn (call parse_hex "00000707000000000000000000000000" (const u64 16384))
      (call err_frame_size))
    (call expect_fv_conn (call parse_hex "0000080700000000010000000500000000" (const u64 16384))
      (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_goaway (const u64 2147483648)
                (const u64 0) "" (const u64 16384))) (call err_protocol))
    ;; WINDOW_UPDATE.
    (let wu1 (call ser_ok (call frame_ser_window_update (const u64 0) (const u64 5))))
    (let wuv1 (call frame_parse wu1 (const u64 0) (str.len wu1) (const u64 16384)))
    (call assert_eq_i64 (get wuv1 status) (call fv_frame))
    (call assert_eq_u64 (get wuv1 frame_type) (call ft_window_update))
    (call assert_eq_u64 (get wuv1 code) (const u64 5))
    (call assert_eq_u64 (get wuv1 stream) (const u64 0))
    (drop wuv1) (drop wu1)
    (let wur (call parse_hex "00000408000000000080000005" (const u64 16384)))
    (call assert_eq_i64 (get wur status) (call fv_frame))
    (call assert_eq_u64 (get wur code) (const u64 5))
    (drop wur)
    (call expect_fv_conn (call parse_hex "000003080000000000000005" (const u64 16384))
      (call err_frame_size))
    (call expect_fv_conn (call parse_hex "00000408000000000000000000" (const u64 16384))
      (call err_protocol))
    (call expect_fv_stream (call parse_hex "00000408000000000100000000" (const u64 16384))
      (const u64 1) (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_window_update (const u64 1)
                (const u64 0))) (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_window_update (const u64 1)
                (const u64 2147483648))) (call err_protocol))
    ;; CONTINUATION and unknown extension frames.
    (let c1 (call ser_ok (call frame_ser_continuation (const u64 5) (const bool true)
                "zz" (const u64 16384))))
    (let cv1 (call frame_parse c1 (const u64 0) (str.len c1) (const u64 16384)))
    (call assert_eq_i64 (get cv1 status) (call fv_frame))
    (call assert_eq_u64 (get cv1 frame_type) (call ft_continuation))
    (call assert_eq_u64 (get cv1 flags) (call flag_end_headers))
    (call assert_eq_u64 (get cv1 data_len) (const u64 2))
    (drop cv1) (drop c1)
    (call expect_fv_conn (call parse_hex "000000090000000000" (const u64 16384))
      (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_continuation (const u64 0)
                (const bool true) "x" (const u64 16384))) (call err_protocol))
    (let u1 (call ser_ok (call frame_ser_unknown (const u64 250) (const u64 51)
                (const u64 0) "ext" (const u64 16384))))
    (let uv1 (call frame_parse u1 (const u64 0) (str.len u1) (const u64 16384)))
    (call assert_eq_i64 (get uv1 status) (call fv_frame))
    (call assert_eq_u64 (get uv1 frame_type) (const u64 250))
    (call assert_eq_u64 (get uv1 flags) (const u64 51))
    (call assert_eq_u64 (get uv1 data_len) (const u64 3))
    (drop uv1) (drop u1)
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_unknown (const u64 8)
                (const u64 0) (const u64 0) "x" (const u64 16384))) (call err_protocol))
    (call assert_eq_u64 (call ser_fail_code (call frame_ser_unknown (const u64 256)
                (const u64 0) (const u64 0) "x" (const u64 16384))) (call err_protocol))
    ;; Incomplete frames and max_frame_size enforcement.
    (let inc1 (call parse_hex "000005000000000001aabb" (const u64 16384)))
    (call assert_eq_i64 (get inc1 status) (call fv_incomplete))
    (call assert_eq_u64 (get inc1 need) (const u64 14))
    (drop inc1)
    (let inc0 (call parse_hex "0000000000" (const u64 16384)))
    (call assert_eq_i64 (get inc0 status) (call fv_incomplete))
    (call assert_eq_u64 (get inc0 need) (const u64 9))
    (drop inc0)
    (call expect_fv_conn (call parse_hex "004001000000000001" (const u64 16384))
      (call err_frame_size))
    ;; Unknown flags on a known frame are preserved.
    (let uf (call parse_hex "00000000f000000001" (const u64 16384)))
    (call assert_eq_i64 (get uf status) (call fv_frame))
    (call assert_eq_u64 (get uf flags) (const u64 240))
    (drop uf)
    (call println_string "ok: frames"))

  ;; ------------------------------------------------------------------
  ;; 8. Connection frame validation, events and stream state machine
  ;; ------------------------------------------------------------------

  (fn mk_settings_empty
    (params (ack bool))
    (ret string)
    (effects alloc abort)
    (return (call ser_ok (call frame_ser_settings ack "" (const u64 16384) (const u64 1)))))

  (fn mk_settings_params
    (params (params string))
    (ret string)
    (effects alloc abort)
    (return (call ser_ok (call frame_ser_settings (const bool false) params
              (const u64 16384) (const u64 1)))))

  (fn mk_headers
    (params (stream u64) (end_stream bool) (end_headers bool) (block_hex string))
    (ret string)
    (effects alloc abort)
    (let blk (call hex_decode block_hex))
    (let r (call ser_ok (call frame_ser_headers stream end_stream end_headers
              (const bool false) (const u64 0) (const bool false) (const bool false)
              (const u64 0) (const u64 0) blk (const u64 16384))))
    (drop blk)
    (return r))

  (fn mk_data
    (params (stream u64) (end_stream bool) (payload string))
    (ret string)
    (effects alloc abort)
    (return (call ser_ok (call frame_ser_data stream end_stream (const bool false)
              (const u64 0) payload (const u64 16384)))))

  (fn mk_rst
    (params (stream u64) (code u64))
    (ret string)
    (effects alloc abort)
    (return (call ser_ok (call frame_ser_rst stream code))))

  (fn mk_ping
    (params (ack bool) (opaque u64))
    (ret string)
    (effects alloc abort)
    (return (call ser_ok (call frame_ser_ping ack opaque))))

  (fn mk_goaway
    (params (last_stream u64) (code u64) (debug string))
    (ret string)
    (effects alloc abort)
    (return (call ser_ok (call frame_ser_goaway last_stream code debug (const u64 16384)))))

  (fn mk_window
    (params (stream u64) (inc u64))
    (ret string)
    (effects alloc abort)
    (return (call ser_ok (call frame_ser_window_update stream inc))))

  (fn mk_priority
    (params (stream u64) (excl bool) (dep u64) (weight u64))
    (ret string)
    (effects alloc abort)
    (return (call ser_ok (call frame_ser_priority stream excl dep weight))))

  (fn mk_continuation
    (params (stream u64) (end_headers bool) (hex_frag string))
    (ret string)
    (effects alloc abort)
    (let frag (call hex_decode hex_frag))
    (let r (call ser_ok (call frame_ser_continuation stream end_headers frag (const u64 16384))))
    (drop frag)
    (return r))

  (fn mk_push
    (params (stream u64) (end_headers bool) (promised u64) (block_hex string))
    (ret string)
    (effects alloc abort)
    (let blk (call hex_decode block_hex))
    (let r (call ser_ok (call frame_ser_push_promise stream end_headers (const bool false)
              (const u64 0) promised blk (const u64 16384))))
    (drop blk)
    (return r))

  (fn expect_feed_ok
    (params (res feed_result))
    (ret unit)
    (effects alloc abort)
    (call assert_eq_i64 (get res status) (call feed_ok))
    (drop res)
    (return (const unit)))

  (fn expect_feed_err
    (params (res feed_result) (code u64))
    (ret unit)
    (effects alloc abort)
    (call assert_eq_i64 (get res status) (call feed_conn_error))
    (call assert_eq_u64 (get res error_code) code)
    (drop res)
    (return (const unit)))

  (fn new_server_conn
    (params (max_conc u64) (init_win u64))
    (ret i64)
    (effects alloc abort)
    (let h (call conn_new_ex (const u64 1) (const u64 16384) (const u64 65536)
              max_conc init_win))
    (let pref (call conn_preface))
    (let settings (call mk_settings_empty (const bool false)))
    (let all (str.concat pref settings))
    (let res (call conn_feed h all (const u64 0) (str.len all)))
    (call expect_feed_ok res)
    (return h))

  (fn new_client_conn
    (params)
    (ret i64)
    (effects alloc abort)
    (let h (call conn_new_ex (const u64 0) (const u64 16384) (const u64 65536)
              (const u64 100) (const u64 65535)))
    (let settings (call mk_settings_empty (const bool false)))
    (let res (call conn_feed h settings (const u64 0) (str.len settings)))
    (call expect_feed_ok res)
    (return h))

  (fn test_conn_preface_first_frame
    (params)
    (ret unit)
    (effects io alloc abort)
    ;; Bad connection preface.
    (let h0 (call conn_new_ex (const u64 1) (const u64 16384) (const u64 65536)
               (const u64 100) (const u64 65535)))
    (let bad "XRI * HTTP/2.0\r\n\r\nSM\r\n\r\n")
    (let r0 (call conn_feed h0 bad (const u64 0) (str.len bad)))
    (call expect_feed_err r0 (call err_protocol))
    (call conn_free h0)
    ;; Preface split across multiple feeds, then SETTINGS.
    (let h1 (call conn_new_ex (const u64 1) (const u64 16384) (const u64 65536)
               (const u64 100) (const u64 65535)))
    (let pref (call conn_preface))
    (let c1 (str.slice pref (const u64 0) (const u64 4)))
    (call expect_feed_ok (call conn_feed h1 c1 (const u64 0) (str.len c1)))
    (let c2 (str.slice pref (const u64 4) (const u64 16)))
    (call expect_feed_ok (call conn_feed h1 c2 (const u64 0) (str.len c2)))
    (let c3 (str.slice pref (const u64 20) (const u64 4)))
    (call expect_feed_ok (call conn_feed h1 c3 (const u64 0) (str.len c3)))
    (let st1 (call mk_settings_empty (const bool false)))
    (call expect_feed_ok (call conn_feed h1 st1 (const u64 0) (str.len st1)))
    (call assert_eq_u64 (call conn_ev_count h1) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type h1 (const u64 0)) (call ev_settings))
    (call conn_free h1)
    ;; First frame after preface must be a non-ACK SETTINGS frame.
    (let h2 (call conn_new_ex (const u64 1) (const u64 16384) (const u64 65536)
               (const u64 100) (const u64 65535)))
    (let ping (call mk_ping (const bool false) (const u64 1)))
    (let p2 (str.concat pref ping))
    (call expect_feed_err (call conn_feed h2 p2 (const u64 0) (str.len p2))
      (call err_protocol))
    (call conn_free h2)
    (let h3 (call conn_new_ex (const u64 1) (const u64 16384) (const u64 65536)
               (const u64 100) (const u64 65535)))
    (let ack (call mk_settings_empty (const bool true)))
    (let p3 (str.concat pref ack))
    (call expect_feed_err (call conn_feed h3 p3 (const u64 0) (str.len p3))
      (call err_protocol))
    (call conn_free h3)
    ;; Client first frame must also be non-ACK SETTINGS.
    (let hc0 (call conn_new_ex (const u64 0) (const u64 16384) (const u64 65536)
                (const u64 100) (const u64 65535)))
    (call expect_feed_err (call conn_feed hc0 ping (const u64 0) (str.len ping))
      (call err_protocol))
    (call conn_free hc0)
    (let hc1 (call conn_new_ex (const u64 0) (const u64 16384) (const u64 65536)
                (const u64 100) (const u64 65535)))
    (call expect_feed_err (call conn_feed hc1 ack (const u64 0) (str.len ack))
      (call err_protocol))
    (call conn_free hc1)
    ;; Incomplete frame bytes are buffered across feeds.
    (let h4 (call new_server_conn (const u64 100) (const u64 65535)))
    (let p4 (call mk_ping (const bool false) (const u64 72623859790382856)))
    (let c4a (str.slice p4 (const u64 0) (const u64 5)))
    (call expect_feed_ok (call conn_feed h4 c4a (const u64 0) (str.len c4a)))
    (call assert_eq_u64 (call conn_ev_count h4) (const u64 0))
    (let c4b (str.slice p4 (const u64 5) (const u64 12)))
    (call expect_feed_ok (call conn_feed h4 c4b (const u64 0) (str.len c4b)))
    (call assert_eq_u64 (call conn_ev_count h4) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type h4 (const u64 0)) (call ev_ping))
    (call assert_eq_u64 (call conn_ev_aux1 h4 (const u64 0)) (const u64 84281096))
    (call assert_eq_u64 (call conn_ev_aux2 h4 (const u64 0)) (const u64 16909060))
    (call conn_free h4)
    (call println_string "ok: conn preface"))

  (fn test_conn_events
    (params)
    (ret unit)
    (effects io alloc abort)
    (let h (call new_server_conn (const u64 100) (const u64 65535)))
    ;; SETTINGS event exposes all settings and applies values.
    (let sp (call hex_decode "0004000003e800050000800000030000000200010000000000ff00000007"))
    (let sf (call mk_settings_params sp))
    (call expect_feed_ok (call conn_feed h sf (const u64 0) (str.len sf)))
    (call assert_eq_u64 (call conn_ev_count h) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_settings))
    (call assert_eq_u64 (call conn_ev_flags h (const u64 0)) (const u64 0))
    (call assert_eq_u64 (call conn_ev_setting_count h (const u64 0)) (const u64 5))
    (call assert_eq_u64 (call conn_ev_setting_id h (const u64 0) (const u64 0))
      (call set_initial_window_size))
    (call assert_eq_u64 (call conn_ev_setting_value h (const u64 0) (const u64 0))
      (const u64 1000))
    (call assert_eq_u64 (call conn_ev_setting_id h (const u64 0) (const u64 1))
      (call set_max_frame_size))
    (call assert_eq_u64 (call conn_ev_setting_value h (const u64 0) (const u64 1))
      (const u64 32768))
    (call assert_eq_u64 (call conn_ev_setting_id h (const u64 0) (const u64 2))
      (call set_max_concurrent_streams))
    (call assert_eq_u64 (call conn_ev_setting_id h (const u64 0) (const u64 3))
      (call set_header_table_size))
    (call assert_eq_u64 (call conn_ev_setting_id h (const u64 0) (const u64 4))
      (const u64 255))
    (call assert_eq_u64 (call conn_ev_setting_value h (const u64 0) (const u64 4))
      (const u64 7))
    (drop sp) (drop sf)
    ;; ACK SETTINGS event.
    (let sa (call mk_settings_empty (const bool true)))
    (call expect_feed_ok (call conn_feed h sa (const u64 0) (str.len sa)))
    (call assert_eq_u64 (call conn_ev_count h) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_settings))
    (call assert_eq_u64 (call conn_ev_flags h (const u64 0)) (call flag_ack))
    (call assert_eq_u64 (call conn_ev_setting_count h (const u64 0)) (const u64 0))
    (drop sa)
    ;; PING and ACK events.
    (let pg (call mk_ping (const bool false) (const u64 72623859790382856)))
    (call expect_feed_ok (call conn_feed h pg (const u64 0) (str.len pg)))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_ping))
    (call assert_eq_u64 (call conn_ev_flags h (const u64 0)) (const u64 0))
    (call assert_eq_u64 (call conn_ev_aux1 h (const u64 0)) (const u64 84281096))
    (call assert_eq_u64 (call conn_ev_aux2 h (const u64 0)) (const u64 16909060))
    (drop pg)
    (let pga (call mk_ping (const bool true) (const u64 72623859790382856)))
    (call expect_feed_ok (call conn_feed h pga (const u64 0) (str.len pga)))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_ping))
    (call assert_eq_u64 (call conn_ev_flags h (const u64 0)) (call flag_ack))
    (call assert_eq_u64 (call conn_ev_aux1 h (const u64 0)) (const u64 84281096))
    (drop pga)
    ;; GOAWAY event carries last stream id, code and debug data.
    (let gw (call mk_goaway (const u64 5) (const u64 11) "bye"))
    (call expect_feed_ok (call conn_feed h gw (const u64 0) (str.len gw)))
    (call assert_eq_u64 (call conn_ev_count h) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_goaway))
    (call assert_eq_u64 (call conn_ev_aux1 h (const u64 0)) (const u64 5))
    (call assert_eq_u64 (call conn_ev_aux2 h (const u64 0)) (const u64 11))
    (call assert_eq_string (call conn_ev_data h (const u64 0) gw) "bye")
    (call conn_free h)
    ;; PRIORITY and unknown extension events.
    (let h2 (call new_server_conn (const u64 100) (const u64 65535)))
    (let pr (call mk_priority (const u64 1) (const bool true) (const u64 2) (const u64 7)))
    (call expect_feed_ok (call conn_feed h2 pr (const u64 0) (str.len pr)))
    (call assert_eq_u64 (call conn_ev_count h2) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type h2 (const u64 0)) (call ev_priority))
    (call assert_eq_u64 (call conn_ev_stream h2 (const u64 0)) (const u64 1))
    (call assert_eq_u64 (call conn_ev_aux1 h2 (const u64 0)) (const u64 1))
    (call assert_eq_u64 (call conn_ev_aux2 h2 (const u64 0)) (const u64 2))
    (call assert_eq_u64 (call conn_ev_aux3 h2 (const u64 0)) (const u64 7))
    (drop pr)
    (let unk (call ser_ok (call frame_ser_unknown (const u64 250) (const u64 51)
                (const u64 0) "ext" (const u64 16384))))
    (call expect_feed_ok (call conn_feed h2 unk (const u64 0) (str.len unk)))
    (call assert_eq_i64 (call conn_ev_type h2 (const u64 0)) (call ev_unknown))
    (call assert_eq_u64 (call conn_ev_flags h2 (const u64 0)) (const u64 51))
    (call assert_eq_u64 (call conn_ev_aux1 h2 (const u64 0)) (const u64 250))
    (call assert_eq_string (call conn_ev_data h2 (const u64 0) unk) "ext")
    (drop unk)
    (call conn_free h2)
    ;; SETTINGS_INITIAL_WINDOW_SIZE drives local stream send windows and
    ;; MAX_CONCURRENT_STREAMS caps conn_begin_stream.
    (let hc (call new_client_conn))
    (let spc (call hex_decode "0004000003e8000300000002"))
    (let sc (call mk_settings_params spc))
    (call expect_feed_ok (call conn_feed hc sc (const u64 0) (str.len sc)))
    (drop spc) (drop sc)
    (let s1 (call conn_begin_stream hc))
    (call assert_eq_u64 s1 (const u64 1))
    (call assert_eq_u64 (cast wrap u64 (call conn_peer_window hc s1)) (const u64 1000))
    (call assert_eq_i64 (call conn_stream_state hc s1) (cast wrap i64 (call st_open)))
    (let s2 (call conn_begin_stream hc))
    (call assert_eq_u64 s2 (const u64 3))
    (call assert_eq_u64 (call conn_begin_stream hc) (const u64 0))
    (call conn_free hc)
    ;; SETTINGS_INITIAL_WINDOW_SIZE can push a stream window over the limit.
    (let hc2 (call new_client_conn))
    (let cs1 (call conn_begin_stream hc2))
    (call assert_eq_u64 cs1 (const u64 1))
    (call assert_eq_u64 (cast wrap u64 (call conn_peer_window hc2 cs1)) (const u64 65535))
    (let wu (call mk_window cs1 (const u64 2147418112)))
    (call expect_feed_ok (call conn_feed hc2 wu (const u64 0) (str.len wu)))
    (call assert_eq_u64 (cast wrap u64 (call conn_peer_window hc2 cs1)) (const u64 2147483647))
    (drop wu)
    (let iw (call mk_settings_params (call hex_decode "000400010000")))
    (call expect_feed_err (call conn_feed hc2 iw (const u64 0) (str.len iw))
      (call err_flow_control))
    (call conn_free hc2)
    ;; SETTINGS_HEADER_TABLE_SIZE=0 makes a 256 entry size update fail.
    (let h3 (call new_server_conn (const u64 100) (const u64 65535)))
    (let ht (call mk_settings_params (call hex_decode "000100000000")))
    (call expect_feed_ok (call conn_feed h3 ht (const u64 0) (str.len ht)))
    (let badhdr (call mk_headers (const u64 1) (const bool true) (const bool true) "3fe101"))
    (call expect_feed_err (call conn_feed h3 badhdr (const u64 0) (str.len badhdr))
      (call err_compression))
    (call conn_free h3)
    (call println_string "ok: conn events"))

  (fn test_conn_stream_state
    (params)
    (ret unit)
    (effects io alloc abort)
    ;; Request -> trailer -> half-closed(remote) -> closed, then late frames.
    (let h (call new_server_conn (const u64 100) (const u64 65535)))
    (let req (call mk_headers (const u64 1) (const bool false) (const bool true)
                "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h req (const u64 0) (str.len req)))
    (call assert_eq_u64 (call conn_ev_count h) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_headers))
    (call assert_eq_u64 (call conn_ev_stream h (const u64 0)) (const u64 1))
    (call assert_eq_u64 (call conn_ev_hdr_count h (const u64 0)) (const u64 4))
    (call assert_eq_string (call conn_ev_hdr_name h (const u64 0) (const u64 3)) ":authority")
    (call assert_eq_string (call conn_ev_hdr_value h (const u64 0) (const u64 3)) "www.example.com")
    (call assert_eq_i64 (call conn_stream_state h (const u64 1)) (cast wrap i64 (call st_open)))
    (drop req)
    (let trl (call mk_headers (const u64 1) (const bool true) (const bool true)
                "4009782d747261696c657204646f6e65"))
    (call expect_feed_ok (call conn_feed h trl (const u64 0) (str.len trl)))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_headers))
    (call assert_eq_u64 (call conn_ev_flags h (const u64 0))
      (bor (call flag_end_stream) (call flag_end_headers)))
    (call assert_eq_u64 (call conn_ev_hdr_count h (const u64 0)) (const u64 1))
    (call assert_eq_string (call conn_ev_hdr_name h (const u64 0) (const u64 0)) "x-trailer")
    (call assert_eq_string (call conn_ev_hdr_value h (const u64 0) (const u64 0)) "done")
    (call assert_eq_i64 (call conn_stream_state h (const u64 1)) (cast wrap i64 (call st_half_closed_remote)))
    (drop trl)
    (let late (call mk_headers (const u64 1) (const bool true) (const bool true)
                 "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h late (const u64 0) (str.len late)))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_stream_error))
    (call assert_eq_u64 (call conn_ev_stream h (const u64 0)) (const u64 1))
    (call assert_eq_u64 (call conn_ev_aux1 h (const u64 0)) (call err_stream_closed))
    (call assert_eq_i64 (call conn_stream_state h (const u64 1)) (const i64 -1))
    (drop late)
    (let ld (call mk_data (const u64 1) (const bool true) "x"))
    (call expect_feed_ok (call conn_feed h ld (const u64 0) (str.len ld)))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_stream_error))
    (call assert_eq_u64 (call conn_ev_aux1 h (const u64 0)) (call err_stream_closed))
    (drop ld)
    ;; Trailer without END_STREAM is a stream PROTOCOL_ERROR.
    (let r3 (call mk_headers (const u64 3) (const bool false) (const bool true)
                "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h r3 (const u64 0) (str.len r3)))
    (drop r3)
    (let trbad (call mk_headers (const u64 3) (const bool false) (const bool true)
                  "4009782d747261696c657204646f6e65"))
    (call expect_feed_ok (call conn_feed h trbad (const u64 0) (str.len trbad)))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_stream_error))
    (call assert_eq_u64 (call conn_ev_aux1 h (const u64 0)) (call err_protocol))
    (call assert_eq_i64 (call conn_stream_state h (const u64 3)) (const i64 -1))
    (drop trbad)
    ;; RST_STREAM closes an open stream and is tolerated on closed streams.
    (let r5 (call mk_headers (const u64 5) (const bool false) (const bool true)
                "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h r5 (const u64 0) (str.len r5)))
    (drop r5)
    (let rs (call mk_rst (const u64 5) (const u64 8)))
    (call expect_feed_ok (call conn_feed h rs (const u64 0) (str.len rs)))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_rst_stream))
    (call assert_eq_u64 (call conn_ev_aux1 h (const u64 0)) (const u64 8))
    (call assert_eq_i64 (call conn_stream_state h (const u64 5)) (const i64 -1))
    (call expect_feed_ok (call conn_feed h rs (const u64 0) (str.len rs)))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_rst_stream))
    (drop rs)
    (call conn_free h)
    ;; RST_STREAM on an idle stream is a connection error.
    (let h2 (call new_server_conn (const u64 100) (const u64 65535)))
    (let ri (call mk_rst (const u64 7) (const u64 8)))
    (call expect_feed_err (call conn_feed h2 ri (const u64 0) (str.len ri))
      (call err_protocol))
    (call conn_free h2)
    ;; Wrong stream parity (even stream sent by client to server).
    (let h3 (call new_server_conn (const u64 100) (const u64 65535)))
    (let even (call mk_headers (const u64 2) (const bool false) (const bool true)
                 "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_err (call conn_feed h3 even (const u64 0) (str.len even))
      (call err_protocol))
    (call conn_free h3)
    ;; MAX_CONCURRENT_STREAMS refusal then reuse after reset.
    (let h4 (call new_server_conn (const u64 1) (const u64 65535)))
    (let c1 (call mk_headers (const u64 1) (const bool false) (const bool true)
                "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h4 c1 (const u64 0) (str.len c1)))
    (let c3 (call mk_headers (const u64 3) (const bool false) (const bool true)
                "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h4 c3 (const u64 0) (str.len c3)))
    (call assert_eq_i64 (call conn_ev_type h4 (const u64 0)) (call ev_stream_error))
    (call assert_eq_u64 (call conn_ev_stream h4 (const u64 0)) (const u64 3))
    (call assert_eq_u64 (call conn_ev_aux1 h4 (const u64 0)) (call err_refused_stream))
    (call assert_eq_i64 (call conn_stream_state h4 (const u64 3)) (const i64 -1))
    (let rst1 (call mk_rst (const u64 1) (const u64 8)))
    (call expect_feed_ok (call conn_feed h4 rst1 (const u64 0) (str.len rst1)))
    (let c5 (call mk_headers (const u64 5) (const bool false) (const bool true)
                "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h4 c5 (const u64 0) (str.len c5)))
    (call assert_eq_i64 (call conn_ev_type h4 (const u64 0)) (call ev_headers))
    (call assert_eq_i64 (call conn_stream_state h4 (const u64 5)) (cast wrap i64 (call st_open)))
    (drop c1) (drop c3) (drop rst1) (drop c5)
    (call conn_free h4)
    ;; Invalid HTTP header semantics produce a stream error but keep the
    ;; connection alive.
    (let h5 (call new_server_conn (const u64 100) (const u64 65535)))
    (let badh (call mk_headers (const u64 1) (const bool true) (const bool true)
                 "828784410b6578616d706c652e636f6d4004486f73740b6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h5 badh (const u64 0) (str.len badh)))
    (call assert_eq_u64 (call conn_ev_count h5) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type h5 (const u64 0)) (call ev_stream_error))
    (call assert_eq_u64 (call conn_ev_stream h5 (const u64 0)) (const u64 1))
    (call assert_eq_u64 (call conn_ev_aux1 h5 (const u64 0)) (call err_protocol))
    (call assert_eq_i64 (call conn_stream_state h5 (const u64 1)) (const i64 -1))
    (let good3 (call mk_headers (const u64 3) (const bool false) (const bool true)
                  "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h5 good3 (const u64 0) (str.len good3)))
    (call assert_eq_i64 (call conn_ev_type h5 (const u64 0)) (call ev_headers))
    (call assert_eq_i64 (call conn_stream_state h5 (const u64 3)) (cast wrap i64 (call st_open)))
    (drop badh) (drop good3)
    (call conn_free h5)
    (call println_string "ok: conn stream state"))

  (fn test_conn_content_length
    (params)
    (ret unit)
    (effects io alloc abort)
    (let clblk "838784410b6578616d706c652e636f6d0f0d0135")
    ;; Exact match on END_STREAM.
    (let h (call new_server_conn (const u64 100) (const u64 65535)))
    (let hdr (call mk_headers (const u64 1) (const bool false) (const bool true) clblk))
    (call expect_feed_ok (call conn_feed h hdr (const u64 0) (str.len hdr)))
    (let d (call mk_data (const u64 1) (const bool true) "hello"))
    (call expect_feed_ok (call conn_feed h d (const u64 0) (str.len d)))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_data))
    (call assert_eq_string (call conn_ev_data h (const u64 0) d) "hello")
    (call assert_eq_i64 (call conn_stream_state h (const u64 1)) (cast wrap i64 (call st_half_closed_remote)))
    (drop hdr) (drop d)
    (call conn_free h)
    ;; Short body at END_STREAM.
    (let h2 (call new_server_conn (const u64 100) (const u64 65535)))
    (let hdr2 (call mk_headers (const u64 1) (const bool false) (const bool true) clblk))
    (call expect_feed_ok (call conn_feed h2 hdr2 (const u64 0) (str.len hdr2)))
    (let d2 (call mk_data (const u64 1) (const bool true) "hi"))
    (call expect_feed_ok (call conn_feed h2 d2 (const u64 0) (str.len d2)))
    (call assert_eq_u64 (call conn_ev_count h2) (const u64 2))
    (call assert_eq_i64 (call conn_ev_type h2 (const u64 0)) (call ev_data))
    (call assert_eq_i64 (call conn_ev_type h2 (const u64 1)) (call ev_stream_error))
    (call assert_eq_u64 (call conn_ev_aux1 h2 (const u64 1)) (call err_protocol))
    (call assert_eq_i64 (call conn_stream_state h2 (const u64 1)) (const i64 -1))
    (drop hdr2) (drop d2)
    (call conn_free h2)
    ;; Body exceeds content-length.
    (let h3 (call new_server_conn (const u64 100) (const u64 65535)))
    (let hdr3 (call mk_headers (const u64 1) (const bool false) (const bool true)
                 "838784410b6578616d706c652e636f6d0f0d0133"))
    (call expect_feed_ok (call conn_feed h3 hdr3 (const u64 0) (str.len hdr3)))
    (let d3 (call mk_data (const u64 1) (const bool false) "abcd"))
    (call expect_feed_ok (call conn_feed h3 d3 (const u64 0) (str.len d3)))
    (call assert_eq_u64 (call conn_ev_count h3) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type h3 (const u64 0)) (call ev_stream_error))
    (call assert_eq_u64 (call conn_ev_aux1 h3 (const u64 0)) (call err_protocol))
    (drop hdr3) (drop d3)
    (call conn_free h3)
    (call println_string "ok: conn content length"))

  (fn test_conn_continuation
    (params)
    (ret unit)
    (effects io alloc abort)
    ;; Split a request header block across HEADERS and CONTINUATION.
    (let h (call new_server_conn (const u64 100) (const u64 65535)))
    (let hf (call mk_headers (const u64 1) (const bool true) (const bool false)
                "828684410f7777772e657861"))
    (let cf (call mk_continuation (const u64 1) (const bool true) "6d706c652e636f6d"))
    (let all (str.concat hf cf))
    (call expect_feed_ok (call conn_feed h all (const u64 0) (str.len all)))
    (call assert_eq_u64 (call conn_ev_count h) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_headers))
    (call assert_eq_u64 (call conn_ev_stream h (const u64 0)) (const u64 1))
    (call assert_eq_u64 (call conn_ev_flags h (const u64 0)) (call flag_end_stream))
    (call assert_eq_u64 (call conn_ev_hdr_count h (const u64 0)) (const u64 4))
    (call assert_eq_i64 (call conn_stream_state h (const u64 1)) (cast wrap i64 (call st_half_closed_remote)))
    (drop hf) (drop cf) (drop all)
    (call conn_free h)
    ;; Split across separate feeds.
    (let h2 (call new_server_conn (const u64 100) (const u64 65535)))
    (let hf2 (call mk_headers (const u64 1) (const bool true) (const bool false)
                 "828684410f7777772e657861"))
    (call expect_feed_ok (call conn_feed h2 hf2 (const u64 0) (str.len hf2)))
    (call assert_eq_u64 (call conn_ev_count h2) (const u64 0))
    (let cf2 (call mk_continuation (const u64 1) (const bool true) "6d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h2 cf2 (const u64 0) (str.len cf2)))
    (call assert_eq_i64 (call conn_ev_type h2 (const u64 0)) (call ev_headers))
    (call assert_eq_i64 (call conn_stream_state h2 (const u64 1)) (cast wrap i64 (call st_half_closed_remote)))
    (drop hf2) (drop cf2)
    (call conn_free h2)
    ;; CONTINUATION without HEADERS is a connection error.
    (let h3 (call new_server_conn (const u64 100) (const u64 65535)))
    (let stray (call mk_continuation (const u64 1) (const bool true) "ab"))
    (call expect_feed_err (call conn_feed h3 stray (const u64 0) (str.len stray))
      (call err_protocol))
    (call conn_free h3)
    ;; Another frame while a header block is pending is a connection error.
    (let h4 (call new_server_conn (const u64 100) (const u64 65535)))
    (let hf4 (call mk_headers (const u64 1) (const bool true) (const bool false)
                 "828684410f7777772e657861"))
    (let inter (str.concat hf4 (call mk_data (const u64 1) (const bool true) "x")))
    (call expect_feed_err (call conn_feed h4 inter (const u64 0) (str.len inter))
      (call err_protocol))
    (call conn_free h4)
    (let h5 (call new_server_conn (const u64 100) (const u64 65535)))
    (let hf5 (call mk_headers (const u64 1) (const bool true) (const bool false)
                 "828684410f7777772e657861"))
    (let badc (str.concat hf5 (call mk_continuation (const u64 3) (const bool true) "ab")))
    (call expect_feed_err (call conn_feed h5 badc (const u64 0) (str.len badc))
      (call err_protocol))
    (call conn_free h5)
    (let h6 (call new_server_conn (const u64 100) (const u64 65535)))
    (let hf6 (call mk_headers (const u64 1) (const bool true) (const bool false)
                 "828684410f7777772e657861"))
    (let hh (str.concat hf6 (call mk_headers (const u64 1) (const bool true) (const bool true)
              "828684410f7777772e6578616d706c652e636f6d")))
    (call expect_feed_err (call conn_feed h6 hh (const u64 0) (str.len hh))
      (call err_protocol))
    (call conn_free h6)
    (call println_string "ok: conn continuation"))

  (fn test_conn_flow_and_window
    (params)
    (ret unit)
    (effects io alloc abort)
    ;; Stream-level receive window violation keeps the connection alive.
    (let h (call new_server_conn (const u64 100) (const u64 5)))
    (let req (call mk_headers (const u64 1) (const bool false) (const bool true)
                "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h req (const u64 0) (str.len req)))
    (call assert_true (call conn_window_update_local h (const u64 0) (const u64 10)))
    (call assert_false (call conn_window_update_local h (const u64 1) (const u64 0)))
    (call assert_false (call conn_window_update_local h (const u64 0) (const u64 0)))
    (call assert_false (call conn_window_update_local h (const u64 0) (const u64 2147483648)))
    (call assert_false (call conn_window_update_local h (const u64 99) (const u64 1)))
    (let d (call mk_data (const u64 1) (const bool false) "abcdef"))
    (call expect_feed_ok (call conn_feed h d (const u64 0) (str.len d)))
    (call assert_eq_u64 (call conn_ev_count h) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type h (const u64 0)) (call ev_stream_error))
    (call assert_eq_u64 (call conn_ev_aux1 h (const u64 0)) (call err_flow_control))
    (call assert_eq_i64 (call conn_stream_state h (const u64 1)) (const i64 -1))
    (drop req) (drop d)
    (call conn_free h)
    ;; Connection-level receive window violation is a connection error.
    (let h2 (call new_server_conn (const u64 100) (const u64 5)))
    (let req2 (call mk_headers (const u64 1) (const bool false) (const bool true)
                 "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h2 req2 (const u64 0) (str.len req2)))
    (call assert_true (call conn_window_update_local h2 (const u64 1) (const u64 10)))
    (let d2 (call mk_data (const u64 1) (const bool false) "abcdef"))
    (call expect_feed_err (call conn_feed h2 d2 (const u64 0) (str.len d2))
      (call err_flow_control))
    (drop req2) (drop d2)
    (call conn_free h2)
    ;; WINDOW_UPDATE accounting for connection and stream send windows.
    (let h3 (call new_server_conn (const u64 100) (const u64 65535)))
    (let req3 (call mk_headers (const u64 1) (const bool false) (const bool true)
                 "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed h3 req3 (const u64 0) (str.len req3)))
    (let w0 (call mk_window (const u64 0) (const u64 5)))
    (call expect_feed_ok (call conn_feed h3 w0 (const u64 0) (str.len w0)))
    (call assert_eq_i64 (call conn_ev_type h3 (const u64 0)) (call ev_window_update))
    (call assert_eq_u64 (call conn_ev_stream h3 (const u64 0)) (const u64 0))
    (call assert_eq_u64 (call conn_ev_aux1 h3 (const u64 0)) (const u64 5))
    (call assert_eq_u64 (cast wrap u64 (call conn_peer_window h3 (const u64 0))) (const u64 65540))
    (drop w0)
    (let w1 (call mk_window (const u64 1) (const u64 10)))
    (call expect_feed_ok (call conn_feed h3 w1 (const u64 0) (str.len w1)))
    (call assert_eq_i64 (call conn_ev_type h3 (const u64 0)) (call ev_window_update))
    (call assert_eq_u64 (call conn_ev_stream h3 (const u64 0)) (const u64 1))
    (call assert_eq_u64 (cast wrap u64 (call conn_peer_window h3 (const u64 1))) (const u64 65545))
    (drop w1)
    (let wov (call mk_window (const u64 1) (const u64 2147483647)))
    (call expect_feed_ok (call conn_feed h3 wov (const u64 0) (str.len wov)))
    (call assert_eq_i64 (call conn_ev_type h3 (const u64 0)) (call ev_stream_error))
    (call assert_eq_u64 (call conn_ev_aux1 h3 (const u64 0)) (call err_flow_control))
    (drop wov)
    (drop req3)
    (call conn_free h3)
    ;; WINDOW_UPDATE on idle stream and connection overflow.
    (let h4 (call new_server_conn (const u64 100) (const u64 65535)))
    (let wi (call mk_window (const u64 5) (const u64 1)))
    (call expect_feed_err (call conn_feed h4 wi (const u64 0) (str.len wi))
      (call err_protocol))
    (call conn_free h4)
    (let h5 (call new_server_conn (const u64 100) (const u64 65535)))
    (let woc (call mk_window (const u64 0) (const u64 2147483647)))
    (call expect_feed_err (call conn_feed h5 woc (const u64 0) (str.len woc))
      (call err_flow_control))
    (call conn_free h5)
    ;; DATA on an idle stream is a connection error.
    (let h6 (call new_server_conn (const u64 100) (const u64 65535)))
    (let di (call mk_data (const u64 1) (const bool true) "x"))
    (call expect_feed_err (call conn_feed h6 di (const u64 0) (str.len di))
      (call err_protocol))
    (call conn_free h6)
    (call println_string "ok: conn flow control"))

  (fn test_conn_client_push
    (params)
    (ret unit)
    (effects io alloc abort)
    ;; Client initiates streams and receives a response.
    (let hc (call new_client_conn))
    (let s1 (call conn_begin_stream hc))
    (call assert_eq_u64 s1 (const u64 1))
    (call assert_eq_i64 (call conn_stream_state hc s1) (cast wrap i64 (call st_open)))
    (let resp (call mk_headers s1 (const bool true) (const bool true) "88"))
    (call expect_feed_ok (call conn_feed hc resp (const u64 0) (str.len resp)))
    (call assert_eq_i64 (call conn_ev_type hc (const u64 0)) (call ev_headers))
    (call assert_eq_u64 (call conn_ev_stream hc (const u64 0)) (const u64 1))
    (call assert_eq_u64 (call conn_ev_hdr_count hc (const u64 0)) (const u64 1))
    (call assert_eq_string (call conn_ev_hdr_name hc (const u64 0) (const u64 0)) ":status")
    (call assert_eq_string (call conn_ev_hdr_value hc (const u64 0) (const u64 0)) "200")
    (call assert_eq_i64 (call conn_stream_state hc (const u64 1)) (cast wrap i64 (call st_half_closed_remote)))
    (drop resp)
    (call conn_free hc)
    ;; PUSH_PROMISE reserves a peer stream; DATA before HEADERS is PROTOCOL_ERROR.
    (let hp (call new_client_conn))
    (let ps1 (call conn_begin_stream hp))
    (call assert_eq_u64 ps1 (const u64 1))
    (let pp (call mk_push ps1 (const bool true) (const u64 2)
                "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed hp pp (const u64 0) (str.len pp)))
    (call assert_eq_u64 (call conn_ev_count hp) (const u64 1))
    (call assert_eq_i64 (call conn_ev_type hp (const u64 0)) (call ev_push_promise))
    (call assert_eq_u64 (call conn_ev_stream hp (const u64 0)) (const u64 1))
    (call assert_eq_u64 (call conn_ev_aux1 hp (const u64 0)) (const u64 2))
    (call assert_eq_u64 (call conn_ev_hdr_count hp (const u64 0)) (const u64 4))
    (call assert_eq_i64 (call conn_stream_state hp (const u64 2)) (cast wrap i64 (call st_reserved_remote)))
    (drop pp)
    (let pd (call mk_data (const u64 2) (const bool true) "x"))
    (call expect_feed_err (call conn_feed hp pd (const u64 0) (str.len pd))
      (call err_protocol))
    (drop pd)
    (call conn_free hp)
    ;; HEADERS on the promised stream transitions reserved(remote) -> half-closed(local).
    (let hp2 (call new_client_conn))
    (let qs1 (call conn_begin_stream hp2))
    (let qp (call mk_push qs1 (const bool true) (const u64 2)
                "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_ok (call conn_feed hp2 qp (const u64 0) (str.len qp)))
    (let ph (call mk_headers (const u64 2) (const bool false) (const bool true) "88"))
    (call expect_feed_ok (call conn_feed hp2 ph (const u64 0) (str.len ph)))
    (call assert_eq_i64 (call conn_ev_type hp2 (const u64 0)) (call ev_headers))
    (call assert_eq_i64 (call conn_stream_state hp2 (const u64 2)) (cast wrap i64 (call st_half_closed_local)))
    (drop qp) (drop ph)
    (call conn_free hp2)
    ;; A server must reject PUSH_PROMISE from its peer.
    (let hs (call new_server_conn (const u64 100) (const u64 65535)))
    (let badp (call mk_push (const u64 1) (const bool true) (const u64 2)
                 "828684410f7777772e6578616d706c652e636f6d"))
    (call expect_feed_err (call conn_feed hs badp (const u64 0) (str.len badp))
      (call err_protocol))
    (drop badp)
    (call conn_free hs)
    (call println_string "ok: conn client push"))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
__MAIN_CALLS__
    (call println_string "http2 hpack smoke ok")
    (return (const u32 0)))
)
'''

HPACK_EXPECTED = (
    "ok: huffman\n"
    "STATIC-TABLE\n"
    + "".join(name + "\n" + value + "\n" for name, value in STATIC_TABLE)
    + "END-STATIC\n"
    "ok: hpack static table\n"
    "ok: hpack decode vectors\n"
    "ok: hpack encode vectors\n"
    "ok: hpack roundtrip\n"
    "ok: hpack errors\n"
    "http2 hpack smoke ok\n"
).encode()

FRAME_CONN_EXPECTED = (
    "ok: frames\n"
    "ok: conn preface\n"
    "ok: conn events\n"
    "ok: conn stream state\n"
    "ok: conn content length\n"
    "ok: conn continuation\n"
    "ok: conn flow control\n"
    "ok: conn client push\n"
    "http2 hpack smoke ok\n"
).encode()


def fail(label, *details):
    print(label)
    for d in details:
        if isinstance(d, bytes):
            d = d.decode("utf-8", "replace")
        print(d)
    sys.exit(1)


def check_program(work: Path, name: str, calls: list[str], expected: bytes):
    calls_txt = "\n".join(f"    (call {c})" for c in calls)
    src = SOURCE_TEMPLATE.replace("__MAIN_CALLS__", calls_txt)
    src_path = work / f"{name}.anl"
    src_path.write_text(src)
    r = subprocess.run([str(ANLANG), "check", str(src_path)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0 or r.stderr:
        fail(f"{name}: check failed", r.stdout, r.stderr)
    r = subprocess.run([str(ANLANG), "run", str(src_path)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    interp_out = r.stdout
    if interp_out == expected + b"0\n":
        interp_out = expected
    if r.returncode != 0 or interp_out != expected:
        fail(f"{name}: interpreter mismatch", r.stdout, r.stderr, expected)
    exe = work / name
    r = subprocess.run([str(ANLANG), "build", str(src_path), "-o", str(exe)],
                       cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    if r.returncode != 0 or r.stderr:
        fail(f"{name}: native build failed", r.stdout, r.stderr)
    r = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    if r.returncode != 0 or r.stdout != expected:
        fail(f"{name}: native mismatch", r.stdout, r.stderr, expected)
    print(f"ok: {name} interpreter+native")


def main():
    work = Path(tempfile.mkdtemp(prefix="_http2_hpack_", dir=ROOT / "tests"))
    try:
        check_program(work, "hpack", HPACK_CALLS, HPACK_EXPECTED)
        check_program(work, "frame_conn", FRAME_CONN_CALLS, FRAME_CONN_EXPECTED)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("http2 hpack smoke ok")


if __name__ == "__main__":
    main()
