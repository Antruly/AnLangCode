#!/usr/bin/env python3
"""TLS handshake lifecycle smoke test.

Covers the stepwise memory-BIO handshake API over a caller-owned transport,
session ticket save/restore and resumption, SNI and ALPN, hostname and chain
verification (self-signed local trust anchor, wrong host, untrusted CA,
expired, not-yet-valid), handshake deadlines, and blocking session hooks on
both interpreter and native backends. All certificates are generated locally
in a temporary directory; no external network is used.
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
TMP = Path(tempfile.mkdtemp(prefix="anltlshs-"))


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
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ---------------------------------------------------------------------------
# Local throwaway PKI (never committed).
# ---------------------------------------------------------------------------
ext_leaf = write_cnf(
    "ext_leaf.cnf",
    "basicConstraints=critical,CA:FALSE\n"
    "keyUsage=critical,digitalSignature,keyEncipherment\n"
    "extendedKeyUsage=serverAuth\n"
    "subjectAltName=DNS:localhost,IP:127.0.0.1\n"
    "subjectKeyIdentifier=hash\n"
    "authorityKeyIdentifier=keyid,issuer\n",
)
ext_misc = write_cnf(
    "ext_misc.cnf",
    "basicConstraints=critical,CA:FALSE\n"
    "keyUsage=critical,digitalSignature,keyEncipherment\n"
    "extendedKeyUsage=serverAuth\n"
    "subjectAltName=DNS:otherhost\n"
    "subjectKeyIdentifier=hash\n"
    "authorityKeyIdentifier=keyid,issuer\n",
)

openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key",
        "-out", "ca.pem", "-days", "2", "-subj", "/CN=AnLang Handshake Root CA",
        "-addext", "basicConstraints=critical,CA:TRUE,pathlen:1",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        "-addext", "subjectKeyIdentifier=hash",
        "-addext", "authorityKeyIdentifier=keyid:always")
openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca2.key",
        "-out", "ca2.pem", "-days", "2", "-subj", "/CN=Other Root CA",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "subjectKeyIdentifier=hash",
        "-addext", "authorityKeyIdentifier=keyid:always")

openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf.key",
        "-out", "leaf.csr", "-subj", "/CN=localhost")
openssl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
        "-CAcreateserial", "-out", "leaf.pem", "-days", "2", "-sha256",
        "-extfile", str(ext_leaf))

openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "misc.key",
        "-out", "misc.csr", "-subj", "/CN=otherhost")
openssl("x509", "-req", "-in", "misc.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
        "-CAcreateserial", "-out", "misc.pem", "-days", "2", "-sha256",
        "-extfile", str(ext_misc))

# A self-signed local test server certificate used directly as trust anchor.
openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "self.key",
        "-out", "self.pem", "-days", "2", "-subj", "/CN=localhost",
        "-addext", "basicConstraints=critical,CA:FALSE",
        "-addext", "keyUsage=critical,digitalSignature,keyEncipherment",
        "-addext", "extendedKeyUsage=serverAuth",
        "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
        "-addext", "subjectKeyIdentifier=hash",
        "-addext", "authorityKeyIdentifier=keyid:always")

# Expired and not-yet-valid certificates signed through `openssl ca` with an
# explicit validity window (portable across OpenSSL 3 and 4).
(TMP / "newcerts").mkdir()
(TMP / "index.txt").write_text("")
(TMP / "index.txt.attr").write_text("unique_subject = no\n")
(TMP / "serial").write_text("1000\n")
write_cnf(
    "ca.cnf",
    "[ ca ]\n"
    "default_ca = CA_default\n"
    "[ CA_default ]\n"
    "dir = " + str(TMP) + "\n"
    "database = $dir/index.txt\n"
    "new_certs_dir = $dir/newcerts\n"
    "certificate = $dir/ca.pem\n"
    "private_key = $dir/ca.key\n"
    "serial = $dir/serial\n"
    "default_md = sha256\n"
    "policy = policy_any\n"
    "x509_extensions = usr_cert\n"
    "copy_extensions = copy\n"
    "[ policy_any ]\n"
    "commonName = supplied\n"
    "[ usr_cert ]\n"
    "basicConstraints = critical,CA:FALSE\n"
    "keyUsage = critical,digitalSignature,keyEncipherment\n"
    "extendedKeyUsage = serverAuth\n"
    "subjectAltName = DNS:localhost,IP:127.0.0.1\n"
    "subjectKeyIdentifier = hash\n"
    "authorityKeyIdentifier = keyid,issuer\n",
)
for stem, start, end in (("expired", "20200101000000Z", "20200102000000Z"),
                         ("future", "20990101000000Z", "21000101000000Z")):
    openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", stem + ".key",
            "-out", stem + ".csr", "-subj", "/CN=localhost")
    openssl("ca", "-batch", "-config", "ca.cnf", "-cert", "ca.pem",
            "-keyfile", "ca.key", "-in", stem + ".csr", "-out", stem + ".pem",
            "-startdate", start, "-enddate", end)
openssl("x509", "-in", "expired.pem", "-noout", "-startdate", "-enddate")


# ---------------------------------------------------------------------------
# Harness helpers
# ---------------------------------------------------------------------------
def normalize_output(out, expected):
    if out == expected + b"0\n":
        return expected
    return out


def run_mode(name, native, src_path, expected, timeout=120):
    if isinstance(expected, str):
        expected = expected.encode()
    if native:
        exe = TMP / (name + "_bin")
        rb = subprocess.run([str(ANLANG), "build", str(src_path), "-o", str(exe)],
                            cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=180)
        if rb.returncode != 0:
            fail("%s native build failed: %s" %
                 (name, rb.stderr.decode("utf-8", "replace")))
        cmd = [str(exe)]
    else:
        cmd = [str(ANLANG), "run", str(src_path)]
    r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=timeout)
    out = normalize_output(r.stdout, expected)
    if r.returncode != 0 or out != expected:
        fail("%s %s failed rc=%s out=%r expected=%r err=%s" %
             (name, "native" if native else "interp", r.returncode, out,
              expected, r.stderr.decode("utf-8", "replace")))
    return r


def start_echo_server(cert, key, alpn=None, sni_box=None, count=1,
                      min_tls=ssl.TLSVersion.TLSv1_3):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    if min_tls is not None:
        ctx.minimum_version = min_tls
    ctx.load_cert_chain(str(cert), str(key))
    if alpn is not None:
        ctx.set_alpn_protocols(alpn)
    if sni_box is not None:
        def sni_cb(sslobj, server_name, c):
            sni_box.append(server_name)
            return None
        ctx.sni_callback = sni_cb
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(max(4, count))
    port = srv.getsockname()[1]
    box = {"info": [], "data": [], "error": None}

    def worker():
        try:
            for _ in range(count):
                srv.settimeout(120.0)
                conn, _ = srv.accept()
                conn.settimeout(30.0)
                with ctx.wrap_socket(conn, server_side=True) as s:
                    box["info"].append({
                        "version": s.version(),
                        "alpn": s.selected_alpn_protocol(),
                        "reused": s.session_reused,
                    })
                    data = s.recv(256)
                    box["data"].append(data)
                    s.sendall(b"pong:" + data)
        except Exception as ex:  # negative tests expect client aborts
            box["error"] = ex
        finally:
            try:
                srv.close()
            except Exception:
                pass

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    return port, th, box


def tls_handshake_helpers():
    return r'''
  (fn drive_hs
    (params (h i64) (sock i64)) (ret i64) (effects io alloc)
    (let out (call handshake_step h ""))
    (let code (call last_error))
    (if (and (eq code (const i64 0)) (gt (call length out) (const u64 0)))
      (do (let sa (call send sock out (const i64 3000)))
          (if (lt sa (const i64 0)) (do (set code (const i64 8))) (do)))
      (do))
    (let iters (const u64 0))
    (while (and (and (eq code (const i64 0)) (not (call handshake_done h))) (lt iters (const u64 64))) (do
      (let chunk (call recv_or sock (const u64 16384) (const i64 3000) ""))
      (if (eq (call length chunk) (const u64 0))
        (do (set code (const i64 9)))
        (do
          (set out (call handshake_step h chunk))
          (set code (call last_error))
          (if (and (eq code (const i64 0)) (gt (call length out) (const u64 0)))
            (do (let sb (call send sock out (const i64 3000)))
                (if (lt sb (const i64 0)) (do (set code (const i64 8))) (do)))
            (do))))
      (set iters (add iters (const u64 1)))))
    (if (and (eq code (const i64 0)) (not (call handshake_done h))) (do (set code (const i64 9))) (do))
    (return code))
  (fn read_until
    (params (h i64) (sock i64) (want u64)) (ret string) (effects io alloc)
    (let got "")
    (let iters (const u64 0))
    (while (and (lt (call length got) want) (lt iters (const u64 32))) (do
      (let chunk (call recv_or sock (const u64 16384) (const i64 2000) ""))
      (if (gt (call length chunk) (const u64 0))
        (do
          (let part (call read_step h chunk))
          (if (gt (call length part) (const u64 0))
            (do (set got (str.concat got part)))
            (do)))
        (do))
      (set iters (add iters (const u64 1)))))
    (return got))
'''


# ---------------------------------------------------------------------------
# 1. Stepwise memory-BIO client: SNI/ALPN, TLS 1.3 roundtrip, ticket reuse.
# ---------------------------------------------------------------------------
client_src = TMP / "hs_mem_client.anl"
client_src.write_text(f'''(anl 1
  (module hs_mem_client)
  (import "{ROOT}/anlang/lib/std/tls.anl"
    (only client_new handshake_step handshake_done read_step write_step take_out
          last_error error_name session_ticket session_set session_reused version
          cipher alpn_selected sni set_deadline deadline_remaining
          (close tls_close)))
  (import "{ROOT}/anlang/lib/std/net.anl"
    (only tcp_connect send recv_or (close net_close)))
  (import "{ROOT}/anlang/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/anlang/lib/std/string.anl" (only println_string length equals))
{tls_handshake_helpers()}
  (fn main (params) (ret u32) (effects io alloc)
    (let h1 (call client_new "localhost" "{TMP}/ca.pem" (const bool true) "h2,http/1.1"))
    (call println_bool (gt h1 (const i64 0)))
    (let s1 (call tcp_connect "127.0.0.1" (const u32 {{port1}}) (const i64 3000)))
    (call println_bool (gt s1 (const i64 0)))
    (let c1 (call drive_hs h1 s1))
    (call println_i64 c1)
    (call println_bool (call handshake_done h1))
    (call println_string (call version h1))
    (call println_string (call alpn_selected h1))
    (call println_bool (call session_reused h1))
    (call println_string (call sni h1))
    (call println_bool (gt (call length (call cipher h1)) (const u64 0)))
    (let enc1 (call write_step h1 "hello"))
    (call println_bool (gt (call length enc1) (const u64 0)))
    (let sr1 (call send s1 enc1 (const i64 3000)))
    (call println_bool (gt sr1 (const i64 0)))
    (let r1 (call read_until h1 s1 (const u64 10)))
    (call println_string r1)
    (let t1 (call session_ticket h1))
    (call println_bool (gt (call length t1) (const u64 0)))
    (call tls_close h1)
    (call tls_close h1)
    (call println_bool (call equals (call version h1) ""))
    (call println_bool (call session_reused h1))
    (call net_close s1)
    (let h2 (call client_new "localhost" "{TMP}/ca.pem" (const bool true) "http/1.1"))
    (call println_bool (gt h2 (const i64 0)))
    (call println_bool (call session_set h2 t1))
    (let s2 (call tcp_connect "127.0.0.1" (const u32 {{port1}}) (const i64 3000)))
    (let c2 (call drive_hs h2 s2))
    (call println_i64 c2)
    (call println_bool (call handshake_done h2))
    (call println_bool (call session_reused h2))
    (let enc2 (call write_step h2 "again"))
    (call println_bool (gt (call length enc2) (const u64 0)))
    (let sr2 (call send s2 enc2 (const i64 3000)))
    (call println_bool (gt sr2 (const i64 0)))
    (let r2 (call read_until h2 s2 (const u64 10)))
    (call println_string r2)
    (call tls_close h2)
    (call net_close s2)
    (return (const u32 0))))
''')

client_expected = "\n".join([
    "true", "true", "0", "true", "TLSv1.3", "http/1.1", "false", "localhost",
    "true", "true", "true", "pong:hello", "true", "true", "false",
    "true", "true", "0", "true", "true", "true", "true", "pong:again",
]) + "\n"

for native in (False, True):
    sni_box = []
    port1, th, box = start_echo_server(TMP / "leaf.pem", TMP / "leaf.key",
                                       alpn=["http/1.1"], sni_box=sni_box,
                                       count=2)
    src = TMP / ("hs_mem_client_%s.anl" % ("n" if native else "i"))
    src.write_text(client_src.read_text().replace("{port1}", str(port1)))
    run_mode("hs_mem_client", native, src, client_expected)
    th.join(timeout=60)
    if box["error"] is not None:
        fail("memory client server error: %r" % (box["error"],))
    if sni_box != ["localhost", "localhost"]:
        fail("memory client SNI box: %r" % (sni_box,))
    if box["data"] != [b"hello", b"again"]:
        fail("memory client server data: %r" % (box["data"],))
    if len(box["info"]) != 2 or [i["reused"] for i in box["info"]] != [False, True]:
        fail("memory client server resumption info: %r" % (box["info"],))
    for info in box["info"]:
        if info["version"] != "TLSv1.3" or info["alpn"] != "http/1.1":
            fail("memory client server negotiated: %r" % (info,))


# ---------------------------------------------------------------------------
# 2. Stepwise memory-BIO server: shared ctx refcount, SNI/ALPN, Python client
#    session resumption.
# ---------------------------------------------------------------------------
server_src = TMP / "hs_mem_server.anl"
server_src.write_text(f'''(anl 1
  (module hs_mem_server)
  (import "{ROOT}/anlang/lib/std/tls.anl"
    (only server_ctx_new server_ctx_free server_new handshake_step handshake_done
          read_step write_step sni alpn_selected session_reused version
          last_error (close tls_close)))
  (import "{ROOT}/anlang/lib/std/net.anl"
    (only tcp_listen tcp_accept send recv_or (close net_close)))
  (import "{ROOT}/anlang/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/anlang/lib/std/string.anl" (only println_string length))
{tls_handshake_helpers()}
  (fn main (params) (ret u32) (effects io alloc)
    (let ctx (call server_ctx_new "{TMP}/leaf.pem" "{TMP}/leaf.key" "h2,http/1.1"))
    (call println_bool (gt ctx (const i64 0)))
    (let lst (call tcp_listen "127.0.0.1" (const u32 {{port2}}) (const u32 4)))
    (call println_bool (gt lst (const i64 0)))
    (let h1 (call server_new ctx))
    (let h2 (call server_new ctx))
    (call println_bool (gt h1 (const i64 0)))
    (call println_bool (gt h2 (const i64 0)))
    (call server_ctx_free ctx)
    (call server_ctx_free ctx)
    (let c1 (call tcp_accept lst (const i64 5000)))
    (call println_bool (gt c1 (const i64 0)))
    (let r1 (call drive_hs h1 c1))
    (call println_i64 r1)
    (call println_string (call version h1))
    (call println_string (call alpn_selected h1))
    (call println_string (call sni h1))
    (call println_bool (call session_reused h1))
    (let m1 (call read_until h1 c1 (const u64 16)))
    (call println_string m1)
    (let e1 (call write_step h1 "mem-pong"))
    (let z1 (call send c1 e1 (const i64 3000)))
    (call println_bool (gt z1 (const i64 0)))
    (call tls_close h1)
    (call net_close c1)
    (let c2 (call tcp_accept lst (const i64 5000)))
    (call println_bool (gt c2 (const i64 0)))
    (let r2 (call drive_hs h2 c2))
    (call println_i64 r2)
    (call println_string (call version h2))
    (call println_string (call alpn_selected h2))
    (call println_string (call sni h2))
    (call println_bool (call session_reused h2))
    (let m2 (call read_until h2 c2 (const u64 16)))
    (call println_string m2)
    (let e2 (call write_step h2 "mem-pong"))
    (let z2 (call send c2 e2 (const i64 3000)))
    (call println_bool (gt z2 (const i64 0)))
    (call tls_close h2)
    (call net_close c2)
    (call net_close lst)
    (return (const u32 0))))
''')

server_expected = "\n".join([
    "true", "true", "true", "true",
    "true", "0", "TLSv1.3", "http/1.1", "localhost", "false",
    "hello-mem-server", "true",
    "true", "0", "TLSv1.3", "http/1.1", "localhost", "true",
    "hello-mem-server", "true",
]) + "\n"

for native in (False, True):
    port2 = free_port()
    src = TMP / ("hs_mem_server_%s.anl" % ("n" if native else "i"))
    src.write_text(server_src.read_text().replace("{port2}", str(port2)))
    if native:
        exe = TMP / "hs_mem_server_bin"
        rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                            cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=180)
        if rb.returncode != 0:
            fail("hs_mem_server native build: " + rb.stderr.decode())
        cmd = [str(exe)]
    else:
        cmd = [str(ANLANG), "run", str(src)]
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    pctx = ssl.create_default_context(cafile=str(TMP / "ca.pem"))
    pctx.minimum_version = ssl.TLSVersion.TLSv1_3
    pctx.set_alpn_protocols(["http/1.1"])
    sess = None
    py_results = []
    py_error = None
    try:
        for msg in (b"hello-mem-server", b"hello-mem-server"):
            raw = None
            for _ in range(1200):
                try:
                    raw = socket.create_connection(("127.0.0.1", port2), timeout=1.0)
                    break
                except OSError:
                    time.sleep(0.05)
            if raw is None:
                raise RuntimeError("could not connect to memory server")
            raw.settimeout(30.0)
            with pctx.wrap_socket(raw, server_hostname="localhost", session=sess) as s:
                reused = s.session_reused
                ver = s.version()
                alpn = s.selected_alpn_protocol()
                s.sendall(msg)
                data = s.recv(128)
                sess = s.session
                py_results.append((reused, data, ver, alpn))
    except Exception as ex:
        py_error = ex
    out, err = proc.communicate(timeout=120)
    expected = server_expected.encode()
    out = normalize_output(out, expected)
    if py_error is not None:
        fail("hs_mem_server Python client error: %r" % (py_error,))
    if proc.returncode != 0 or out != expected:
        fail("hs_mem_server %s mismatch rc=%s out=%r err=%s" %
             ("native" if native else "interp", proc.returncode, out, err))
    if py_results != [
        (False, b"mem-pong", "TLSv1.3", "http/1.1"),
        (True, b"mem-pong", "TLSv1.3", "http/1.1"),
    ]:
        fail("hs_mem_server Python results: %r" % (py_results,))


# ---------------------------------------------------------------------------
# 3. Verification negatives, self-signed trust, ALPN mismatch, deadlines and
#    invalid call handling in the stepwise client.
# ---------------------------------------------------------------------------
NEG_SERVERS = [
    ("self", "self.pem", "self.key", None),
    ("wronghost", "misc.pem", "misc.key", None),
    ("untrusted", "leaf.pem", "leaf.key", None),
    ("expired", "expired.pem", "expired.key", None),
    ("future", "future.pem", "future.key", None),
    ("hostname", "leaf.pem", "leaf.key", None),
    ("alpn", "leaf.pem", "leaf.key", ["h2"]),
]


def start_negative_servers():
    ports = {}
    servers = []
    for tag, cert, key, alpn in NEG_SERVERS:
        p, th, box = start_echo_server(TMP / cert, TMP / key, alpn=alpn, count=1)
        ports[tag] = p
        servers.append((th, box))
    return ports, servers

neg_src = TMP / "hs_neg.anl"
neg_src.write_text(f'''(anl 1
  (module hs_neg)
  (import "{ROOT}/anlang/lib/std/tls.anl"
    (only client_new handshake_step handshake_done read_step write_step take_out
          last_error error_name session_ticket session_set version
          set_deadline deadline_remaining cert_verify_pem cert_error_name
          server_ctx_new server_ctx_free server_new (close tls_close)))
  (import "{ROOT}/anlang/lib/std/net.anl"
    (only tcp_connect send recv_or (close net_close)))
  (import "{ROOT}/anlang/lib/std/fs.anl" (only read_file_or))
  (import "{ROOT}/anlang/lib/std/time.anl" (only sleep_ms))
  (import "{ROOT}/anlang/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/anlang/lib/std/string.anl" (only println_string length equals))
{tls_handshake_helpers()}
  (fn try_verify
    (params (host string) (ca string) (port u32)) (ret i64) (effects io alloc)
    (let h (call client_new host ca (const bool true) ""))
    (if (le h (const i64 0)) (do (return (const i64 -1))) (do))
    (let sock (call tcp_connect "127.0.0.1" port (const i64 2000)))
    (if (le sock (const i64 0))
      (do (call tls_close h) (return (const i64 -2)))
      (do))
    (let code (call drive_hs h sock))
    (call net_close sock)
    (call tls_close h)
    (return code))
  (fn main (params) (ret u32) (effects io alloc)
    (let ca (call read_file_or "{TMP}/ca.pem" ""))
    (let ca2 (call read_file_or "{TMP}/ca2.pem" ""))
    (let leaf (call read_file_or "{TMP}/leaf.pem" ""))
    (let misc (call read_file_or "{TMP}/misc.pem" ""))
    (let expired (call read_file_or "{TMP}/expired.pem" ""))
    (let future (call read_file_or "{TMP}/future.pem" ""))
    (call println_string (call cert_error_name (call cert_verify_pem expired ca "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_pem future ca "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_pem misc ca "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_pem leaf ca2 "localhost" (const i64 -1))))
    (let hs (call client_new "localhost" "{TMP}/self.pem" (const bool true) ""))
    (call println_bool (gt hs (const i64 0)))
    (let ss (call tcp_connect "127.0.0.1" (const u32 {{self}}) (const i64 2000)))
    (let cs (call drive_hs hs ss))
    (call println_bool (eq cs (const i64 0)))
    (call println_bool (call handshake_done hs))
    (let es (call write_step hs "self"))
    (let rs (call send ss es (const i64 2000)))
    (let ms (call read_until hs ss (const u64 9)))
    (call println_string ms)
    (call tls_close hs)
    (call net_close ss)
    (let cw (call try_verify "localhost" "{TMP}/ca.pem" (const u32 {{wronghost}})))
    (call println_i64 cw)
    (call println_string (call error_name cw))
    (let cu (call try_verify "localhost" "{TMP}/ca2.pem" (const u32 {{untrusted}})))
    (call println_i64 cu)
    (call println_string (call error_name cu))
    (let ce (call try_verify "localhost" "{TMP}/ca.pem" (const u32 {{expired}})))
    (call println_i64 ce)
    (call println_string (call error_name ce))
    (let cf (call try_verify "localhost" "{TMP}/ca.pem" (const u32 {{future}})))
    (call println_i64 cf)
    (call println_string (call error_name cf))
    (let ch (call try_verify "wrong.example" "{TMP}/ca.pem" (const u32 {{hostname}})))
    (call println_i64 ch)
    (call println_string (call error_name ch))
    (let ha (call client_new "localhost" "{TMP}/ca.pem" (const bool true) "http/1.1"))
    (let sa (call tcp_connect "127.0.0.1" (const u32 {{alpn}}) (const i64 2000)))
    (let ca_code (call drive_hs ha sa))
    (call println_i64 ca_code)
    (call println_string (call error_name ca_code))
    (call net_close sa)
    (call tls_close ha)
    (let badh (call client_new "" "{TMP}/ca.pem" (const bool true) ""))
    (call println_bool (eq badh (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (let badctx (call server_ctx_new "" "" ""))
    (call println_bool (eq badctx (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (let badconn (call server_new (const i64 0)))
    (call println_bool (eq badconn (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (call server_ctx_free (const i64 0))
    (call tls_close (const i64 0))
    (let hm (call client_new "localhost" "{TMP}/ca.pem" (const bool false) ""))
    (call println_bool (call session_set hm "not-a-session"))
    (call println_string (call error_name (call last_error)))
    (let hd (call client_new "localhost" "{TMP}/ca.pem" (const bool true) ""))
    (call println_bool (call set_deadline hd (const i64 0)))
    (call println_i64 (call deadline_remaining hd))
    (let od (call handshake_step hd ""))
    (call println_bool (eq (call length od) (const u64 0)))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call handshake_done hd))
    (call tls_close hd)
    (let he (call client_new "localhost" "{TMP}/ca.pem" (const bool true) ""))
    (call println_bool (call set_deadline he (const i64 1000)))
    (call println_bool (gt (call deadline_remaining he) (const i64 0)))
    (call println_bool (call set_deadline he (const i64 1)))
    (call sleep_ms (const u64 25))
    (let oe (call handshake_step he ""))
    (call println_bool (eq (call length oe) (const u64 0)))
    (call println_string (call error_name (call last_error)))
    (call tls_close he)
    (let hc (call client_new "localhost" "{TMP}/ca.pem" (const bool false) ""))
    (call println_bool (call set_deadline hc (const i64 5000)))
    (call println_bool (gt (call deadline_remaining hc) (const i64 0)))
    (call println_bool (call set_deadline hc (const i64 -1)))
    (call println_bool (eq (call deadline_remaining hc) (const i64 -1)))
    (let oc (call handshake_step hc ""))
    (call println_bool (gt (call length oc) (const u64 0)))
    (call println_bool (call session_set hc "x"))
    (call println_string (call error_name (call last_error)))
    (call println_bool (call equals (call take_out hc) ""))
    (call println_bool (call handshake_done hc))
    (call tls_close hc)
    (call println_bool (call handshake_done (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (return (const u32 0))))
''')

neg_expected = "\n".join([
    "expired", "not_yet_valid", "hostname_mismatch", "untrusted_chain",
    "true", "true", "true", "pong:self",
    "5", "verify_failed",
    "5", "verify_failed",
    "5", "verify_failed",
    "5", "verify_failed",
    "5", "verify_failed",
    "4", "handshake_failed",
    "true", "invalid_argument",
    "true", "invalid_argument",
    "true", "invalid_argument",
    "false", "invalid_argument",
    "true", "0", "true", "timeout", "false",
    "true", "true", "true", "true", "timeout",
    "true", "true", "true", "true",
    "true", "false", "invalid_argument",
    "true", "false",
    "false", "invalid_argument",
]) + "\n"

for native in (False, True):
    ports, servers = start_negative_servers()
    src = TMP / ("hs_neg_%s.anl" % ("n" if native else "i"))
    text = neg_src.read_text()
    for tag, p in ports.items():
        text = text.replace("{" + tag + "}", str(p))
    src.write_text(text)
    run_mode("hs_neg", native, src, neg_expected)
    for th, box in servers:
        th.join(timeout=0.2)


# ---------------------------------------------------------------------------
# 4. Blocking worker path: session_ticket -> connect_session resumption.
# ---------------------------------------------------------------------------
block_src = TMP / "hs_block.anl"
block_src.write_text(f'''(anl 1
  (module hs_block)
  (import "{ROOT}/anlang/lib/std/tls.anl"
    (only connect_ex connect_session send recv_or session_reused session_ticket
          last_error error_name (close tls_close)))
  (import "{ROOT}/anlang/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/anlang/lib/std/string.anl" (only println_string length))
  (fn main (params) (ret u32) (effects io alloc)
    (let h1 (call connect_ex "localhost" (const u32 {{port4}}) (const i64 3000) "{TMP}/ca.pem" (const bool true) ""))
    (call println_bool (gt h1 (const i64 0)))
    (let q1 (call send h1 "blocking" (const i64 1000)))
    (call println_bool (gt q1 (const i64 0)))
    (call println_string (call recv_or h1 (const u64 128) (const i64 1000) "fb"))
    (let t1 (call session_ticket h1))
    (call println_bool (gt (call length t1) (const u64 0)))
    (call tls_close h1)
    (let h2 (call connect_session "localhost" (const u32 {{port4}}) (const i64 3000) "{TMP}/ca.pem" (const bool true) "" t1))
    (call println_bool (gt h2 (const i64 0)))
    (call println_bool (call session_reused h2))
    (let q2 (call send h2 "resumed" (const i64 1000)))
    (call println_bool (gt q2 (const i64 0)))
    (call println_string (call recv_or h2 (const u64 128) (const i64 1000) "fb"))
    (call tls_close h2)
    (return (const u32 0))))
''')

block_expected = "\n".join([
    "true", "true", "pong:blocking", "true", "true", "true", "true", "pong:resumed",
]) + "\n"

for native in (False, True):
    port4, th, box = start_echo_server(TMP / "leaf.pem", TMP / "leaf.key",
                                       count=2)
    src = TMP / ("hs_block_%s.anl" % ("n" if native else "i"))
    src.write_text(block_src.read_text().replace("{port4}", str(port4)))
    run_mode("hs_block", native, src, block_expected)
    th.join(timeout=60)
    if box["error"] is not None:
        fail("blocking server error: %r" % (box["error"],))
    if box["data"] != [b"blocking", b"resumed"]:
        fail("blocking server data: %r" % (box["data"],))
    if [i["reused"] for i in box["info"]] != [False, True]:
        fail("blocking server resumption: %r" % (box["info"],))

print("tls handshake smoke ok")
