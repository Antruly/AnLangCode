#!/usr/bin/env python3
"""Verify std.thread on interpreter and native backends (pthread runtime)."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, **kwargs):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **kwargs)


def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def check_asan_stderr(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


tmp = Path(tempfile.mkdtemp(prefix="anlthread-"))
try:
    demo = ROOT / "tests" / "cases" / "thread_atomic_demo.anl"
    handles = ROOT / "tests" / "cases" / "thread_handles.anl"

    for fixture in (demo, handles):
        checked = run([str(ANLANG), "check", str(fixture)])
        if checked.returncode != 0 or checked.stderr:
            fail(f"{fixture.name}: check failed",
                 checked.stdout, checked.stderr)

        interp = run([str(ANLANG), "run", str(fixture)])
        if fixture == demo:
            expected = b"2000\n0\n"
        else:
            expected = b"0\n"
        if interp.returncode != 0 or interp.stdout != expected or interp.stderr:
            fail(f"{fixture.name}: interpreter mismatch",
                 f"rc={interp.returncode}",
                 f"stdout={interp.stdout!r}",
                 f"stderr={interp.stderr!r}")

    lowered = run([str(ANLANG), "lower", str(demo)])
    if lowered.returncode != 0 or lowered.stderr:
        fail("thread_atomic_demo.anl: lower failed", lowered.stderr)
    lowtext = lowered.stdout.decode("utf-8", "replace")
    for op in ("thread.spawn", "thread.join"):
        if op not in lowtext:
            fail(f"lower output missing {op!r}")

    env = asan_env()
    for fixture, expected, label in (
            (demo, b"2000\n", "thread_atomic_demo"),
            (handles, b"", "thread_handles")):
        exe = tmp / label
        built = run([str(ANLANG), "build", str(fixture), "-o", str(exe)])
        if built.returncode != 0 or built.stderr:
            fail(f"{label}: native build failed", built.stdout, built.stderr)
        native = subprocess.run([str(exe)], cwd=str(ROOT),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=env)
        check_asan_stderr(label, native.stderr)
        if native.returncode != 0 or native.stdout != expected:
            fail(f"{label}: native run mismatch",
                 f"rc={native.returncode}",
                 f"stdout={native.stdout!r}",
                 f"stderr={native.stderr!r}")

    # Table-full test: spawn 257 threads (256 live slots), 257th must fail.
    # Per-function local limit is 128, so three no-arg helpers each spawn 85
    # threads in a loop (discarding handles keeps slots occupied) and return
    # one sample handle; main spawns the 256th and checks the 257th fails.
    lines = [
        "(anl 1",
        "  (module example.thread_full)",
        f'  (import "{ROOT}/lib/std/thread.anl" (only spawn join))',
        "  (fn worker",
        "    (params (x u64))",
        "    (ret u64)",
        "    (effects task)",
        "    (return x))",
    ]
    helpers = [("fill_a", 0, "h0"), ("fill_b", 85, "h85"), ("fill_c", 170, "h170")]
    for name, base, first in helpers:
        lines += [
            f"  (fn {name}",
            "    (params)",
            "    (ret i64)",
            "    (effects alloc task)",
            f"    (let {first} (call spawn (fnref worker) (const u64 {base})))",
        ]
        if base == 0:
            start = "(const u32 1)"
        else:
            start = f"(add (const u32 {base}) (const u32 1))"
        lines += [
            f"    (for i {start} (const u32 {base + 85})",
            "      (do",
            "        (let h (call spawn (fnref worker) (cast wrap u64 i)))))",
            f"    (return {first}))",
        ]
    lines += [
        "  (fn main",
        "    (params)",
        "    (ret u32)",
        "    (effects alloc task)",
        "    (let ha (call fill_a))",
        "    (if (eq ha (const i64 0)) (do (return (const u32 1))) (do))",
        "    (let hb (call fill_b))",
        "    (if (eq hb (const i64 0)) (do (return (const u32 2))) (do))",
        "    (let hc (call fill_c))",
        "    (if (eq hc (const i64 0)) (do (return (const u32 3))) (do))",
        "    (let h255 (call spawn (fnref worker) (const u64 255)))",
        "    (if (eq h255 (const i64 0)) (do (return (const u32 4))) (do))",
        "    (let h256 (call spawn (fnref worker) (const u64 256)))",
        "    (if (ne h256 (const i64 0)) (do (return (const u32 5))) (do))",
        "    (let r0 (call join ha))",
        "    (if (ne r0 (const u64 0)) (do (return (const u32 6))) (do))",
        "    (let r85 (call join hb))",
        "    (if (ne r85 (const u64 85)) (do (return (const u32 7))) (do))",
        "    (let r170 (call join hc))",
        "    (if (ne r170 (const u64 170)) (do (return (const u32 8))) (do))",
        "    (let r255 (call join h255))",
        "    (if (ne r255 (const u64 255)) (do (return (const u32 9))) (do))",
        "    (return (const u32 0))",
        "))",
    ]
    full = tmp / "thread_full.anl"
    full.write_text("\n".join(lines) + "\n")

    full_check = run([str(ANLANG), "check", str(full)])
    if full_check.returncode != 0 or full_check.stderr:
        fail("thread_full.anl: check failed", full_check.stdout,
             full_check.stderr)
    full_interp = run([str(ANLANG), "run", str(full)])
    if full_interp.returncode != 0 or full_interp.stdout != b"0\n" \
            or full_interp.stderr:
        fail("thread_full.anl: interpreter failed",
             f"rc={full_interp.returncode}",
             f"stdout={full_interp.stdout!r}",
             f"stderr={full_interp.stderr!r}")

    full_exe = tmp / "thread_full"
    built = run([str(ANLANG), "build", str(full), "-o", str(full_exe)])
    if built.returncode != 0 or built.stderr:
        fail("thread_full.anl: native build failed", built.stdout,
             built.stderr)
    native = subprocess.run([str(full_exe)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=env)
    check_asan_stderr("thread_full", native.stderr)
    if native.returncode != 0 or native.stdout != b"":
        fail("thread_full.anl: native run failed",
             f"rc={native.returncode}",
             f"stdout={native.stdout!r}",
             f"stderr={native.stderr!r}")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("thread smoke ok")
