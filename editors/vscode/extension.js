const vscode = require('vscode');
const cp = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

function findAnlangc() {
  const cfg = vscode.workspace.getConfiguration('anlang').get('format.command') || 'anlangc';
  if (cfg !== 'anlangc') return cfg;
  const folders = vscode.workspace.workspaceFolders || [];
  for (const f of folders) {
    const candidates = [
      path.join(f.uri.fsPath, 'build', 'anlangc'),
      path.join(f.uri.fsPath, 'AnLangCode', 'build', 'anlangc'),
      path.join(f.uri.fsPath, '..', 'AnLangCode', 'build', 'anlangc'),
    ];
    for (const c of candidates) {
      if (fs.existsSync(c)) return c;
    }
  }
  return cfg;
}

function runFormat(text, isAnl) {
  const cmd = findAnlangc();
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'anlang-vscode-'));
  const file = path.join(dir, isAnl ? 'document.anl' : 'document.anlir');
  try {
    fs.writeFileSync(file, text, 'utf8');
    const r = cmd.includes(path.sep) || cmd.includes('/')
      ? cp.spawnSync(cmd, ['fmt', file], { encoding: 'utf8' })
      : cp.spawnSync(cmd, ['fmt', file], { encoding: 'utf8', shell: false });
    if (r.error) throw new Error(`failed to run ${cmd}: ${r.error.message}`);
    if (r.status !== 0) throw new Error((r.stderr || 'anlangc fmt failed').trim());
    return r.stdout;
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

function activate(context) {
  const selector = [{ language: 'anlang' }, { language: 'anlir' }];
  const provider = vscode.languages.registerDocumentFormattingEditProvider(selector, {
    provideDocumentFormattingEdits(document) {
      try {
        const isAnl = document.languageId === 'anlang';
        const formatted = runFormat(document.getText(), isAnl);
        const full = new vscode.Range(
          document.positionAt(0),
          document.positionAt(document.getText().length)
        );
        return [vscode.TextEdit.replace(full, formatted)];
      } catch (err) {
        vscode.window.showErrorMessage(`AnLang format failed: ${err.message || err}`);
        return [];
      }
    }
  });
  context.subscriptions.push(provider);
  context.subscriptions.push(vscode.commands.registerCommand('anlang.format', async () => {
    const editor = vscode.window.activeTextEditor;
    if (!editor) return;
    await vscode.commands.executeCommand('editor.action.formatDocument');
  }));
}

function deactivate() {}

module.exports = { activate, deactivate };
