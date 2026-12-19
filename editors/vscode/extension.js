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

function workspaceRoot() {
  const wf = vscode.workspace.workspaceFolders;
  return wf && wf.length ? wf[0].uri.fsPath : null;
}

function projectConfig() {
  const root = workspaceRoot() || process.cwd();
  const cfg = vscode.workspace.getConfiguration('anlang');
  const res = {
    root,
    name: path.basename(root),
    entry: cfg.get('project.entry', 'src/main.anl'),
    out: cfg.get('build.output', ''),
  };
  const manifest = path.join(root, 'anlang.toml');
  try {
    if (fs.existsSync(manifest)) {
      const text = fs.readFileSync(manifest, 'utf8');
      for (const raw of text.split(/\r?\n/)) {
        const line = raw.replace(/#.*$/, '').trim();
        const m = line.match(/^([A-Za-z0-9_.-]+)\s*=\s*"([^"]*)"/);
        if (!m) continue;
        if (m[1] === 'name') res.name = m[2];
        else if (m[1] === 'entry') res.entry = m[2];
        else if (m[1] === 'out' || m[1] === 'output') res.out = m[2];
      }
    }
  } catch (_) {}
  if (!res.out) res.out = path.join('build', res.name);
  return res;
}

function activeAnlFile() {
  const ed = vscode.window.activeTextEditor;
  if (ed && ['anlang', 'anlir'].includes(ed.document.languageId) && ed.document.uri.scheme === 'file')
    return ed.document.uri.fsPath;
  return null;
}

function showOutput(title, text) {
  if (!outputChannel) outputChannel = vscode.window.createOutputChannel('AnLang');
  outputChannel.clear();
  outputChannel.appendLine(text || '(no output)');
  outputChannel.show(true);
}

function runCompiler(args, cwd) {
  const cmd = findAnlangc();
  const r = cp.spawnSync(cmd, args, { cwd: cwd || workspaceRoot() || process.cwd(), encoding: 'utf8' });
  const out = `${r.stdout || ''}${r.stderr || ''}`;
  if (r.error) return { status: 1, out: `failed to run ${cmd}: ${r.error.message}` };
  return { status: r.status === null ? 1 : r.status, out };
}

function refreshOpenDiagnostics(collection) {
  for (const d of vscode.workspace.textDocuments) scheduleCheck(d, collection);
}

function buildFile(file, collection, outputOverride) {
  if (!file) { vscode.window.showErrorMessage('AnLang: no active .anl file'); return; }
  const root = workspaceRoot() || path.dirname(file);
  const stem = path.basename(file, path.extname(file));
  const out = outputOverride || path.join(root, 'build', stem);
  fs.mkdirSync(path.dirname(out), { recursive: true });
  const r = runCompiler(['build', file, '-o', out], root);
  showOutput('AnLang build', r.out);
  if (r.status !== 0) {
    vscode.window.showErrorMessage(`AnLang build failed: ${r.out.trim().split('\n').slice(-1)[0] || 'error'}`);
    refreshOpenDiagnostics(collection);
    return null;
  }
  vscode.window.showInformationMessage(`AnLang: built ${path.relative(root, out)}`);
  return out;
}

function runInterpreter(file) {
  if (!file) { vscode.window.showErrorMessage('AnLang: no active .anl file'); return; }
  const r = runCompiler(['run', file]);
  showOutput('AnLang run', r.out);
  if (r.status !== 0) vscode.window.showErrorMessage(`AnLang run failed (exit ${r.status})`);
}

function terminalRun(args) {
  const cmd = findAnlangc();
  const term = vscode.window.createTerminal({ name: 'AnLang' });
  term.show();
  term.sendText([cmd, ...args].map(x => /\s/.test(x) ? `"${x}"` : x).join(' '));
}

function createTask(def) {
  const root = workspaceRoot() || process.cwd();
  const cfg = projectConfig();
  const cmd = findAnlangc();
  let args, label, file = def.file;
  if (def.task === 'buildProject') {
    const entry = path.isAbsolute(cfg.entry) ? cfg.entry : path.join(root, cfg.entry);
    const out = path.isAbsolute(cfg.out) ? cfg.out : path.join(root, cfg.out);
    label = 'AnLang: Build Project';
    args = ['build', entry, '-o', out];
  } else if (def.task === 'build') {
    file = file || activeAnlFile() || path.join(root, cfg.entry);
    const out = path.join(root, 'build', path.basename(file, path.extname(file)));
    label = 'AnLang: Build Current File';
    args = ['build', file, '-o', out];
  } else if (def.task === 'run') {
    file = file || activeAnlFile() || path.join(root, cfg.entry);
    label = 'AnLang: Run Current File';
    args = ['run', file];
  } else if (def.task === 'native-run') {
    file = file || activeAnlFile() || path.join(root, cfg.entry);
    label = 'AnLang: Native Run Current File';
    args = ['native-run', file];
  } else {
    file = file || activeAnlFile() || path.join(root, cfg.entry);
    label = 'AnLang: Check Current File';
    args = ['check', file];
  }
  const exec = new vscode.ShellExecution(cmd, args, { cwd: root });
  const task = new vscode.Task(def, vscode.TaskScope.Workspace, label, 'anlang', exec);
  if (def.task === 'buildProject' || def.task === 'build') task.group = vscode.TaskGroup.Build;
  return task;
}

function newProjectCommand() {
  return (async () => {
    const name = await vscode.window.showInputBox({ prompt: 'AnLang project name', value: 'anlang_app' });
    if (!name) return;
    const safe = String(name).trim().replace(/[^A-Za-z0-9_.-]/g, '_') || 'anlang_app';
    const picked = await vscode.window.showOpenDialog({ canSelectFolders: true, canSelectFiles: false, openLabel: 'Create project here' });
    if (!picked || !picked.length) return;
    const dir = path.join(picked[0].fsPath, safe);
    fs.mkdirSync(path.join(dir, 'src'), { recursive: true });
    fs.mkdirSync(path.join(dir, 'include'), { recursive: true });
    fs.mkdirSync(path.join(dir, 'build'), { recursive: true });
    fs.mkdirSync(path.join(dir, 'dist'), { recursive: true });
    fs.writeFileSync(path.join(dir, 'anlang.toml'),
      `name = "${safe}"\nentry = "src/main.anl"\n\n[build]\nout = "build/${safe}"\n`, 'utf8');
    const mainPath = path.join(dir, 'src', 'main.anl');
    fs.writeFileSync(mainPath, `(anl 1\n  (module ${safe}.main)\n  (fn main (params) (ret u32) (effects io)\n    (println "Hello from ${safe}!")\n    (return (const u32 0))))\n`, 'utf8');
    fs.writeFileSync(path.join(dir, 'include', '.gitkeep'), '', 'utf8');
    const doc = await vscode.workspace.openTextDocument(mainPath);
    await vscode.window.showTextDocument(doc);
    vscode.window.showInformationMessage(`Created AnLang project ${safe}`);
  })();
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
  context.subscriptions.push(vscode.commands.registerCommand('anlang.build', async () => {
    const file = activeAnlFile();
    if (!file) { vscode.window.showErrorMessage('AnLang: open an .anl file first'); return; }
    const root = workspaceRoot() || path.dirname(file);
    buildFile(file, diagnostics, path.join(root, 'build', path.basename(file, path.extname(file))));
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.run', () => {
    const file = activeAnlFile();
    if (!file) { vscode.window.showErrorMessage('AnLang: open an .anl file first'); return; }
    runInterpreter(file);
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.nativeRun', () => {
    const file = activeAnlFile();
    if (!file) { vscode.window.showErrorMessage('AnLang: open an .anl file first'); return; }
    terminalRun(['native-run', file]);
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.buildProject', () => {
    const cfg = projectConfig();
    const root = cfg.root;
    const entry = path.isAbsolute(cfg.entry) ? cfg.entry : path.join(root, cfg.entry);
    if (!fs.existsSync(entry)) {
      vscode.window.showErrorMessage(`AnLang: project entry not found: ${path.relative(root, entry)}`);
      return;
    }
    const out = path.isAbsolute(cfg.out) ? cfg.out : path.join(root, cfg.out);
    buildFile(entry, diagnostics, out);
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.newProject', newProjectCommand()));
  context.subscriptions.push(vscode.tasks.registerTaskProvider('anlang', {
    provideTasks() {
      return ['buildProject', 'build', 'run', 'native-run', 'check'].map(t => createTask({ type: 'anlang', task: t }));
    },
    resolveTask(task) {
      const def = task.definition;
      if (def && def.type === 'anlang' && def.task) return createTask(def);
      return undefined;
    }
  }));
  context.subscriptions.push(vscode.workspace.onDidOpenTextDocument(doc => scheduleCheck(doc, diagnostics)));
  context.subscriptions.push(vscode.workspace.onDidSaveTextDocument(doc => checkDocument(doc, diagnostics)));
  context.subscriptions.push(vscode.workspace.onDidChangeTextDocument(ev => scheduleCheck(ev.document, diagnostics)));
  context.subscriptions.push(vscode.workspace.onDidCloseTextDocument(doc => diagnostics.delete(doc.uri)));
  for (const doc of vscode.workspace.textDocuments) scheduleCheck(doc, diagnostics);
}
function deactivate() {}

module.exports = { activate, deactivate };
