# AnLang VS Code Extension

Language support for AnLang `.anl` / `.anh` / `.anlir` files:

- syntax highlighting for S-expression syntax, keywords, types, core ops, numbers, strings, comments
- language configuration (`;` line comments, nested `#| ... |#` block comments, bracket pairs)
- snippets for modules, functions, coroutines and std imports
- one-click formatting via `anlangc fmt` (Format Document / `AnLang: Format Document`)
- live diagnostics: runs `anlangc check --json` on open/change (debounced)/save and publishes errors/warnings to Problems panel and editor squiggles (source `anlangc`, code/rule, line/column mapped; missing/extra parenthesis hints such as "missing closing ')'")
- `AnLang: Check Document` command for manual check with notification summary
- syntax errors (missing/extra parentheses, unterminated forms) are reported as **red squiggles** at the exact line/column in the editor and in the Problems panel; diagnostics include row/column in the message location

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
