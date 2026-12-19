# Disclaimer

## Responsible use

AnLangCode is a compiler toolchain for lawful software development: writing,
checking, compiling, debugging, and benchmarking programs you own or are
authorised to work on, and integrating with C libraries your project is licensed
to use.

The project does not support and will not help with:

- compiling or distributing malware, or code whose purpose is to attack,
  deceive, or degrade another system;
- bypassing authentication, access controls, or transport security on systems
  you do not control;
- using the provider runtimes (`net`, `tls`, `crypto`) to attack or scan
  third-party systems;
- violating the licences of C libraries you link or load through FFI.

## User responsibility

You decide what you compile and run. Native binaries and the reference
interpreter execute with your permissions; `unsafe` blocks and FFI calls to C
libraries are your responsibility to bound and review. Standard-library
providers may dynamically load system libraries; point them at trusted paths.

The compiler and VS Code extension are pre-1.0. They are tested on Linux
(`x86_64`) with the toolchains described in the README, but they are not audited
for every platform, ABI, or workload. Do not rely on them for safety-critical or
regulated deployments without your own review and validation.

## Benchmarks and claims

Benchmark numbers in `docs/BENCHMARKS.md` are measured on one machine with
specific toolchain versions and inputs. They describe that measurement, not a
guarantee for every workload. Statements about comparable ecosystems or missing
features are kept in the README's "Gaps" section so claims stay honest.

## No warranty

The software is provided under the [MIT License](LICENSE), without warranty of
any kind. See the licence for the full terms.
