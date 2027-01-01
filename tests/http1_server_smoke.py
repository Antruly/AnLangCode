#!/usr/bin/env python3
"""Dual-backend smoke test for std.http1_server.

Covers:
- pure request-head parsing on top of std.http1 (request line/headers, Host,
  Content-Length/chunked framing, Expect, versions, limits and smuggling
  rejection);
- response serialization (framing headers, HEAD/204, header-injection
  rejection, redirect validation);
- route matching (:params, trailing * wildcard), safe static path resolution
  and static reads;
- live loopback std.http1_server sessions on the interpreter and native
  backends with an AnLang std.http1_client loopback client (GET/POST,
  keep-alive reuse, redirect, static files, HEAD, 204);
- raw-socket HTTP/1.1 checks for split chunked request bodies and trailers,
  pipelining, 100-continue, HEAD/method/404/close routes, traversal defenses,
  malformed/smuggling requests, header/body size bounds, timeouts and the
  std.net anio provider.

Prints `http1 server smoke ok` on success.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anlhttp1srv-"))
SERVER_SRC = TMP / "http1_server_app.anl"
SERVER_EXE = TMP / "http1_server_app_bin"
CLIENT_SRC = TMP / "http1_server_client.anl"


def fail(label, *details):
    print(label)
    for d in details:
        if isinstance(d, bytes):
            d = d.decode("utf-8", "replace")
        print(d)
    sys.exit(1)


def asan_env(extra=None):
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    if extra:
        env.update(extra)
    return env


def clean_env(extra=None):
    env = dict(os.environ)
    for key in ("ANLANG_ASYNC_BACKEND", "ANLANG_NET_BACKEND",
                "ANLANG_BACKENDS_FILE", "LD_PRELOAD", "ASAN_OPTIONS"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def normalize(out, expected):
    if out == expected + b"0\n":
        return expected
    if out == expected:
        return expected
    return out


def run_pair(label, source, expected_lines):
    src = TMP / (label + ".anl")
    src.write_text(source)
    expected = ("\n".join(expected_lines) + "\n").encode()
    exe = TMP / (label + "_bin")

    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=90)
    outi = normalize(ri.stdout, expected)
    if ri.returncode != 0 or outi != expected:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}", f"stdout={ri.stdout!r}",
             f"expected={expected!r}", ri.stderr)

    rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, timeout=180)
    if rb.returncode != 0:
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=asan_env(), timeout=90)
    outn = normalize(rn.stdout, expected)
    check_sanitizer(label, rn.stderr)
    if rn.returncode != 0 or outn != expected:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode}", f"stdout={rn.stdout!r}",
             f"expected={expected!r}", rn.stderr)


# ---------------------------------------------------------------------------
# Pure components program (interpreter + native)
# ---------------------------------------------------------------------------
PURE_SRC = r'''(anl 1 (module http1_server_pure_smoke)
  (import "ROOT/lib/std/http1_server.anl"
    (only request response response_build route_match path_result file_result
          err_ok err_invalid_arg err_protocol err_timeout err_too_large
          err_too_many_headers err_bad_chunk err_smuggling err_host
          err_expectation err_version err_invalid_handle err_route err_response
          err_eof err_header_too_large err_not_found
          error_message error_status status_reason
          default_timeout_ms default_max_body default_max_headers
          default_max_header_bytes default_backlog max_config_timeout_ms
          max_config_body max_config_headers max_config_header_bytes
          parse_request_head build_response build_response_for response_make
          response_text response_json response_redirect response_header
          response_wire
          header_add header_set header_remove header_get header_get_all
          header_count header_name_at header_value_at header_has
          header_has_token header_count_named header_name_valid
          header_value_valid header_blob_valid
          route_match route_param static_resolve static_read
          session_valid session_new_with session_free session_read_request
          session_closed server_valid server_port server_free server_new
          server_bind_with server_accept server_run_demo))
  (import "ROOT/lib/std/testing.anl"
    (only assert assert_eq_u64 assert_eq_i64 assert_eq_bool assert_eq_string
          assert_true assert_false))
  (import "ROOT/lib/std/io.anl" (only println_i64 println_u64 println_bool))
  (import "ROOT/lib/std/string.anl" (only println_string contains))

  (fn check_parse (params) (ret unit) (effects io alloc abort)
    (let r (call parse_request_head
      "GET /a?x=1 HTTP/1.1\r\nHost: ex\r\nConnection: keep-alive\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get r state) (const i64 1))
    (call assert_true (get r ok))
    (call assert_eq_string (get r method) "GET")
    (call assert_eq_string (get r target) "/a?x=1")
    (call assert_eq_string (get r path) "/a")
    (call assert_eq_string (get r query) "x=1")
    (call assert_eq_u64 (get r minor) (const u64 1))
    (call assert_true (get r keep_alive))
    (call assert_eq_u64 (get r body_kind) (const u64 0))
    (call assert_eq_u64 (get r header_count) (const u64 2))
    (call assert_eq_string (call header_get (get r headers) "host") "ex")
    (drop r)
    (let post (call parse_request_head
      "POST /e HTTP/1.1\r\nHost: ex\r\nContent-Length: 3\r\n\r\nabc"
      (const u64 10) (const u64 4096)))
    (call assert_eq_u64 (get post body_kind) (const u64 1))
    (call assert_eq_u64 (get post content_length) (const u64 3))
    (call assert_eq_u64 (get post head_len) (const u64 49))
    (drop post)
    (let chunked (call parse_request_head
      "POST /e HTTP/1.1\r\nHost: ex\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_u64 (get chunked body_kind) (const u64 2))
    (call assert_true (get chunked keep_alive))
    (drop chunked)
    (let partial (call parse_request_head
      "GET / HTTP/1.1\r\nHost: ex\r\n" (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get partial state) (const i64 0))
    (drop partial)
    (let clte (call parse_request_head
      "GET / HTTP/1.1\r\nHost: ex\r\nContent-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get clte error) (call err_smuggling))
    (drop clte)
    (let cldup (call parse_request_head
      "GET / HTTP/1.1\r\nHost: ex\r\nContent-Length: 2\r\nContent-Length: 3\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get cldup error) (call err_smuggling))
    (drop cldup)
    (let clbad (call parse_request_head
      "GET / HTTP/1.1\r\nHost: ex\r\nContent-Length: abc\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get clbad error) (call err_smuggling))
    (drop clbad)
    (let tebad (call parse_request_head
      "POST / HTTP/1.1\r\nHost: ex\r\nTransfer-Encoding: gzip\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get tebad error) (call err_smuggling))
    (drop tebad)
    (let te10 (call parse_request_head
      "POST / HTTP/1.0\r\nHost: ex\r\nTransfer-Encoding: chunked\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get te10 error) (call err_smuggling))
    (drop te10)
    (let nohost (call parse_request_head
      "GET / HTTP/1.1\r\n\r\n" (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get nohost error) (call err_host))
    (drop nohost)
    (let duphost (call parse_request_head
      "GET / HTTP/1.1\r\nHost: a\r\nHost: b\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get duphost error) (call err_host))
    (drop duphost)
    (let mismatch (call parse_request_head
      "GET http://a.example/x HTTP/1.1\r\nHost: b.example\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get mismatch error) (call err_host))
    (drop mismatch)
    (let abssh (call parse_request_head
      "GET http://ex:8080/p?q=1 HTTP/1.1\r\nHost: ex:8080\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get abssh error) (call err_ok))
    (call assert_eq_string (get abssh path) "/p")
    (call assert_eq_string (get abssh query) "q=1")
    (drop abssh)
    (let ver (call parse_request_head
      "GET / HTTP/2.0\r\nHost: ex\r\n\r\n" (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get ver error) (call err_version))
    (drop ver)
    (let fold (call parse_request_head
      "GET / HTTP/1.1\r\nHost: ex\r\nX: a\r\n b\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get fold error) (call err_protocol))
    (drop fold)
    (let lf (call parse_request_head
      "GET / HTTP/1.1\nHost: ex\r\n\r\n" (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get lf error) (call err_protocol))
    (drop lf)
    (let many (call parse_request_head
      "GET / HTTP/1.1\r\nHost: ex\r\nA: 1\r\nB: 2\r\n\r\n"
      (const u64 2) (const u64 4096)))
    (call assert_eq_i64 (get many error) (call err_too_many_headers))
    (drop many)
    (let big (call parse_request_head
      "GET / HTTP/1.1\r\nHost: ex\r\nX: y\r\n\r\n"
      (const u64 10) (const u64 20)))
    (call assert_eq_i64 (get big error) (call err_header_too_large))
    (drop big)
    (let expc (call parse_request_head
      "POST / HTTP/1.1\r\nHost: ex\r\nExpect: 100-continue\r\nContent-Length: 1\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_true (get expc expect_present))
    (call assert_true (get expc expect_continue))
    (drop expc)
    (let badexp (call parse_request_head
      "POST / HTTP/1.1\r\nHost: ex\r\nExpect: nope\r\nContent-Length: 1\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_eq_i64 (get badexp error) (call err_expectation))
    (drop badexp)
    (let h10 (call parse_request_head
      "GET / HTTP/1.0\r\nConnection: keep-alive\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_true (get h10 keep_alive))
    (drop h10)
    (let h10c (call parse_request_head
      "GET / HTTP/1.0\r\n\r\n" (const u64 10) (const u64 4096)))
    (call assert_false (get h10c keep_alive))
    (drop h10c)
    (let closeq (call parse_request_head
      "GET / HTTP/1.1\r\nHost: ex\r\nConnection: close\r\n\r\n"
      (const u64 10) (const u64 4096)))
    (call assert_false (get closeq keep_alive))
    (drop closeq)
    (println "pure-parse")
    (return (const unit)))

  (fn check_headers (params) (ret unit) (effects io alloc abort)
    (call assert_true (call header_name_valid "Content-Type"))
    (call assert_false (call header_name_valid "Bad Header"))
    (call assert_false (call header_name_valid ""))
    (call assert_true (call header_value_valid "text/plain"))
    (call assert_false (call header_value_valid "bad\r\nvalue"))
    (call assert_false (call header_value_valid "bad\u{0000}value"))
    (let h0 "")
    (let h1 (call header_add h0 "X-Test" "  a  "))
    (let h2 (call header_add h1 "x-test" "b"))
    (let h3 (call header_add h2 "Content-Type" "text/plain"))
    (call assert_eq_u64 (call header_count h3) (const u64 3))
    (call assert_eq_string (call header_name_at h3 (const u64 0)) "X-Test")
    (call assert_eq_string (call header_value_at h3 (const u64 0)) "a")
    (call assert_eq_string (call header_get h3 "X-TEST") "a")
    (call assert_eq_u64 (call header_count_named h3 "x-test") (const u64 2))
    (call assert_eq_string (call header_get_all h3 "x-test" ",") "a,b")
    (call assert_true (call header_has h3 "CONTENT-TYPE"))
    (call assert_true (call header_has_token
      (call header_add "" "Connection" "keep-alive, Upgrade")
      "connection" "upgrade"))
    (call assert_true (call header_blob_valid h3))
    (let h4 (call header_add h3 "X-Bad" "a\r\nInjected: yes"))
    (call assert_eq_u64 (call header_count h4) (const u64 3))
    (let h5 (call header_set h3 "X-Test" "z"))
    (call assert_eq_u64 (call header_count h5) (const u64 2))
    (call assert_eq_string (call header_get h5 "x-test") "z")
    (let h6 (call header_remove h5 "x-TEST"))
    (call assert_eq_u64 (call header_count h6) (const u64 1))
    (call assert_eq_string (call header_get h6 "Content-Type") "text/plain")
    (call assert_false (call header_blob_valid "bad"))
    (println "pure-headers")
    (return (const unit)))

  (fn check_response (params) (ret unit) (effects io alloc abort)
    (let h0 (call header_add "" "Content-Length" "999"))
    (let h1 (call header_add h0 "Transfer-Encoding" "chunked"))
    (let h2 (call header_add h1 "Connection" "close"))
    (let h3 (call header_add h2 "X-Ok" "yes"))
    (let b (call build_response_for "GET" (const u64 200) "" h3 "hello" (const bool true)))
    (call assert_true (get b ok))
    (let w (get b wire))
    (call assert_eq_string (str.slice w (const u64 0) (const u64 15)) "HTTP/1.1 200 OK")
    (call assert_true (call contains w "X-Ok: yes"))
    (call assert_true (call contains w "Content-Length: 5"))
    (call assert_true (call contains w "Connection: keep-alive"))
    (call assert_true (not (call contains w "999")))
    (call assert_true (not (call contains w "chunked")))
    (call assert_false (get b close))
    (call assert_eq_u64 (get b body_len) (const u64 5))
    (drop b)
    (let hbad (call build_response (const u64 200) "OK\r\nX: y" "" "x" (const bool true)))
    (call assert_false (get hbad ok))
    (call assert_eq_i64 (get hbad error) (call err_response))
    (drop hbad)
    (let sbad (call build_response (const u64 99) "x" "" "" (const bool true)))
    (call assert_false (get sbad ok))
    (call assert_eq_i64 (get sbad error) (call err_response))
    (drop sbad)
    (let blob (call build_response (const u64 200) "OK" "not-a-blob" "x" (const bool true)))
    (call assert_false (get blob ok))
    (call assert_eq_i64 (get blob error) (call err_response))
    (drop blob)
    (let rh (call response_text (const u64 200) "text/plain" "hi"))
    (let rb (call build_response_for "HEAD" (get rh status) (get rh reason) (get rh headers) (get rh body) (const bool true)))
    (call assert_true (get rb ok))
    (call assert_true (call contains (get rb wire) "Content-Length: 2"))
    (call assert_true (not (call contains (get rb wire) "\r\n\r\nhi")))
    (drop rb)
    (drop rh)
    (let r204 (call response_make (const u64 204) "No Content" "" "" (const bool false)))
    (let b204 (call build_response_for "GET" (get r204 status) (get r204 reason) (get r204 headers) (get r204 body) (const bool true)))
    (call assert_true (get b204 ok))
    (call assert_true (not (call contains (get b204 wire) "Content-Length")))
    (call assert_true (call contains (get b204 wire) "Connection: keep-alive"))
    (drop b204)
    (drop r204)
    (let red (call response_redirect "/ok"))
    (call assert_eq_u64 (get red status) (const u64 302))
    (call assert_eq_string (call header_get (get red headers) "location") "/ok")
    (drop red)
    (let badred (call response_redirect "/ok\r\nX: y"))
    (call assert_eq_u64 (get badred status) (const u64 500))
    (call assert_false (call header_has (get badred headers) "Location"))
    (drop badred)
    (let r0 (call response_json (const u64 200) "{\"a\":1}"))
    (let r1 (call response_header r0 "X-Extra" "v"))
    (call assert_eq_string (call header_get (get r1 headers) "x-extra") "v")
    (let r2 (call response_header r1 "X-Bad" "a\r\nb"))
    (call assert_eq_string (call header_get (get r2 headers) "x-extra") "v")
    (call assert_false (call header_has (get r2 headers) "X-Bad"))
    (let rw (call response_wire "GET" r2 (const bool false)))
    (call assert_true (get rw ok))
    (call assert_true (get rw close))
    (drop rw)
    (println "pure-response")
    (return (const unit)))

  (fn check_routes (params) (ret unit) (effects io alloc abort)
    (let r0 (call route_match "/users/:id/files/*" "/users/42/files/a/b.txt"))
    (call assert_true (get r0 matched))
    (call assert_eq_i64 (get r0 error) (call err_ok))
    (call assert_eq_string (call route_param (get r0 params) "id") "42")
    (call assert_eq_string (call route_param (get r0 params) "*") "a/b.txt")
    (call assert_eq_string (call route_param (get r0 params) "missing") "")
    (drop r0)
    (let r1 (call route_match "/items/:item" "/items/abc"))
    (call assert_true (get r1 matched))
    (call assert_eq_string (call route_param (get r1 params) "item") "abc")
    (drop r1)
    (let r2 (call route_match "/items/:item" "/items"))
    (call assert_false (get r2 matched))
    (drop r2)
    (let r3 (call route_match "/a/*/b" "/a/x/b"))
    (call assert_false (get r3 matched))
    (call assert_eq_i64 (get r3 error) (call err_route))
    (drop r3)
    (let r4 (call route_match "/a" "/b"))
    (call assert_false (get r4 matched))
    (call assert_eq_i64 (get r4 error) (call err_ok))
    (drop r4)
    (let r5 (call route_match "/" "/"))
    (call assert_true (get r5 matched))
    (drop r5)
    (let r6 (call route_match "/a" "a"))
    (call assert_false (get r6 matched))
    (call assert_eq_i64 (get r6 error) (call err_route))
    (drop r6)
    (let r7 (call route_match "bad" "/a"))
    (call assert_false (get r7 matched))
    (call assert_eq_i64 (get r7 error) (call err_route))
    (drop r7)
    (println "pure-routes")
    (return (const unit)))

  (fn check_static (params) (ret unit) (effects io alloc abort)
    (let sp (call static_resolve "STATIC_ROOT" "hello.txt"))
    (call assert_true (get sp ok))
    (call assert_true (call contains (get sp path) "hello.txt"))
    (drop sp)
    (let sp1 (call static_resolve "STATIC_ROOT" "../secret.txt"))
    (call assert_false (get sp1 ok))
    (call assert_eq_i64 (get sp1 error) (call err_route))
    (drop sp1)
    (let sp2 (call static_resolve "STATIC_ROOT" "%2e%2e/secret.txt"))
    (call assert_false (get sp2 ok))
    (call assert_eq_i64 (get sp2 error) (call err_route))
    (drop sp2)
    (let sp3 (call static_resolve "STATIC_ROOT" "sub/../hello.txt"))
    (call assert_false (get sp3 ok))
    (drop sp3)
    (let sp4 (call static_resolve "STATIC_ROOT" "a%2fb.txt"))
    (call assert_false (get sp4 ok))
    (drop sp4)
    (let sp5 (call static_resolve "STATIC_ROOT" "%00.txt"))
    (call assert_false (get sp5 ok))
    (drop sp5)
    (let sp6 (call static_resolve "STATIC_ROOT" "%zz.txt"))
    (call assert_false (get sp6 ok))
    (drop sp6)
    (let sp7 (call static_resolve "STATIC_ROOT" ""))
    (call assert_false (get sp7 ok))
    (drop sp7)
    (let fr (call static_read "STATIC_ROOT" "hello.txt" (const u64 1024)))
    (call assert_true (get fr ok))
    (call assert_eq_string (get fr body) "static hello")
    (call assert_eq_string (get fr content_type) "text/plain; charset=utf-8")
    (drop fr)
    (let fr2 (call static_read "STATIC_ROOT" "missing.txt" (const u64 1024)))
    (call assert_false (get fr2 ok))
    (call assert_eq_i64 (get fr2 error) (call err_not_found))
    (drop fr2)
    (let fr3 (call static_read "STATIC_ROOT" "hello.txt" (const u64 4)))
    (call assert_false (get fr3 ok))
    (call assert_eq_i64 (get fr3 error) (call err_too_large))
    (drop fr3)
    (let fr4 (call static_read "STATIC_ROOT" "../secret.txt" (const u64 1024)))
    (call assert_false (get fr4 ok))
    (call assert_eq_i64 (get fr4 error) (call err_route))
    (drop fr4)
    (println "pure-static")
    (return (const unit)))

  (fn check_config (params) (ret unit) (effects io alloc abort)
    (call assert_eq_i64 (call default_timeout_ms) (const i64 5000))
    (call assert_eq_u64 (call default_max_body) (const u64 1048576))
    (call assert_eq_u64 (call default_max_headers) (const u64 100))
    (call assert_eq_u64 (call default_max_header_bytes) (const u64 65536))
    (call assert_eq_u64 (cast wrap u64 (call default_backlog)) (const u64 128))
    (call assert_eq_i64 (call max_config_timeout_ms) (const i64 600000))
    (call assert_eq_u64 (call max_config_body) (const u64 67108864))
    (call assert_eq_u64 (call max_config_headers) (const u64 1000))
    (call assert_eq_u64 (call max_config_header_bytes) (const u64 1048576))
    (call assert_eq_u64 (call error_status (call err_timeout)) (const u64 408))
    (call assert_eq_u64 (call error_status (call err_too_large)) (const u64 413))
    (call assert_eq_u64 (call error_status (call err_too_many_headers)) (const u64 431))
    (call assert_eq_u64 (call error_status (call err_header_too_large)) (const u64 431))
    (call assert_eq_u64 (call error_status (call err_expectation)) (const u64 417))
    (call assert_eq_u64 (call error_status (call err_version)) (const u64 505))
    (call assert_eq_string (call status_reason (const u64 404)) "Not Found")
    (call assert_eq_string (call error_message (call err_smuggling)) "err_smuggling")
    (call assert_eq_string (call error_message (call err_route)) "err_route")
    (call assert_eq_string (call error_message (call err_eof)) "err_eof")
    (call assert_false (call session_valid (const i64 0)))
    (call assert_eq_i64 (call server_port (const i64 0)) (const i64 -1))
    (let badreq (call session_read_request (const i64 0)))
    (call assert_eq_i64 (get badreq error) (call err_invalid_handle))
    (drop badreq)
    (call session_free (const i64 0))
    (call server_free (const i64 0))
    (call assert_eq_i64 (call session_new_with (const i64 0)
      (const i64 1000) (const u64 1024) (const u64 10) (const u64 256)) (const i64 0))
    (call assert_eq_i64 (call server_bind_with "127.0.0.1" (const u32 0)
      (const u32 8) (const i64 0) (const u64 1024) (const u64 10)
      (const u64 256)) (const i64 0))
    (call assert_eq_i64 (call server_new_with_bad)
      (const i64 0))
    (let srv (call server_bind_with "127.0.0.1" (const u32 0)
      (const u32 8) (const i64 1000) (const u64 1024) (const u64 10)
      (const u64 256)))
    (call assert_true (gt srv (const i64 0)))
    (call assert_true (call server_valid srv))
    (call assert_true (gt (call server_port srv) (const i64 0)))
    (let sr (call server_run_demo srv "" (const u64 0)))
    (call assert_false (get sr ok))
    (call assert_eq_i64 (get sr error) (call err_invalid_arg))
    (drop sr)
    (call server_free srv)
    (call server_free srv)
    (println "pure-config")
    (return (const unit)))

  (fn server_new_with_bad (params) (ret i64) (effects io alloc)
    (return (call server_bind_with "127.0.0.1" (const u32 0)
      (const u32 8) (const i64 1000) (const u64 1024) (const u64 10)
      (const u64 16))))

  (fn main (params) (ret u32) (effects io alloc abort)
    (call check_parse)
    (call check_headers)
    (call check_response)
    (call check_routes)
    (call check_static)
    (call check_config)
    (println "pure ok")
    (return (const u32 0))))
'''

PURE_EXPECTED = [
    "pure-parse",
    "pure-headers",
    "pure-response",
    "pure-routes",
    "pure-static",
    "pure-config",
    "pure ok",
]

# ---------------------------------------------------------------------------
# Live server program + AnLang std.http1_client loopback program
# ---------------------------------------------------------------------------
SERVER_TEMPLATE = r'''(anl 1 (module http1_server_live_app)
  (import "ROOT/lib/std/http1_server.anl"
    (only server_bind_with server_run_demo server_free))
  (import "ROOT/lib/std/args.anl" (only (count acount) (get aget)))
  (import "ROOT/lib/std/string.anl"
    (only println_string parse_u64_or parse_i64_or))
  (import "ROOT/lib/std/io.anl" (only println_u64))
  (fn main (params) (ret u32) (effects io alloc)
    (if (lt (call acount) (const u64 7))
      (do (call println_string "USAGE") (return (const u32 2)))
      (do))
    (let port (cast wrap u32 (call parse_u64_or (call aget (const u64 0)) (const u64 0))))
    (let maxreq (call parse_u64_or (call aget (const u64 1)) (const u64 1)))
    (let timeout (call parse_i64_or (call aget (const u64 2)) (const i64 5000)))
    (let maxbody (call parse_u64_or (call aget (const u64 3)) (const u64 1048576)))
    (let maxheaders (call parse_u64_or (call aget (const u64 4)) (const u64 100)))
    (let maxhb (call parse_u64_or (call aget (const u64 5)) (const u64 65536)))
    (let root (call aget (const u64 6)))
    (let h (call server_bind_with "127.0.0.1" port (const u32 16)
      timeout maxbody maxheaders maxhb))
    (if (le h (const i64 0))
      (do (call println_string "BIND_FAIL") (return (const u32 1)))
      (do))
    (let r (call server_run_demo h root maxreq))
    (call server_free h)
    (call println_u64 (get r requests))
    (if (get r ok) (do (return (const u32 0))) (do))
    (return (const u32 1))))
'''

CLIENT_TEMPLATE = r'''(anl 1 (module http1_server_client_loopback)
  (import "ROOT/lib/std/http1_client.anl"
    (only client_new_with client_free client_get client_post client_request
          client_send make_request header_add header_get err_ok))
  (import "ROOT/lib/std/testing.anl"
    (only assert assert_eq_u64 assert_eq_i64 assert_eq_string assert_true
          assert_false))
  (import "ROOT/lib/std/io.anl" (only println_u64))
  (import "ROOT/lib/std/string.anl" (only println_string contains))

  (fn main (params) (ret u32) (effects io alloc abort)
    (let c (call client_new_with (const i64 30000) (const u64 1048576)
      (const u64 100) (const u64 5)))
    (call assert_true (gt c (const i64 0)))
    (let r1 (call client_get c "http://127.0.0.1:PORT/hello"))
    (call assert_eq_i64 (get r1 error) (call err_ok))
    (call assert_eq_u64 (get r1 status) (const u64 200))
    (call assert_eq_string (get r1 body) "hello")
    (call assert_false (get r1 reused))
    (drop r1)
    (let r2 (call client_get c "http://127.0.0.1:PORT/json?q=1"))
    (call assert_eq_u64 (get r2 status) (const u64 200))
    (call assert_true (call contains (get r2 body) "\"query\":\"q=1\""))
    (call assert_true (call contains (get r2 body) "\"method\":\"GET\""))
    (call assert_true (get r2 reused))
    (drop r2)
    (let r3 (call client_post c "http://127.0.0.1:PORT/echo" "abc"))
    (call assert_eq_u64 (get r3 status) (const u64 200))
    (call assert_true (call contains (get r3 body) "\"body\":\"abc\""))
    (call assert_true (call contains (get r3 body) "\"method\":\"POST\""))
    (call assert_true (get r3 reused))
    (drop r3)
    (let r4 (call client_get c "http://127.0.0.1:PORT/redirect"))
    (call assert_eq_i64 (get r4 error) (call err_ok))
    (call assert_eq_u64 (get r4 status) (const u64 200))
    (call assert_eq_u64 (get r4 redirects) (const u64 1))
    (call assert_eq_string (get r4 body) "hello")
    (drop r4)
    (let r5 (call client_get c "http://127.0.0.1:PORT/static/hello.txt"))
    (call assert_eq_u64 (get r5 status) (const u64 200))
    (call assert_eq_string (get r5 body) "static hello")
    (call assert_eq_string (call header_get (get r5 headers) "content-type")
      "text/plain; charset=utf-8")
    (call assert_true (get r5 reused))
    (drop r5)
    (let r6 (call client_get c "http://127.0.0.1:PORT/static/sub/data.json"))
    (call assert_eq_u64 (get r6 status) (const u64 200))
    (call assert_eq_string (get r6 body) "{\"ok\":true}")
    (call assert_eq_string (call header_get (get r6 headers) "content-type")
      "application/json")
    (call assert_true (get r6 reused))
    (drop r6)
    (let r7 (call client_request c "HEAD"
      "http://127.0.0.1:PORT/hello" "" ""))
    (call assert_eq_u64 (get r7 status) (const u64 200))
    (call assert_eq_string (get r7 body) "")
    (call assert_eq_string (call header_get (get r7 headers) "content-length") "5")
    (call assert_true (get r7 reused))
    (drop r7)
    (let r8 (call client_get c "http://127.0.0.1:PORT/empty"))
    (call assert_eq_u64 (get r8 status) (const u64 204))
    (call assert_eq_string (get r8 body) "")
    (call assert_true (get r8 reused))
    (drop r8)
    (let hreq (call make_request "GET"
      "http://127.0.0.1:PORT/header"
      (call header_add "" "X-Test" "client-hd") ""))
    (let r9 (call client_send c hreq))
    (call assert_eq_u64 (get r9 status) (const u64 200))
    (call assert_eq_string (get r9 body) "client-hd")
    (drop r9)
    (call client_free c)
    (call println_string "client-loopback")
    (call println_string "client ok")
    (return (const u32 0))))
'''


class RawResponse:
    def __init__(self, status, headers, body, raw_head):
        self.status = status
        self.headers = headers
        self.body = body
        self.raw_head = raw_head

    def header(self, name):
        lname = name.lower()
        for k, v in self.headers:
            if k.lower() == lname:
                return v
        return ""


class RawClient:
    def __init__(self, port, timeout=15.0):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b""

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def send(self, data):
        self.sock.sendall(data)

    def _fill(self):
        data = self.sock.recv(65536)
        if not data:
            raise EOFError("connection closed")
        self.buf += data

    def _read_until(self, marker):
        while marker not in self.buf:
            self._fill()
        idx = self.buf.index(marker)
        out = self.buf[:idx + len(marker)]
        self.buf = self.buf[idx + len(marker):]
        return out

    def _read_exact(self, n):
        while len(self.buf) < n:
            self._fill()
        out = self.buf[:n]
        self.buf = self.buf[n:]
        return out

    def read_response(self, method="GET"):
        head = self._read_until(b"\r\n\r\n")
        text = head[:-4].decode("latin-1")
        lines = text.split("\r\n")
        parts = lines[0].split(" ", 2)
        if len(parts) < 2:
            raise AssertionError(f"bad status line: {lines[0]!r}")
        status = int(parts[1])
        headers = []
        for line in lines[1:]:
            if ":" not in line:
                raise AssertionError(f"bad header line: {line!r}")
            k, v = line.split(":", 1)
            headers.append((k.strip(), v.strip()))
        no_body = status < 200 or status in (204, 304) or method == "HEAD"
        body = b""
        if not no_body:
            cl = None
            for k, v in headers:
                if k.lower() == "content-length":
                    cl = int(v)
            if cl is not None and cl > 0:
                body = self._read_exact(cl)
        return RawResponse(status, headers, body, head)

    def read_eof(self):
        self.sock.settimeout(15.0)
        while True:
            try:
                data = self.sock.recv(4096)
            except socket.timeout:
                return False
            if not data:
                return True
            self.buf += data


class LiveServer:
    def __init__(self, backend, port, max_req, timeout=3000, max_body=4096,
                 max_headers=50, max_header_bytes=2048, root="",
                 env_extra=None):
        self.backend = backend
        self.max_req = max_req
        args = [str(port), str(max_req), str(timeout), str(max_body),
                str(max_headers), str(max_header_bytes), root]
        if backend == "interpreter":
            cmd = [str(ANLANG), "run", str(SERVER_SRC), "--"] + args
        else:
            cmd = [str(SERVER_EXE)] + args
        env = asan_env(env_extra) if backend == "native" else clean_env(env_extra)
        self.proc = subprocess.Popen(cmd, cwd=str(ROOT),
                                     stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=env)
        self.port = port
        # Interpreter startup parses the embedded server source; under a
        # loaded shared runner this can take well over the old 30s window.
        deadline = time.time() + 120.0
        while time.time() < deadline:
            if self.proc.poll() is not None:
                out, err = self.proc.communicate()
                fail(f"server {backend} exited before listening",
                     f"rc={self.proc.returncode}", out, err)
            try:
                probe = socket.create_connection(("127.0.0.1", port), timeout=0.2)
                probe.close()
                return
            except OSError:
                time.sleep(0.02)
        self.stop()
        fail(f"server {backend} did not listen on port {port}")

    def wait(self, label):
        try:
            out, err = self.proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            self.stop()
            fail(f"{label}: server did not exit after max_requests")
        if self.backend == "native":
            check_sanitizer(label, err)
        if self.proc.returncode != 0:
            fail(f"{label}: server exit status {self.proc.returncode}", out, err)
        expected = f"{self.max_req}\n".encode()
        if out not in (expected, expected + b"0\n"):
            fail(f"{label}: server request count mismatch",
                 f"stdout={out!r}", f"expected={expected!r}", err)

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2)


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def prepare_static():
    root = TMP / "static_root"
    root.mkdir()
    (root / "hello.txt").write_text("static hello")
    (root / "sub").mkdir()
    (root / "sub" / "data.json").write_text('{"ok":true}')
    (TMP / "secret.txt").write_text("TOP-SECRET-OUTSIDE")
    return root


def run_client_program(port):
    src = TMP / ("client_%d.anl" % port)
    src.write_text(CLIENT_TEMPLATE.replace("ROOT", str(ROOT))
                   .replace("PORT", str(port)))
    r = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=180)
    expected = b"client-loopback\nclient ok\n"
    out = normalize(r.stdout, expected)
    if r.returncode != 0 or out != expected:
        fail("AnLang client loopback failed",
             f"rc={r.returncode}", f"stdout={r.stdout!r}",
             f"expected={expected!r}", r.stderr)


def test_client_loopback(backend, root):
    port = free_port()
    # The loopback client uses a 30s socket timeout and the server a 30s idle
    # timeout so a loaded shared runner does not turn a slow handshake into an
    # aborted client program.
    srv = LiveServer(backend, port, 10, timeout=30000, max_body=4096,
                     max_headers=50, max_header_bytes=2048, root=str(root))
    try:
        run_client_program(port)
        srv.wait(f"{backend} client-loopback")
    finally:
        srv.stop()
    print(f"http1 server client loopback ok ({backend})")


def test_raw_happy(backend, root):
    port = free_port()
    srv = LiveServer(backend, port, 6, timeout=3000, max_body=4096,
                     max_headers=50, max_header_bytes=2048, root=str(root))
    c = None
    try:
        c = RawClient(port)
        # split chunked request body
        c.send(b"POST /echo HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n")
        time.sleep(0.02)
        c.send(b"5\r\nhe")
        time.sleep(0.02)
        c.send(b"llo\r\n0\r\n\r\n")
        r1 = c.read_response()
        if r1.status != 200 or b'"body":"hello"' not in r1.body:
            fail(f"{backend} raw split chunk failed", r1.raw_head, r1.body)
        if r1.header("connection").lower() != "keep-alive":
            fail(f"{backend} raw keep-alive header missing", r1.raw_head)
        # chunk extension/trailer + pipelined GET
        c.send(
            b"POST /echo HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n"
            b"5;ext=1\r\nhello\r\n6\r\n world\r\n0\r\nX-Trail: yes\r\n\r\n"
            b"GET /hello HTTP/1.1\r\nHost: x\r\n\r\n")
        r2 = c.read_response()
        r3 = c.read_response()
        if r2.status != 200 or b'"body":"hello world"' not in r2.body:
            fail(f"{backend} raw chunk trailer failed", r2.raw_head, r2.body)
        if r3.status != 200 or r3.body != b"hello":
            fail(f"{backend} raw pipelined GET failed", r3.raw_head, r3.body)
        # 100-continue
        c.send(b"POST /echo HTTP/1.1\r\nHost: x\r\nExpect: 100-continue\r\n"
               b"Content-Length: 4\r\n\r\n")
        r100 = c.read_response()
        if r100.status != 100:
            fail(f"{backend} 100-continue interim missing", r100.raw_head)
        c.send(b"ping")
        r4 = c.read_response()
        if r4.status != 200 or b'"body":"ping"' not in r4.body:
            fail(f"{backend} 100-continue body failed", r4.raw_head, r4.body)
        # pipelined JSON + hello; final response closes
        c.send(b"GET /json?q=z HTTP/1.1\r\nHost: x\r\n\r\n"
               b"GET /hello HTTP/1.1\r\nHost: x\r\n\r\n")
        r5 = c.read_response()
        r6 = c.read_response()
        if r5.status != 200 or b'"query":"q=z"' not in r5.body:
            fail(f"{backend} pipelined JSON failed", r5.raw_head, r5.body)
        if r6.status != 200 or r6.body != b"hello":
            fail(f"{backend} pipelined final hello failed", r6.raw_head, r6.body)
        if r6.header("connection").lower() != "close":
            fail(f"{backend} final response missing Connection: close", r6.raw_head)
        srv.wait(f"{backend} raw-happy")
    finally:
        if c is not None:
            c.close()
        srv.stop()
    print(f"http1 server chunked/pipelining/100-continue ok ({backend})")


def test_raw_errors(backend, root):
    cases = [
        ("malformed", b"NOT HTTP\r\n\r\n", 400),
        ("bare-lf", b"GET /hello HTTP/1.1\nHost: x\r\n\r\n", 400),
        ("obs-fold", b"GET /hello HTTP/1.1\r\nHost: x\r\nX: a\r\n b\r\n\r\n", 400),
        ("cl-te", b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n"
                  b"Transfer-Encoding: chunked\r\n\r\n", 400),
        ("cl-conflict", b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n"
                        b"Content-Length: 3\r\n\r\n", 400),
        ("dup-host", b"GET /hello HTTP/1.1\r\nHost: x\r\nHost: y\r\n\r\n", 400),
        ("bad-te", b"POST /echo HTTP/1.1\r\nHost: x\r\n"
                   b"Transfer-Encoding: gzip\r\n\r\n", 400),
        ("te-http10", b"POST /echo HTTP/1.0\r\nHost: x\r\n"
                      b"Transfer-Encoding: chunked\r\n\r\n", 400),
        ("bad-chunk", b"POST /echo HTTP/1.1\r\nHost: x\r\n"
                      b"Transfer-Encoding: chunked\r\n\r\nZZ\r\n", 400),
        ("expect", b"POST /echo HTTP/1.1\r\nHost: x\r\nExpect: nope\r\n"
                   b"Content-Length: 1\r\n\r\nx", 417),
        ("version", b"GET /hello HTTP/2.0\r\nHost: x\r\n\r\n", 505),
        ("body-limit", b"POST /echo HTTP/1.1\r\nHost: x\r\n"
                       b"Content-Length: 100\r\n\r\n", 413),
        ("chunk-limit", b"POST /echo HTTP/1.1\r\nHost: x\r\n"
                        b"Transfer-Encoding: chunked\r\n\r\n64\r\n"
                        + b"x" * 100 + b"\r\n0\r\n\r\n", 413),
        ("header-limit", b"GET /hello HTTP/1.1\r\nHost: x\r\nX-Big: "
                         + b"a" * 600 + b"\r\n\r\n", 431),
        ("header-count", b"GET /hello HTTP/1.1\r\nHost: x\r\n"
                         + b"".join(b"A%d: 1\r\n" % i for i in range(9))
                         + b"\r\n", 431),
        ("nul-header", b"GET /hello HTTP/1.1\r\nHost: x\r\nX: a\x00b\r\n\r\n", 400),
    ]
    port = free_port()
    srv = LiveServer(backend, port, len(cases), timeout=1000, max_body=64,
                     max_headers=8, max_header_bytes=512, root=str(root))
    try:
        for label, raw, expected in cases:
            c = RawClient(port)
            try:
                c.send(raw)
                r = c.read_response()
                if r.status != expected:
                    fail(f"{backend} bad-request {label}: status {r.status} != {expected}",
                         r.raw_head, r.body)
                if r.header("connection").lower() != "close":
                    fail(f"{backend} bad-request {label}: missing Connection: close",
                         r.raw_head)
            finally:
                c.close()
        srv.wait(f"{backend} raw-errors")
    finally:
        srv.stop()
    print(f"http1 server bad-request/smuggling/limits ok ({backend})")


def test_raw_routes(backend, root):
    port = free_port()
    srv = LiveServer(backend, port, 9, timeout=3000, max_body=4096,
                     max_headers=50, max_header_bytes=2048, root=str(root))
    c = None
    c2 = None
    try:
        c = RawClient(port)
        c.send(b"GET /static/hello.txt HTTP/1.1\r\nHost: x\r\n\r\n")
        r1 = c.read_response()
        if r1.status != 200 or r1.body != b"static hello":
            fail(f"{backend} static hello failed", r1.raw_head, r1.body)
        if r1.header("content-type") != "text/plain; charset=utf-8":
            fail(f"{backend} static content-type wrong", r1.raw_head)
        c.send(b"GET /static/sub/data.json HTTP/1.1\r\nHost: x\r\n\r\n")
        r2 = c.read_response()
        if r2.status != 200 or r2.body != b'{"ok":true}':
            fail(f"{backend} static json failed", r2.raw_head, r2.body)
        if r2.header("content-type") != "application/json":
            fail(f"{backend} static json content-type wrong", r2.raw_head)
        for path in (b"/static/../secret.txt", b"/static/%2e%2e/secret.txt",
                     b"/static/a%2fb.txt"):
            c.send(b"GET " + path + b" HTTP/1.1\r\nHost: x\r\n\r\n")
            r = c.read_response()
            if r.status not in (400, 404) or b"TOP-SECRET-OUTSIDE" in r.body:
                fail(f"{backend} traversal not blocked for {path!r}",
                     r.raw_head, r.body)
        c.send(b"POST /hello HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n")
        r6 = c.read_response()
        if r6.status != 405 or r6.header("allow") != "GET, HEAD":
            fail(f"{backend} 405 route failed", r6.raw_head, r6.body)
        c.send(b"GET /missing HTTP/1.1\r\nHost: x\r\n\r\n")
        r7 = c.read_response()
        if r7.status != 404:
            fail(f"{backend} 404 route failed", r7.raw_head, r7.body)
        c.send(b"GET /close HTTP/1.1\r\nHost: x\r\n\r\n")
        r8 = c.read_response()
        if r8.status != 200 or r8.body != b"closing":
            fail(f"{backend} /close route failed", r8.raw_head, r8.body)
        if r8.header("connection").lower() != "close":
            fail(f"{backend} /close missing Connection: close", r8.raw_head)
        if not c.read_eof():
            fail(f"{backend} /close did not close connection")
        c.close()
        c = None
        c2 = RawClient(port)
        c2.send(b"GET /empty HTTP/1.1\r\nHost: x\r\n\r\n")
        r9 = c2.read_response()
        if r9.status != 204 or r9.body != b"":
            fail(f"{backend} 204 route failed", r9.raw_head, r9.body)
        if r9.header("content-length") != "":
            fail(f"{backend} 204 should not send Content-Length", r9.raw_head)
        srv.wait(f"{backend} raw-routes")
    finally:
        if c is not None:
            c.close()
        if c2 is not None:
            c2.close()
        srv.stop()
    print(f"http1 server routes/static/security ok ({backend})")


def test_timeout(backend, root):
    port = free_port()
    srv = LiveServer(backend, port, 1, timeout=300, max_body=4096,
                     max_headers=50, max_header_bytes=2048, root=str(root))
    c = None
    try:
        c = RawClient(port, timeout=4.0)
        start = time.time()
        c.send(b"GET /hello HTTP/1.1\r\nHost: x\r\n")
        r = c.read_response()
        elapsed = time.time() - start
        if r.status != 408:
            fail(f"{backend} timeout status {r.status} != 408", r.raw_head, r.body)
        if elapsed < 0.1:
            fail(f"{backend} timeout returned too early: {elapsed:.3f}s")
        if r.header("connection").lower() != "close":
            fail(f"{backend} timeout missing Connection: close", r.raw_head)
        srv.wait(f"{backend} timeout")
    finally:
        if c is not None:
            c.close()
        srv.stop()
    print(f"http1 server timeout ok ({backend})")


def test_provider(backend, root):
    port = free_port()
    srv = LiveServer(backend, port, 1, timeout=3000, max_body=4096,
                     max_headers=50, max_header_bytes=2048, root=str(root),
                     env_extra={"ANLANG_ASYNC_BACKEND": "anio"})
    c = None
    try:
        c = RawClient(port)
        c.send(b"GET /hello HTTP/1.1\r\nHost: x\r\n\r\n")
        r = c.read_response()
        if r.status != 200 or r.body != b"hello":
            fail(f"{backend} anio provider request failed", r.raw_head, r.body)
        srv.wait(f"{backend} provider")
    finally:
        if c is not None:
            c.close()
        srv.stop()
    print(f"http1 server anio provider ok ({backend})")


def main():
    root = prepare_static()
    try:
        pure = (PURE_SRC.replace("STATIC_ROOT", str(root))
                .replace("ROOT", str(ROOT)))
        run_pair("pure", pure, PURE_EXPECTED)
        print("http1 server pure components ok (interpreter+native)")

        SERVER_SRC.write_text(SERVER_TEMPLATE.replace("ROOT", str(ROOT)))
        rb = subprocess.run([str(ANLANG), "build", str(SERVER_SRC),
                             "-o", str(SERVER_EXE)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=180)
        if rb.returncode != 0:
            fail("server native build failed", rb.stdout, rb.stderr)

        for backend in ("interpreter", "native"):
            test_client_loopback(backend, root)
            test_raw_happy(backend, root)
            test_raw_errors(backend, root)
            test_raw_routes(backend, root)
            test_timeout(backend, root)
            test_provider(backend, root)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("http1 server smoke ok")


if __name__ == "__main__":
    main()
