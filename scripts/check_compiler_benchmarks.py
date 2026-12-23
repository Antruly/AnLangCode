#!/usr/bin/env python3
"""Check website/data/compiler-benchmarks.json and its README/site wiring."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "website" / "data" / "compiler-benchmarks.json"
README_ZH = ROOT / "README.zh-CN.md"
README_EN = ROOT / "README.md"
SITE_HTML = ROOT / "website" / "index.html"
SITE_JS = ROOT / "website" / "site.js"

ERRORS: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        ERRORS.append(message)


def approx(actual: float, expected: float, tol: float = 0.011) -> bool:
    return abs(float(actual) - float(expected)) <= tol


def require_fields(obj: dict, fields: list[str], where: str) -> None:
    for field in fields:
        check(field in obj, f"{where}: missing field '{field}'")


def main() -> int:
    try:
        data = json.loads(DATA.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - report parse/read failures
        print(f"compiler benchmark check failed: cannot read {DATA}: {exc}", file=sys.stderr)
        return 1

    # ---- top level ----
    require_fields(
        data,
        [
            "schema_version",
            "updated_at",
            "source_note",
            "toolchains",
            "requirements",
            "feature_matrix",
            "limitations",
            "language_comparison_note",
        ],
        "root",
    )
    check(data.get("schema_version") == 1, "schema_version must be 1")
    check(
        isinstance(data.get("updated_at"), str)
        and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["updated_at"])),
        "updated_at must be YYYY-MM-DD",
    )
    for field in ("source_note", "language_comparison_note"):
        value = data.get(field)
        check(isinstance(value, dict), f"{field} must be an object")
        if isinstance(value, dict):
            for lang in ("zh", "en"):
                check(
                    isinstance(value.get(lang), str) and bool(value[lang].strip()),
                    f"{field}.{lang} must be a non-empty string",
                )

    # ---- toolchains ----
    toolchains = data.get("toolchains", [])
    expected_names = [
        "AnLang / clang",
        "C / clang",
        "C / gcc",
        "C++ / clang++",
        "C++ / g++",
        "Rust / rustc",
        "Go / go",
        "Python / python3",
        "C# / mono",
        "Java / javac",
    ]
    check(isinstance(toolchains, list) and len(toolchains) == 10, "toolchains must have 10 entries")
    toolchain_fields = [
        "name",
        "loc",
        "compile_ms",
        "startup_ms",
        "run_ms",
        "compute_ms",
        "cpu_pct",
        "rss_kb",
        "artifact_kb",
        "is_anlang",
    ]
    by_name: dict[str, dict] = {}
    for index, item in enumerate(toolchains if isinstance(toolchains, list) else []):
        where = f"toolchains[{index}]"
        require_fields(item, toolchain_fields, where)
        name = item.get("name")
        by_name[name] = item
        if index < len(expected_names):
            check(name == expected_names[index], f"{where}: name {name!r} != {expected_names[index]!r}")
        for field in toolchain_fields:
            if field in ("name", "is_anlang"):
                continue
            check(
                isinstance(item.get(field), (int, float)) and not isinstance(item.get(field), bool),
                f"{where}.{field} must be numeric",
            )
        check(isinstance(item.get("is_anlang"), bool), f"{where}.is_anlang must be boolean")
        check(item.get("is_anlang") is (name == "AnLang / clang"), f"{where}.is_anlang mismatch")
    anlang = by_name.get("AnLang / clang", {})
    c_clang = by_name.get("C / clang", {})
    cpp_clang = by_name.get("C++ / clang++", {})
    rust = by_name.get("Rust / rustc", {})

    # ---- requirements ----
    requirements = data.get("requirements", [])
    check(isinstance(requirements, list), "requirements must be an array")
    req_by_id: dict[str, dict] = {}
    req_fields = [
        "id",
        "label_zh",
        "label_en",
        "current",
        "target",
        "unit",
        "direction",
        "display_zh",
        "display_en",
        "state",
        "over_target",
        "in_progress",
        "note_zh",
        "note_en",
    ]
    for index, item in enumerate(requirements if isinstance(requirements, list) else []):
        where = f"requirements[{index}]"
        require_fields(item, req_fields, where)
        req_id = item.get("id")
        req_by_id[req_id] = item
        for field in ("label_zh", "label_en", "unit", "display_zh", "display_en", "note_zh", "note_en"):
            check(
                isinstance(item.get(field), str) and bool(item[field].strip()),
                f"{where}.{field} must be a non-empty string",
            )
        for field in ("current", "target"):
            check(
                isinstance(item.get(field), (int, float)) and not isinstance(item.get(field), bool),
                f"{where}.{field} must be numeric",
            )
        check(item.get("direction") in ("higher", "lower"), f"{where}.direction invalid")
        check(item.get("state") in ("pass", "partial", "fail"), f"{where}.state invalid")
        check(isinstance(item.get("over_target"), bool), f"{where}.over_target must be boolean")
        check(isinstance(item.get("in_progress"), bool), f"{where}.in_progress must be boolean")
        if item.get("state") == "pass":
            check(item.get("over_target") is True, f"{where}: pass must set over_target true")
            if item.get("direction") == "higher":
                check(item.get("current", 0) >= item.get("target", 0), f"{where}: pass but current < target")
            else:
                check(item.get("current", 0) <= item.get("target", 0), f"{where}: pass but current > target")
        elif item.get("state") == "fail":
            check(item.get("over_target") is False, f"{where}: fail must set over_target false")
            if item.get("direction") == "higher":
                check(item.get("current", 0) < item.get("target", 0), f"{where}: fail but current >= target")
            else:
                check(item.get("current", 0) > item.get("target", 0), f"{where}: fail but current <= target")

    required_ids = [
        "runtime_vs_c",
        "startup_vs_c",
        "binary_size_vs_c",
        "compile_vs_cpp",
        "json_dom_34k_vs_yyjson",
    ]
    for req_id in required_ids:
        check(req_id in req_by_id, f"requirements: missing required id '{req_id}'")

    runtime = req_by_id.get("runtime_vs_c", {})
    if runtime and anlang and c_clang:
        expected = round(anlang["compute_ms"] / c_clang["compute_ms"], 2)
        check(approx(runtime.get("current", 0), 1.26), "runtime_vs_c current must be 1.26")
        check(approx(runtime.get("current", 0), expected), f"runtime_vs_c current {runtime.get('current')} != toolchain ratio {expected}")
        check(approx(runtime.get("target", 0), 1.30), "runtime_vs_c target must be 1.30")
        check(runtime.get("state") == "pass" and runtime.get("over_target") is True, "runtime_vs_c must pass/over_target")
        for token in ("4.12", "3.27", "1.26"):
            check(token in runtime.get("display_zh", "") + runtime.get("display_en", ""), f"runtime_vs_c display missing {token}")

    startup = req_by_id.get("startup_vs_c", {})
    if startup and anlang and c_clang:
        expected = round(anlang["startup_ms"] / c_clang["startup_ms"], 2)
        check(approx(startup.get("current", 0), 0.93), "startup_vs_c current must be 0.93")
        check(approx(startup.get("current", 0), expected), f"startup_vs_c current {startup.get('current')} != toolchain ratio {expected}")
        check(approx(startup.get("target", 0), 1.0), "startup_vs_c target must be 1.0")
        check(startup.get("state") == "pass" and startup.get("over_target") is True, "startup_vs_c must pass/over_target")
        for token in ("0.40", "0.43", "0.93"):
            check(token in startup.get("display_zh", "") + startup.get("display_en", ""), f"startup_vs_c display missing {token}")

    binary = req_by_id.get("binary_size_vs_c", {})
    if binary and anlang and c_clang and cpp_clang:
        expected = round(anlang["artifact_kb"] / c_clang["artifact_kb"], 2)
        check(approx(binary.get("current", 0), 1.02), "binary_size_vs_c current must be 1.02")
        check(approx(binary.get("current", 0), expected), f"binary_size_vs_c current {binary.get('current')} != toolchain ratio {expected}")
        check(approx(binary.get("target", 0), 1.10), "binary_size_vs_c target must be 1.10")
        check(binary.get("state") == "pass" and binary.get("over_target") is True, "binary_size_vs_c must pass/over_target")
        for token in ("16.0", "15.7", "1.02", "16.5", "0.97"):
            check(token in binary.get("display_zh", "") + binary.get("display_en", ""), f"binary_size_vs_c display missing {token}")

    compile_req = req_by_id.get("compile_vs_cpp", {})
    if compile_req and anlang and cpp_clang and rust:
        expected_cpp = round(cpp_clang["compile_ms"] / anlang["compile_ms"], 2)
        expected_rust = round(rust["compile_ms"] / anlang["compile_ms"], 2)
        check(approx(compile_req.get("current", 0), 2.15), "compile_vs_cpp current must be 2.15")
        check(approx(compile_req.get("current", 0), expected_cpp, 0.02), f"compile_vs_cpp current {compile_req.get('current')} != toolchain ratio {expected_cpp}")
        check(approx(compile_req.get("target", 0), 1.50), "compile_vs_cpp target must be 1.50")
        check(compile_req.get("state") == "pass" and compile_req.get("over_target") is True, "compile_vs_cpp must pass/over_target")
        for token in ("84.6", "181.9", "2.15", "271.3", "3.21"):
            check(token in compile_req.get("display_zh", "") + compile_req.get("display_en", ""), f"compile_vs_cpp display missing {token}")
        notes = compile_req.get("note_zh", "") + compile_req.get("note_en", "")
        for token in ("Go", "Python"):
            check(token in notes, f"compile_vs_cpp note must honestly mention {token}")

    json_req = req_by_id.get("json_dom_34k_vs_yyjson", {})
    if json_req:
        check(json_req.get("state") == "fail", "json_dom_34k_vs_yyjson must remain state=fail")
        check(json_req.get("over_target") is False, "json_dom_34k_vs_yyjson over_target must be false")
        check(json_req.get("in_progress") is False, "json_dom_34k_vs_yyjson in_progress must be false")
        check(approx(json_req.get("target", 0), 0.769, 0.001), "json_dom_34k_vs_yyjson target must be 0.769")
        for token in ("0.769", "19.0"):
            check(token in json_req.get("display_zh", "") + json_req.get("display_en", ""), f"json_dom_34k_vs_yyjson display missing {token}")

    json_5m = req_by_id.get("json_5m_dom")
    if json_5m:
        check(json_5m.get("state") == "pass" and json_5m.get("over_target") is True, "json_5m_dom must pass/over_target")
        check(approx(json_5m.get("current", 0), 0.31, 0.02), "json_5m_dom current should be ~0.31")

    # ---- feature matrix ----
    matrix = data.get("feature_matrix", {})
    check(isinstance(matrix, dict), "feature_matrix must be an object")
    languages = matrix.get("languages", [])
    expected_langs = [
        ("anlang", "AnLang"),
        ("c", "C"),
        ("cpp", "C++"),
        ("rust", "Rust"),
        ("go", "Go"),
        ("python", "Python"),
    ]
    check(
        isinstance(languages, list)
        and [(x.get("id"), x.get("label")) for x in languages] == expected_langs,
        "feature_matrix.languages must be AnLang/C/C++/Rust/Go/Python",
    )
    rows = matrix.get("rows", [])
    expected_row_ids = [
        "native_compile_no_gc",
        "default_memory_safety",
        "type_effect_ownership_validation",
        "builtin_protocol_stdlib",
        "debugger_dap",
        "mcp_ai_tooling",
        "c_ffi",
        "cross_platform",
        "package_management_ecosystem",
    ]
    check(isinstance(rows, list), "feature_matrix.rows must be an array")
    row_ids = [row.get("id") for row in rows] if isinstance(rows, list) else []
    check(row_ids == expected_row_ids, f"feature_matrix rows must be {expected_row_ids}")
    allowed_values = {
        "yes": "是",
        "no": "否",
        "partial": "部分",
        "third_party": "第三方",
        "mature": "成熟",
        "limited": "有限",
    }
    lang_keys = [item[0] for item in expected_langs]
    for row in rows if isinstance(rows, list) else []:
        row_id = row.get("id", "?")
        for field in ("label_zh", "label_en"):
            check(isinstance(row.get(field), str) and bool(row[field].strip()), f"feature_matrix.{row_id}.{field} missing")
        cells = row.get("cells", {})
        check(set(cells) == set(lang_keys), f"feature_matrix.{row_id}.cells languages mismatch")
        for lang in lang_keys:
            cell = cells.get(lang, {})
            value = cell.get("value")
            check(value in allowed_values, f"feature_matrix.{row_id}.{lang}: invalid value {value!r}")
            if value in allowed_values:
                check(cell.get("value_zh") == allowed_values[value], f"feature_matrix.{row_id}.{lang}: value_zh mismatch")
                check(isinstance(cell.get("value_en"), str) and bool(cell["value_en"].strip()), f"feature_matrix.{row_id}.{lang}: value_en missing")
            for field in ("note_zh", "note_en"):
                check(
                    isinstance(cell.get(field), str) and bool(cell[field].strip()),
                    f"feature_matrix.{row_id}.{lang}: {field} missing",
                )

    # ---- limitations ----
    limitations = data.get("limitations", [])
    check(isinstance(limitations, list) and len(limitations) >= 7, "limitations must list the known gaps")
    limitation_text = ""
    for index, item in enumerate(limitations if isinstance(limitations, list) else []):
        where = f"limitations[{index}]"
        require_fields(item, ["id", "zh", "en"], where)
        for field in ("id", "zh", "en"):
            check(isinstance(item.get(field), str) and bool(item[field].strip()), f"{where}.{field} missing")
        limitation_text += str(item.get("zh", "")) + " " + str(item.get("en", ""))
    for token in ("Linux x86_64", "64", "1024", "i128", "包管理", "package manager"):
        check(token in limitation_text, f"limitations missing expected coverage: {token}")

    # ---- README consistency ----
    readme_zh = README_ZH.read_text(encoding="utf-8")
    readme_en = README_EN.read_text(encoding="utf-8")
    for path, text in ((README_ZH, readme_zh), (README_EN, readme_en)):
        for token in (
            "website/data/compiler-benchmarks.json",
            "docs/COMPILER_BENCHMARK_DATA.md",
            "docs/BENCHMARKS.md",
            "4.12",
            "3.27",
            "1.26",
            "0.40",
            "0.43",
            "0.93",
            "16.0",
            "15.7",
            "1.02",
            "16.5",
            "0.97",
            "84.6",
            "181.9",
            "2.15",
            "271.3",
            "3.21",
            "0.769",
            "19.0",
            "Linux x86_64",
            "i128",
        ):
            check(token in text, f"{path.name} missing key benchmark token {token!r}")
    check("性能要求与功能对比" in readme_zh, "README.zh-CN.md missing requirements section heading")
    check("未达" in readme_zh, "README.zh-CN.md must show the unmet JSON requirement")
    check("Performance requirements & capability comparison" in readme_en, "README.md missing requirements section heading")
    check("Unmet" in readme_en, "README.md must show the unmet JSON requirement")

    # ---- website wiring ----
    html = SITE_HTML.read_text(encoding="utf-8")
    js = SITE_JS.read_text(encoding="utf-8")
    check('id="requirements"' in html, "website/index.html missing #requirements section")
    check('href="#requirements"' in html, "website/index.html nav missing #requirements link")
    bench_pos = html.find('id="bench"')
    req_pos = html.find('id="requirements"')
    debug_pos = html.find('id="debug"')
    check(
        0 <= bench_pos < req_pos < debug_pos,
        "website/index.html #requirements must be after #bench and before #debug",
    )
    check("data/compiler-benchmarks.json" in html or "data/compiler-benchmarks.json" in js, "site does not reference data/compiler-benchmarks.json")
    check("compiler-benchmarks.json" in js, "site.js must load compiler-benchmarks.json")
    check("docs/BENCHMARKS.md" in html or "docs/BENCHMARKS.md" in js, "site error fallback must link docs/BENCHMARKS.md")
    check("data-en" in html, "website bilingual data-en mechanism missing")

    # ---- report ----
    if ERRORS:
        for error in ERRORS:
            print(f"ERROR: {error}", file=sys.stderr)
        print(f"compiler benchmark check failed: {len(ERRORS)} error(s)", file=sys.stderr)
        return 1
    print(
        "compiler benchmark checks ok: "
        f"{len(toolchains)} toolchains, {len(requirements)} requirements, "
        f"{len(rows)} feature rows, {len(limitations)} limitations"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
