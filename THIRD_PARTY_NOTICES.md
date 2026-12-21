# Third-party notices

AnLangCode's own source is licensed under the [MIT License](LICENSE).
Third-party components retain their own licences and terms; nothing in this
repository relicenses them.

This file is an inventory with pointers, not a substitute for a licence text.
The authoritative licence for any dependency is the one distributed with it.

## Vendored components

| Component | Location | Licence | Used for |
| --- | --- | --- | --- |
| mbedTLS (crypto subset) | `third_party/mbedtls/` | Dual Apache-2.0 OR GPL-2.0-or-later | Built-in crypto provider primitives for SHA/HMAC/AES-GCM/ChaCha20-Poly1305/PBKDF2/CSPRNG; Ed25519/X25519 curve arithmetic is AnLang's bundled runtime implementation on top of vendored SHA-512 |
| anjson (JSON DOM/validator/writer) | `anlang/lib/vendor/anjson/anjson.anl` (vendored via the `anlang` submodule) | MIT (author: Antruly) | `std.json` implementation; synced with `anlang/scripts/vendor_anjson.sh` from [Antruly/anjson](https://github.com/Antruly/anjson) |
| anhttp1 (HTTP/1.1 parser and chunked decoder) | `anlang/lib/vendor/anhttp1/` (vendored via the `anlang` submodule) | MIT (author: Antruly) | `std.http1` implementation; synced with `anlang/scripts/vendor_anhttp1.sh` from [Antruly/anhttp1](https://github.com/Antruly/anhttp1) |
| anhttp2 (HTTP/2 frames, HPACK and connection) | `anlang/lib/vendor/anhttp2/` (vendored via the `anlang` submodule) | MIT (author: Antruly) | `std.http2` implementation; synced with `anlang/scripts/vendor_anhttp2.sh` from [Antruly/anhttp2](https://github.com/Antruly/anhttp2) |
| anhttp3 (HTTP/3 frames, QPACK, Huffman and connection) | `anlang/lib/vendor/anhttp3/` (vendored via the `anlang` submodule) | MIT (author: Antruly) | `std.http3` implementation; synced with `anlang/scripts/vendor_anhttp3.sh` from [Antruly/anhttp3](https://github.com/Antruly/anhttp3) |
| angrpc (gRPC framing and protobuf codec) | `anlang/lib/vendor/angrpc/` (vendored via the `anlang` submodule) | MIT (author: Antruly) | `std.grpc` implementation; synced with `anlang/scripts/vendor_angrpc.sh` from [Antruly/angrpc](https://github.com/Antruly/angrpc) |
| Unicode Character Database data files (grapheme/word/line break properties, emoji data, Indic_Conjunct_Break excerpt, GraphemeBreakTest, WordBreakTest, LineBreakTest, CaseFolding) | `anlang/scripts/ucd/` (vendored via the `anlang` submodule) | Unicode License v3 (https://www.unicode.org/license.txt) | Unicode 16.0.0 grapheme/word/line/case/normalization table generation and conformance vectors |

Full texts ship next to each component:

- `third_party/mbedtls/LICENSE`

## System libraries loaded at runtime

These are not redistributed by this repository. Provider adapters link or load
the system copy on the machine that builds or runs the program, and their
licences attach to your binary and your distribution:

| Library | Used by | Typical licence |
| --- | --- | --- |
| zlib | `std.json` zlib helpers, `std.zlib` runtime (`-lz`) | zlib licence |
| OpenSSL (libcrypto / libssl) | optional `crypto` / `tls` provider via `dlopen` | Apache-2.0 |
| libc, libm, libdl | every native build | glibc / musl / BSD |

## Build and test tooling

Not distributed with the compiler:

| Tool | Used for | Licence |
| --- | --- | --- |
| LLVM / clang | native code generation path invoked by `anlangc build` | Apache-2.0 with LLVM exceptions / Apache-2.0 |
| GNU Make, `cc` | building AnLangCode itself and running tests | GPL-3.0-or-later / GPL |
| GNU gdb | debug testing and VS Code Debug Adapter backend | GPL-3.0-or-later |
| Python 3 | test harness and MCP server (`mcp/anlang_mcp.py`) | PSF-2.0 |
| Node.js | VS Code extension smoke tests | MIT |

## Other reference toolchains in benchmarks

`tests/bench/` includes small programs in C, C++, Rust, Go, Python, C#, and Java
for comparative measurement. Those programs and the toolchains that build them
remain under their respective licences; only the benchmark sources live here.
