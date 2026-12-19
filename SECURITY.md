# Security Policy

## Supported versions

Security fixes are provided for the latest state of `main` and the latest
published VS Code extension and compiler build. AnLangCode is pre-1.0; until the
first tagged release, fixes land on `main`. Upgrade before reporting a problem
that may already have been resolved.

## Reporting a vulnerability

Do not disclose vulnerabilities in a public issue.

Use **Report a vulnerability** in the repository's **Security** tab to submit a
report privately. Include:

- the affected revision or extension version;
- operating system, architecture, C compiler (`clang`/`cc`), and LLVM version;
- the affected component (`anlangc`, validator, runtime provider, LLVM backend,
  MCP server, VS Code extension/debug adapter);
- impact, minimal reproduction, and any suggested mitigation;
- whether the issue also affects the [AnLang](https://github.com/Antruly/AnLang)
  standard library.

Remove credentials, tokens, private paths, and unintended personal data from
logs and sample programs.

The maintainer will acknowledge the report, assess its scope, and coordinate
remediation and disclosure timing with the reporter.

## Security boundary

AnLangCode is a compiler toolchain and editor integration that runs locally with
the invoking user's permissions. **It is not a sandbox.**

- **It compiles and runs the programs you ask it to run.** Native output and the
  reference interpreter execute with your permissions, exactly like a C program
  built with your compiler. There is no process isolation, capability sandbox, or
  seccomp policy implied by the language's effect annotations.
- **Debug builds require a local gdb.** The VS Code adapter launches `gdb` against
  the debug binary you built (`-O0 -g`). Release builds (`-O2`) deliberately carry
  no debug information and the extension refuses to debug them.
- **Provider adapters load native libraries.** Standard-library modules for
  `crypto`, `tls`, `zlib`, and JSON can load system libraries dynamically
  (`dlopen`) or link against them. A compromised or unexpected library in the
  search path is trusted as your process would trust it. Keep `LD_LIBRARY_PATH`,
  `ANLANG_INCLUDE_PATH`, and provider selections pointed at directories you trust.
- **`unsafe` and FFI are explicit escape hatches.** They exist to call C
  libraries safely wrapped by the standard library or by user code. Once inside
  an `unsafe` block or a foreign call, memory safety is the wrapper's
  responsibility, as with C.
- **Vendored third-party code** (`third_party/mbedtls`, `third_party/yyjson`) is
  built into parts of the runtime. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- **MCP server and AI skills** operate on files and processes you point them at.
  The MCP server does not listen on a network socket; it speaks stdio. Review
  tool calls before allowing an agent to write files or run builds.
- **No telemetry or phone-home.** The compiler, runtime, MCP server, and extension
  do not contact a network service of their own.
- **The compiler does not invoke `sudo`** and does not install toolchains.

### Generated binaries

A native binary built by `anlangc build` is an ordinary executable linked against
your libc and whatever provider libraries it uses. Treat it like any other
compiled program: review the code it came from, and do not run binaries from
untrusted sources.

### Cryptography notice

The `crypto` and `tls` standard-library modules provide safe wrappers over
backends such as OpenSSL or mbedTLS. They have not been independently audited.
Do not treat them as a substitute for a reviewed cryptographic design or
FIPS-certified module where those are required.
