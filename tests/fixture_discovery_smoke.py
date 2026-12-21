#!/usr/bin/env python3
"""BA-014 negative fixture discovery gate.

Scans every `.anl` and `.anlir` fixture under `tests/cases/` and verifies:

- every fixture is referenced by a test source, a transitive fixture import,
  or the `tests/cases/EXPECTED.json` manifest;
- every negative fixture is declared in `EXPECTED.json`;
- diagnostic negatives are rejected by `anlangc check` and the leading error
  code starts with the expected prefix recorded in `EXPECTED.json`;
- runtime-trap negatives pass `check` and abort under `anlangc run` with the
  recorded exit code and stderr line prefix;
- all other fixtures pass `check`, including explicit structural-positive
  overrides for accepted fixtures whose names contain a negative keyword;
- negative-looking (`*_bad_*`, `*_trap_*`, `*wouldblock*`) fixtures cannot be
  added silently: a new rejected fixture fails unless it is registered;
- the already-referenced positive fixture `eval_add.anlir` runs identically on
  the reference interpreter and the LLVM native backend, and representative
  negative fixtures are rejected before both backends execute them;
- the gate's own positive/negative/boundary behaviour is self-tested: adding
  an unreferenced fixture or breaking an expectation makes the CLI fail.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ANLANG = ROOT / "build" / "anlangc"
EXPECTED = Path("tests/cases/EXPECTED.json")
NEGATIVE_NAME_RE = re.compile(r"(?:^|_)(?:bad|trap)(?:_|\.|$)|wouldblock")
DIAGNOSTIC_CODE_RE = re.compile(r"^E_[A-Z0-9_]+$")
TEST_SOURCE_SUFFIXES = {".py", ".c", ".h", ".sh", ".json"}
SELF_PATH = "tests/fixture_discovery_smoke.py"


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE"):
        env.pop(key, None)
    return env


def run_tool(anlang, args, cwd, timeout=60):
    return subprocess.run(
        [str(anlang), *map(str, args)], cwd=str(cwd), env=clean_env(),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)


def fixture_files(root):
    cases = Path(root) / "tests" / "cases"
    if not cases.is_dir():
        return []
    return sorted(
        path.relative_to(root).as_posix()
        for path in cases.rglob("*")
        if path.is_file() and path.suffix in (".anl", ".anlir")
    )


def is_negative_looking(rel):
    return bool(NEGATIVE_NAME_RE.search(Path(rel).name.lower()))


def no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def load_manifest(root):
    path = Path(root) / EXPECTED
    errors = []
    if not path.is_file():
        return None, [f"missing fixture expectation manifest: {EXPECTED.as_posix()}"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"),
                          object_pairs_hook=no_duplicate_keys)
    except (OSError, ValueError) as exc:
        return None, [f"invalid {EXPECTED.as_posix()}: {exc}"]
    if not isinstance(data, dict):
        return None, [f"invalid {EXPECTED.as_posix()}: top level must be an object"]
    if data.get("version") != 1:
        errors.append(f"invalid {EXPECTED.as_posix()}: version must be 1")
    negative = data.get("negative_fixtures")
    if not isinstance(negative, dict):
        errors.append(
            f"invalid {EXPECTED.as_posix()}: negative_fixtures must be an object")
        negative = {}
    structural = data.get("structural_positive", {})
    if not isinstance(structural, dict):
        errors.append(
            f"invalid {EXPECTED.as_posix()}: structural_positive must be an object")
        structural = {}
    for rel, entry in negative.items():
        if not isinstance(rel, str) or not rel.startswith("tests/cases/"):
            errors.append(f"invalid negative fixture key in manifest: {rel!r}")
        if not isinstance(entry, dict):
            errors.append(f"{rel}: fixture entry must be an object")
            continue
        if rel in structural:
            errors.append(f"{rel}: declared as both negative and structural_positive")
        kind = entry.get("kind")
        if kind == "diagnostic":
            code = entry.get("code")
            if not isinstance(code, str) or not DIAGNOSTIC_CODE_RE.match(code):
                errors.append(f"{rel}: invalid diagnostic code prefix {code!r}")
        elif kind == "runtime-trap":
            expected_stderr = entry.get("stderr")
            if not isinstance(expected_stderr, str) or not expected_stderr:
                errors.append(f"{rel}: runtime-trap requires non-empty stderr prefix")
            exit_code = entry.get("exit_code", 1)
            if isinstance(exit_code, bool) or not isinstance(exit_code, int):
                errors.append(f"{rel}: runtime-trap exit_code must be an integer")
        else:
            errors.append(f"{rel}: unknown fixture kind {kind!r}")
    for rel, note in structural.items():
        if not isinstance(rel, str) or not rel.startswith("tests/cases/"):
            errors.append(f"invalid structural_positive key in manifest: {rel!r}")
        elif not isinstance(note, str) or not note.strip():
            errors.append(f"{rel}: structural_positive requires a non-empty reason")
    if errors:
        return None, errors
    return {
        "negative_fixtures": negative,
        "structural_positive": structural,
    }, []


def token_mentioned(text, token):
    pattern = re.compile(
        r"(?<![A-Za-z0-9_.-])" + re.escape(token) + r"(?![A-Za-z0-9_.-])")
    return pattern.search(text) is not None


def collect_references(root, fixtures, manifest, errors):
    fixture_set = set(fixtures)
    refs = {rel: [] for rel in fixtures}
    tests_dir = Path(root) / "tests"
    if tests_dir.is_dir():
        for path in sorted(tests_dir.rglob("*")):
            if not path.is_file() or path.suffix not in TEST_SOURCE_SUFFIXES:
                continue
            rel_path = path.relative_to(root).as_posix()
            if rel_path.startswith("tests/cases/") or rel_path == SELF_PATH:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for fixture in fixtures:
                name = Path(fixture).name
                if token_mentioned(text, fixture) or token_mentioned(text, name):
                    refs[fixture].append(f"test:{rel_path}")

    manifest_keys = set(manifest.get("negative_fixtures", {}))
    manifest_keys.update(manifest.get("structural_positive", {}))
    for fixture in fixtures:
        if fixture in manifest_keys:
            refs[fixture].append(f"manifest:{EXPECTED.as_posix()}")

    # Fixture-to-fixture imports are references too, followed transitively
    # from anything already referenced by a test or manifest entry.
    edges = {rel: set() for rel in fixtures}
    import_re = re.compile(r'\(import\s+"([^"]+)"')
    root_resolved = Path(root).resolve()
    for rel in fixtures:
        path = Path(root) / rel
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for target in import_re.findall(text):
            resolved = (path.parent / target).resolve()
            try:
                target_rel = resolved.relative_to(root_resolved).as_posix()
            except ValueError:
                continue
            if target_rel in fixture_set:
                edges[rel].add(target_rel)
            elif target.startswith("../../lib/std") or target.startswith("../../anlang/"):
                continue
            elif target.endswith((".anl", ".anlir")):
                errors.append(
                    f"fixture import missing: {rel} imports {target!r}")

    queue = [rel for rel in fixtures if refs[rel]]
    seen = set(queue)
    while queue:
        current = queue.pop()
        for target in sorted(edges.get(current, ())):
            if target not in seen:
                seen.add(target)
                refs[target].append(f"import:{current}")
                queue.append(target)
        # If a fixture is reached only through imports, a later manifest/test
        # seed still wins; seen tracks closure membership.

    return refs


def first_diagnostic_line(stderr):
    for line in stderr.decode("utf-8", "replace").splitlines():
        if line.strip():
            return line.strip()
    return ""


def check_result(anlang, root, rel, timeout=60):
    return run_tool(anlang, ["check", str(Path(root) / rel)], root, timeout)


def scan_root(root, anlang):
    root = Path(root).resolve()
    errors = []
    counts = {
        "fixtures": 0,
        "positive": 0,
        "diagnostic": 0,
        "runtime_trap": 0,
        "structural_positive": 0,
    }
    fixtures = fixture_files(root)
    counts["fixtures"] = len(fixtures)
    if not fixtures:
        return [f"no fixtures found under {root / 'tests' / 'cases'}"], counts

    manifest, manifest_errors = load_manifest(root)
    errors.extend(manifest_errors)
    if manifest is None:
        manifest = {"negative_fixtures": {}, "structural_positive": {}}
    negative = manifest["negative_fixtures"]
    structural = manifest["structural_positive"]

    fixture_set = set(fixtures)
    for rel in sorted(set(negative) | set(structural)):
        if rel not in fixture_set:
            errors.append(f"manifest references missing fixture: {rel}")

    refs = collect_references(root, fixtures, manifest, errors)
    for rel in fixtures:
        if not refs[rel]:
            errors.append(
                f"unreferenced fixture: {rel} "
                f"(no test, manifest, or fixture-import reference)")

    for rel in fixtures:
        entry = negative.get(rel)
        if rel in structural:
            result = check_result(anlang, root, rel)
            if result.returncode != 0:
                line = first_diagnostic_line(result.stderr)
                errors.append(
                    f"structural_positive fixture rejected by check: {rel} "
                    f"({line or 'no diagnostic'})")
            else:
                counts["structural_positive"] += 1
            continue
        if entry is not None:
            kind = entry.get("kind")
            if kind == "diagnostic":
                result = check_result(anlang, root, rel)
                if result.returncode == 0:
                    errors.append(
                        f"expected diagnostic rejection but check passed: {rel} "
                        f"(expected code prefix {entry['code']})")
                    continue
                line = first_diagnostic_line(result.stderr)
                if not line:
                    errors.append(
                        f"diagnostic missing stderr for negative fixture: {rel}")
                    continue
                actual_code = line.split(None, 1)[0]
                if not actual_code.startswith(entry["code"]):
                    errors.append(
                        f"diagnostic mismatch: {rel}: expected code prefix "
                        f"{entry['code']}, got {actual_code} ({line})")
                    continue
                counts["diagnostic"] += 1
            elif kind == "runtime-trap":
                checked = check_result(anlang, root, rel)
                if checked.returncode != 0:
                    line = first_diagnostic_line(checked.stderr)
                    errors.append(
                        f"runtime-trap fixture must pass check: {rel} "
                        f"({line or 'no diagnostic'})")
                    continue
                try:
                    result = run_tool(anlang, ["run", str(Path(root) / rel)],
                                      root, timeout=30)
                except subprocess.TimeoutExpired:
                    errors.append(
                        f"runtime-trap fixture timed out under run: {rel}")
                    continue
                expected_exit = entry.get("exit_code", 1)
                if result.returncode != expected_exit:
                    line = first_diagnostic_line(result.stderr)
                    errors.append(
                        f"runtime-trap exit mismatch: {rel}: expected "
                        f"{expected_exit}, got {result.returncode} "
                        f"({line or 'no stderr'})")
                    continue
                lines = result.stderr.decode("utf-8", "replace").splitlines()
                prefix = entry["stderr"]
                if not any(line.startswith(prefix) for line in lines):
                    errors.append(
                        f"runtime-trap stderr mismatch: {rel}: expected line "
                        f"prefix {prefix!r}, got {lines!r}")
                    continue
                counts["runtime_trap"] += 1
            continue

        result = check_result(anlang, root, rel)
        if result.returncode != 0:
            line = first_diagnostic_line(result.stderr)
            errors.append(
                f"undeclared negative fixture: {rel} is rejected by check "
                f"({line or 'no diagnostic'}) but is missing from "
                f"{EXPECTED.as_posix()}")
        elif is_negative_looking(rel):
            errors.append(
                f"negative-looking fixture not declared: {rel} passes check "
                f"but is absent from {EXPECTED.as_posix()} "
                f"negative_fixtures/structural_positive")
        else:
            counts["positive"] += 1

    return errors, counts


def dual_backend_checks(root, anlang):
    root = Path(root).resolve()
    errors = []
    locked = []

    eval_add = root / "tests" / "cases" / "eval_add.anlir"
    if eval_add.is_file():
        interp = run_tool(anlang, ["run", str(eval_add)], root, timeout=60)
        if (interp.returncode != 0 or interp.stdout != b"5\n" or
                interp.stderr):
            errors.append(
                "positive eval_add.anlir interpreter mismatch: "
                f"rc={interp.returncode} stdout={interp.stdout!r} "
                f"stderr={interp.stderr.decode('utf-8', 'replace')!r}")
        else:
            print("positive eval_add.anlir interpreter: 5")
            locked.append("interpreter eval_add")
        with tempfile.TemporaryDirectory(prefix="anl-fixture-native-") as tmp:
            exe = Path(tmp) / "eval_add"
            built = run_tool(anlang, ["build", str(eval_add), "-o", str(exe)],
                             root, timeout=120)
            if built.returncode != 0 or not exe.is_file():
                errors.append(
                    "positive eval_add.anlir native build failed: "
                    f"rc={built.returncode} "
                    f"stderr={built.stderr.decode('utf-8', 'replace')!r}")
            else:
                native = subprocess.run(
                    [str(exe)], cwd=str(root), env=clean_env(),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
                if native.returncode != 5 or native.stdout or native.stderr:
                    errors.append(
                        "positive eval_add.anlir native mismatch: "
                        f"rc={native.returncode} stdout={native.stdout!r} "
                        f"stderr={native.stderr.decode('utf-8', 'replace')!r}")
                else:
                    print("positive eval_add.anlir native: exit 5")
                    locked.append("native eval_add")

    cases = [
        ("run", "tests/cases/fnvalues_bad_effect.anl", "E_EFFECT_MISMATCH"),
        ("run", "tests/cases/rawptr_bad_core_unsafe.anlir",
         "E_UNSAFE_CONTEXT"),
        ("native-run", "tests/cases/rawptr_bad_core_unsafe.anlir",
         "E_UNSAFE_CONTEXT"),
    ]
    for command, rel, code in cases:
        path = root / rel
        if not path.is_file():
            continue
        result = run_tool(anlang, [command, str(path)], root, timeout=120)
        line = first_diagnostic_line(result.stderr)
        if (result.returncode == 0 or not line or
                not line.split(None, 1)[0].startswith(code)):
            errors.append(
                f"negative fixture not rejected by {command}: {rel}: "
                f"rc={result.returncode} expected {code} got {line or 'none'}")
        else:
            print(f"negative {rel} rejected by {command}: {code}")
            locked.append(f"{command} {rel}")

    neg_build = root / "tests" / "cases" / "fnvalues_bad_effect.anl"
    if neg_build.is_file():
        with tempfile.TemporaryDirectory(prefix="anl-fixture-neg-") as tmp:
            exe = Path(tmp) / "must_not_exist"
            result = run_tool(anlang, ["build", str(neg_build), "-o", str(exe)],
                              root, timeout=120)
            if result.returncode == 0 or exe.exists():
                errors.append(
                    "negative fixture fnvalues_bad_effect.anl was accepted by "
                    f"build (rc={result.returncode}, binary={exe.exists()})")
            else:
                print("negative fnvalues_bad_effect.anl rejected by build")
                locked.append("build fnvalues_bad_effect")
    return errors, len(locked)


VALID_FIXTURE = '''(anl 1
  (module self.good)
  (fn main (params) (ret u32) (effects)
    (return (const u32 0))))
'''

IMPORT_LIB = '''(anl 1
  (module self.import_lib)
  (fn id (params (x u32)) (ret u32) (effects) (return x)))
'''

IMPORT_MAIN = '''(anl 1
  (module self.import_main)
  (import "import_lib.anl" (only (id my_id)))
  (fn main (params) (ret u32) (effects)
    (return (const u32 0))))
'''

BAD_FIXTURE = '''(anl 1
  (module self.bad)
  (fn main (params) (ret u32) (effects)
    (let x (const i128 1))
    (return (const u32 0))))
'''

TRAP_FIXTURE = '''(anl 1
  (module self.trap)
  (fn main (params) (ret u32) (effects)
    (let p (unsafe (ptr.from_u64 u32 (const u64 0))))
    (return (unsafe (ptr.load p)))))
'''

SELF_TEST_REFS = '''"""Synthetic fixture references for fixture discovery self-tests."""
CASES = [
    "good.anl",
    "import_main.anl",
    "bad_code.anl",
    "rawptr_trap_self.anl",
    "self_bad_positive.anl",
]
'''


def write_case_tree(base, *, extra=None, manifest_update=None,
                    test_append=""):
    files = {
        "tests/cases/good.anl": VALID_FIXTURE,
        "tests/cases/import_lib.anl": IMPORT_LIB,
        "tests/cases/import_main.anl": IMPORT_MAIN,
        "tests/cases/bad_code.anl": BAD_FIXTURE,
        "tests/cases/rawptr_trap_self.anl": TRAP_FIXTURE,
        "tests/cases/self_bad_positive.anl": VALID_FIXTURE,
        "tests/test_refs.py": SELF_TEST_REFS + test_append,
        "tests/cases/EXPECTED.json": json.dumps({
            "version": 1,
            "description": "synthetic self-test manifest",
            "negative_fixtures": {
                "tests/cases/bad_code.anl": {
                    "kind": "diagnostic",
                    "code": "E_UNSUPPORTED",
                },
                "tests/cases/rawptr_trap_self.anl": {
                    "kind": "runtime-trap",
                    "exit_code": 1,
                    "stderr": "raw memory error: null dereference",
                },
            },
            "structural_positive": {
                "tests/cases/self_bad_positive.anl":
                    "synthetic accepted fixture whose name contains bad",
            },
        }, indent=2) + "\n",
    }
    for rel, text in (extra or {}).items():
        files[rel] = text
    root = Path(base)
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    manifest_path = root / EXPECTED
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest_update is not None:
        manifest_update(manifest)
    manifest_path.write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return root


def invoke_gate_cli(root, anlang):
    return subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--root", str(root),
         "--anlang", str(anlang), "--skip-self-test"],
        cwd=str(root), env=clean_env(), stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=120)


def self_tests(anlang):
    errors = []
    cases = 0
    tmp_base = Path(tempfile.mkdtemp(prefix="anl-fixture-discovery-self-"))
    try:
        # Positive + boundary: the import-only fixture is referenced through a
        # transitive fixture import; structural-positive override is accepted.
        base = write_case_tree(tmp_base / "positive")
        proc = invoke_gate_cli(base, anlang)
        out = (proc.stdout + proc.stderr).decode("utf-8", "replace")
        if proc.returncode != 0 or "fixture discovery smoke ok:" not in out:
            errors.append(
                "self-test positive baseline unexpectedly failed: "
                f"rc={proc.returncode} {out}")
        else:
            print("self-test positive: baseline with import-only reference passes")
            cases += 1

        def expect_cli_failure(name, tree, needles):
            nonlocal cases
            proc = invoke_gate_cli(tree, anlang)
            out = (proc.stdout + proc.stderr).decode("utf-8", "replace")
            if proc.returncode == 0:
                errors.append(
                    f"self-test negative {name}: gate unexpectedly passed")
                return
            missing = [needle for needle in needles if needle not in out]
            if missing:
                errors.append(
                    f"self-test negative {name}: missing {missing!r} in output: "
                    f"{out[:1000]}")
                return
            print(f"self-test negative {name}: gate failed with expected message")
            cases += 1

        # 1. Deliberately add an unreferenced fixture: gate must fail.
        orphan = write_case_tree(
            tmp_base / "orphan",
            extra={"tests/cases/orphan_extra.anl": VALID_FIXTURE})
        expect_cli_failure("orphan fixture", orphan,
                           ["unreferenced fixture: tests/cases/orphan_extra.anl"])

        # 2. Deliberately corrupt an expected diagnostic code: gate must fail.
        def wrong_code(manifest):
            manifest["negative_fixtures"]["tests/cases/bad_code.anl"]["code"] = \
                "E_UNKNOWN_NAME"

        wrong = write_case_tree(tmp_base / "wrong_code",
                                manifest_update=wrong_code)
        expect_cli_failure(
            "wrong diagnostic expectation", wrong,
            ["diagnostic mismatch: tests/cases/bad_code.anl",
             "E_UNKNOWN_NAME", "E_UNSUPPORTED"])

        # 3. New rejected fixture that is referenced but not registered.
        undeclared = write_case_tree(
            tmp_base / "undeclared_negative",
            extra={"tests/cases/new_bad_fixture.anl": BAD_FIXTURE},
            test_append='CASES.append("new_bad_fixture.anl")\n')
        expect_cli_failure(
            "undeclared diagnostic fixture", undeclared,
            ["undeclared negative fixture: tests/cases/new_bad_fixture.anl"])

        # 4. New negative-looking fixture that compiles but is not declared.
        sneaky = write_case_tree(
            tmp_base / "undeclared_positive_name",
            extra={"tests/cases/sneaky_bad_fixture.anl": VALID_FIXTURE},
            test_append='CASES.append("sneaky_bad_fixture.anl")\n')
        expect_cli_failure(
            "undeclared negative-looking fixture", sneaky,
            ["negative-looking fixture not declared: "
             "tests/cases/sneaky_bad_fixture.anl"])

        # 5. Corrupt a runtime-trap stderr expectation: gate must fail.
        def wrong_trap(manifest):
            manifest["negative_fixtures"][
                "tests/cases/rawptr_trap_self.anl"]["stderr"] = \
                "raw memory error: wrong category"

        trap = write_case_tree(tmp_base / "wrong_trap",
                               manifest_update=wrong_trap)
        expect_cli_failure(
            "wrong runtime-trap expectation", trap,
            ["runtime-trap stderr mismatch: tests/cases/rawptr_trap_self.anl"])

        # 6. Manifest entry naming a missing fixture: gate must fail.
        def ghost(manifest):
            manifest["negative_fixtures"]["tests/cases/ghost_bad.anl"] = {
                "kind": "diagnostic",
                "code": "E_TYPE_INVALID",
            }

        missing = write_case_tree(tmp_base / "missing_manifest_fixture",
                                  manifest_update=ghost)
        expect_cli_failure(
            "manifest missing fixture", missing,
            ["manifest references missing fixture: tests/cases/ghost_bad.anl"])
    finally:
        shutil.rmtree(tmp_base, ignore_errors=True)
    return errors, cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT),
                        help="repository root to scan (default: repo root)")
    parser.add_argument("--anlang", default=None,
                        help="path to anlangc (default: ROOT/build/anlangc)")
    parser.add_argument("--skip-self-test", action="store_true",
                        help="run only the fixture scan and dual-backend checks")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    anlang = (Path(args.anlang).resolve() if args.anlang
              else root / "build" / "anlangc")
    if not anlang.is_file():
        print("anlangc missing; run make first", file=sys.stderr)
        sys.exit(1)

    errors, counts = scan_root(root, anlang)
    if errors:
        print("fixture discovery smoke failed:", file=sys.stderr)
        for error in errors:
            print(" -", error, file=sys.stderr)
        sys.exit(1)
    print(
        f"fixture scan ok: {counts['fixtures']} fixtures referenced; "
        f"{counts['diagnostic']} diagnostic negatives rejected; "
        f"{counts['runtime_trap']} runtime traps matched; "
        f"{counts['structural_positive']} structural positive overrides; "
        f"{counts['positive']} positive fixtures checked")

    backend_errors, backend_count = dual_backend_checks(root, anlang)
    if backend_errors:
        print("fixture discovery dual-backend checks failed:", file=sys.stderr)
        for error in backend_errors:
            print(" -", error, file=sys.stderr)
        sys.exit(1)
    if backend_count:
        print(f"dual-backend fixture checks ok: {backend_count}")

    self_count = 0
    if not args.skip_self_test:
        self_errors, self_count = self_tests(anlang)
        if self_errors:
            print("fixture discovery self-tests failed:", file=sys.stderr)
            for error in self_errors:
                print(" -", error, file=sys.stderr)
            sys.exit(1)
        print(f"fixture discovery self-tests ok: {self_count} cases")

    print(
        f"fixture discovery smoke ok: {counts['fixtures']} fixtures, "
        f"{counts['diagnostic']} diagnostic negatives, "
        f"{counts['runtime_trap']} runtime traps, "
        f"{counts['structural_positive']} structural positives, "
        f"{counts['positive']} positives, {backend_count} dual-backend checks, "
        f"{self_count} self-tests")


if __name__ == "__main__":
    main()
