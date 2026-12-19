# AnLang VS Code Extension

Language support for AnLang `.anl` / `.anh` / `.anlir` files:

- syntax highlighting for S-expression syntax, keywords, types, core ops, numbers, strings, comments
- language configuration (`;` line comments, nested `#| ... |#` block comments, bracket pairs)
- snippets for modules, functions, coroutines and std imports
- one-click formatting via `anlangc fmt` (Format Document / `AnLang: Format Document`)
- live diagnostics: runs `anlangc check --json` on open/change (debounced)/save and publishes errors/warnings to Problems panel and editor squiggles (source `anlangc`, code/rule, line/column mapped; missing/extra parenthesis hints such as "missing closing ')'")
- `AnLang: Check Document` command for manual check with notification summary
- syntax errors (missing/extra parentheses, unterminated forms) are reported as **red squiggles** at the exact line/column in the editor and in the Problems panel; diagnostic messages include `(line X, col Y)` plus the error message and a human-readable `reason:` (e.g. unclosed `(`, extra `)`, type/effect/ownership/bounds/import cause)

## Development / install

```sh
cd editors/vscode
# copy or symlink into ~/.vscode/extensions/anlang-0.1.0 (or package with vsce)
code --extensionDevelopmentPath="$(pwd)"
```

The formatter searches the configured `anlang.format.command` (default `anlangc`), then
`<workspace>/build/anlangc`, `<workspace>/AnLangCode/build/anlangc` and
`<workspace>/../AnLangCode/build/anlangc`.

Format Document (`Shift+Alt+F`) or run command `AnLang: Format Document`.

## Colors and icons

- Comments are also forced to dark green (`#6A9955`, italic) through editor decorations, so they stay dark green regardless of the active theme.
- The extension contributes **AnLang Dark** color theme: comments are dark green (`#6A9955`, italic),
  keywords/strings/numbers/types/builtins/parentheses have dedicated colors similar to C++/VS Code Dark+.
  Select `AnLang Dark` via `Preferences: Color Theme` (Ctrl+K Ctrl+T) for the intended palette.
- Project tree uses distinct icons/colors and descriptions by file type:
  - project manifest `anlang.toml` — gear icon, orange; lockfile `anlang.lock` — lock icon, yellow
  - `.anl` source — blue file-code icon, description `source`
  - `.anh` interface — purple interface icon, description `interface`
  - `.anlir` IR — yellow namespace icon, description `IR`
  - `.anlo` object — orange binary icon, description `object`
  - `.anla` / `.anl.so` / `.anl.dylib` / `.anl.dll` / `.anl.lib` — purple library icon, description `static/shared library`
  - `.anlpkg` package — orange package icon; docs `.md` green book icon; `.json/.toml` config icons
  - executable binaries — green terminal icon
  - missing imports — red warning icon with `file:line -> spec` description
- Each file item has a description tag (source/interface/IR/object/library/package/config/dependency/entry)
  so project files, sources, dependencies and other formats are visually distinguishable.

## Project tree

The AnLang activity-bar view reads `anlang.toml` (or defaults to `src/main.anl`), scans all
`.anl` files under the workspace (skipping `build/`, `dist/`, `.git`, `node_modules`,
`third_party/`), parses `(import "...")` declarations, and shows:

- `Project: <name>` with root path tooltip
- `Build Project (anlangc)` one-click build action
- project entry file
- Source Files (`.anl` / `.anh`) separated from Project Files (manifest/config/docs incl. `.vscode` config), Build Artifacts (`.anlir`/`.anlo`/`.anla`/shared/static libs/executables) and Other Files — each category has its own folder, icon, color and description; empty groups show an explanatory placeholder
- resolved transitive dependencies of the entry
- any missing imports (warning icon with exact file -> import path)

The tree refreshes on file create/delete and configuration changes; `AnLang: Show Project Dependencies`
prints the full dependency report to the AnLang output channel.

## Project workflow

The extension also acts as an IDE front-end for `anlangc`:

- `AnLang: New Project` — scaffolds `anlang.toml`, `src/main.anl`, `include/`, `build/`, `dist/`
- `AnLang: Build Project` — finds the nearest project root (`anlang.toml` from active `.anl` ancestors or workspace folders), reads `name`/`entry`/`out`, falls back to the active `.anl` file if the manifest entry is absent, compiles with `anlangc build`, creates `build/` if needed, reports output/errors
- `AnLang: Build Current File` — compiles the active `.anl` to `build/<stem>`
- `AnLang: Run Current File (Interpreter)` — runs `anlangc run <file>` in the AnLang output channel
- `AnLang: Build and Run (Native)` — opens an AnLang terminal and executes `anlangc native-run <file>`
- `AnLang: Check Document` — runs `anlangc check --json`, updates Problems panel and red squiggles
- Task provider (`type: "anlang"`): `Build Project`, `Build Current File`, `Run`, `Native Run`, `Check`
  available from `Tasks: Run Task`; default build group is wired for `Ctrl+Shift+B`
- Build/run failures refresh diagnostics (including `Tasks: Run Task` / `Ctrl+Shift+B` task failures) so compiler errors appear as **red squiggles** at exact line/column in Problems/output, with `(line X, col Y)`, error code, message and `reason: ...`

Example `anlang.toml`:

```toml
name = "myproject"
entry = "src/main.anl"

[build]
out = "build/myproject"
```

## Settings, language and IDE features

- `anlang.uiLanguage`: `auto` / `en` / `zh-CN` (command titles also follow VS Code display language via `package.nls`/`package.nls.zh-cn.json`)
- `anlang.includeDirs`, `anlang.libraryDirs`: import search paths exported as `ANLANG_INCLUDE_PATH` for check/build/run
- `anlang.optimization`: `release` (`-O2`) or `debug` (`-O0 -g`)
- `anlang.comments.color`, `anlang.comments.italic`: comment decoration style (default dark green `#6A9955` italic)
- `anlang.diagnostics.enable`, `anlang.diagnostics.delayMs`, `anlang.format.command`, `anlang.project.entry`, `anlang.build.output`
- Gear button / `AnLang: Open Settings` opens VS Code settings filtered to `anlang`
- Editor title buttons: Build (release), Build Debug (`-O0 -g`), Run (interpreter), Debug (unoptimized + gdb when available), Format, Settings
- Status bar buttons: `$(tools) AnLang Build`, `$(play) AnLang Run`
- Explorer context menu: Open File Location (`revealFileInOS`), Copy Path, Copy Relative Path, Build / Run / Debug selected `.anl`
- Go to Definition (`F12`): resolves `(import "...")` strings (relative + includeDirs/libraryDirs) and function/coroutine/type names across project files
- Outline / Symbols (`Ctrl+Shift+O`): lists functions, coroutines, enums, structs and types
- Build options: Release `-O2` vs Debug `-O0 -g`; debug command builds an unoptimized binary and launches `gdb` in the AnLang terminal when available

## Debugging status

- **Debug build only**: `AnLang: Build Current File (Debug -O0 -g)` / `Build Project (Debug)` and `AnLang: Build and Debug (No Optimization)` always use `anlangc build --debug` (`-O0 -g`). Release builds (`-O2`) intentionally have no debug information.
- Currently debug launch runs `gdb` in the AnLang terminal; function breakpoints (e.g. `break main`), registers and memory (`info registers`, `x/16xb`) can be inspected.
- Source-line red-dot breakpoints, variables panel and memory view via VS Code DAP require DWARF line/variable metadata + a debug adapter; tracked in AnLangCode issue for debugging support.
