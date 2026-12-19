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

let diagnostics = null;
let checkTimer = null;
let tmpSeq = 0;

function hintMessage(msg) {
  const m = String(msg || '');
  if (/unterminated list/i.test(m)) return m + " (hint: missing closing ')')";
  if (/unexpected .*\)|unexpected \)|unmatched/i.test(m)) return m + " (hint: extra or misplaced ')')";
  if (/trailing data/i.test(m)) return m + " (hint: extra ')' or stray top-level form)";
  return m;
}

function parseDiagnostics(text) {
  const out = [];
  for (const line of text.split(/\r?\n/)) {
    const t = line.trim();
    if (!t || !t.startsWith('{')) continue;
    try {
      const d = JSON.parse(t);
      const line0 = Math.max(0, (Number(d.line) || 1) - 1);
      const col0 = Math.max(0, (Number(d.column) || 1) - 1);
      out.push({
        line: line0, col: col0,
        severity: String(d.severity || 'error').toLowerCase(),
        code: d.code || d.rule || 'DIAG',
        rule: d.rule || d.code || 'DIAG',
        message: d.message || 'diagnostic'
      });
    } catch (_) {}
  }
  return out;
}

function checkDocument(document, collection) {
  if (!document) return;
  if (!['anlang', 'anlir'].includes(document.languageId)) return;
  const cfg = vscode.workspace.getConfiguration('anlang');
  if (cfg.get('diagnostics.enable', true) === false) {
    collection.delete(document.uri);
    return;
  }
  const cmd = findAnlangc();
  let file = document.uri.scheme === 'file' ? document.uri.fsPath : null;
  let tmp = null;
  if (!file || document.isDirty) {
    let dir = file ? path.dirname(file) : (vscode.workspace.workspaceFolders?.[0]?.uri.fsPath || os.tmpdir());
    try {
      tmp = path.join(dir, `.anlang-live-${process.pid}-${++tmpSeq}.${document.languageId === 'anlir' ? 'anlir' : 'anl'}`);
      fs.writeFileSync(tmp, document.getText(), 'utf8');
      file = tmp;
    } catch (_) {
      tmp = path.join(os.tmpdir(), `anlang-live-${process.pid}-${++tmpSeq}.anl`);
      fs.writeFileSync(tmp, document.getText(), 'utf8');
      file = tmp;
    }
  }
  let r;
  try {
    r = cp.spawnSync(cmd, ['check', '--json', file], { encoding: 'utf8' });
  } finally {
    if (tmp) { try { fs.unlinkSync(tmp); } catch (_) {} }
  }
  const diags = [];
  const parsed = parseDiagnostics((r.stdout || '') + '\n' + (r.stderr || ''));
  for (const d of parsed) {
    const line = Math.min(d.line, Math.max(0, document.lineCount - 1));
    const lineObj = document.lineAt(line);
    const col = Math.min(d.col, lineObj.text.length);
    const endCol = Math.min(lineObj.text.length, col + 1);
    const range = new vscode.Range(line, col, line, endCol);
    const severity = d.severity === 'warning' ? vscode.DiagnosticSeverity.Warning
      : d.severity === 'info' ? vscode.DiagnosticSeverity.Information
      : vscode.DiagnosticSeverity.Error;
    const diag = new vscode.Diagnostic(range, d.message, severity);
    diag.source = 'anlangc';
    diag.code = d.code;
    diags.push(diag);
  }
  if (diags.length === 0 && r.error) {
    diags.push(new vscode.Diagnostic(new vscode.Range(0, 0, 0, 1),
      `failed to run ${cmd}: ${r.error.message}`, vscode.DiagnosticSeverity.Error));
  }
  collection.set(document.uri, diags);
}

function scheduleCheck(document, collection) {
  if (!document) return;
  if (!['anlang', 'anlir'].includes(document.languageId)) return;
  if (checkTimer) clearTimeout(checkTimer);
  checkTimer = setTimeout(() => checkDocument(document, collection), 300);
}

function activate(context) {
  diagnostics = vscode.languages.createDiagnosticCollection('anlang');
  context.subscriptions.push(diagnostics);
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
  context.subscriptions.push(vscode.commands.registerCommand('anlang.check', () => {
    const editor = vscode.window.activeTextEditor;
    if (!editor) return;
    checkDocument(editor.document, diagnostics);
    const n = diagnostics.get(editor.document.uri)?.length || 0;
    if (n === 0) vscode.window.showInformationMessage('AnLang check: no diagnostics');
    else vscode.window.showWarningMessage(`AnLang check: ${n} diagnostic(s) — see Problems panel`);
  }));
  context.subscriptions.push(vscode.workspace.onDidOpenTextDocument(doc => scheduleCheck(doc, diagnostics)));
  context.subscriptions.push(vscode.workspace.onDidSaveTextDocument(doc => checkDocument(doc, diagnostics)));
  context.subscriptions.push(vscode.workspace.onDidChangeTextDocument(ev => scheduleCheck(ev.document, diagnostics)));
  context.subscriptions.push(vscode.workspace.onDidCloseTextDocument(doc => diagnostics.delete(doc.uri)));
  for (const doc of vscode.workspace.textDocuments) scheduleCheck(doc, diagnostics);
}
function deactivate() {}

module.exports = { activate, deactivate };
