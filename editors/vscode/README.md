# AnLang VS Code Extension

Language support for AnLang `.anl` / `.anh` / `.anlir` files:

- syntax highlighting for S-expression syntax, keywords, types, core ops, numbers, strings, comments
- language configuration (`;` line comments, nested `#| ... |#` block comments, bracket pairs)
- snippets for modules, functions, coroutines and std imports
- one-click formatting via `anlangc fmt` (Format Document / `AnLang: Format Document`)
- live diagnostics: runs `anlangc check --json` in the project root with `ANLANG_INCLUDE_PATH` (configured `anlang.includeDirs`/`anlang.libraryDirs`) on open/change (debounced)/save and publishes errors/warnings to Problems panel and editor squiggles (source `anlangc`, code/rule, line/column mapped; missing/extra parenthesis hints such as "missing closing ')'")
- `AnLang: Check Document` command for manual check with notification summary
- syntax errors (missing/extra parentheses, unterminated forms) are reported as **red squiggles** at the exact line/column in the editor and in the Problems panel; diagnostic messages include `(line X, col Y)` plus the error message and a human-readable `reason:` (e.g. unclosed `(`, extra `)`, type/effect/ownership/bounds/import cause)

## Development / install

```sh
cd editors/vscode
# copy or symlink into ~/.vscode/extensions/antruly.anlang-0.1.6 (or run python3 scripts/package_vsix.py)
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
`third_party/`), parses `(import "...")` declarations, resolves imports by absolute path,
relative to the importing file, then through the configured include/library dirs
(`ANLANG_INCLUDE_PATH`), and shows:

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
- `AnLang: Build Current File` — compiles the active `.anl` to `build/<stem>`; if the active file has no `(fn main ...)` or is not in the project, falls back to the `anlang.toml` entry and reports the fallback in the AnLang output channel and a notification
- `AnLang: Generate Module Interface (.anh)` — runs `anlangc anh <file> -o <file>.anh` for the active `.anl` file and writes/refreshes the sibling `.anh` module interface (成功提示「已生成模块接口: <相对路径>」，失败时在 AnLang 输出面板显示编译器原始输出)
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
- Editor title buttons: Build (release), Build Debug (`-O0 -g`), Run (interpreter), Debug (VS Code debugger), Format, Settings, Generate Module Interface (`.anl`)
- Status bar buttons: `$(tools) AnLang Build`, `$(play) AnLang Run`
- Explorer context menu: Open File Location (`revealFileInOS`), Copy Path, Copy Relative Path, Build / Run / Debug selected `.anl`
- Go to Definition (`F12`): resolves `(import "...")` strings (relative + includeDirs/libraryDirs) and function/coroutine/type names across project files
- Outline / Symbols (`Ctrl+Shift+O`): lists functions, coroutines, enums, structs and types
- Build options: Release `-O2` vs Debug `-O0 -g`; the debug command launches the VS Code debugger and builds with `--debug` automatically

## Debugging

Debugging runs through the built-in VS Code debugger using the `anlang` debug adapter (gdb/MI backend). Only **Debug builds** (`anlangc build ... --debug`, i.e. `-O0 -g` with DWARF line tables and local variables) are debuggable; Release builds are rejected with `Release build is not debuggable ... --debug`.

### Quick start

- Open an `.anl` file with `(fn main ...)` and press **F5** (or click the editor title **Debug** button / run `AnLang: Debug Current File (Debug Build)`).
- The extension builds the file to `build/debug/<stem>` with `--debug`, then starts a debug session automatically. No `launch.json` is required for the default workflow.
- The debugger provider offers a default launch configuration pointing at the project entry (`${workspaceFolder}/<entry>` from `anlang.toml`, `src/main.anl` by default) so **F5** works in a fresh project even without an active `.anl` editor. When the active file has no `(fn main ...)` or focus is not on an `.anl` file, debugging falls back to the project entry and reports the fallback.

### launch.json example

```json
{
  "version": "0.2.0",
  "configurations": [
    {
      "type": "anlang",
      "request": "launch",
      "name": "AnLang: Debug current file",
      "program": "${file}",
      "args": [],
      "cwd": "${workspaceFolder}",
      "stopOnEntry": false
    }
  ]
}
```

`program` may be either an `.anl` source file (built automatically with `--debug` into `build/debug/<stem>`) or a prebuilt debug binary that contains `.debug_line` DWARF info. Launching a binary without DWARF info fails with `Release build is not debuggable` and a hint to rebuild with `--debug`.

### Debugger features

- **Line breakpoints**: click in the gutter of an `.anl` file; breakpoints are sent to gdb on the exact source line.
- **Variables**: inspect locals and function parameters in the Run and Debug sidebar (DWARF local/parameter info).
- **Watch / Evaluate**: evaluate variables and simple expressions in the Watch panel.
- **Stepping**: Step Over, Step Into, Step Out, Pause and Continue.
- **Memory view**: run `AnLang: Inspect Memory (Debug Session)` (`anlang.inspectMemory`) while an AnLang debug session is active. Enter an address or gdb expression (default `$sp`) and a byte count (1–256, default 64); the panel shows address, 16 bytes per line and the ASCII column, with a Refresh button.

Release builds intentionally contain no debug information and are refused by the debugger.
