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

## Project tree

The AnLang activity-bar view reads `anlang.toml` (or defaults to `src/main.anl`), scans all
`.anl` files under the workspace (skipping `build/`, `dist/`, `.git`, `node_modules`,
`third_party/`), parses `(import "...")` declarations, and shows:

- `Build Project (anlangc)` one-click build action
- project entry file
- all source files
- resolved transitive dependencies of the entry
- any missing imports (warning icon with exact file -> import path)

The tree refreshes on file create/delete and configuration changes; `AnLang: Show Project Dependencies`
prints the full dependency report to the AnLang output channel.

## Project workflow

The extension also acts as an IDE front-end for `anlangc`:

- `AnLang: New Project` — scaffolds `anlang.toml`, `src/main.anl`, `include/`, `build/`, `dist/`
- `AnLang: Build Project` — reads `anlang.toml` (`name`, `entry`, optional `out`/`[build] out`),
  compiles the entry with `anlangc build`, creates `build/` if needed, reports output/errors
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
