#!/usr/bin/env python3
"""Dual-backend smoke test for std.http1_client.

Covers pure request construction, bounded status-line/header parsing
(case-insensitive lookup, duplicate headers, framing errors), Content-Length
and chunked decoding with trailers, URL resolution, cookie jar semantics,
and synchronous loopback client requests (GET/POST, keep-alive reuse,
redirects and redirect limit, malformed responses, body/header limits and
deadlines) on both the interpreter and native backends.

Prints `http client smoke ok` on success.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anlhttpc-"))


def fail(label, *details):
    print(label)
    for d in details:
        if isinstance(d, bytes):
            d = d.decode("utf-8", "replace")
        print(d)
    sys.exit(1)


# ---------------------------------------------------------------------------
# Loopback HTTP/1.1 test server (raw sockets for exact frame control)
# ---------------------------------------------------------------------------
class TestServer:
    def __init__(self):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(32)
        self.port = self.srv.getsockname()[1]
        self.lock = threading.Lock()
        self.next_conn = 1
        self.stopped = False
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.thread.start()

    def close(self):
        self.stopped = True
        try:
            self.srv.close()
        except OSError:
            pass

    def _accept_loop(self):
        while not self.stopped:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            with self.lock:
                cid = self.next_conn
                self.next_conn += 1
            threading.Thread(target=self._handle, args=(conn, cid),
                             daemon=True).start()

    @staticmethod
    def _resp(body, extra="", status="200 OK", version="HTTP/1.1"):
        if isinstance(body, str):
            body = body.encode()
        head = (version + " " + status + "\r\n" +
                "Content-Length: " + str(len(body)) + "\r\n" +
                extra + "\r\n")
        return head.encode() + body

    def _handle(self, conn, cid):
        buf = b""
        try:
            while not self.stopped:
                while b"\r\n\r\n" not in buf:
                    data = conn.recv(4096)
                    if not data:
                        return
                    buf += data
                head, rest = buf.split(b"\r\n\r\n", 1)
                lines = head.split(b"\r\n")
                parts = lines[0].split(b" ")
                if len(parts) < 3:
                    return
                method, path, _ = parts[0], parts[1], parts[2]
                headers = {}
                hlist = []
                for line in lines[1:]:
                    if b":" in line:
                        k, v = line.split(b":", 1)
                        k = k.strip().lower()
                        v = v.strip()
                        headers[k] = v
                        hlist.append((k, v))
                cl = 0
                if b"content-length" in headers:
                    try:
                        cl = int(headers[b"content-length"])
                    except ValueError:
                        cl = 0
                while len(rest) < cl:
                    data = conn.recv(4096)
                    if not data:
                        return
                    rest += data
                body = rest[:cl]
                buf = rest[cl:]
                close_after = self._dispatch(conn, cid, method, path,
                                             headers, body)
                if close_after:
                    return
        except (BrokenPipeError, ConnectionResetError, OSError):
            return
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _send(self, conn, data):
        conn.sendall(data)

    def _dispatch(self, conn, cid, method, path, headers, body):
        cookie = headers.get(b"cookie", b"").decode("utf-8", "replace")
        if path == b"/hello":
            resp = self._resp(
                "hello",
                "Set-Cookie: sid=abc; Path=/\r\n"
                "X-Dup: one\r\n"
                "x-dup: two\r\n")
        elif path == b"/cookie" or path == b"/sub/cookie":
            resp = self._resp(cookie)
        elif path == b"/echo":
            resp = self._resp(body)
        elif path == b"/echo-method":
            payload = method + b":" + body
            resp = self._resp(payload)
        elif path == b"/chunked":
            resp = (
                b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                b"5\r\nhello\r\n"
                b"6;ext=val\r\n world\r\n"
                b"0\r\nX-Trailer: yes\r\nX-Trailer2: v2\r\n\r\n"
            )
        elif path == b"/split":
            self._send(conn, b"HTTP/1.1 200 ")
            time.sleep(0.02)
            self._send(conn, b"OK\r\nContent-Length: 10\r\nX-Split: yes\r\n\r\n")
            time.sleep(0.02)
            self._send(conn, b"abcde")
            time.sleep(0.02)
            self._send(conn, b"fghij")
            return False
        elif path == b"/conn":
            resp = self._resp(str(cid), "Connection: keep-alive\r\n")
        elif path == b"/close":
            resp = self._resp("ok", "Connection: close\r\n")
            self._send(conn, resp)
            return True
        elif path == b"/http10":
            resp = self._resp("ok", version="HTTP/1.0")
            self._send(conn, resp)
            return True
        elif path == b"/204":
            resp = b"HTTP/1.1 204 No Content\r\nX-Extra: x\r\n\r\n"
        elif path == b"/head":
            if method == b"HEAD":
                resp = (b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n"
                        b"X-Head: yes\r\n\r\n")
            else:
                resp = self._resp("hello")
        elif path == b"/redir":
            resp = self._resp("skip", "Location: /final\r\n", "302 Found")
        elif path == b"/redir-abs":
            resp = self._resp(
                "skip",
                "Location: http://127.0.0.1:%d/final\r\n" % self.port,
                "302 Found")
        elif path == b"/redir-noloc":
            resp = self._resp("", "", "302 Found")
        elif path == b"/dir/redir-rel":
            resp = self._resp("", "Location: final\r\n", "302 Found")
        elif path == b"/dir/final":
            resp = self._resp("relfinal")
        elif path == b"/final":
            resp = self._resp("final")
        elif path == b"/redir-post303":
            resp = self._resp("", "Location: /echo-method\r\n", "303 See Other")
        elif path == b"/redir-post307":
            resp = self._resp("", "Location: /echo-method\r\n",
                              "307 Temporary Redirect")
        elif path == b"/loop":
            resp = self._resp("", "Location: /loop\r\n", "302 Found")
        elif path == b"/setpath":
            resp = self._resp(
                "set", "Set-Cookie: p=v; Path=/sub\r\nSet-Cookie: bad; Domain=x\r\n")
        elif path == b"/deletecookie":
            resp = self._resp(
                "deleted", "Set-Cookie: sid=gone; Path=/; Max-Age=0\r\n")
        elif path == b"/bad":
            self._send(conn, b"NOT HTTP\r\n\r\n")
            return True
        elif path == b"/bad-cl":
            self._send(conn, b"HTTP/1.1 200 OK\r\nContent-Length: abc\r\n\r\n")
            return True
        elif path == b"/bad-chunk":
            self._send(conn,
                       b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                       b"ZZ\r\nx\r\n")
            return True
        elif path == b"/truncated":
            self._send(conn,
                       b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc")
            return True
        elif path == b"/emptyclose":
            return True
        elif path == b"/large":
            resp = self._resp("x" * 100)
        elif path == b"/large-chunked":
            payload = ("64\r\n" + "x" * 100 + "\r\n0\r\n\r\n").encode()
            resp = (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                    + payload)
        elif path == b"/many-headers":
            resp = self._resp(
                "ok", "X-A: 1\r\nX-B: 2\r\nX-C: 3\r\nX-D: 4\r\n")
        elif path == b"/bigheader":
            self._send(conn,
                       b"HTTP/1.1 200 OK\r\nX-Big: " + b"a" * 66000 +
                       b"\r\n\r\n")
            return True
        elif path == b"/slow":
            time.sleep(1.0)
            resp = self._resp("ok")
        elif path == b"/slowbody":
            self._send(conn,
                       b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc")
            time.sleep(1.0)
            self._send(conn, b"defghij")
            return True
        else:
            resp = self._send(conn, self._resp("", "", "404 Not Found"))
            return False
        self._send(conn, resp)
        return False


SERVER = TestServer()
PORT = SERVER.port

# Reserve a port with nothing listening for connect-failure coverage.
_unused = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
_unused.bind(("127.0.0.1", 0))
UNUSED_PORT = _unused.getsockname()[1]
_unused.close()


def normalize(out, expected):
    if out == expected + b"0\n":
        return expected
    if out == expected:
        return expected
    return out


def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def run_pair(label, source, expected_lines):
    src = TMP / (label + ".anl")
    src.write_text(source)
    expected = ("\n".join(expected_lines) + "\n").encode()
    exe = TMP / (label + "_bin")

    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    outi = normalize(ri.stdout, expected)
    if ri.returncode != 0 or outi != expected:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}", f"stdout={ri.stdout!r}",
             f"expected={expected!r}", ri.stderr)

    rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, timeout=120)
    if rb.returncode != 0:
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=asan_env(), timeout=60)
    outn = normalize(rn.stdout, expected)
    check_sanitizer(label, rn.stderr)
    if rn.returncode != 0 or outn != expected:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode}", f"stdout={rn.stdout!r}",
             f"expected={expected!r}", rn.stderr)


# ---------------------------------------------------------------------------
# Pure components program
# ---------------------------------------------------------------------------
PURE_SRC = r'''(anl 1 (module http1_client_pure_smoke)
  (import "ROOT/lib/std/http1_client.anl"
    (only url_info request request_build response head_result chunk_result
          error_message err_ok err_invalid_arg err_bad_url err_unsupported_scheme
          err_connect err_timeout err_io err_protocol err_too_large
          err_too_many_headers err_bad_chunk err_redirect_limit err_invalid_handle
          body_none body_length body_chunked body_close
          default_timeout_ms default_max_body default_max_headers
          default_max_redirects max_header_bytes max_cookie_count
          parse_url resolve_location
          header_add header_set header_remove header_count header_name_at
          header_value_at header_get header_get_all header_count_named
          header_has header_has_token header_name_valid header_value_valid
          make_request request_get request_post build_request build_request_parts
          parse_response_head decode_chunked
          cookie_jar_new cookie_jar_add cookie_jar_header cookie_jar_get
          cookie_jar_count cookie_jar_clear))
  (import "ROOT/lib/std/testing.anl"
    (only assert assert_eq_u64 assert_eq_i64 assert_eq_bool assert_eq_string
          assert_true assert_false))
  (import "ROOT/lib/std/io.anl" (only println_i64 println_u64 println_bool))
  (import "ROOT/lib/std/string.anl" (only println_string))

  (fn check_urls (params) (ret unit) (effects io alloc abort)
    (let u (call parse_url "http://127.0.0.1:8080/a?b=1#frag"))
    (call assert_true (get u ok))
    (call assert_eq_string (get u host) "127.0.0.1")
    (call assert_eq_u64 (cast wrap u64 (get u port)) (const u64 8080))
    (call assert_eq_string (get u target) "/a?b=1")
    (call assert_eq_string (get u scheme) "http")
    (drop u)
    (let u2 (call parse_url "HTTP://example.com"))
    (call assert_true (get u2 ok))
    (call assert_eq_u64 (cast wrap u64 (get u2 port)) (const u64 80))
    (call assert_eq_string (get u2 target) "/")
    (drop u2)
    (let u3 (call parse_url "http://[::1]:81/x"))
    (call assert_true (get u3 ok))
    (call assert_eq_string (get u3 host) "::1")
    (call assert_eq_u64 (cast wrap u64 (get u3 port)) (const u64 81))
    (drop u3)
    (let u4 (call parse_url "http://example.com?x=1"))
    (call assert_eq_string (get u4 target) "/?x=1")
    (drop u4)
    (let e1 (call parse_url "https://example.com/"))
    (call assert_eq_i64 (get e1 error) (call err_unsupported_scheme))
    (drop e1)
    (let e2 (call parse_url "ftp://example.com/"))
    (call assert_eq_i64 (get e2 error) (call err_bad_url))
    (drop e2)
    (let e3 (call parse_url "http://example.com:0/"))
    (call assert_eq_i64 (get e3 error) (call err_bad_url))
    (drop e3)
    (let e4 (call parse_url "http://user@example.com/"))
    (call assert_eq_i64 (get e4 error) (call err_bad_url))
    (drop e4)
    (let r1 (call resolve_location "http://example.com/a/b?q=1" "../c"))
    (call assert_true (get r1 ok))
    (call assert_eq_string (get r1 target) "/c")
    (drop r1)
    (let r2 (call resolve_location "http://example.com/" "next"))
    (call assert_true (get r2 ok))
    (call assert_eq_string (get r2 target) "/next")
    (drop r2)
    (let r3 (call resolve_location "http://example.com/a" "//other.example/z"))
    (call assert_true (get r3 ok))
    (call assert_eq_string (get r3 host) "other.example")
    (call assert_eq_string (get r3 target) "/z")
    (drop r3)
    (let r4 (call resolve_location "http://example.com/a" "?q=2"))
    (call assert_eq_string (get r4 target) "/a?q=2")
    (drop r4)
    (println "url")
    (return (const unit)))

  (fn check_headers (params) (ret unit) (effects io alloc abort)
    (call assert_true (call header_name_valid "Content-Type"))
    (call assert_false (call header_name_valid "Bad Header"))
    (call assert_false (call header_name_valid ""))
    (call assert_true (call header_value_valid "text/plain"))
    (call assert_false (call header_value_valid "bad\r\nvalue"))
    (let h0 "")
    (let h1 (call header_add h0 "X-Test" "  a  "))
    (let h2 (call header_add h1 "x-test" "b"))
    (let h3 (call header_add h2 "Content-Type" "text/plain"))
    (let h4 (call header_add h3 "X-Bad" "a\r\nb"))
    (call assert_eq_u64 (call header_count h3) (const u64 3))
    (call assert_eq_u64 (call header_count h4) (const u64 3))
    (call assert_eq_string (call header_name_at h3 (const u64 0)) "X-Test")
    (call assert_eq_string (call header_value_at h3 (const u64 0)) "a")
    (call assert_eq_string (call header_get h3 "X-TEST") "a")
    (call assert_eq_u64 (call header_count_named h3 "x-test") (const u64 2))
    (call assert_eq_string (call header_get_all h3 "x-test" ",") "a,b")
    (call assert_true (call header_has h3 "CONTENT-TYPE"))
    (call assert_true (call header_has_token
      (call header_add "" "Connection" "keep-alive, Upgrade")
      "connection" "upgrade"))
    (let h5 (call header_set h3 "X-Test" "z"))
    (call assert_eq_u64 (call header_count h5) (const u64 2))
    (call assert_eq_string (call header_get h5 "x-test") "z")
    (let h6 (call header_remove h5 "x-TEST"))
    (call assert_eq_u64 (call header_count h6) (const u64 1))
    (call assert_eq_string (call header_get h6 "Content-Type") "text/plain")
    (println "headers")
    (return (const unit)))

  (fn check_request (params) (ret unit) (effects io alloc abort)
    (let h0 (call header_add "" "X-A" "1"))
    (let h1 (call header_add h0 "X-A" "2"))
    (let req (call make_request "POST" "http://example.com:8080/p?x=1"
      h1 "hello"))
    (let b (call build_request req (const bool true)))
    (call assert_true (get b ok))
    (call assert_eq_string (get b host) "example.com")
    (call assert_eq_u64 (cast wrap u64 (get b port)) (const u64 8080))
    (call assert_eq_string (get b target) "/p?x=1")
    (call assert_eq_string (get b wire)
      (str.concat
        "POST /p?x=1 HTTP/1.1\r\n"
        (str.concat
          "X-A: 1\r\nX-A: 2\r\nContent-Length: 5\r\n"
          "Host: example.com:8080\r\nConnection: keep-alive\r\n\r\nhello")))
    (drop b)
    (let g (call build_request (call request_get "http://example.com/") (const bool false)))
    (call assert_true (get g ok))
    (call assert_eq_string (get g wire)
      "GET / HTTP/1.1\r\nHost: example.com\r\nConnection: close\r\n\r\n")
    (drop g)
    (let bad1 (call build_request_parts "GET" "http://example.com/" "badblob"
      "" (const bool true)))
    (call assert_false (get bad1 ok))
    (call assert_eq_i64 (get bad1 error) (call err_invalid_arg))
    (drop bad1)
    (let bad2 (call build_request_parts "BAD METHOD" "http://example.com/" ""
      "" (const bool true)))
    (call assert_eq_i64 (get bad2 error) (call err_invalid_arg))
    (drop bad2)
    (let bad3 (call build_request_parts "POST" "http://example.com/"
      (call header_add "" "Transfer-Encoding" "chunked") "" (const bool true)))
    (call assert_eq_i64 (get bad3 error) (call err_invalid_arg))
    (drop bad3)
    (let bad4 (call build_request_parts "POST" "http://example.com/"
      (call header_add "" "Content-Length" "3") "hello" (const bool true)))
    (call assert_eq_i64 (get bad4 error) (call err_invalid_arg))
    (drop bad4)
    (println "request")
    (return (const unit)))

  (fn head_err (params (raw string)) (ret i64) (effects alloc)
    (let r (call parse_response_head raw (const u64 10) (const bool false)))
    (let code (const i64 0))
    (let st (get r state))
    (if (eq st (const i64 -1))
      (do (set code (get r error)))
      (do (set code st)))
    (drop r)
    (return code))

  (fn check_response_head (params) (ret unit) (effects io alloc abort)
    (let raw (str.concat
      "HTTP/1.1 200 OK\r\n"
      (str.concat
        "Set-Cookie: a=1\r\nx-dup: one\r\nX-Dup: two\r\n"
        "Content-Length: 5\r\n\r\nhello")))
    (let r (call parse_response_head raw (const u64 10) (const bool false)))
    (call assert_eq_i64 (get r state) (const i64 1))
    (call assert_eq_u64 (get r status) (const u64 200))
    (call assert_eq_string (get r reason) "OK")
    (call assert_eq_u64 (get r minor) (const u64 1))
    (call assert_eq_u64 (get r head_len) (const u64 79))
    (call assert_eq_u64 (get r body_kind) (call body_length))
    (call assert_eq_u64 (get r content_length) (const u64 5))
    (call assert_true (get r keep_alive))
    (let hdrs (get r headers))
    (call assert_eq_u64 (call header_count hdrs) (const u64 4))
    (call assert_eq_string (call header_get hdrs "CONTENT-LENGTH") "5")
    (call assert_eq_string (call header_get_all hdrs "X-DUP" "|") "one|two")
    (drop r)
    (let inc (call parse_response_head "HTTP/1.1 200 OK\r\nX: y\r\n"
      (const u64 10) (const bool false)))
    (call assert_eq_i64 (get inc state) (const i64 0))
    (drop inc)
    (let r204 (call parse_response_head
      "HTTP/1.1 204 No Content\r\nContent-Length: 9\r\n\r\n"
      (const u64 10) (const bool false)))
    (call assert_eq_u64 (get r204 body_kind) (call body_none))
    (drop r204)
    (let rhead (call parse_response_head
      "HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\n"
      (const u64 10) (const bool true)))
    (call assert_eq_u64 (get rhead body_kind) (call body_none))
    (call assert_true (get rhead keep_alive))
    (drop rhead)
    (let r10 (call parse_response_head
      "HTTP/1.0 200 OK\r\n\r\n" (const u64 10) (const bool false)))
    (call assert_eq_u64 (get r10 body_kind) (call body_close))
    (call assert_eq_u64 (get r10 minor) (const u64 0))
    (call assert_false (get r10 keep_alive))
    (drop r10)
    (let r10k (call parse_response_head
      "HTTP/1.0 200 OK\r\nConnection: keep-alive\r\nContent-Length: 0\r\n\r\n"
      (const u64 10) (const bool false)))
    (call assert_true (get r10k keep_alive))
    (drop r10k)
    (let rdup (call parse_response_head
      "HTTP/1.1 200 OK\r\nContent-Length: 2\r\ncontent-length: 2\r\n\r\n"
      (const u64 10) (const bool false)))
    (call assert_eq_u64 (get rdup body_kind) (call body_length))
    (call assert_eq_u64 (get rdup content_length) (const u64 2))
    (drop rdup)
    (call assert_eq_i64 (call head_err
      "HTTP/1.1 200 OK\r\nContent-Length: 2\r\ncontent-length: 3\r\n\r\n")
      (call err_protocol))
    (call assert_eq_i64 (call head_err
      "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n")
      (call err_protocol))
    (call assert_eq_i64 (call head_err
      "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n\r\n")
      (call err_protocol))
    (call assert_eq_i64 (call head_err
      "HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip\r\n\r\n")
      (call err_protocol))
    (call assert_eq_i64 (call head_err
      "HTTP/1.0 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
      (call err_protocol))
    (call assert_eq_i64 (call head_err "HTTP/1.1 200 OK\r\nBad Header: x\r\n\r\n")
      (call err_protocol))
    (call assert_eq_i64 (call head_err "HTTP/1.1 200 OK\r\n folded\r\n\r\n")
      (call err_protocol))
    (call assert_eq_i64 (call head_err "NOT HTTP\r\n\r\n")
      (call err_protocol))
    (call assert_eq_i64 (call head_err "HTTP/1.1 999 Bad\r\n\r\n")
      (call err_protocol))
    (call assert_eq_i64 (call head_err "HTTP/1.1 200 OK\r\nX: a\r\nY: b\r\n\r\n")
      (const i64 1))
    (let many (call parse_response_head
      "HTTP/1.1 200 OK\r\nA: 1\r\nB: 2\r\nC: 3\r\n\r\n"
      (const u64 2) (const bool false)))
    (call assert_eq_i64 (get many state) (const i64 -1))
    (call assert_eq_i64 (get many error) (call err_too_many_headers))
    (drop many)
    (let big (call parse_response_head
      (str.repeat "a" (const u64 70000)) (const u64 10) (const bool false)))
    (call assert_eq_i64 (get big state) (const i64 -1))
    (call assert_eq_i64 (get big error) (call err_too_large))
    (drop big)
    (println "response-head")
    (return (const unit)))

  (fn check_chunked (params) (ret unit) (effects io alloc abort)
    (let raw (str.concat
      "5;ext=1\r\nhello\r\n"
      (str.concat "6\r\n world\r\n"
        "0\r\nX-T: 1\r\nX-T: 2\r\n\r\nNEXT")))
    (let cr (call decode_chunked raw (const u64 100) (const u64 10)))
    (call assert_eq_i64 (get cr state) (const i64 1))
    (call assert_eq_string (get cr body) "hello world")
    (call assert_eq_u64 (get cr consumed) (const u64 48))
    (call assert_eq_string (call header_get_all (get cr trailers) "x-t" ",") "1,2")
    (drop cr)
    (let part (call decode_chunked "5\r\nhel" (const u64 100) (const u64 10)))
    (call assert_eq_i64 (get part state) (const i64 0))
    (drop part)
    (let upper (call decode_chunked "A\r\n0123456789\r\n0\r\n\r\n"
      (const u64 20) (const u64 10)))
    (call assert_eq_i64 (get upper state) (const i64 1))
    (call assert_eq_string (get upper body) "0123456789")
    (drop upper)
    (let empty (call decode_chunked "0\r\n\r\n" (const u64 10) (const u64 10)))
    (call assert_eq_i64 (get empty state) (const i64 1))
    (call assert_eq_string (get empty body) "")
    (call assert_eq_u64 (get empty consumed) (const u64 5))
    (drop empty)
    (let badhex (call decode_chunked "ZZ\r\n" (const u64 10) (const u64 10)))
    (call assert_eq_i64 (get badhex state) (const i64 -1))
    (call assert_eq_i64 (get badhex error) (call err_bad_chunk))
    (drop badhex)
    (let badcrlf (call decode_chunked "1\r\nxX\r\n0\r\n\r\n"
      (const u64 10) (const u64 10)))
    (call assert_eq_i64 (get badcrlf error) (call err_bad_chunk))
    (drop badcrlf)
    (let toolarge (call decode_chunked "ff\r\n" (const u64 10)
      (const u64 10)))
    (call assert_eq_i64 (get toolarge error) (call err_too_large))
    (drop toolarge)
    (let manytr (call decode_chunked "0\r\nA: 1\r\nB: 2\r\nC: 3\r\n\r\n"
      (const u64 10) (const u64 2)))
    (call assert_eq_i64 (get manytr error) (call err_too_many_headers))
    (drop manytr)
    (let overflow (call decode_chunked
      "10000000000000000\r\n" (const u64 100) (const u64 10)))
    (call assert_eq_i64 (get overflow error) (call err_bad_chunk))
    (drop overflow)
    (println "chunked")
    (return (const unit)))

  (fn check_cookie_cap (params) (ret unit) (effects io alloc abort)
    ; Build a full 64-entry jar through the public encoder once, then add one
    ; more cookie through cookie_jar_add to exercise oldest-entry eviction.
    (let bh (bytes.new (const u64 4096)))
    (let i (const u64 0))
    (while (lt i (const u64 64)) (do
      (let nm (str.concat "n" (str.from_u64 i)))
      (let k1 (bytes.append_str bh "127.0.0.1"))
      (let k2 (bytes.append_u8 bh (const u32 0)))
      (let k3 (bytes.append_str bh "/"))
      (let k4 (bytes.append_u8 bh (const u32 0)))
      (let k5 (bytes.append_str bh nm))
      (let k6 (bytes.append_u8 bh (const u32 0)))
      (let k7 (bytes.append_str bh "v"))
      (let k8 (bytes.append_u8 bh (const u32 0)))
      (set i (add i (const u64 1)))))
    (let jar0 (bytes.to_string bh))
    (bytes.free bh)
    (call assert_eq_u64 (call cookie_jar_count jar0) (const u64 64))
    (let jar (call cookie_jar_add jar0 "n64=v" "127.0.0.1" "/"))
    (call assert_eq_u64 (call cookie_jar_count jar) (const u64 64))
    (call assert_eq_string (call cookie_jar_get jar "n0") "")
    (call assert_eq_string (call cookie_jar_get jar "n1") "v")
    (call assert_eq_string (call cookie_jar_get jar "n64") "v")
    (return (const unit)))

  (fn check_cookies (params) (ret unit) (effects io alloc abort)
    (let j0 (call cookie_jar_new))
    (call assert_eq_u64 (call cookie_jar_count j0) (const u64 0))
    (let j1 (call cookie_jar_add j0 "sid=abc; Path=/; HttpOnly"
      "127.0.0.1" "/app/page"))
    (let j2 (call cookie_jar_add j1 "pref=1; Path=/app; Max-Age=3600"
      "127.0.0.1" "/app/page"))
    (let j3 (call cookie_jar_add j2 "bad=no; Domain=other.example"
      "127.0.0.1" "/"))
    (let j4 (call cookie_jar_add j3 "dom=1; Domain=example.com; Path=/"
      "www.example.com" "/"))
    (let j5 (call cookie_jar_add j4 "badcookie" "www.example.com" "/"))
    (call assert_eq_u64 (call cookie_jar_count j5) (const u64 3))
    (call assert_eq_string (call cookie_jar_get j5 "sid") "abc")
    (call assert_eq_string (call cookie_jar_get j5 "pref") "1")
    (call assert_eq_string (call cookie_jar_get j5 "dom") "1")
    (call assert_eq_string (call cookie_jar_header j5 "127.0.0.1" "/app/page")
      "sid=abc; pref=1")
    (call assert_eq_string (call cookie_jar_header j5 "127.0.0.1" "/other")
      "sid=abc")
    (call assert_eq_string (call cookie_jar_header j5 "www.example.com" "/x")
      "dom=1")
    (call assert_eq_string (call cookie_jar_header j5 "notexample.com" "/x")
      "")
    (let j6 (call cookie_jar_add j5 "sid=gone; Path=/; Max-Age=0"
      "127.0.0.1" "/app/page"))
    (call assert_eq_u64 (call cookie_jar_count j6) (const u64 2))
    (call assert_eq_string (call cookie_jar_get j6 "sid") "")
    (call assert_eq_string (call cookie_jar_header j6 "127.0.0.1" "/app/page")
      "pref=1")
    (call assert_eq_string (call cookie_jar_clear j6) "")
    (println "cookies")
    (call check_cookie_cap)
    (return (const unit)))

  (fn check_limits (params) (ret unit) (effects io alloc abort)
    (call assert_eq_i64 (call default_timeout_ms) (const i64 5000))
    (call assert_eq_u64 (call default_max_body) (const u64 1048576))
    (call assert_eq_u64 (call default_max_headers) (const u64 100))
    (call assert_eq_u64 (call default_max_redirects) (const u64 5))
    (call assert_eq_u64 (call max_header_bytes) (const u64 65536))
    (call assert_eq_u64 (call max_cookie_count) (const u64 64))
    (call assert_eq_string (call error_message (call err_ok)) "ok")
    (call assert_eq_string (call error_message (call err_protocol)) "err_protocol")
    (call assert_eq_string (call error_message (call err_invalid_handle))
      "err_invalid_handle")
    (call assert_eq_i64 (call err_bad_url) (const i64 -2))
    (call assert_eq_i64 (call err_timeout) (const i64 -5))
    (call assert_eq_i64 (call err_redirect_limit) (const i64 -11))
    (println "limits")
    (return (const unit)))

  (fn main (params) (ret u32) (effects io alloc abort)
    (call check_urls)
    (call check_headers)
    (call check_request)
    (call check_response_head)
    (call check_chunked)
    (call check_cookies)
    (call check_limits)
    (println "pure ok")
    (return (const u32 0))))
'''

PURE_EXPECTED = [
    "url",
    "headers",
    "request",
    "response-head",
    "chunked",
    "cookies",
    "limits",
    "pure ok",
]


# ---------------------------------------------------------------------------
# Loopback client program
# ---------------------------------------------------------------------------
CLIENT_SRC = r'''(anl 1 (module http1_client_loopback_smoke)
  (import "ROOT/lib/std/http1_client.anl"
    (only response client_new client_new_with client_free client_close
          client_get client_post client_request client_send
          client_cookies client_cookie_get client_clear_cookies
          client_set_cookie_jar client_add_cookie
          client_timeout_ms client_max_body client_max_headers
          client_max_redirects
          make_request header_add header_get header_get_all header_count
          error_message err_ok err_invalid_arg err_bad_url
          err_unsupported_scheme err_connect err_timeout err_io err_protocol
          err_too_large err_too_many_headers err_bad_chunk err_redirect_limit
          err_invalid_handle))
  (import "ROOT/lib/std/testing.anl"
    (only assert assert_eq_u64 assert_eq_i64 assert_eq_bool assert_eq_string
          assert_true assert_false))
  (import "ROOT/lib/std/io.anl" (only println_i64 println_u64 println_bool))
  (import "ROOT/lib/std/string.anl" (only println_string contains))

  (fn check_config (params) (ret unit) (effects io alloc abort)
    (call assert_eq_i64 (call client_new_with (const i64 0) (const u64 1)
      (const u64 1) (const u64 0)) (const i64 0))
    (call assert_eq_i64 (call client_new_with (const i64 1) (const u64 0)
      (const u64 1) (const u64 0)) (const i64 0))
    (call assert_eq_i64 (call client_new_with (const i64 1) (const u64 1)
      (const u64 0) (const u64 0)) (const i64 0))
    (call assert_eq_i64 (call client_new_with (const i64 1) (const u64 1)
      (const u64 1) (const u64 51)) (const i64 0))
    (let c (call client_new))
    (call assert_true (gt c (const i64 0)))
    (call assert_eq_i64 (call client_timeout_ms c) (const i64 5000))
    (call assert_eq_u64 (call client_max_body c) (const u64 1048576))
    (call assert_eq_u64 (call client_max_headers c) (const u64 100))
    (call assert_eq_u64 (call client_max_redirects c) (const u64 5))
    (call assert_true (call client_clear_cookies c))
    (call assert_true (call client_set_cookie_jar c "cookie_blob_sentinel"))
    (call assert_eq_string (call client_cookies c) "cookie_blob_sentinel")
    (call assert_true (call client_clear_cookies c))
    (call client_free c)
    (call client_free c)
    (call client_free (const i64 0))
    (let bad (call client_get (const i64 0) "http://127.0.0.1:1/"))
    (call assert_eq_i64 (get bad error) (call err_invalid_handle))
    (drop bad)
    (println "config")
    (return (const unit)))

  (fn check_basic (params) (ret unit) (effects io alloc abort)
    (let c (call client_new))
    (let r1 (call client_get c "http://127.0.0.1:PORT/hello"))
    (call assert_eq_i64 (get r1 error) (call err_ok))
    (call assert_eq_u64 (get r1 status) (const u64 200))
    (call assert_eq_u64 (get r1 http_minor) (const u64 1))
    (call assert_eq_string (get r1 reason) "OK")
    (call assert_eq_string (get r1 body) "hello")
    (call assert_eq_u64 (get r1 redirects) (const u64 0))
    (call assert_false (get r1 reused))
    (let h1 (get r1 headers))
    (call assert_eq_u64 (call header_count h1) (const u64 4))
    (call assert_eq_string (call header_get h1 "X-DUP") "one")
    (call assert_eq_string (call header_get_all h1 "x-dup" "|") "one|two")
    (drop r1)
    (call assert_eq_string (call client_cookie_get c "sid") "abc")
    (let rc (call client_get c "http://127.0.0.1:PORT/cookie"))
    (call assert_eq_string (get rc body) "sid=abc")
    (call assert_true (get rc reused))
    (drop rc)
    (let rp (call client_post c "http://127.0.0.1:PORT/echo" "post-body"))
    (call assert_eq_string (get rp body) "post-body")
    (call assert_eq_u64 (get rp status) (const u64 200))
    (call assert_true (get rp reused))
    (drop rp)
    (let req (call make_request "PUT" "http://127.0.0.1:PORT/echo-method"
      (call header_add "" "X-Extra" "1") "put-body"))
    (let rr (call client_send c req))
    (call assert_eq_string (get rr body) "PUT:put-body")
    (call assert_true (get rr reused))
    (drop rr)
    (let rch (call client_get c "http://127.0.0.1:PORT/chunked"))
    (call assert_eq_u64 (get rch status) (const u64 200))
    (call assert_eq_string (get rch body) "hello world")
    (call assert_eq_string (call header_get (get rch trailers) "X-Trailer") "yes")
    (call assert_eq_string
      (call header_get_all (get rch trailers) "x-trailer2" ",") "v2")
    (call assert_true (get rch reused))
    (drop rch)
    (let rsp (call client_get c "http://127.0.0.1:PORT/split"))
    (call assert_eq_string (get rsp body) "abcdefghij")
    (call assert_eq_string (call header_get (get rsp headers) "x-split") "yes")
    (call assert_true (get rsp reused))
    (drop rsp)
    (let rid1 (call client_get c "http://127.0.0.1:PORT/conn"))
    (let id1 (get rid1 body))
    (call assert_true (get rid1 reused))
    (drop rid1)
    (let rid2 (call client_get c "http://127.0.0.1:PORT/conn"))
    (call assert_eq_string (get rid2 body) id1)
    (call assert_true (get rid2 reused))
    (drop rid2)
    (println "basic")
    (return (const unit)))

  (fn check_no_body (params) (ret unit) (effects io alloc abort)
    (let c (call client_new))
    (let rid (call client_get c "http://127.0.0.1:PORT/conn"))
    (let id1 (get rid body))
    (call assert_false (get rid reused))
    (drop rid)
    (let rh (call client_request c "HEAD" "http://127.0.0.1:PORT/head" "" ""))
    (call assert_eq_u64 (get rh status) (const u64 200))
    (call assert_eq_string (get rh body) "")
    (call assert_eq_string (call header_get (get rh headers) "content-length") "5")
    (call assert_eq_string (call header_get (get rh headers) "x-head") "yes")
    (call assert_true (get rh reused))
    (drop rh)
    (let r204 (call client_get c "http://127.0.0.1:PORT/204"))
    (call assert_eq_u64 (get r204 status) (const u64 204))
    (call assert_eq_string (get r204 body) "")
    (call assert_true (get r204 reused))
    (drop r204)
    (let rid2 (call client_get c "http://127.0.0.1:PORT/conn"))
    (call assert_eq_string (get rid2 body) id1)
    (call assert_true (get rid2 reused))
    (drop rid2)
    (let r10 (call client_get c "http://127.0.0.1:PORT/http10"))
    (call assert_eq_u64 (get r10 status) (const u64 200))
    (call assert_eq_u64 (get r10 http_minor) (const u64 0))
    (call assert_eq_string (get r10 body) "ok")
    (call assert_true (get r10 reused))
    (drop r10)
    (let rid3 (call client_get c "http://127.0.0.1:PORT/conn"))
    (call assert_false (get rid3 reused))
    (call assert_true (not (str.eq (get rid3 body) id1)))
    (call assert_eq_i64 (get rid3 error) (call err_ok))
    (drop rid3)
    (call client_free c)
    (println "no-body")
    (return (const unit)))

  (fn check_close_header (params) (ret unit) (effects io alloc abort)
    (let c (call client_new))
    (let a (call client_get c "http://127.0.0.1:PORT/conn"))
    (let id1 (get a body))
    (drop a)
    (let r (call client_get c "http://127.0.0.1:PORT/close"))
    (call assert_eq_string (get r body) "ok")
    (call assert_true (get r reused))
    (drop r)
    (let b (call client_get c "http://127.0.0.1:PORT/conn"))
    (call assert_false (get b reused))
    (call assert_true (not (str.eq (get b body) id1)))
    (drop b)
    (call client_close c)
    (let c2 (call client_get c "http://127.0.0.1:PORT/conn"))
    (call assert_false (get c2 reused))
    (drop c2)
    (call client_free c)
    (println "close")
    (return (const unit)))

  (fn check_redirects (params) (ret unit) (effects io alloc abort)
    (let c (call client_new))
    (let r1 (call client_get c "http://127.0.0.1:PORT/redir"))
    (call assert_eq_i64 (get r1 error) (call err_ok))
    (call assert_eq_u64 (get r1 status) (const u64 200))
    (call assert_eq_string (get r1 body) "final")
    (call assert_eq_u64 (get r1 redirects) (const u64 1))
    (drop r1)
    (let r2 (call client_get c "http://127.0.0.1:PORT/redir-abs"))
    (call assert_eq_string (get r2 body) "final")
    (call assert_eq_u64 (get r2 redirects) (const u64 1))
    (drop r2)
    (let r3 (call client_get c "http://127.0.0.1:PORT/dir/redir-rel"))
    (call assert_eq_string (get r3 body) "relfinal")
    (call assert_eq_u64 (get r3 redirects) (const u64 1))
    (drop r3)
    (let r4 (call client_post c "http://127.0.0.1:PORT/redir-post303" "payload"))
    (call assert_eq_string (get r4 body) "GET:")
    (call assert_eq_u64 (get r4 redirects) (const u64 1))
    (drop r4)
    (let r5 (call client_post c "http://127.0.0.1:PORT/redir-post307" "keepme"))
    (call assert_eq_string (get r5 body) "POST:keepme")
    (call assert_eq_u64 (get r5 redirects) (const u64 1))
    (drop r5)
    (let r6 (call client_get c "http://127.0.0.1:PORT/redir-noloc"))
    (call assert_eq_i64 (get r6 error) (call err_ok))
    (call assert_eq_u64 (get r6 status) (const u64 302))
    (call assert_eq_u64 (get r6 redirects) (const u64 0))
    (drop r6)
    (call client_free c)
    (let cl (call client_new_with (const i64 10000) (const u64 1048576)
      (const u64 100) (const u64 2)))
    (let rl (call client_get cl "http://127.0.0.1:PORT/loop"))
    (call assert_eq_i64 (get rl error) (call err_redirect_limit))
    (call assert_eq_u64 (get rl redirects) (const u64 2))
    (drop rl)
    (call client_free cl)
    (let c0 (call client_new_with (const i64 10000) (const u64 1048576)
      (const u64 100) (const u64 0)))
    (let r0 (call client_get c0 "http://127.0.0.1:PORT/redir"))
    (call assert_eq_i64 (get r0 error) (call err_redirect_limit))
    (call assert_eq_u64 (get r0 redirects) (const u64 0))
    (drop r0)
    (call client_free c0)
    (println "redirects")
    (return (const unit)))

  (fn check_bad_responses (params) (ret unit) (effects io alloc abort)
    (let c (call client_new))
    (let r1 (call client_get c "http://127.0.0.1:PORT/bad"))
    (call assert_eq_i64 (get r1 error) (call err_protocol))
    (call assert_eq_u64 (get r1 status) (const u64 0))
    (drop r1)
    (let r1b (call client_get c "http://127.0.0.1:PORT/hello"))
    (call assert_eq_i64 (get r1b error) (call err_ok))
    (call assert_eq_string (get r1b body) "hello")
    (drop r1b)
    (let r2 (call client_get c "http://127.0.0.1:PORT/bad-cl"))
    (call assert_eq_i64 (get r2 error) (call err_protocol))
    (drop r2)
    (let r3 (call client_get c "http://127.0.0.1:PORT/bad-chunk"))
    (call assert_eq_i64 (get r3 error) (call err_bad_chunk))
    (drop r3)
    (let r4 (call client_get c "http://127.0.0.1:PORT/truncated"))
    (call assert_eq_i64 (get r4 error) (call err_io))
    (drop r4)
    (let r5 (call client_get c "http://127.0.0.1:PORT/emptyclose"))
    (call assert_eq_i64 (get r5 error) (call err_io))
    (drop r5)
    (let r6 (call client_get c "http://127.0.0.1:PORT/many-headers"))
    (call assert_eq_i64 (get r6 error) (call err_ok))
    (call assert_eq_u64 (call header_count (get r6 headers)) (const u64 5))
    (drop r6)
    (let r7 (call client_get c "http://127.0.0.1:PORT/bigheader"))
    (call assert_eq_i64 (get r7 error) (call err_too_large))
    (drop r7)
    (call client_free c)
    (println "bad")
    (return (const unit)))

  (fn check_bounds (params) (ret unit) (effects io alloc abort)
    (let c (call client_new_with (const i64 2000) (const u64 16)
      (const u64 100) (const u64 5)))
    (let r1 (call client_get c "http://127.0.0.1:PORT/large"))
    (call assert_eq_i64 (get r1 error) (call err_too_large))
    (drop r1)
    (let r2 (call client_get c "http://127.0.0.1:PORT/large-chunked"))
    (call assert_eq_i64 (get r2 error) (call err_too_large))
    (drop r2)
    (call client_free c)
    (let ch (call client_new_with (const i64 2000) (const u64 65536)
      (const u64 2) (const u64 5)))
    (let r3 (call client_get ch "http://127.0.0.1:PORT/many-headers"))
    (call assert_eq_i64 (get r3 error) (call err_too_many_headers))
    (drop r3)
    (call client_free ch)
    (println "bounds")
    (return (const unit)))

  (fn check_timeouts (params) (ret unit) (effects io alloc abort)
    (let c (call client_new_with (const i64 250) (const u64 1048576)
      (const u64 100) (const u64 5)))
    (let r1 (call client_get c "http://127.0.0.1:PORT/slow"))
    (call assert_eq_i64 (get r1 error) (call err_timeout))
    (drop r1)
    (let r2 (call client_get c "http://127.0.0.1:PORT/slowbody"))
    (call assert_eq_i64 (get r2 error) (call err_timeout))
    (drop r2)
    (call client_free c)
    (println "timeouts")
    (return (const unit)))

  (fn check_misc_errors (params) (ret unit) (effects io alloc abort)
    (let c (call client_new))
    (let r1 (call client_get c "https://127.0.0.1:PORT/hello"))
    (call assert_eq_i64 (get r1 error) (call err_unsupported_scheme))
    (drop r1)
    (let r2 (call client_get c "not-a-url"))
    (call assert_eq_i64 (get r2 error) (call err_bad_url))
    (drop r2)
    (let r3 (call client_get c "http://127.0.0.1:UNUSED_PORT/"))
    (call assert_eq_i64 (get r3 error) (call err_connect))
    (drop r3)
    (call client_free c)
    (println "misc")
    (return (const unit)))

  (fn check_cookie_flow (params) (ret unit) (effects io alloc abort)
    (let c (call client_new))
    (let r1 (call client_get c "http://127.0.0.1:PORT/hello"))
    (call assert_eq_string (call client_cookie_get c "sid") "abc")
    (drop r1)
    (let r2 (call client_get c "http://127.0.0.1:PORT/cookie"))
    (call assert_eq_string (get r2 body) "sid=abc")
    (drop r2)
    (let r3 (call client_get c "http://127.0.0.1:PORT/setpath"))
    (call assert_eq_string (get r3 body) "set")
    (drop r3)
    (let r4 (call client_get c "http://127.0.0.1:PORT/sub/cookie"))
    (let ck (get r4 body))
    (call assert_true (call contains ck "sid=abc"))
    (call assert_true (call contains ck "p=v"))
    (drop r4)
    (let r5 (call client_get c "http://127.0.0.1:PORT/deletecookie"))
    (drop r5)
    (call assert_eq_string (call client_cookie_get c "sid") "")
    (let r6 (call client_get c "http://127.0.0.1:PORT/sub/cookie"))
    (call assert_false (call contains (get r6 body) "sid=abc"))
    (call assert_true (call contains (get r6 body) "p=v"))
    (drop r6)
    (call assert_true (call client_clear_cookies c))
    (call assert_eq_string (call client_cookies c) "")
    (call assert_eq_string (call client_cookie_get c "p") "")
    (call assert_true (call client_add_cookie c "x=1" "127.0.0.1" "/"))
    (call assert_eq_string (call client_cookie_get c "x") "1")
    (call assert_true (call client_set_cookie_jar c ""))
    (call assert_eq_string (call client_cookies c) "")
    (call client_free c)
    (println "cookie-flow")
    (return (const unit)))

  (fn main (params) (ret u32) (effects io alloc abort)
    (call check_config)
    (call check_basic)
    (call check_no_body)
    (call check_close_header)
    (call check_redirects)
    (call check_bad_responses)
    (call check_bounds)
    (call check_timeouts)
    (call check_misc_errors)
    (call check_cookie_flow)
    (println "client ok")
    (return (const u32 0))))
'''

CLIENT_EXPECTED = [
    "config",
    "basic",
    "no-body",
    "close",
    "redirects",
    "bad",
    "bounds",
    "timeouts",
    "misc",
    "cookie-flow",
    "client ok",
]

try:
    run_pair("pure",
             PURE_SRC.replace("ROOT", str(ROOT)),
             PURE_EXPECTED)
    run_pair("client",
             CLIENT_SRC.replace("ROOT", str(ROOT)).replace("UNUSED_PORT", str(UNUSED_PORT))
                 .replace("PORT", str(PORT)),
             CLIENT_EXPECTED)
finally:
    SERVER.close()

print("http client smoke ok")
