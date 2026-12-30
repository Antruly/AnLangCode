#!/usr/bin/env python3
"""Minimal stdio MCP server exposing the anlang toolchain to AI clients."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"

TOOLS = [
    {
        "name": "anlang_check",
        "description": "Validate a .anl/.anlir file or source string (parse, type, ownership, bounds, effects) and return diagnostics.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to .anl/.anlir relative to repo root"},
                "source": {"type": "string", "description": "Inline .anl source text"}
            }
        }
    },
    {
        "name": "anlang_run",
        "description": "Run a .anl/.anlir program with the reference interpreter, optionally selecting entry function and arguments.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "source": {"type": "string"},
                "entry": {"type": "string"},
                "args": {"type": "array", "items": {"type": "string"}}
            }
        }
    },
    {
        "name": "anlang_native_run",
        "description": "Compile the program to a native executable with LLVM/clang and execute it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "source": {"type": "string"}
            }
        }
    },
    {
        "name": "anlang_build",
        "description": "Compile a .anl/.anlir program to a native executable, C ABI shared library, C ABI static library archive, or native AnLang ABI shared library (clang/ar via anlangc build; --shared adds -shared -fPIC and does not require main; --static builds a .anla archive bundling libanlangrt.a and does not require main; --anl-shared builds a native ABI .anl.so with embedded .anlmeta, companion .anh header and DT_NEEDED libanlangrt.so.1 shared runtime; optional --cpu profile: baseline|x86-64-v2|x86-64-v3|native; optional --target host|linux|windows).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "source": {"type": "string"},
                "output": {"type": "string", "description": "Output executable, shared library, or static archive path"},
                "shared": {"type": "boolean", "description": "Build a C ABI shared library (-shared -fPIC)"},
                "static": {"type": "boolean", "description": "Build a C ABI static library archive (.anla bundling runtime)"},
                "anl_shared": {"type": "boolean", "description": "Build a native AnLang ABI shared library (.anl.so with .anlmeta and companion .anh)"},
                "anh": {"type": "string", "description": "Companion .anh interface path for --anl-shared"},
                "cpu": {"type": "string", "description": "Target CPU profile: baseline, x86-64-v2, x86-64-v3, or native"},
                "target": {"type": "string", "description": "Target platform: host, linux, or windows (x86_64-pc-windows-gnu cross build)"}
            }
        }
    },
    {
        "name": "anlang_emit_llvm",
        "description": "Emit textual LLVM IR for a source file and return it (optional --cpu profile and --target host|linux|windows).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "source": {"type": "string"},
                "cpu": {"type": "string", "description": "Target CPU profile: baseline, x86-64-v2, x86-64-v3, or native"},
                "target": {"type": "string", "description": "Target platform: host, linux, or windows (emits x86_64-pc-windows-gnu IR)"}
            }
        }
    },
    {
        "name": "anlang_fmt",
        "description": "Format .anl/.anlir source into stable canonical S-expression form.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "source": {"type": "string"}
            }
        }
    },
    {
        "name": "anlang_summary",
        "description": "Return machine-readable JSON summary of module types and functions for a file or source, optionally filtered by symbol.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "source": {"type": "string"},
                "symbol": {"type": "string"}
            }
        }
    },
    {
        "name": "anlang_anhi",
        "description": "Emit machine-readable .anhi interface JSON (anhi schema 1) for a .anl/.anlir file or source.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "source": {"type": "string"}
            }
        }
    },
    {
        "name": "anlang_deps",
        "description": "Emit JSON dependency list (module + import paths) for a .anl file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "source": {"type": "string"}
            }
        }
    },
    {
        "name": "anlang_stdlib",
        "description": "List 70 standard library modules and exported functions as JSON summaries (including vendored std.http1/std.http2/std.http3/std.grpc protocol libraries, pure-AnLang std.http1_server HTTP/1.1 server sessions/routing and std.http1_client, pure-AnLang std.http2_h2c HTTP/2 cleartext framing/connection layer (strict frame encode/parse, SETTINGS/PING/flow-control/RST/GOAWAY, loopback client/server exchange and raw-wire tests), `std.agent` typed tool schema/argument validation, least-privilege permission policies and tamper-evident replayable HMAC-SHA256 audit journal, `std.agent_memory` namespaced typed memory records (string/u64/bool get/set/delete/list, versions/updates, canonical JSON, capacity limits), `std.agent_journal` deterministic execution journal with numbered typed events (model_call/tool_call/io/time/random; string/u64/bool), frozen time and random cursor, record/replay phases returning recorded effect values, strict canonical JSON `anlang.journal/1` with SHA-256 digest, tamper detection, capacity limits and statistics, `std.agent_collab` multi-agent collaboration primitives (named bounded channels, typed string/u64/bool messages, backpressure, controlled handoff, shared priority task queue, deterministic canonical JSON `anlang.collab/1`, sequence history and stats), and std.anio/std.anio_tcp/std.anio_udp/std.anio_pipe/std.anio_op_tcp async loop/op adapters, std.simd SIMD helpers, simd byte add/sub and unchecked digit parsers, unchecked str/vec/bytes hot-path primitives (including pread/pwrite/ftruncate/fsync/fdatasync/chmod/fchmod/chown/fchown/flock and fcntl record locks), std.fs random access/durability/permissions/locks and atomic_write temp+fsync+rename+dir-fsync replace, buffer data addresses with raw pointer access, std.mem arena module, std.mstr mutable-string pool module with generation-checked handles, detach/clear_and_release/free lifecycle APIs and 16 MiB cap, std.fs result-style error APIs for file read/write/append/remove/rename/copy and fd read/write/flush/close/seek/mkdir, std.strbuf compatibility string builder on the shared bytes engine, std.strvec owned-string dynamic array backed by bytes buffers (new/len/capacity/push/get/set/remove/clear/free, copy-on-push/get, tail data reclaim, 16 MiB cap, invalid/freed/forged/corrupted handles safe fallback), std.gvec generic Vec<T> container for u8/u32/u64 elements, std.gopt generic Option<T> module, std.gpair generic Pair<T, U> module, std.gres generic Res<T, E> module, std.gdeque generic Deque<T> ring deque module, std.gstrmap generic string-key map module with u8/u32/u64 values, std.gpq generic priority queue module with u8/u32/u64 elements and explicit pure comparator function values, std.gmap generic hash map module with u8/u32/u64 keys and values and explicit pure hash/equality function values, std.gset generic hash set module with u8/u32/u64 keys and explicit pure hash/equality function values, std.sched cooperative coroutine scheduler over the std.async loop with timers, cancellation, fair FIFO and deadline timeout, std.os syscall primitives, std.json DOM construction/mutation/compact+pretty serialization, typed RFC 6901 pointer get/set/remove/escape/unescape, atomic RFC 6902 JSON Patch (add/remove/replace/move/copy/test) and RFC 7396 JSON Merge Patch with DOM handle lifecycle, and pull streaming tokenizer, and provider-backed json/crypto/tls/net/async/coro/zlib/gzip/regex/fs/time/codec/utf8/unicode_data (std.regex: regex_compile_result/regex_match_result, compile_result/match_span/matches_span byte spans + no_match/err errno, legacy bool APIs preserve errno, fail-closed provider selection with pcre2/native -> ENOSYS and unknown -> EINVAL; std.zlib: zlib_result, compress_result/decompress_result/gzip_compress_result/gzip_decompress_result, ok including legitimate empty output vs err errno, max_out bound, legacy fallback/empty-string + errno, fail-closed provider selection with miniz -> ENOSYS and unknown -> EINVAL); std.net includes TCP/UDP/DNS and POSIX Unix-domain stream/dgram sockets (unix_listen/unix_connect/unix_accept/unix_send/unix_recv/unix_dgram_*/unix_close with path-length/existing/permission errors, handle validation and path cleanup) (utf8 includes streaming UTF-8 decoder/encoder handles with chunk-boundary pending bytes, per-byte/maximal-subpart replacement strategies, strict first-error location/reason and incremental statistics, fullwidth/halfwidth ASCII mapping, UAX #29 extended grapheme clusters and word boundaries, UAX #14 default line breaking, full multi-code-point case folding and full Unicode 16.0.0 NFC/NFD normalization); crypto/tls include SHA-1 legacy/HMAC, AES-128/192/256-GCM, ChaCha20-Poly1305, HKDF, ct_equal, zeroize_bytes, PEM/DER codecs, Ed25519 EdDSA sign/verify and X25519 shared-secret key exchange with opaque zeroizing key handles, X.509 parsing/validation/SPKI pinning and TLS ALPN/error codes, stepwise memory-BIO handshake, server SNI multi-certificate selection, mTLS client certificate verification, peer certificate queries, session ticket resumption, SNI queries and deadlines) std.process includes argv/env builders, spawn/spawn_opts/spawn_replace_env with workdir and pipe descriptors, streaming stdin/stdout/stderr read/write, reliable wait/exit-code/signal status with timeout SIGKILL+reap, signal send/ignore/default/raise and POSIX self-pipe watch/unwatch helpers, capture with output cap/timeout, and generation-checked child handles with cleanup. Platform backend status: std.os io_uring Linux backend, kqueue/IOCP compile-guarded backends verified as ENOSYS stubs on Linux (including os.iocp_post/os.iocp_cancel via win-iocp-test).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "module": {"type": "string", "description": "Optional module name filter, e.g. std.string"}
            }
        }
    },
    {
        "name": "anlang_tests",
        "description": "Build and run the full anlang test suite (make test).",
        "inputSchema": {"type": "object", "properties": {}}
    },
    {
        "name": "anlang_bench",
        "description": "Run the benchmark suite and compare against baseline (make bench).",
        "inputSchema": {"type": "object", "properties": {}}
    },
    {
        "name": "anlang_consistency",
        "description": "Run interpreter/native output consistency and ASan/LSAN leak checks (make consistency-test).",
        "inputSchema": {"type": "object", "properties": {}}
    },
    {
        "name": "anlang_backend_test",
        "description": "Run native backend regression tests for own/shared/region/reborrow/check.cond (make backend-test).",
        "inputSchema": {"type": "object", "properties": {}}
    },
    {
        "name": "anlang_io_test",
        "description": "Run file/stdin/args/env smoke tests across interpreter and native backends (make io-test).",
        "inputSchema": {"type": "object", "properties": {}}
    },
    {
        "name": "anlang_sync_test",
        "description": "Verify Skills, MCP tools/resources, docs and Makefile test targets are synchronized (make sync-test).",
        "inputSchema": {"type": "object", "properties": {}}
    },
    {
        "name": "anlang_provider_test",
        "description": "Run the cross-provider conformance gate (make provider-test): JSON, regex, zlib/gzip, crypto, net/UDP/DNS, async/timers, coroutines, fs, TLS, math, parse_f64 and malformed-config checks.",
        "inputSchema": {"type": "object", "properties": {}}
    },
    {
        "name": "anlang_security_test",
        "description": "Run safety, property/fuzz, sanitizer and consistency suites (make safety-test, property-test, fuzz-test, fuzz-gate-test, sanitize, consistency-test).",
        "inputSchema": {"type": "object", "properties": {}}
    }
]

RESOURCES = [
    {"uri": "anlang://docs/anl", "name": "ANL syntax", "mimeType": "text/markdown", "description": "High-level .anl language syntax", "path": "docs/ANL_FORMAT.md"},
    {"uri": "anlang://docs/stdlib", "name": "Standard library", "mimeType": "text/markdown", "description": "anlang standard library API (including std.mstr mutable strings and std.strbuf compatibility layer)", "path": "docs/STDLIB.md"},
    {"uri": "anlang://docs/llvm", "name": "LLVM backend", "mimeType": "text/markdown", "description": "LLVM backend design and limits", "path": "docs/LLVM_BACKEND.md"},
    {"uri": "anlang://docs/benchmarks", "name": "Benchmarks", "mimeType": "text/markdown", "description": "Benchmark methodology and comparisons", "path": "docs/BENCHMARKS.md"},
    {"uri": "anlang://docs/ffi", "name": "FFI", "mimeType": "text/markdown", "description": "C FFI and dynamic library support", "path": "docs/C_FFI.md"},
    {"uri": "anlang://docs/backends", "name": "Backends/providers", "mimeType": "text/markdown", "description": "Replaceable provider architecture and safety contract", "path": "docs/BACKENDS.md"},
    {"uri": "anlang://docs/memory", "name": "Memory model", "mimeType": "text/markdown", "description": "Ownership, borrowing, regions and lifetime rules", "path": "docs/MEMORY.md"}
]

def run_cmd(args, timeout=120):
    try:
        p = subprocess.run(args, cwd=str(ROOT), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=timeout)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s"
    except Exception as exc:
        return 1, "", f"{type(exc).__name__}: {exc}"

def materialize(args, tmpdir, suffix=".anl"):
    source = args.get("source")
    if isinstance(source, str):
        p = Path(tmpdir) / ("inline" + suffix)
        p.write_text(source)
        return p
    path = args.get("path")
    if not isinstance(path, str) or not path:
        return None
    p = Path(path)
    if not p.is_absolute():
        p = ROOT / p
    return p

def text_result(text, is_error=False):
    return {"content": [{"type": "text", "text": text}], "isError": is_error}

def tool_call(name, args):
    if not ANLANG.exists():
        return text_result("anlangc binary missing; run make first", True)
    if name in ("anlang_tests", "anlang_bench", "anlang_consistency",
                "anlang_backend_test", "anlang_io_test", "anlang_sync_test"):
        target = {"anlang_tests": "test", "anlang_bench": "bench",
                  "anlang_consistency": "consistency-test",
                  "anlang_backend_test": "backend-test",
                  "anlang_io_test": "io-test",
                  "anlang_sync_test": "sync-test",
                  "anlang_provider_test": "provider-test",
                  "anlang_security_test": "safety-test"}[name]
        cmd = ["make", target]
        rc, out, err = run_cmd(cmd, timeout=180)
        return text_result((out + err).strip() or "(no output)", rc != 0)
    if name == "anlang_stdlib":
        filt = args.get("module") if isinstance(args.get("module"), str) else None
        summaries = []
        for f in sorted((ROOT / "lib" / "std").glob("*.anl")):
            rc, out, err = run_cmd([str(ANLANG), "summary", str(f)], timeout=30)
            if rc == 0:
                try:
                    obj = json.loads(out)
                    if filt is None or obj.get("module") == filt:
                        summaries.append(obj)
                except Exception:
                    pass
        return text_result(json.dumps({"modules": summaries}, indent=2), False)
    with tempfile.TemporaryDirectory(prefix="anlang-mcp-") as td:
        path = materialize(args, td, ".anl")
        if path is None:
            return text_result("missing 'path' or 'source' argument", True)
        if not path.exists():
            return text_result(f"file not found: {path}", True)
        if name == "anlang_check":
            cmd = [str(ANLANG), "check", "--json", str(path)]
        elif name == "anlang_run":
            cmd = [str(ANLANG), "run", str(path)]
            entry = args.get("entry")
            argv = args.get("args")
            if isinstance(entry, str) and entry:
                cmd.append(entry)
                if isinstance(argv, list):
                    cmd.extend(str(x) for x in argv)
            elif isinstance(argv, list) and argv:
                cmd.append("main")
                cmd.extend(str(x) for x in argv)
        elif name == "anlang_native_run":
            cmd = [str(ANLANG), "native-run", str(path)]
        elif name == "anlang_build":
            output = args.get("output")
            if not isinstance(output, str) or not output:
                output = str(ROOT / "a.out")
            cmd = [str(ANLANG), "build", str(path), "-o", output]
            if args.get("shared") is True:
                cmd.append("--shared")
            if args.get("static") is True:
                cmd.append("--static")
            if args.get("anl_shared") is True:
                cmd.append("--anl-shared")
            anh = args.get("anh")
            if isinstance(anh, str) and anh:
                cmd.extend(["--anh", anh])
            cpu = args.get("cpu")
            if isinstance(cpu, str) and cpu:
                cmd.extend(["--cpu", cpu])
            target = args.get("target")
            if isinstance(target, str) and target:
                cmd.extend(["--target", target])
        elif name == "anlang_emit_llvm":
            outfile = Path(td) / "out.ll"
            cmd = [str(ANLANG), "emit-llvm", str(path), str(outfile)]
            cpu = args.get("cpu")
            if isinstance(cpu, str) and cpu:
                cmd.extend(["--cpu", cpu])
            target = args.get("target")
            if isinstance(target, str) and target:
                cmd.extend(["--target", target])
            rc, out, err = run_cmd(cmd)
            if rc != 0:
                return text_result((out + err).strip(), True)
            return text_result(outfile.read_text() if outfile.exists() else "", False)
        elif name == "anlang_fmt":
            rc, out, err = run_cmd([str(ANLANG), "fmt", str(path)])
            return text_result(out if rc == 0 else (out + err).strip(), rc != 0)
        elif name == "anlang_anhi":
            cmd = [str(ANLANG), "anhi", str(path)]
        elif name == "anlang_deps":
            cmd = [str(ANLANG), "deps", str(path)]
        elif name == "anlang_summary":
            cmd = [str(ANLANG), "summary", str(path)]
            sym = args.get("symbol")
            if isinstance(sym, str) and sym:
                cmd.append(sym)
        else:
            return text_result(f"unknown tool: {name}", True)
        rc, out, err = run_cmd(cmd)
        body = out
        if err:
            body = (out + ("\n" if out and err else "") + err).strip()
        if not body:
            body = "(no output)"
        return text_result(body, rc != 0)

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception as exc:
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"parse error: {exc}"}})
            continue
        mid = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {"listChanged": False}, "resources": {}},
                "serverInfo": {"name": "anlang-mcp", "version": "0.2.0"}
            }})
        elif method in ("notifications/initialized", "notifications/cancelled"):
            continue
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            try:
                result = tool_call(name, args)
            except Exception as exc:
                result = text_result(f"{type(exc).__name__}: {exc}", True)
            send({"jsonrpc": "2.0", "id": mid, "result": result})
        elif method == "resources/list":
            items = [{"uri": r["uri"], "name": r["name"], "mimeType": r["mimeType"],
                      "description": r["description"]} for r in RESOURCES]
            send({"jsonrpc": "2.0", "id": mid, "result": {"resources": items}})
        elif method == "resources/read":
            uri = params.get("uri")
            found = next((r for r in RESOURCES if r["uri"] == uri), None)
            if not found:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown resource"}})
            else:
                p = ROOT / found["path"]
                text = p.read_text() if p.exists() else ""
                send({"jsonrpc": "2.0", "id": mid, "result": {"contents": [
                    {"uri": uri, "mimeType": found["mimeType"], "text": text}
                ]}})
        else:
            if mid is not None:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}})

if __name__ == "__main__":
    main()
