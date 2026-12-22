#!/usr/bin/env python3
"""TLS-next smoke test: X.509 parsing/validation, PEM/DER codecs, TLS 1.3 ALPN/SNI,
explicit error codes, and negative certificate/TLS cases on interpreter + native."""
import base64, hashlib, os, socket, ssl, subprocess, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
TMP = Path(tempfile.mkdtemp(prefix="anltlsnext-"))


def fail(msg):
    print("FAILED:", msg)
    sys.exit(1)


def openssl(*args):
    r = subprocess.run(["openssl"] + list(args), cwd=str(TMP),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        fail("openssl %s failed: %s" % (" ".join(args), r.stderr.decode()))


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


def read_pem_der(path):
    pem = Path(path).read_text()
    lines = pem.strip().splitlines()
    return base64.b64decode("".join(l for l in lines[1:-1]))


def cert_time(path, which):
    out = subprocess.check_output(
        ["openssl", "x509", "-in", str(path), "-noout", which], text=True).strip()
    return int(ssl.cert_time_to_seconds(out.split("=", 1)[1]))


# ---------------------------------------------------------------------------
# Generate local, throwaway test certificates (never committed).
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
ext_int = write_cnf(
    "ext_int.cnf",
    "basicConstraints=critical,CA:TRUE,pathlen:0\n"
    "keyUsage=critical,keyCertSign,cRLSign\n"
    "subjectKeyIdentifier=hash\n"
    "authorityKeyIdentifier=keyid,issuer\n",
)
ext_badint = write_cnf(
    "ext_badint.cnf",
    "basicConstraints=critical,CA:FALSE\n"
    "subjectKeyIdentifier=hash\n"
    "authorityKeyIdentifier=keyid,issuer\n",
)

# Root CA (pathlen 1), second unrelated root, and pathlen-0 root.
openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key",
        "-out", "ca.pem", "-days", "2", "-subj", "/CN=AnLang Test Root CA",
        "-addext", "basicConstraints=critical,CA:TRUE,pathlen:1",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        "-addext", "subjectKeyIdentifier=hash",
        "-addext", "authorityKeyIdentifier=keyid:always")
openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca2.key",
        "-out", "ca2.pem", "-days", "2", "-subj", "/CN=Other Root CA",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "subjectKeyIdentifier=hash",
        "-addext", "authorityKeyIdentifier=keyid:always")
openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca0.key",
        "-out", "ca0.pem", "-days", "2", "-subj", "/CN=Pathlen0 Root",
        "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
        "-addext", "subjectKeyIdentifier=hash",
        "-addext", "authorityKeyIdentifier=keyid:always")

# Leaf signed directly by root (SAN localhost + 127.0.0.1).
openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf.key",
        "-out", "leaf.csr", "-subj", "/CN=localhost")
openssl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
        "-CAcreateserial", "-out", "leaf.pem", "-days", "2", "-sha256",
        "-extfile", str(ext_leaf))

# Leaf with SAN only otherhost (used for TLS hostname mismatch).
openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "misc.key",
        "-out", "misc.csr", "-subj", "/CN=otherhost")
openssl("x509", "-req", "-in", "misc.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
        "-CAcreateserial", "-out", "misc.pem", "-days", "2", "-sha256",
        "-extfile", str(ext_misc))

# Intermediate CA and a leaf beneath it.
openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "int.key",
        "-out", "int.csr", "-subj", "/CN=AnLang Test Intermediate CA")
openssl("x509", "-req", "-in", "int.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
        "-CAcreateserial", "-out", "int.pem", "-days", "2", "-sha256",
        "-extfile", str(ext_int))
openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf2.key",
        "-out", "leaf2.csr", "-subj", "/CN=localhost")
openssl("x509", "-req", "-in", "leaf2.csr", "-CA", "int.pem", "-CAkey", "int.key",
        "-CAcreateserial", "-out", "leaf2.pem", "-days", "2", "-sha256",
        "-extfile", str(ext_leaf))
(TMP / "chain.pem").write_text((TMP / "leaf2.pem").read_text() + (TMP / "int.pem").read_text())

# Leaf signed by a non-CA intermediate (invalid basicConstraints chain).
openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "badint.key",
        "-out", "badint.csr", "-subj", "/CN=Not A CA")
openssl("x509", "-req", "-in", "badint.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
        "-CAcreateserial", "-out", "badint.pem", "-days", "2", "-sha256",
        "-extfile", str(ext_badint))
openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf3.key",
        "-out", "leaf3.csr", "-subj", "/CN=localhost")
openssl("x509", "-req", "-in", "leaf3.csr", "-CA", "badint.pem", "-CAkey", "badint.key",
        "-CAcreateserial", "-out", "leaf3.pem", "-days", "2", "-sha256",
        "-extfile", str(ext_leaf))
(TMP / "badchain.pem").write_text((TMP / "leaf3.pem").read_text() + (TMP / "badint.pem").read_text())

# Chain violating root pathlen=0.
openssl("x509", "-req", "-in", "int.csr", "-CA", "ca0.pem", "-CAkey", "ca0.key",
        "-CAcreateserial", "-out", "int0.pem", "-days", "2", "-sha256",
        "-extfile", str(ext_int))
(TMP / "badpath.pem").write_text((TMP / "leaf2.pem").read_text() + (TMP / "int0.pem").read_text())

# Tampered leaf: flip a signature bit while keeping DER parseable.
raw_pem_lines = (TMP / "leaf.pem").read_text().strip().splitlines()
tam_der = bytearray(base64.b64decode("".join(raw_pem_lines[1:-1])))
tam_der[-2] ^= 0x01
tam_b64 = base64.b64encode(bytes(tam_der)).decode()
(TMP / "tampered.pem").write_text(
    "-----BEGIN CERTIFICATE-----\n"
    + "\n".join(tam_b64[i:i + 64] for i in range(0, len(tam_b64), 64))
    + "\n-----END CERTIFICATE-----\n"
)

leaf_der = read_pem_der(TMP / "leaf.pem")
leaf_fp = hashlib.sha256(leaf_der).hexdigest()
leaf_serial = subprocess.check_output(
    ["openssl", "x509", "-in", str(TMP / "leaf.pem"), "-serial", "-noout"],
    text=True).strip().split("=", 1)[1].lower()
leaf_nb = cert_time(TMP / "leaf.pem", "-startdate")
leaf_na = cert_time(TMP / "leaf.pem", "-enddate")


def run_program(name, src, expected, env=None):
    """Run an AnLang source with interpreter and native build; compare output."""
    if isinstance(expected, str):
        expected_bytes = expected.encode()
    else:
        expected_bytes = expected
    def check(cmd):
        r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=120, env=env)
        out = r.stdout
        if out == expected_bytes + b"0\n":
            out = expected_bytes
        if r.returncode != 0 or out != expected_bytes:
            fail("%s failed (cmd=%s) rc=%s out=%r err=%s" %
                 (name, cmd, r.returncode, out, r.stderr.decode("utf-8", "replace")))
    check([str(ANLANG), "run", str(src)])
    exe = TMP / (name + "_bin")
    rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120, env=env)
    if rb.returncode != 0:
        fail("%s native build failed: %s" % (name, rb.stderr.decode("utf-8", "replace")))
    check([str(exe)])


# ---------------------------------------------------------------------------
# 1. X.509 parsing, PEM/DER codecs, field access, validation (both backends)
# ---------------------------------------------------------------------------
cert_src = TMP / "certtest.anl"
cert_src.write_text(f'''(anl 1 (module certtest)
  (import "{ROOT}/lib/std/tls.anl"
    (only cert_parse_pem cert_parse_der cert_free cert_subject cert_issuer cert_subject_cn
          cert_issuer_cn cert_serial_hex cert_sans cert_dns_sans cert_sha256_fingerprint
          cert_key_algorithm cert_signature_algorithm cert_not_before cert_not_after cert_is_ca
          cert_path_len cert_key_bits cert_version cert_san_count cert_verify_pem cert_verify_der
          cert_verify_chain_pem cert_error_name cert_pem_to_der cert_pem_to_der_or cert_der_to_pem))
  (import "{ROOT}/lib/std/crypto.anl" (only pem_encode pem_decode_or))
  (import "{ROOT}/lib/std/fs.anl" (only read_file_or))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64 println_u64))
  (import "{ROOT}/lib/std/string.anl" (only println_string equals length))
  (fn main (params) (ret u32) (effects io alloc)
    (let ca (call read_file_or "{TMP}/ca.pem" ""))
    (let ca2 (call read_file_or "{TMP}/ca2.pem" ""))
    (let ca0 (call read_file_or "{TMP}/ca0.pem" ""))
    (let leaf (call read_file_or "{TMP}/leaf.pem" ""))
    (let inter (call read_file_or "{TMP}/int.pem" ""))
    (let chain (call read_file_or "{TMP}/chain.pem" ""))
    (let badchain (call read_file_or "{TMP}/badchain.pem" ""))
    (let badpath (call read_file_or "{TMP}/badpath.pem" ""))
    (let tampered (call read_file_or "{TMP}/tampered.pem" ""))
    (let h (call cert_parse_pem leaf))
    (call println_bool (gt h (const i64 0)))
    (call println_string (call cert_subject h))
    (call println_string (call cert_issuer h))
    (call println_string (call cert_subject_cn h))
    (call println_string (call cert_issuer_cn h))
    (call println_string (call cert_serial_hex h))
    (call println_string (call cert_sans h))
    (call println_string (call cert_dns_sans h))
    (call println_string (call cert_sha256_fingerprint h))
    (call println_string (call cert_key_algorithm h))
    (call println_string (call cert_signature_algorithm h))
    (call println_i64 (call cert_not_before h))
    (call println_i64 (call cert_not_after h))
    (call println_bool (call cert_is_ca h))
    (call println_i64 (call cert_path_len h))
    (call println_i64 (call cert_key_bits h))
    (call println_i64 (call cert_version h))
    (call println_i64 (call cert_san_count h))
    (let der (call cert_pem_to_der leaf))
    (let hd (call cert_parse_der der))
    (call println_bool (gt hd (const i64 0)))
    (call println_bool (call equals (call cert_subject_cn hd) "localhost"))
    (call println_bool (call equals (call cert_sha256_fingerprint hd) (call cert_sha256_fingerprint h)))
    (call println_bool (call equals (call cert_sans hd) "DNS:localhost;IP:127.0.0.1"))
    (let hi (call cert_parse_pem inter))
    (call println_bool (gt hi (const i64 0)))
    (call println_bool (call cert_is_ca hi))
    (call println_i64 (call cert_path_len hi))
    (call println_i64 (call cert_key_bits hi))
    (call cert_free hi)
    (call println_bool (call equals (call cert_subject (const i64 0)) ""))
    (call println_bool (eq (call cert_key_bits (const i64 999999)) (const i64 -1)))
    (call cert_free (const i64 0))
    (call cert_free (const i64 999999))
    (call cert_free hd)
    (call cert_free hd)
    (call println_bool (call equals (call cert_subject hd) ""))
    (call println_u64 (call length der))
    (call println_bool (call equals leaf (call cert_der_to_pem der)))
    (call println_bool (call equals der (call cert_pem_to_der_or leaf "fb")))
    (call println_bool (call equals (call cert_pem_to_der_or "bad" "fb") "fb"))
    (let enc (call pem_encode "abc" "TEST"))
    (call println_bool (call equals enc "-----BEGIN TEST-----\\nYWJj\\n-----END TEST-----\\n"))
    (call println_bool (call equals (call pem_decode_or enc "TEST" "fb") "abc"))
    (call println_bool (call equals (call pem_decode_or enc "OTHER" "fb") "fb"))
    (call println_bool (call equals (call pem_decode_or "-----BEGIN CERTIFICATE-----\\n!!!\\n-----END CERTIFICATE-----" "CERTIFICATE" "fb") "fb"))
    (call println_bool (call equals (call pem_decode_or "-----BEGIN CERTIFICATE-----\\nYWJj\\n" "CERTIFICATE" "fb") "fb"))
    (call println_bool (call equals (call pem_encode "" "TEST") ""))
    (call println_bool (call equals (call pem_encode "abc" "") ""))
    (call println_bool (call equals (call pem_encode "abc" "BAD\\nLABEL") ""))
    (call println_bool (eq (call cert_parse_der "notder") (const i64 0)))
    (call println_string (call cert_error_name (call cert_verify_pem leaf ca "localhost" (const i64 -1))))
    (call println_i64 (call cert_verify_pem leaf ca "127.0.0.1" (const i64 -1)))
    (call println_string (call cert_error_name (call cert_verify_pem leaf ca "wrong.example" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_pem leaf ca2 "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_pem leaf ca "localhost" (sub (call cert_not_before h) (const i64 3600)))))
    (call println_string (call cert_error_name (call cert_verify_pem leaf ca "localhost" (add (call cert_not_after h) (const i64 3600)))))
    (call println_string (call cert_error_name (call cert_verify_pem chain ca "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_pem badchain ca "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_pem badpath ca0 "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_pem tampered ca "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_pem "not a certificate" ca "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_pem leaf "bad ca" "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_pem leaf "" "localhost" (const i64 -1))))
    (let ca_der (call cert_pem_to_der ca))
    (call println_string (call cert_error_name (call cert_verify_der der ca_der "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_der der ca_der "wrong.example" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_der der "bad der" "localhost" (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_chain_pem chain ca (const i64 -1))))
    (call println_string (call cert_error_name (call cert_verify_chain_pem chain ca2 (const i64 -1))))
    (call println_string (call cert_error_name (const i64 99)))
    (call cert_free h)
    (call cert_free h)
    (return (const u32 0))))
''')

cert_expected = [
    "true",
    "/CN=localhost",
    "/CN=AnLang Test Root CA",
    "localhost",
    "AnLang Test Root CA",
    leaf_serial,
    "DNS:localhost;IP:127.0.0.1",
    "localhost",
    leaf_fp,
    "rsaEncryption",
    "RSA-SHA256",
    str(leaf_nb),
    str(leaf_na),
    "false",
    "-1",
    "2048",
    "3",
    "2",
    "true",
    "true",
    "true",
    "true",
    "true",
    "true",
    "0",
    "2048",
    "true",
    "true",
    "true",
    str(len(leaf_der)),
    "true",
    "true",
    "true",
    "true",
    "true",
    "true",
    "true",
    "true",
    "true",
    "true",
    "true",
    "true",
    "ok",
    "0",
    "hostname_mismatch",
    "untrusted_chain",
    "not_yet_valid",
    "expired",
    "ok",
    "invalid_ca",
    "invalid_ca",
    "bad_signature",
    "malformed",
    "malformed",
    "malformed",
    "ok",
    "hostname_mismatch",
    "malformed",
    "ok",
    "untrusted_chain",
    "unknown",
]
run_program("certtest", cert_src, "\n".join(cert_expected) + "\n")


# ---------------------------------------------------------------------------
# 2. TLS 1.3 client handshake with CA verify, SNI, ALPN, connection info
# ---------------------------------------------------------------------------
KNOWN = "hello-anlang-tls13"
RESP = "pong-anlang-ok"

def start_tls_echo_server(cert, key, alpn=None, sni_box=None):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(str(cert), str(key))
    if alpn:
        ctx.set_alpn_protocols(alpn)
    if sni_box is not None:
        def sni_cb(sslobj, name, c):
            sni_box.append(name)
            return None
        ctx.sni_callback = sni_cb
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    box = {"data": None, "error": None, "alpn": None, "version": None}

    def worker():
        try:
            conn, _ = srv.accept()
            with ctx.wrap_socket(conn, server_side=True) as s:
                box["alpn"] = s.selected_alpn_protocol()
                box["version"] = s.version()
                s.settimeout(3)
                box["data"] = s.recv(128)
                s.sendall(RESP.encode())
        except Exception as e:
            box["error"] = e
        finally:
            try:
                srv.close()
            except Exception:
                pass
    t = threading.Thread(target=worker, daemon=True)
    t.start()
    return port, t, box


client_src = TMP / "clienttest.anl"
for native in (False, True):
    sni_box = []
    port, th, box = start_tls_echo_server(TMP / "leaf.pem", TMP / "leaf.key",
                                          alpn=["http/1.1"], sni_box=sni_box)
    client_src.write_text(f'''(anl 1 (module clienttest)
  (import "{ROOT}/lib/std/tls.anl"
    (only connect_ex send recv_or close alpn_selected version cipher session_reused last_error error_name))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string equals length))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call connect_ex "localhost" (const u32 {port}) (const i64 3000) "{TMP}/ca.pem" (const bool true) "h2,http/1.1"))
    (call println_bool (gt h (const i64 0)))
    (call println_string (call alpn_selected h))
    (call println_string (call version h))
    (call println_bool (gt (call length (call cipher h)) (const u64 0)))
    (call println_bool (call session_reused h))
    (call println_bool (eq (call send h "{KNOWN}" (const i64 1000)) (const i64 {len(KNOWN)})))
    (call println_string (call recv_or h (const u64 128) (const i64 1000) "fb"))
    (call close h)
    (call println_bool (call equals (call alpn_selected h) ""))
    (call println_bool (call equals (call version h) ""))
    (call close h)
    (call println_string (call error_name (call last_error)))
    (return (const u32 0))))
''')
    expected = "\n".join([
        "true", "http/1.1", "TLSv1.3", "true", "false", "true", RESP,
        "true", "true", "invalid_argument",
    ]) + "\n"
    if native:
        exe = TMP / "clienttest_bin"
        rb = subprocess.run([str(ANLANG), "build", str(client_src), "-o", str(exe)],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode:
            fail("client native build: " + rb.stderr.decode())
        cmd = [str(exe)]
    else:
        cmd = [str(ANLANG), "run", str(client_src)]
    r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=20)
    out = r.stdout
    if out == expected.encode() + b"0\n":
        out = expected.encode()
    if r.returncode != 0 or out != expected.encode():
        fail("client %s output mismatch: rc=%s out=%r err=%s" %
             (native, r.returncode, out, r.stderr.decode()))
    th.join(timeout=3)
    if box["error"] is not None:
        fail("client server-side error: %r" % (box["error"],))
    if box["data"] != KNOWN.encode():
        fail("client server received %r" % (box["data"],))
    if box["alpn"] != "http/1.1" or box["version"] != "TLSv1.3":
        fail("client negotiated alpn=%r version=%r" % (box["alpn"], box["version"]))
    if sni_box != ["localhost"]:
        fail("client SNI not sent as expected: %r" % (sni_box,))


# ---------------------------------------------------------------------------
# 3. TLS 1.3 server handshake with cert/key, ALPN, known plaintext both ways
# ---------------------------------------------------------------------------
PY_KNOWN = "hello-from-python"
PY_RESP = "tls13-server-ok"
for native in (False, True):
    port = free_port()
    srv_src = TMP / ("servertest_%s.anl" % ("n" if native else "i"))
    srv_src.write_text(f'''(anl 1 (module servertest)
  (import "{ROOT}/lib/std/tls.anl"
    (only listen_alpn accept send recv_or close alpn_selected version session_reused last_error error_name))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let l (call listen_alpn "127.0.0.1" (const u32 {port}) (const u32 4) "{TMP}/leaf.pem" "{TMP}/leaf.key" "h2,http/1.1"))
    (call println_bool (gt l (const i64 0)))
    (let c (call accept l (const i64 5000)))
    (call println_bool (gt c (const i64 0)))
    (call println_string (call alpn_selected c))
    (call println_string (call version c))
    (call println_bool (call session_reused c))
    (call println_string (call recv_or c (const u64 128) (const i64 2000) "fb"))
    (call println_bool (eq (call send c "{PY_RESP}" (const i64 1000)) (const i64 {len(PY_RESP)})))
    (call close c)
    (call close l)
    (call println_string (call error_name (call last_error)))
    (return (const u32 0))))
''')
    if native:
        exe = TMP / "servertest_bin"
        rb = subprocess.run([str(ANLANG), "build", str(srv_src), "-o", str(exe)],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode:
            fail("server native build: " + rb.stderr.decode())
        cmd = [str(exe)]
    else:
        cmd = [str(ANLANG), "run", str(srv_src)]
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, universal_newlines=True)
    got = None
    py_alpn = None
    py_ver = None
    last = None
    ctx = ssl.create_default_context(cafile=str(TMP / "ca.pem"))
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.set_alpn_protocols(["http/1.1"])
    for _ in range(600):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1.0) as raw:
                with ctx.wrap_socket(raw, server_hostname="localhost") as s:
                    py_alpn = s.selected_alpn_protocol()
                    py_ver = s.version()
                    s.sendall(PY_KNOWN.encode())
                    got = s.recv(128)
            break
        except Exception as ex:
            last = ex
            time.sleep(0.05)
    out, err = proc.communicate(timeout=20)
    expected = "\n".join([
        "true", "true", "http/1.1", "TLSv1.3", "false", PY_KNOWN, "true", "ok",
    ]) + "\n"
    if out == expected + "0\n":
        out = expected
    if proc.returncode != 0 or out != expected:
        fail("server %s stdout mismatch rc=%s out=%r err=%s last=%r" %
             (native, proc.returncode, out, err, last))
    if got != PY_RESP.encode() or py_alpn != "http/1.1" or py_ver != "TLSv1.3":
        fail("server client-side got=%r alpn=%r ver=%r last=%r" %
             (got, py_alpn, py_ver, last))


# ---------------------------------------------------------------------------
# 4. ALPN mismatch must fail the server handshake explicitly
# ---------------------------------------------------------------------------
for native in (False, True):
    port = free_port()
    src = TMP / ("alpnneg_%s.anl" % ("n" if native else "i"))
    src.write_text(f'''(anl 1 (module alpnneg)
  (import "{ROOT}/lib/std/tls.anl" (only listen_alpn accept close last_error error_name))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let l (call listen_alpn "127.0.0.1" (const u32 {port}) (const u32 4) "{TMP}/leaf.pem" "{TMP}/leaf.key" "http/1.1"))
    (call println_bool (gt l (const i64 0)))
    (let c (call accept l (const i64 4000)))
    (call println_bool (eq c (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (call close l)
    (return (const u32 0))))
''')
    if native:
        exe = TMP / "alpnneg_bin"
        rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode:
            fail("alpnneg native build: " + rb.stderr.decode())
        cmd = [str(exe)]
    else:
        cmd = [str(ANLANG), "run", str(src)]
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, universal_newlines=True)
    ctx = ssl.create_default_context(cafile=str(TMP / "ca.pem"))
    ctx.set_alpn_protocols(["h2"])
    rejected = False
    last = None
    for _ in range(600):
        try:
            raw = socket.create_connection(("127.0.0.1", port), timeout=1.0)
        except OSError as ex:
            last = ex
            time.sleep(0.05)
            continue
        try:
            with raw:
                with ctx.wrap_socket(raw, server_hostname="localhost") as s:
                    s.sendall(b"x")
            fail("ALPN mismatch handshake unexpectedly succeeded")
        except Exception as ex:
            rejected = True
            break
    out, err = proc.communicate(timeout=20)
    expected = "true\ntrue\nhandshake_failed\n"
    if out == expected + "0\n":
        out = expected
    if not rejected:
        fail("ALPN mismatch client was not rejected (last=%r)" % (last,))
    if proc.returncode != 0 or out != expected:
        fail("alpnneg %s mismatch rc=%s out=%r err=%s" %
             (native, proc.returncode, out, err))


# ---------------------------------------------------------------------------
# 5. Client negative TLS cases: hostname mismatch, untrusted CA, timeout, bad args
# ---------------------------------------------------------------------------
for native in (False, True):
    port_mis, th_mis, box_mis = start_tls_echo_server(TMP / "misc.pem", TMP / "misc.key")
    port_untrusted, th_untrusted, box_untrusted = start_tls_echo_server(
        TMP / "leaf.pem", TMP / "leaf.key")
    hole = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    hole.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    hole.bind(("127.0.0.1", 0))
    hole.listen(4)
    port_timeout = hole.getsockname()[1]
    held = []
    def hole_worker():
        try:
            conn, _ = hole.accept()
            held.append(conn)
            time.sleep(2.0)
            conn.close()
        except Exception:
            pass
    threading.Thread(target=hole_worker, daemon=True).start()
    src = TMP / ("negtest_%s.anl" % ("n" if native else "i"))
    src.write_text(f'''(anl 1 (module negtest)
  (import "{ROOT}/lib/std/tls.anl" (only connect_ex close last_error error_name))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let h1 (call connect_ex "localhost" (const u32 {port_mis}) (const i64 1500) "{TMP}/ca.pem" (const bool true) ""))
    (call println_bool (eq h1 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (let h2 (call connect_ex "localhost" (const u32 {port_untrusted}) (const i64 1500) "{TMP}/ca2.pem" (const bool true) ""))
    (call println_bool (eq h2 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (let h3 (call connect_ex "127.0.0.1" (const u32 {port_timeout}) (const i64 300) "{TMP}/ca.pem" (const bool true) ""))
    (call println_bool (eq h3 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (let h4 (call connect_ex "localhost" (const u32 70000) (const i64 100) "" (const bool false) ""))
    (call println_bool (eq h4 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (let h5 (call connect_ex "localhost" (const u32 {port_untrusted}) (const i64 100) "" (const bool false) "h2,,http/1.1"))
    (call println_bool (eq h5 (const i64 0)))
    (call println_string (call error_name (call last_error)))
    (return (const u32 0))))
''')
    if native:
        exe = TMP / "negtest_bin"
        rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode:
            fail("neg native build: " + rb.stderr.decode())
        cmd = [str(exe)]
    else:
        cmd = [str(ANLANG), "run", str(src)]
    r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=20)
    expected = "\n".join([
        "true", "verify_failed",
        "true", "verify_failed",
        "true", "timeout",
        "true", "invalid_argument",
        "true", "invalid_argument",
    ]) + "\n"
    out = r.stdout
    if out == expected.encode() + b"0\n":
        out = expected.encode()
    if r.returncode != 0 or out != expected.encode():
        fail("neg %s mismatch rc=%s out=%r err=%s" %
             (native, r.returncode, out, r.stderr.decode()))
    try:
        hole.close()
    except Exception:
        pass
    for c in held:
        try:
            c.close()
        except Exception:
            pass
    th_mis.join(timeout=1)
    th_untrusted.join(timeout=1)

print("tls next smoke ok")
