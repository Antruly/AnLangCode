#!/usr/bin/env python3
"""TLS server suite smoke test.

Covers server-side TLS capabilities on both interpreter and native backends:
SNI multi-certificate selection (exact, wildcard, fallback), mTLS client
certificate verification (required/optional, missing/untrusted cert),
ALPN server preference and mismatch, session ticket issuance/resumption,
handshake and accept timeouts, concurrent clients (sequential blocking accept
loop and interleaved memory-BIO handshakes), listener/context reference
counts, and error cleanup (malformed handshakes, stale/forged handles, close
while a connection is live). All certificates are generated locally in a
temporary directory; no external network is used.
"""
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
TMP = Path(tempfile.mkdtemp(prefix="anltlssuite-"))


def fail(msg):
    print("FAILED:", msg)
    sys.exit(1)


def openssl(*args):
    r = subprocess.run(["openssl"] + list(args), cwd=str(TMP),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        fail("openssl %s failed: %s" %
             (" ".join(args), r.stderr.decode("utf-8", "replace")))


def write_cnf(name, text):
    p = TMP / name
    p.write_text(text)
    return p


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ---------------------------------------------------------------------------
# Local throwaway PKI (never committed).
# ---------------------------------------------------------------------------
write_cnf(
    "ext_srv_default.cnf",
    "basicConstraints=critical,CA:FALSE\n"
    "keyUsage=critical,digitalSignature,keyEncipherment\n"
    "extendedKeyUsage=serverAuth\n"
    "subjectAltName=DNS:default.local\n"
    "subjectKeyIdentifier=hash\n"
    "authorityKeyIdentifier=keyid,issuer\n",
)
write_cnf(
    "ext_srv_alt.cnf",
    "basicConstraints=critical,CA:FALSE\n"
    "keyUsage=critical,digitalSignature,keyEncipherment\n"
    "extendedKeyUsage=serverAuth\n"
    "subjectAltName=DNS:alt.local\n"
    "subjectKeyIdentifier=hash\n"
    "authorityKeyIdentifier=keyid,issuer\n",
)
write_cnf(
    "ext_srv_wild.cnf",
    "basicConstraints=critical,CA:FALSE\n"
    "keyUsage=critical,digitalSignature,keyEncipherment\n"
    "extendedKeyUsage=serverAuth\n"
    "subjectAltName=DNS:*.wild.local\n"
    "subjectKeyIdentifier=hash\n"
    "authorityKeyIdentifier=keyid,issuer\n",
)
write_cnf(
    "ext_client.cnf",
    "basicConstraints=critical,CA:FALSE\n"
    "keyUsage=critical,digitalSignature,keyEncipherment\n"
    "extendedKeyUsage=clientAuth\n"
    "subjectKeyIdentifier=hash\n"
    "authorityKeyIdentifier=keyid,issuer\n",
)

openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key",
        "-out", "ca.pem", "-days", "2", "-subj", "/CN=AnLang Server Suite CA",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        "-addext", "subjectKeyIdentifier=hash",
        "-addext", "authorityKeyIdentifier=keyid:always")
openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "client_ca.key",
        "-out", "client_ca.pem", "-days", "2", "-subj", "/CN=AnLang Client CA",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        "-addext", "subjectKeyIdentifier=hash",
        "-addext", "authorityKeyIdentifier=keyid:always")
openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "client_ca2.key",
        "-out", "client_ca2.pem", "-days", "2", "-subj", "/CN=AnLang Other Client CA",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        "-addext", "subjectKeyIdentifier=hash",
        "-addext", "authorityKeyIdentifier=keyid:always")

for stem, cn, ext in (("srv_default", "srv-default", "ext_srv_default.cnf"),
                      ("srv_alt", "srv-alt", "ext_srv_alt.cnf"),
                      ("srv_wild", "srv-wild", "ext_srv_wild.cnf")):
    openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", stem + ".key",
            "-out", stem + ".csr", "-subj", "/CN=" + cn)
    openssl("x509", "-req", "-in", stem + ".csr", "-CA", "ca.pem",
            "-CAkey", "ca.key", "-CAcreateserial", "-out", stem + ".pem",
            "-days", "2", "-sha256", "-extfile", str(TMP / ext))

openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "client_ok.key",
        "-out", "client_ok.csr", "-subj", "/CN=client-alpha")
openssl("x509", "-req", "-in", "client_ok.csr", "-CA", "client_ca.pem",
        "-CAkey", "client_ca.key", "-CAcreateserial", "-out", "client_ok.pem",
        "-days", "2", "-sha256", "-extfile", str(TMP / "ext_client.cnf"))

openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "client_bad.key",
        "-out", "client_bad.csr", "-subj", "/CN=client-evil")
openssl("x509", "-req", "-in", "client_bad.csr", "-CA", "client_ca2.pem",
        "-CAkey", "client_ca2.key", "-CAcreateserial", "-out", "client_bad.pem",
        "-days", "2", "-sha256", "-extfile", str(TMP / "ext_client.cnf"))


# ---------------------------------------------------------------------------
# Harness helpers
# ---------------------------------------------------------------------------
def normalize_output(out, expected):
    if out == expected + b"0\n":
        return expected
    return out


def prepare_cmd(name, native, src_path):
    if native:
        exe = TMP / (name + "_bin")
        rb = subprocess.run([str(ANLANG), "build", str(src_path), "-o", str(exe)],
                            cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=300)
        if rb.returncode != 0:
            fail("%s native build failed: %s" %
                 (name, rb.stderr.decode("utf-8", "replace")))
        return [str(exe)]
    return [str(ANLANG), "run", str(src_path)]


def run_plain(name, native, src_text, expected):
    src = TMP / (name + ("_n.anl" if native else "_i.anl"))
    src.write_text(src_text)
    cmd = prepare_cmd(name, native, src)
    r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=180)
    if isinstance(expected, str):
        expected = expected.encode()
    out = normalize_output(r.stdout, expected)
    if r.returncode != 0 or out != expected:
        fail("%s %s failed rc=%s out=%r expected=%r err=%s" %
             (name, "native" if native else "interp", r.returncode, out,
              expected, r.stderr.decode("utf-8", "replace")))


def connect_raw(port, timeout=180.0):
    # The suite server can take well over the old 30s window to start and bind
    # under a loaded shared CI runner; keep retrying while the process is
    # expected to be starting and give the connected socket enough headroom
    # for a slow handshake.  Tests that exercise a specific short timeout set
    # it explicitly on the socket afterwards.
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            return socket.create_connection(("127.0.0.1", port), timeout=60.0)
        except OSError as ex:
            last = ex
            time.sleep(0.05)
    raise RuntimeError("could not connect to 127.0.0.1:%d: %r" % (port, last))


def parse_output_lines(out):
    lines = out.decode("utf-8", "replace").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if lines and lines[-1] == "0":
        lines.pop()
    return lines


def peer_cn(sock):
    cert = sock.getpeercert()
    for rdn in cert.get("subject", ()):
        for key, value in rdn:
            if key == "commonName":
                return value
    return ""


def make_client_ctx(client_cert=None, check_hostname=True, min_tls13=False):
    ctx = ssl.create_default_context(cafile=str(TMP / "ca.pem"))
    if min_tls13:
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    if not check_hostname:
        ctx.check_hostname = False
    if client_cert == "ok":
        ctx.load_cert_chain(str(TMP / "client_ok.pem"),
                            str(TMP / "client_ok.key"))
    elif client_cert == "bad":
        ctx.load_cert_chain(str(TMP / "client_bad.pem"),
                            str(TMP / "client_bad.key"))
    return ctx


def try_client(port, hostname="default.local", alpn=None, client_cert=None,
               check_hostname=True, min_tls13=False, send_msg=None,
               expect_reply=None):
    """Best-effort client connection for cases where either side may reject."""
    raw = connect_raw(port)
    ctx = make_client_ctx(client_cert, check_hostname, min_tls13)
    if alpn is not None:
        ctx.set_alpn_protocols(alpn)
    info = {"wrap_ok": False, "io_ok": False, "cn": None, "alpn": None,
            "reply": None, "error": None}
    try:
        sock = ctx.wrap_socket(raw, server_hostname=hostname)
        info["wrap_ok"] = True
        info["cn"] = peer_cn(sock)
        info["alpn"] = sock.selected_alpn_protocol()
        with sock:
            if send_msg is not None:
                sock.sendall(send_msg)
                info["reply"] = sock.recv(256)
                info["io_ok"] = True
    except Exception as ex:  # expected for negative handshake cases
        info["error"] = ex
    finally:
        try:
            raw.close()
        except Exception:
            pass
    if expect_reply is not None and info["reply"] != expect_reply:
        fail("client reply mismatch: %r expected %r (info=%r)" %
             (info["reply"], expect_reply, info))
    return info


# ---------------------------------------------------------------------------
# 1. Blocking listener suite: SNI/mTLS/ALPN, timeouts, resumption,
#    concurrent clients, close/cleanup. Driven by a single Python orchestrator.
# ---------------------------------------------------------------------------
BLOCK_SRC = r'''(anl 1
  (module tlsblocksuite)
  (import "__ROOT__/anlang/lib/std/tls.anl"
    (only listen_alpn listen_add_sni listen_set_client_ca accept send recv_or
          sni alpn_selected peer_cert_subject peer_cert_cn peer_cert_verified
          session_reused version last_error error_name (close tls_close)))
  (import "__ROOT__/anlang/lib/std/io.anl" (only println_bool println_i64))
  (import "__ROOT__/anlang/lib/std/string.anl" (only println_string length))
  (fn main (params) (ret u32) (effects io alloc)
    (let l (call listen_alpn "127.0.0.1" (const u32 __PORT_MAIN__) (const u32 16)
            "__TMP__/srv_default.pem" "__TMP__/srv_default.key" "h2,http/1.1"))
    (call println_bool (gt l (const i64 0)))
    (call println_bool (call listen_add_sni l "alt.local"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_bool (call listen_add_sni l "*.wild.local"
                        "__TMP__/srv_wild.pem" "__TMP__/srv_wild.key"))
    (call println_bool (call listen_add_sni l ""
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call listen_add_sni l "*.local"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_bool (call listen_add_sni l "bad..host"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_bool (call listen_add_sni l "bad host"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_bool (call listen_add_sni l "alt.local"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_bool (call listen_add_sni l "badpair.local"
                        "__TMP__/srv_default.pem" "__TMP__/srv_alt.key"))
    (call println_bool (call listen_add_sni l "missing.local"
                        "__TMP__/nope.pem" "__TMP__/nope.key"))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call listen_set_client_ca l "__TMP__/nope-ca.pem"
                        (const bool true)))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call listen_set_client_ca l "__TMP__/client_ca.pem"
                        (const bool true)))
    (call println_bool (call listen_add_sni (const i64 0) "alt.local"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call listen_set_client_ca (const i64 0)
                        "__TMP__/client_ca.pem" (const bool true)))
    (call println_string (call error_name (call last_error)))
    (call println_string (call peer_cert_cn (const i64 0)))
    (call println_bool (call peer_cert_verified (const i64 0)))
    (let c1 (call accept l (const i64 15000)))
    (call println_bool (gt c1 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (let c2 (call accept l (const i64 15000)))
    (call println_bool (gt c2 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (let c3 (call accept l (const i64 15000)))
    (call println_bool (gt c3 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (let c4 (call accept l (const i64 15000)))
    (call println_bool (gt c4 (const i64 0)))
    (call println_string (call sni c4))
    (call println_string (call alpn_selected c4))
    (call println_string (call peer_cert_subject c4))
    (call println_string (call peer_cert_cn c4))
    (call println_bool (call peer_cert_verified c4))
    (call println_string (call version c4))
    (call println_bool (call session_reused c4))
    (let m4 (call recv_or c4 (const u64 128) (const i64 15000) "fb"))
    (call println_string m4)
    (let s4 (call send c4 "pong-one" (const i64 15000)))
    (call println_bool (gt s4 (const i64 0)))
    (call tls_close c4)
    (let c5 (call accept l (const i64 15000)))
    (call println_bool (gt c5 (const i64 0)))
    (call println_string (call sni c5))
    (call println_string (call alpn_selected c5))
    (call println_string (call peer_cert_cn c5))
    (call println_bool (call peer_cert_verified c5))
    (let m5 (call recv_or c5 (const u64 128) (const i64 15000) "fb"))
    (call println_string m5)
    (let s5 (call send c5 "pong-two" (const i64 15000)))
    (call println_bool (gt s5 (const i64 0)))
    (call tls_close c5)
    (let c6 (call accept l (const i64 15000)))
    (call println_bool (gt c6 (const i64 0)))
    (call println_string (call sni c6))
    (call println_string (call alpn_selected c6))
    (call println_string (call peer_cert_cn c6))
    (call println_bool (call peer_cert_verified c6))
    (let m6 (call recv_or c6 (const u64 128) (const i64 15000) "fb"))
    (call println_string m6)
    (let s6 (call send c6 "pong-three" (const i64 15000)))
    (call println_bool (gt s6 (const i64 0)))
    (call tls_close c6)
    (let c7 (call accept l (const i64 15000)))
    (call println_bool (gt c7 (const i64 0)))
    (call println_bool (eq (call length (call sni c7)) (const u64 0)))
    (call println_string (call alpn_selected c7))
    (call println_string (call peer_cert_cn c7))
    (call println_bool (call peer_cert_verified c7))
    (let m7 (call recv_or c7 (const u64 128) (const i64 15000) "fb"))
    (call println_string m7)
    (let s7 (call send c7 "pong-four" (const i64 15000)))
    (call println_bool (gt s7 (const i64 0)))
    (call tls_close c7)
    (let c8 (call accept l (const i64 15000)))
    (call println_bool (gt c8 (const i64 0)))
    (call tls_close l)
    (call tls_close l)
    (call println_string (call sni c8))
    (let m8 (call recv_or c8 (const u64 128) (const i64 15000) "fb"))
    (call println_string m8)
    (let s8 (call send c8 "after-close" (const i64 15000)))
    (call println_bool (gt s8 (const i64 0)))
    (call tls_close c8)
    (let c9 (call accept l (const i64 100)))
    (call println_bool (gt c9 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call listen_add_sni l "x.local"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call listen_set_client_ca l "__TMP__/client_ca.pem"
                        (const bool true)))
    (call println_string (call error_name (call last_error)))
    (let l2 (call listen_alpn "127.0.0.1" (const u32 __PORT_RES__) (const u32 16)
             "__TMP__/srv_default.pem" "__TMP__/srv_default.key" "http/1.1"))
    (call println_bool (gt l2 (const i64 0)))
    (call println_bool (call listen_set_client_ca l2 "__TMP__/client_ca.pem"
                        (const bool false)))
    (let g1 (call accept l2 (const i64 15000)))
    (call println_bool (gt g1 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (let r1 (call accept l2 (const i64 20000)))
    (call println_bool (gt r1 (const i64 0)))
    (call println_bool (call session_reused r1))
    (call println_bool (call peer_cert_verified r1))
    (let rm1 (call recv_or r1 (const u64 128) (const i64 15000) "fb"))
    (call println_string rm1)
    (let rs1 (call send r1 "r-one" (const i64 15000)))
    (call println_bool (gt rs1 (const i64 0)))
    (call tls_close r1)
    (let r2 (call accept l2 (const i64 20000)))
    (call println_bool (gt r2 (const i64 0)))
    (call println_bool (call session_reused r2))
    (let rm2 (call recv_or r2 (const u64 128) (const i64 15000) "fb"))
    (call println_string rm2)
    (let rs2 (call send r2 "r-two" (const i64 15000)))
    (call println_bool (gt rs2 (const i64 0)))
    (call tls_close r2)
    (let o1 (call accept l2 (const i64 20000)))
    (call println_bool (gt o1 (const i64 0)))
    (let om (call recv_or o1 (const u64 128) (const i64 15000) "fb"))
    (call println_string om)
    (call println_string (call peer_cert_cn o1))
    (call println_bool (call peer_cert_verified o1))
    (let os (call send o1 "opt-ok" (const i64 15000)))
    (call println_bool (gt os (const i64 0)))
    (call tls_close o1)
    (let ci (const i64 0))
    (while (lt ci (const i64 4)) (do
      (let cc (call accept l2 (const i64 30000)))
      (call println_bool (gt cc (const i64 0)))
      (let cm (call recv_or cc (const u64 128) (const i64 15000) "fb"))
      (call println_bool (gt (call length cm) (const u64 0)))
      (let cs (call send cc cm (const i64 15000)))
      (call println_bool (gt cs (const i64 0)))
      (call tls_close cc)
      (set ci (add ci (const i64 1)))))
    (let t1 (call accept l2 (const i64 300)))
    (call println_bool (gt t1 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (call tls_close l2)
    (call tls_close l2)
    (call tls_close (const i64 0))
    (call tls_close (const i64 999999))
    (call println_bool (eq (call length (call peer_cert_cn (const i64 0)))
                           (const u64 0)))
    (call println_bool (call peer_cert_verified (const i64 0)))
    (return (const u32 0))))
'''

BLOCK_EXPECTED = [
    "true", "true", "true",
    "false", "invalid_argument",
    "false", "false", "false", "false", "false", "false",
    "invalid_argument",
    "false", "invalid_argument",
    "true",
    "false", "invalid_argument",
    "false", "invalid_argument",
    "",
    "false",
    "false", "timeout",
    "false", "verify_failed",
    "false", "verify_failed",
    "true", "default.local", "h2", "/CN=client-alpha", "client-alpha",
    "true", "TLSv1.3", "false", "one", "true",
    "true", "alt.local", "http/1.1", "client-alpha", "true", "two", "true",
    "true", "www.wild.local", "h2", "client-alpha", "true", "three", "true",
    "true", "true", "h2", "client-alpha", "true", "four", "true",
    "true", "default.local", "five", "true",
    "false", "invalid_argument",
    "false", "invalid_argument",
    "false", "invalid_argument",
    "true", "true",
    "false", "handshake_failed",
    "true", "false", "false", "s-one", "true",
    "true", "true", "s-two", "true",
    "true", "opt", "client-alpha", "true", "true",
]
BLOCK_EXPECTED += ["true", "true", "true"] * 4
BLOCK_EXPECTED += [
    "false", "timeout",
    "true", "false",
]


def run_block_suite(native):
    port_main = free_port()
    port_res = free_port()
    src_text = (BLOCK_SRC
                .replace("__ROOT__", str(ROOT))
                .replace("__TMP__", str(TMP))
                .replace("__PORT_MAIN__", str(port_main))
                .replace("__PORT_RES__", str(port_res)))
    src = TMP / ("block_suite_%s.anl" % ("n" if native else "i"))
    src.write_text(src_text)
    cmd = prepare_cmd("block_suite", native, src)
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    stalled = None
    try:
        # 1: TCP connect without any TLS bytes -> handshake timeout.
        stalled = connect_raw(port_main)
        # 2: missing client certificate (queued behind the stalled client).
        try_client(port_main, client_cert=None, alpn=["http/1.1"])
        # 3: client certificate signed by an untrusted CA.
        try_client(port_main, client_cert="bad", alpn=["http/1.1"])
        # 4: valid default SNI, mTLS, server-preferred ALPN h2.
        info = try_client(port_main, "default.local", ["http/1.1", "h2"],
                          "ok", send_msg=b"one", expect_reply=b"pong-one")
        if info["cn"] != "srv-default" or info["alpn"] != "h2":
            fail("block default SNI client info: %r" % (info,))
        # 5: exact SNI alt.local selects alt cert, single ALPN http/1.1.
        info = try_client(port_main, "alt.local", ["http/1.1"],
                          "ok", send_msg=b"two", expect_reply=b"pong-two")
        if info["cn"] != "srv-alt" or info["alpn"] != "http/1.1":
            fail("block alt SNI client info: %r" % (info,))
        # 6: wildcard SNI selects wildcard cert.
        info = try_client(port_main, "www.wild.local", ["http/1.1", "h2"],
                          "ok", send_msg=b"three", expect_reply=b"pong-three")
        if info["cn"] != "srv-wild" or info["alpn"] != "h2":
            fail("block wildcard SNI client info: %r" % (info,))
        # 7: no SNI -> default cert fallback, no hostname check.
        info = try_client(port_main, None, ["http/1.1", "h2"], "ok",
                          check_hostname=False, send_msg=b"four",
                          expect_reply=b"pong-four")
        if info["cn"] != "srv-default" or info["alpn"] != "h2":
            fail("block no-SNI client info: %r" % (info,))
        # 8: listener closes while accepted connection is still usable.
        info = try_client(port_main, "default.local", ["http/1.1"], "ok",
                          send_msg=b"five", expect_reply=b"after-close")
        if info["cn"] != "srv-default" or not info["io_ok"]:
            fail("block post-close connection info: %r" % (info,))
        try:
            stalled.close()
        except Exception:
            pass
        stalled = None

        # 10: plaintext garbage on the non-mTLS listener -> handshake failed.
        raw = connect_raw(port_res)
        try:
            raw.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            raw.shutdown(socket.SHUT_WR)
            raw.settimeout(1.0)
            try:
                raw.recv(16)
            except Exception:
                pass
        finally:
            raw.close()

        # 11: blocking server session issuance and resumption.
        ctx = make_client_ctx(min_tls13=True)
        ctx.set_alpn_protocols(["http/1.1"])
        sess = None
        for idx, msg in enumerate((b"s-one", b"s-two")):
            raw = connect_raw(port_res)
            with ctx.wrap_socket(raw, server_hostname="default.local",
                                 session=sess) as s:
                if s.session_reused != (idx == 1):
                    fail("block client session_reused idx=%d" % idx)
                s.sendall(msg)
                reply = s.recv(128)
                if reply != (b"r-one" if idx == 0 else b"r-two"):
                    fail("block session reply: %r" % (reply,))
                sess = s.session
        if sess is None:
            fail("block client did not receive a session ticket")

        # Optional mTLS client presenting a trusted certificate.
        info = try_client(port_res, "default.local", ["http/1.1"], "ok",
                          send_msg=b"opt", expect_reply=b"opt-ok")
        if info["cn"] != "srv-default" or not info["io_ok"]:
            fail("block optional-mTLS client info: %r" % (info,))

        # 12: four concurrent clients queued against the blocking accept loop.
        results = [None] * 4
        errors = []

        def worker(i):
            try:
                raw = connect_raw(port_res)
                wctx = make_client_ctx(min_tls13=True)
                wctx.set_alpn_protocols(["http/1.1"])
                with wctx.wrap_socket(raw, server_hostname="default.local") as s:
                    payload = b"conc%d" % i
                    s.sendall(payload)
                    got = s.recv(128)
                    results[i] = (s.session_reused, got)
                    if got != payload:
                        raise RuntimeError("concurrent client %d reply %r" %
                                           (i, got))
            except Exception as ex:
                errors.append(ex)

        threads = [threading.Thread(target=worker, args=(i,), daemon=True)
                   for i in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(timeout=120)
        if errors:
            fail("concurrent client errors: %r" % (errors,))
        if any(results[i] is None for i in range(4)):
            fail("concurrent clients incomplete: %r" % (results,))
    finally:
        if stalled is not None:
            try:
                stalled.close()
            except Exception:
                pass
        try:
            out, err = proc.communicate(timeout=300)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            fail("block suite timed out; partial out=%r err=%s" %
                 (out, err.decode("utf-8", "replace")))
    expected = ("\n".join(BLOCK_EXPECTED) + "\n").encode()
    actual = normalize_output(out, expected)
    if proc.returncode != 0 or actual != expected:
        # Show a compact first-difference diagnostic.
        got_lines = parse_output_lines(out)
        diff = "lines got=%d expected=%d" % (len(got_lines),
                                             len(BLOCK_EXPECTED))
        for i in range(min(len(got_lines), len(BLOCK_EXPECTED))):
            if got_lines[i] != BLOCK_EXPECTED[i]:
                diff += "; first mismatch line %d got=%r expected=%r" % (
                    i + 1, got_lines[i], BLOCK_EXPECTED[i])
                break
        fail("block suite %s failed rc=%s %s err=%s" %
             ("native" if native else "interp", proc.returncode, diff,
              err.decode("utf-8", "replace")))


# ---------------------------------------------------------------------------
# 2. Stepwise memory-BIO server suite: shared ctx SNI/mTLS/ALPN, interleaved
#    concurrent handshakes, negative handshakes, session resumption, cleanup.
# ---------------------------------------------------------------------------
STEP_SRC = r'''(anl 1
  (module tlsstepsuite)
  (import "__ROOT__/anlang/lib/std/tls.anl"
    (only server_ctx_new server_ctx_add_sni server_ctx_set_client_ca
          server_ctx_free server_new handshake_step handshake_done read_step
          write_step take_out sni alpn_selected peer_cert_cn peer_cert_verified
          session_reused version last_error error_name (close tls_close)))
  (import "__ROOT__/anlang/lib/std/net.anl"
    (only tcp_listen tcp_accept send recv_or (close net_close)))
  (import "__ROOT__/anlang/lib/std/io.anl" (only println_bool println_i64))
  (import "__ROOT__/anlang/lib/std/string.anl" (only println_string length))
  (fn drive_hs
    (params (h i64) (sock i64)) (ret i64) (effects io alloc)
    (let out (call handshake_step h ""))
    (let code (call last_error))
    (if (gt (call length out) (const u64 0))
      (do (let z1 (call send sock out (const i64 30000)))
          (if (and (eq code (const i64 0)) (le z1 (const i64 0)))
            (do (set code (const i64 8))) (do)))
      (do))
    (let iters (const u64 0))
    (while (and (and (eq code (const i64 0)) (not (call handshake_done h)))
                (lt iters (const u64 600))) (do
      (let chunk (call recv_or sock (const u64 16384) (const i64 30000) ""))
      (if (eq (call length chunk) (const u64 0))
        (do (set code (const i64 9)))
        (do
          (set out (call handshake_step h chunk))
          (set code (call last_error))
          (if (gt (call length out) (const u64 0))
            (do (let z2 (call send sock out (const i64 30000)))
                (if (and (eq code (const i64 0)) (le z2 (const i64 0)))
                  (do (set code (const i64 8))) (do)))
            (do))))
      (set iters (add iters (const u64 1)))))
    (if (and (eq code (const i64 0)) (not (call handshake_done h)))
      (do (set code (const i64 9))) (do))
    (return code))
  (fn pump_step
    (params (h i64) (sock i64)) (ret unit) (effects io alloc)
    (if (not (call handshake_done h))
      (do
        (let chunk (call recv_or sock (const u64 16384) (const i64 100) ""))
        (if (gt (call length chunk) (const u64 0))
          (do
            (let out (call handshake_step h chunk))
            (if (gt (call length out) (const u64 0))
              (do (let z3 (call send sock out (const i64 30000))) (const unit))
              (do)))
          (do)))
      (do))
    (return (const unit)))
  (fn read_until
    (params (h i64) (sock i64) (want u64)) (ret string) (effects io alloc)
    (let got "")
    (let iters (const u64 0))
    (while (and (lt (call length got) want) (lt iters (const u64 300))) (do
      (let chunk (call recv_or sock (const u64 16384) (const i64 200) ""))
      (let part (call read_step h chunk))
      (if (gt (call length part) (const u64 0))
        (do (set got (str.concat got part))) (do))
      (set iters (add iters (const u64 1)))))
    (return got))
  (fn main (params) (ret u32) (effects io alloc)
    (let ctx (call server_ctx_new "__TMP__/srv_default.pem"
              "__TMP__/srv_default.key" "h2,http/1.1"))
    (call println_bool (gt ctx (const i64 0)))
    (call println_bool (call server_ctx_add_sni ctx "alt.local"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_bool (call server_ctx_add_sni ctx "*.wild.local"
                        "__TMP__/srv_wild.pem" "__TMP__/srv_wild.key"))
    (call println_bool (call server_ctx_add_sni ctx "alt.local"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call server_ctx_add_sni ctx "*.local"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_bool (call server_ctx_add_sni ctx "badpair.local"
                        "__TMP__/srv_default.pem" "__TMP__/srv_alt.key"))
    (call println_bool (call server_ctx_set_client_ca ctx "__TMP__/nope-ca.pem"
                        (const bool true)))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call server_ctx_set_client_ca ctx "__TMP__/client_ca.pem"
                        (const bool true)))
    (call println_bool (call server_ctx_add_sni (const i64 0) "x.local"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call server_ctx_set_client_ca (const i64 0)
                        "__TMP__/client_ca.pem" (const bool true)))
    (call println_string (call error_name (call last_error)))
    (let hbad (call server_new ctx))
    (call println_bool (gt hbad (const i64 0)))
    (let badout (call handshake_step hbad "GET / HTTP/1.1\r\n\r\n"))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call handshake_done hbad))
    (let badout2 (call handshake_step hbad ""))
    (call println_string (call error_name (call last_error)))
    (call println_bool (eq (call length (call peer_cert_cn hbad))
                           (const u64 0)))
    (call tls_close hbad)
    (call tls_close hbad)
    (call println_bool (eq (call length (call version hbad))
                           (const u64 0)))
    (let lst (call tcp_listen "127.0.0.1" (const u32 __PORT__) (const u32 16)))
    (call println_bool (gt lst (const i64 0)))
    (let s1 (call tcp_accept lst (const i64 30000)))
    (let s2 (call tcp_accept lst (const i64 30000)))
    (call println_bool (and (gt s1 (const i64 0)) (gt s2 (const i64 0))))
    (let h1 (call server_new ctx))
    (let h2 (call server_new ctx))
    (call println_bool (and (gt h1 (const i64 0)) (gt h2 (const i64 0))))
    (let d1 (const bool false))
    (let d2 (const bool false))
    (let iters (const u64 0))
    (while (and (lt iters (const u64 600)) (or (not d1) (not d2))) (do
      (if (not d1) (do (call pump_step h1 s1)) (do))
      (if (not d2) (do (call pump_step h2 s2)) (do))
      (set d1 (call handshake_done h1))
      (set d2 (call handshake_done h2))
      (set iters (add iters (const u64 1)))))
    (call println_bool (and (call handshake_done h1) (call handshake_done h2)))
    (call println_string (call sni h1))
    (call println_string (call alpn_selected h1))
    (call println_string (call peer_cert_cn h1))
    (call println_bool (call peer_cert_verified h1))
    (call println_string (call version h1))
    (call println_string (call sni h2))
    (call println_string (call alpn_selected h2))
    (call println_string (call peer_cert_cn h2))
    (call println_bool (call peer_cert_verified h2))
    (let m1 (call read_until h1 s1 (const u64 6)))
    (call println_string m1)
    (let w1 (call write_step h1 "echo-1"))
    (let z4 (call send s1 w1 (const i64 30000)))
    (let m2 (call read_until h2 s2 (const u64 6)))
    (call println_string m2)
    (let w2 (call write_step h2 "echo-2"))
    (let z5 (call send s2 w2 (const i64 30000)))
    (call println_bool (and (gt z4 (const i64 0)) (gt z5 (const i64 0))))
    (call tls_close h1)
    (call tls_close h2)
    (call net_close s1)
    (call net_close s2)
    (let s3 (call tcp_accept lst (const i64 20000)))
    (call println_bool (gt s3 (const i64 0)))
    (let h3 (call server_new ctx))
    (let code3 (call drive_hs h3 s3))
    (call println_i64 code3)
    (call println_string (call error_name code3))
    (call tls_close h3)
    (call net_close s3)
    (let s4 (call tcp_accept lst (const i64 20000)))
    (call println_bool (gt s4 (const i64 0)))
    (let h4 (call server_new ctx))
    (let code4 (call drive_hs h4 s4))
    (call println_i64 code4)
    (call println_string (call error_name code4))
    (call tls_close h4)
    (call net_close s4)
    (let s5 (call tcp_accept lst (const i64 20000)))
    (call println_bool (gt s5 (const i64 0)))
    (let h5 (call server_new ctx))
    (let code5 (call drive_hs h5 s5))
    (call println_i64 code5)
    (call println_string (call error_name code5))
    (call tls_close h5)
    (call net_close s5)
    (let s6 (call tcp_accept lst (const i64 20000)))
    (call println_bool (gt s6 (const i64 0)))
    (let h6 (call server_new ctx))
    (let code6 (call drive_hs h6 s6))
    (call println_i64 code6)
    (call println_bool (call session_reused h6))
    (let m6 (call read_until h6 s6 (const u64 3)))
    (call println_string m6)
    (let w6 (call write_step h6 "rs1"))
    (let z6 (call send s6 w6 (const i64 30000)))
    (call println_bool (gt z6 (const i64 0)))
    (call tls_close h6)
    (call net_close s6)
    (let s7 (call tcp_accept lst (const i64 20000)))
    (call println_bool (gt s7 (const i64 0)))
    (let h7 (call server_new ctx))
    (let code7 (call drive_hs h7 s7))
    (call println_i64 code7)
    (call println_bool (call session_reused h7))
    (let m7 (call read_until h7 s7 (const u64 3)))
    (call println_string m7)
    (let w7 (call write_step h7 "rs2"))
    (let z7 (call send s7 w7 (const i64 30000)))
    (call println_bool (gt z7 (const i64 0)))
    (call tls_close h7)
    (call net_close s7)
    (let h8 (call server_new ctx))
    (call println_bool (gt h8 (const i64 0)))
    (call server_ctx_free ctx)
    (call server_ctx_free ctx)
    (call tls_close h8)
    (let h9 (call server_new ctx))
    (call println_bool (gt h9 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call server_ctx_add_sni ctx "again.local"
                        "__TMP__/srv_alt.pem" "__TMP__/srv_alt.key"))
    (call println_string (call error_name (call last_error)))
    (call net_close lst)
    (call net_close lst)
    (let s9 (call tcp_accept lst (const i64 100)))
    (call println_bool (gt s9 (const i64 0)))
    (return (const u32 0))))
'''

STEP_EXPECTED = [
    "true", "true", "true",
    "false", "invalid_argument",
    "false", "false",
    "false", "invalid_argument",
    "true",
    "false", "invalid_argument",
    "false", "invalid_argument",
    "true", "handshake_failed", "false", "handshake_failed", "true", "true",
    "true",
    "true",
    "true",
    "true",
    "alt.local", "http/1.1", "client-alpha", "true", "TLSv1.3",
    "www.wild.local", "h2", "client-alpha", "true",
    "step-1", "step-2", "true",
    "true", "4", "handshake_failed",
    "true", "5", "verify_failed",
    "true", "5", "verify_failed",
    "true", "0", "false", "ms1", "true",
    "true", "0", "true", "ms2", "true",
    "true",
    "false", "invalid_argument",
    "false", "invalid_argument",
    "false",
]


def run_step_suite(native):
    port = free_port()
    src_text = (STEP_SRC
                .replace("__ROOT__", str(ROOT))
                .replace("__TMP__", str(TMP))
                .replace("__PORT__", str(port)))
    src = TMP / ("step_suite_%s.anl" % ("n" if native else "i"))
    src.write_text(src_text)
    cmd = prepare_cmd("step_suite", native, src)
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    thread_results = {}
    thread_errors = []
    try:
        # Two raw connections are queued in a known order, then wrapped and
        # handshaked concurrently while the AnLang server pumps both memory-BIO
        # state machines alternately.
        raw1 = connect_raw(port)
        raw2 = connect_raw(port)

        def concurrent_client(idx, raw, hostname, alpn_list, msg, expect_alpn,
                              expect_cn, expect_reply):
            try:
                ctx = make_client_ctx("ok", min_tls13=True)
                ctx.set_alpn_protocols(alpn_list)
                with ctx.wrap_socket(raw, server_hostname=hostname) as s:
                    thread_results[idx] = (peer_cn(s),
                                           s.selected_alpn_protocol())
                    if thread_results[idx] != (expect_cn, expect_alpn):
                        raise RuntimeError("step concurrent client %d info %r" %
                                           (idx, thread_results[idx]))
                    s.sendall(msg)
                    reply = s.recv(128)
                    if reply != expect_reply:
                        raise RuntimeError("step concurrent client %d reply %r" %
                                           (idx, reply))
            except Exception as ex:
                thread_errors.append(ex)

        t1 = threading.Thread(
            target=concurrent_client,
            args=(1, raw1, "alt.local", ["http/1.1"], b"step-1", "http/1.1",
                  "srv-alt", b"echo-1"), daemon=True)
        t2 = threading.Thread(
            target=concurrent_client,
            args=(2, raw2, "www.wild.local", ["http/1.1", "h2"], b"step-2",
                  "h2", "srv-wild", b"echo-2"), daemon=True)
        t1.start()
        t2.start()
        t1.join(timeout=120)
        t2.join(timeout=120)
        if thread_errors:
            fail("step concurrent client errors: %r" % (thread_errors,))
        if set(thread_results) != {1, 2}:
            fail("step concurrent results: %r" % (thread_results,))

        # ALPN mismatch: server must fail the handshake.
        try_client(port, "default.local", ["bogus"], "ok")
        # Missing client certificate (mTLS required).
        try_client(port, "default.local", ["http/1.1"], None)
        # Client certificate signed by an untrusted CA.
        try_client(port, "default.local", ["http/1.1"], "bad")

        # Stepwise session resumption pair (shared ctx, mTLS client cert).
        ctx = make_client_ctx("ok", min_tls13=True)
        ctx.set_alpn_protocols(["http/1.1"])
        sess = None
        for idx, msg in enumerate((b"ms1", b"ms2")):
            raw = connect_raw(port)
            with ctx.wrap_socket(raw, server_hostname="default.local",
                                 session=sess) as s:
                if s.session_reused != (idx == 1):
                    fail("step client session_reused idx=%d" % idx)
                s.sendall(msg)
                reply = s.recv(128)
                if reply != (b"rs1" if idx == 0 else b"rs2"):
                    fail("step session reply: %r" % (reply,))
                sess = s.session
        if sess is None:
            fail("step client did not receive a session ticket")
    finally:
        try:
            out, err = proc.communicate(timeout=300)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            fail("step suite timed out; partial out=%r err=%s" %
                 (out, err.decode("utf-8", "replace")))
    expected = ("\n".join(STEP_EXPECTED) + "\n").encode()
    actual = normalize_output(out, expected)
    if proc.returncode != 0 or actual != expected:
        got_lines = parse_output_lines(out)
        diff = "lines got=%d expected=%d" % (len(got_lines),
                                             len(STEP_EXPECTED))
        for i in range(min(len(got_lines), len(STEP_EXPECTED))):
            if got_lines[i] != STEP_EXPECTED[i]:
                diff += "; first mismatch line %d got=%r expected=%r" % (
                    i + 1, got_lines[i], STEP_EXPECTED[i])
                break
        fail("step suite %s failed rc=%s %s err=%s" %
             ("native" if native else "interp", proc.returncode, diff,
              err.decode("utf-8", "replace")))


# ---------------------------------------------------------------------------
# Run both suites on interpreter and native backends.
# ---------------------------------------------------------------------------
for use_native in (False, True):
    try:
        run_block_suite(use_native)
        run_step_suite(use_native)
    except Exception as ex:
        fail("%s suite error: %s" % ("native" if use_native else "interp", ex))

print("tls server suite smoke ok")
