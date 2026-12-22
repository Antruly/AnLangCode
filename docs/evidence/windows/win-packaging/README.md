# Windows 10 distribution package evidence (2026-12-22)

Status: verified on the real Windows 10 QEMU guest (Windows 10
10.0.19045.2965) in an elevated Administrator `cmd.exe`, driven via the local
VNC console. Analysis and commands: [docs/WINDOWS.md](../../../WINDOWS.md);
full transcript also appended to
[docs/WINDOWS_TEST_LOG.md](../../../WINDOWS_TEST_LOG.md).

## Artifacts verified in the guest

- `anlangc-0.1.0-windows-x86_64.zip` — 2,459,312 bytes, SHA-256
  `4eda2d1d7ed3099aadd5d296d575f6ef3392b8d46fa79e03218de4e68eee8e58`
  (built on Linux with `scripts/win_package.sh --skip-build --out dist/windows`
  from the deterministic `build-win/anlangc.exe` + `build-win/libanlangrt.a`).
- `anlangc-0.1.0-windows-x86_64.zip.sha256` — SHA-256
  `405a547b6318377852fbfaab50d505fd6e248cd5bbfcce16db1c05195c793f84`.
- `anlangc-0.1.0-windows-x86_64.manifest.json` — 35,586 bytes.

## Files in this directory

- `raw_output.txt` — raw guest report written to
  `\\host.lan\Data\win_packaging_out.txt` (3,290 bytes, CRLF preserved,
  SHA-256 `827241b19aa8373400a9ba6f1f03ab65e9705755fe4eacb0fcb6c9aa6efb7724`).
- The VNC console screenshot is kept outside the text-only evidence archive at
  [docs/assets/evidence/win-packaging-console.png](../../../assets/evidence/win-packaging-console.png)
  (1280x800 PNG, 49,114 bytes, SHA-256
  `d40fc06b0a9fabb38e3593572ac4ef6e0036afe2fcc4303997b5ec2aabae88ee`);
  it shows version, hello, stdlib demo, `containers-ok`, manifest check
  `FILES_CHECKED=263 BAD=0`, `smoke.cmd`, installer and uninstaller results.
- `run.cmd` — the CRLF guest batch script executed via `wp.cmd` that produced
  `raw_output.txt` (copies the three package files from
  `\\host.lan\Data\win_packaging` to `C:\win_packaging`, checks SHA-256,
  extracts with PowerShell `Expand-Archive`, runs hello/stdlib/smoke/install/
  manifest/uninstall and writes the report to
  `\\host.lan\Data\win_packaging_out.txt`).

## Guest checks (all exit code 0)

1. `certutil -hashfile anlangc-0.1.0-windows-x86_64.zip SHA256` matched the
   `.sha256` sidecar (`4eda2d1d...`).
2. PowerShell `Expand-Archive` extracted the zip to `C:\win_packaging\extracted`.
3. Extracted `anlangc.exe --version` -> `anlangc 0.1.0`.
4. `anlangc.exe run examples\hello\hello.anl` -> `Hello, World!`.
5. `anlangc.exe run examples\stdlib\demo.anl` -> stdlib demo output (27
   lines, exit 0).
6. `anlangc.exe run tests\win_suite\containers.anl` -> golden `containers-ok`
   (exit 0).
7. `smoke.cmd` -> `AnLangCode smoke ok` (exit 0).
8. `install.cmd C:\anlang-installed` -> installed compiler ran
   `anlangc 0.1.0` and `examples\hello\hello.anl` (`Hello, World!`);
   `uninstall.cmd C:\anlang-installed` removed it (`UNINSTALL_CLEAN`).
9. PowerShell `Get-FileHash` over the internal `manifest.json` verified all 263
   hashed files: `FILES_CHECKED=263 BAD=0` (exit 0).

## Raw guest output

```text
== WIN PACKAGING START ==

Microsoft Windows [Version 10.0.19045.2965]
== COPY ==
        1 file(s) copied.
        1 file(s) copied.
        1 file(s) copied.
== SHA256_FILE ==
4eda2d1d7ed3099aadd5d296d575f6ef3392b8d46fa79e03218de4e68eee8e58  anlangc-0.1.0-windows-x86_64.zip
== SHA256_CERTUTIL ==
SHA256 hash of anlangc-0.1.0-windows-x86_64.zip:
4eda2d1d7ed3099aadd5d296d575f6ef3392b8d46fa79e03218de4e68eee8e58
CertUtil: -hashfile command completed successfully.
CERTUTIL_RC=0
== EXTRACT ==
EXTRACT_RC=0
== FILES ==
anlangc.exe
examples
install.cmd
lib
libanlangrt.a
LICENSE
manifest.json
README.md
README.zh-CN.md
smoke.cmd
tests
third_party
THIRD_PARTY_NOTICES.md
uninstall.cmd
VERSION
== VERSION ==
anlangc 0.1.0
VERSION_RC=0
== HELLO ==
Hello, World!
0
HELLO_RC=0
== STDLIB_DEMO ==
stdlib demo
6
5
true
8
anlang
6
true
Hello, anlang
anlang
7
true
true
true
Hello, anlang-lang
3
beta
3
alpha-beta-gamma
6
1
1
true
true
13
21
0
STDLIB_DEMO_RC=0
== STDLIB_SMOKE ==
containers-vec
true
true
true
true
3
20
99
true
30
87
true
false
77
10
77
true
false
99
7
10
true
14
true
1
0
true
3
bc
containers-deque
true
8
true
true
true
3
0
2
9
0
2
1
true
42
false
true
0
7
0
8
containers-bitset
true
72
true
true
true
true
true
false
true
4
0
70
true
false
true
true
2
true
-1
-1
0
containers-pq
true
true
true
3
1
10
true
1
11
true
5
50
true
0
99
false
true
containers-map-set
true
true
true
2
111
7
true
true
false
1
1
2
1
200
0
true
true
false
true
true
2
true
true
false
true
3
true
true
true
1
true
false
true
2
false
true
false
0
containers-ok
0
STDLIB_SMOKE_RC=0
== SMOKE_CMD ==
== AnLangCode smoke: version ==
anlangc 0.1.0
== AnLangCode smoke: hello ==
check ok: example.hello
Hello, World!
0
== AnLangCode smoke: stdlib ==
stdlib demo
6
5
true
8
anlang
6
true
Hello, anlang
anlang
7
true
true
true
Hello, anlang-lang
3
beta
3
alpha-beta-gamma
6
1
1
true
true
13
21
0
containers-vec
true
true
true
true
3
20
99
true
30
87
true
false
77
10
77
true
false
99
7
10
true
14
true
1
0
true
3
bc
containers-deque
true
8
true
true
true
3
0
2
9
0
2
1
true
42
false
true
0
7
0
8
containers-bitset
true
72
true
true
true
true
true
false
true
4
0
70
true
false
true
true
2
true
-1
-1
0
containers-pq
true
true
true
3
1
10
true
1
11
true
5
50
true
0
99
false
true
containers-map-set
true
true
true
2
111
7
true
true
false
1
1
2
1
200
0
true
true
false
true
true
2
true
true
false
true
3
true
true
true
1
true
false
true
2
false
true
false
0
containers-ok
0
AnLangCode smoke ok
SMOKE_CMD_RC=0
== INSTALL ==
Installed AnLangCode to "C:\anlang-installed"
Run "C:\anlang-installed\anlangc.exe --version" or add "C:\anlang-installed" to PATH.
INSTALL_RC=0
anlangc 0.1.0
INSTALLED_VERSION_RC=0
Hello, World!
0
INSTALLED_HELLO_RC=0
== MANIFEST_CHECK ==
FILES_CHECKED=263 BAD=0
MANIFEST_CHECK_RC=0
== UNINSTALL ==
Removed "C:\anlang-installed"
UNINSTALL_RC=0
UNINSTALL_CLEAN
== END WIN PACKAGING ==
```
