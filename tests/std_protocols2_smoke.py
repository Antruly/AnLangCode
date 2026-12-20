#!/usr/bin/env python3
"""Verify std.http3 / std.grpc adapter modules on interpreter and native backends."""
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

HTTP3_SRC = r'''(anl 1 (module std_http3_smoke)
  (import "../../lib/std/http3.anl"
    (only hex_encode hex_decode varint_put varint_get varint_size
          frame_header_put frame_parse h3_frame
          qpack_enc_new qpack_enc_free qpack_enc_set_huffman qpack_enc_encode encode_result
          qpack_dec_new qpack_dec_free qpack_dec_decode_section qpack_result qp_ok))
  (import "../../lib/std/io.anl" (only println_i64 println_u64 println_bool))
  (import "../../lib/std/string.anl" (only println_string))

  (fn push_field (params (spans i64) (hb i64) (name string) (value string))
    (ret unit) (effects alloc)
    (let noff (bytes.len hb))
    (let a (bytes.append_str hb name))
    (let voff (bytes.len hb))
    (let b (bytes.append_str hb value))
    (let p1 (vec.push_u32 spans (cast wrap u32 noff)))
    (let p2 (vec.push_u32 spans (cast wrap u32 (str.len name))))
    (let p3 (vec.push_u32 spans (cast wrap u32 voff)))
    (let p4 (vec.push_u32 spans (cast wrap u32 (str.len value))))
    (drop a) (drop b) (drop p1) (drop p2) (drop p3) (drop p4)
    (return (const unit)))

  (fn name_of (params (body string) (spans i64) (i u64)) (ret string) (effects alloc)
    (let b (shl i (const u64 2)))
    (let off (cast wrap u64 (vec.get_u32 spans b (const u32 0))))
    (let len (cast wrap u64 (vec.get_u32 spans (add b (const u64 1)) (const u32 0))))
    (return (str.slice body off len)))

  (fn value_of (params (body string) (spans i64) (i u64)) (ret string) (effects alloc)
    (let b (shl i (const u64 2)))
    (let off (cast wrap u64 (vec.get_u32 spans (add b (const u64 2)) (const u32 0))))
    (let len (cast wrap u64 (vec.get_u32 spans (add b (const u64 3)) (const u32 0))))
    (return (str.slice body off len)))

  (fn main (params) (ret u32) (effects io alloc)
    ; QUIC varint round-trip: 1337 = 0x4539 in two-byte form.
    (let vb (bytes.new (const u64 16)))
    (let vok (call varint_put vb (const u64 1337)))
    (let vs (bytes.take_string vb))
    (bytes.free vb)
    (call println_bool vok)
    (call println_string (call hex_encode vs))
    (call println_u64 (call varint_size (const u64 1337)))
    (let vr (call varint_get vs (const u64 0) (str.len vs)))
    (call println_i64 (get vr status))
    (call println_u64 (get vr value))
    (call println_u64 (get vr pos))
    (drop vr) (drop vs)

    ; HTTP/3 frame header + payload: HEADERS (type 1), length 4, "test".
    (let fb (bytes.new (const u64 32)))
    (let hok (call frame_header_put fb (const u64 1) (const u64 4)))
    (let fa (bytes.append_str fb "test"))
    (let fs (bytes.take_string fb))
    (bytes.free fb)
    (call println_bool hok)
    (call println_string (call hex_encode fs))
    (let fr (call frame_parse fs (const u64 0) (str.len fs)))
    (call println_i64 (get fr status))
    (call println_u64 (get fr ftype))
    (call println_u64 (get fr flen))
    (call println_u64 (get fr payload_off))
    (call println_string (str.slice fs (get fr payload_off) (get fr payload_len)))
    (drop fr) (drop fs)
    (let inc (call frame_parse "abc" (const u64 0) (const u64 3)))
    (call println_i64 (get inc status))
    (drop inc)

    ; QPACK field section encode/decode (RFC 9204 B.1, Huffman disabled).
    (let enc (call qpack_enc_new (const u64 0) (const u64 0)))
    (call qpack_enc_set_huffman enc (const bool false))
    (let fhb (bytes.new (const u64 64)))
    (let sp (vec.new_u32 (const u64 16)))
    (call push_field sp fhb ":path" "/index.html")
    (let body (bytes.take_string fhb))
    (bytes.free fhb)
    (let er (call qpack_enc_encode enc (const u64 0) body sp))
    (call println_bool (get er ok))
    (call println_string (call hex_encode (get er data)))
    (drop er)
    (let dec (call qpack_dec_new (const u64 4096) (const u64 0)))
    (let dsp (vec.new_u32 (const u64 16)))
    (let block (call hex_decode "0000510b2f696e6465782e68746d6c"))
    (let dr (call qpack_dec_decode_section dec (const u64 0) block dsp))
    (call println_bool (eq (get dr status) (call qp_ok)))
    (call println_u64 (get dr hdr_count))
    (call println_string (call name_of (get dr body) dsp (const u64 0)))
    (call println_string (call value_of (get dr body) dsp (const u64 0)))
    (drop dr) (drop block)
    (vec.free_u32 sp)
    (vec.free_u32 dsp)
    (call qpack_enc_free enc)
    (call qpack_dec_free dec)
    (return (const u32 0))))
'''

HTTP3_EXPECTED = (
    "true\n"
    "4539\n"
    "2\n"
    "1\n"
    "1337\n"
    "2\n"
    "true\n"
    "010474657374\n"
    "1\n"
    "1\n"
    "4\n"
    "2\n"
    "test\n"
    "0\n"
    "true\n"
    "0000510b2f696e6465782e68746d6c\n"
    "true\n"
    "1\n"
    ":path\n"
    "/index.html\n"
).encode()

# Minimal FileDescriptorSet generated with protoc for:
#   syntax = "proto3"; package smoke;
#   message Inner { int32 id = 1; string label = 2; }
#   message Msg { int32 a = 1; string name = 2; Inner inner = 3;
#                 sint64 s = 4; repeated int32 nums = 5; }
SMOKE_DESC_HEX = (
    "0aba010a0b736d6f6b652e70726f746f1205736d6f6b65222d0a05496e6e6572120e0a026964"
    "1801200128055202696412140a056c6162656c18022001280952056c6162656c226d0a034d7367"
    "120c0a016118012001280552016112120a046e616d6518022001280952046e616d6512220a0569"
    "6e6e657218032001280b320c2e736d6f6b652e496e6e65725205696e6e6572120c0a0173180420"
    "01281252017312120a046e756d7318052003280552046e756d73620670726f746f33"
)

GRPC_SRC = r'''(anl 1 (module std_grpc_smoke)
  (import "../../lib/std/grpc.anl"
    (only hex_encode hex_decode_or
          grpc_frame_encode grpc_frame_peek grpc_frame_peek_status
          grpc_frame_peek_flag grpc_frame_peek_len
          grpc_frames_new grpc_frames_free grpc_message_frames grpc_frames_end
          grpc_event_count grpc_event_type grpc_event_msg
          grpc_meta_new grpc_meta_add grpc_meta_to_string grpc_meta_free
          grpc_meta_count grpc_meta_get grpc_meta_validate
          grpc_status_resolve grpc_timeout_parse grpc_timeout_format
          grpc_http_status_to_code grpc_message_escape
          grpc_request_headers_validate grpc_req_info
          pb_schema_load_checked pb_schema_free pb_schema_msg_count pb_schema_find_msg
          pb_msg_new pb_msg_free pb_set_i64 pb_set_string pb_set_msg pb_add_i64
          pb_encode pb_decode pb_field_count pb_field_i64 pb_field_string
          pb_submsg grpc_err_truncated))
  (import "../../lib/std/io.anl" (only println_i64 println_u64 println_u32 println_bool))
  (import "../../lib/std/string.anl" (only println_string))

  (fn main (params) (ret u32) (effects io alloc)
    ; gRPC length-prefixed frame encode / peek / incremental decode.
    (let frame (call grpc_frame_encode "hello"))
    (call println_string (call hex_encode frame))
    (let pk (call grpc_frame_peek frame (const u64 0) (str.len frame)))
    (call println_i64 (call grpc_frame_peek_status pk))
    (call println_u32 (call grpc_frame_peek_flag pk))
    (call println_u64 (call grpc_frame_peek_len pk))
    (let shortp (call hex_decode_or "00000000056865" ""))
    (call println_i64 (call grpc_frame_peek_status
      (call grpc_frame_peek shortp (const u64 0) (str.len shortp))))
    (call println_bool (eq (call grpc_frame_peek_status
      (call grpc_frame_peek shortp (const u64 0) (str.len shortp)))
      (call grpc_err_truncated)))
    (let fh (call grpc_frames_new (const u64 1000) (const u32 0) (const u64 1000)))
    (let ret (call grpc_message_frames fh frame (const u64 0) (str.len frame)))
    (call println_i64 ret)
    (call println_u64 (call grpc_event_count fh))
    (call println_u32 (call grpc_event_type fh (const u64 0)))
    (call println_string (call grpc_event_msg fh (const u64 1)))
    (call println_i64 (call grpc_frames_end fh))
    (call grpc_frames_free fh)

    ; Metadata / status / timeout / request headers.
    (let mh (call grpc_meta_new))
    (let ma (call grpc_meta_add mh "x-a" "1"))
    (let mb (call grpc_meta_add mh "x-b" "22"))
    (let meta (call grpc_meta_to_string mh))
    (call println_u64 (call grpc_meta_count meta))
    (call println_string (call grpc_meta_get meta "x-a"))
    (call println_i64 (call grpc_meta_validate meta))
    (call grpc_meta_free mh)
    (let t1 (call grpc_timeout_parse "1S"))
    (call println_bool (get t1 ok))
    (call println_u64 (get t1 ns))
    (call println_string (call grpc_timeout_format (const u64 100000000)))
    (call println_i64 (call grpc_http_status_to_code (const u64 503)))
    (call println_string (call grpc_message_escape "a b%"))
    (let sm (call grpc_meta_new))
    (let sm1 (call grpc_meta_add sm "grpc-status" "7"))
    (let sm2 (call grpc_meta_add sm "grpc-message" "denied"))
    (let smeta (call grpc_meta_to_string sm))
    (call grpc_meta_free sm)
    (drop sm1) (drop sm2)
    (let sr (call grpc_status_resolve (const u64 200) (const bool true) smeta))
    (call println_i64 (get sr code))
    (call println_string (get sr message))
    (let rh (call grpc_meta_new))
    (let rh1 (call grpc_meta_add rh ":method" "POST"))
    (let rh2 (call grpc_meta_add rh ":scheme" "https"))
    (let rh3 (call grpc_meta_add rh ":authority" "example.com"))
    (let rh4 (call grpc_meta_add rh ":path" "/demo.Echo/Hello"))
    (let rh5 (call grpc_meta_add rh "content-type" "application/grpc"))
    (let rh6 (call grpc_meta_add rh "te" "trailers"))
    (let rh7 (call grpc_meta_add rh "grpc-encoding" "gzip"))
    (let rmeta (call grpc_meta_to_string rh))
    (call grpc_meta_free rh)
    (drop rh1) (drop rh2) (drop rh3) (drop rh4) (drop rh5) (drop rh6) (drop rh7)
    (let rq (call grpc_request_headers_validate rmeta))
    (call println_i64 (get rq code))
    (call println_u32 (get rq encoding))

    ; Protobuf small nested message encode/decode via an embedded descriptor.
    (let desc (call hex_decode_or "{{DESC_HEX}}" ""))
    (let sch (call pb_schema_load_checked desc))
    (call println_i64 (get sch code))
    (let schema (get sch handle))
    (call println_u64 (call pb_schema_msg_count schema))
    (let mid (call pb_schema_find_msg schema "smoke.Msg"))
    (let iid (call pb_schema_find_msg schema "smoke.Inner"))
    (call println_u64 mid)
    (call println_u64 iid)
    (let h (call pb_msg_new schema mid))
    (call println_bool (call pb_set_i64 h (const u32 1) (const i64 150)))
    (call println_bool (call pb_set_string h (const u32 2) "hi"))
    (let ih (call pb_msg_new schema iid))
    (let i1 (call pb_set_i64 ih (const u32 1) (const i64 7)))
    (let i2 (call pb_set_string ih (const u32 2) "in"))
    (drop i1) (drop i2)
    (call println_bool (call pb_set_msg h (const u32 3) ih))
    (call println_bool (call pb_set_i64 h (const u32 4) (const i64 -3)))
    (call println_bool (call pb_add_i64 h (const u32 5) (const i64 1)))
    (call println_bool (call pb_add_i64 h (const u32 5) (const i64 2)))
    (let enc (call pb_encode h))
    (call println_string (call hex_encode enc))
    (let dr (call pb_decode h enc))
    (call println_i64 (get dr code))
    (call println_u64 (get dr field_count))
    (call println_i64 (call pb_field_i64 h (const u64 0)))
    (call println_string (call pb_field_string h (const u64 1)))
    (call println_string (call hex_encode (call pb_field_string h (const u64 2))))
    (call println_bool (ne (call pb_submsg h (const u64 2)) (const i64 0)))
    (call pb_msg_free h)
    (call pb_schema_free schema)
    (return (const u32 0))))
'''.replace("{{DESC_HEX}}", SMOKE_DESC_HEX)

GRPC_EXPECTED = (
    "000000000568656c6c6f\n"
    "0\n"
    "0\n"
    "5\n"
    "7\n"
    "true\n"
    "0\n"
    "2\n"
    "1\n"
    "hello\n"
    "0\n"
    "2\n"
    "1\n"
    "0\n"
    "true\n"
    "1000000000\n"
    "100m\n"
    "14\n"
    "a b%25\n"
    "7\n"
    "denied\n"
    "0\n"
    "1\n"
    "0\n"
    "2\n"
    "1\n"
    "0\n"
    "true\n"
    "true\n"
    "true\n"
    "true\n"
    "true\n"
    "true\n"
    "089601120268691a0608071202696e20052a020102\n"
    "0\n"
    "6\n"
    "150\n"
    "hi\n"
    "08071202696e\n"
    "true\n"
).encode()

INCLUDE_SRC = r'''(anl 1 (module include_http3_grpc_smoke)
  (import "http3.anl" (only varint_size hex_encode huffman_encode))
  (import "grpc.anl" (only grpc_frame_encode grpc_timeout_format))
  (import "io.anl" (only println_u64))
  (import "string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_u64 (call varint_size (const u64 1337)))
    (call println_string (call grpc_timeout_format (const u64 0)))
    (call println_string (call hex_encode (call grpc_frame_encode "")))
    (let hx (call huffman_encode "abc" (const u64 0) (const u64 3)))
    (call println_string (call hex_encode hx))
    (return (const u32 0))))
'''

INCLUDE_EXPECTED = b"2\n0n\n0000000000\n1c64\n"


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
    tmp = Path(tempfile.mkdtemp(prefix="anlproto2-"))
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
    work = Path(tempfile.mkdtemp(prefix="_smoke2_", dir=ROOT / "tests"))
    try:
        h3 = work / "http3_smoke.anl"
        h3.write_text(HTTP3_SRC)
        check_program(h3, HTTP3_EXPECTED)

        gr = work / "grpc_smoke.anl"
        gr.write_text(GRPC_SRC)
        check_program(gr, GRPC_EXPECTED)

        inc_tmp = Path(tempfile.mkdtemp(prefix="anlhttp3grpc-inc-"))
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

    print("std protocols 2 smoke ok")


if __name__ == "__main__":
    main()
