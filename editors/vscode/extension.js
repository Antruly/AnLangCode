const vscode = require('vscode');
const cp = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { AnlangDebugAdapter } = require('./dap.js');

function findInPath(name) {
  const dirs = (process.env.PATH || '').split(path.delimiter);
  const exts = process.platform === 'win32' ? ['.exe', '.cmd', '.bat', ''] : [''];
  for (const dir of dirs) {
    if (!dir) continue;
    for (const ext of exts) {
      const p = path.join(dir, name + ext);
      try { fs.accessSync(p, fs.constants.X_OK); return p; } catch (_) {}
    }
  }
  return null;
}

function candidateRoots() {
  const roots = [];
  const active = activeAnlFile();
  if (active) {
    let d = path.dirname(active);
    for (let i = 0; i < 8; i++) {
      roots.push(d);
      const up = path.dirname(d);
      if (up === d) break;
      d = up;
    }
  }
  for (const f of (vscode.workspace.workspaceFolders || [])) roots.push(f.uri.fsPath);
  try {
    const editor = vscode.window.activeTextEditor;
    if (editor && editor.document && editor.document.uri && editor.document.uri.scheme === 'file')
      roots.push(path.dirname(editor.document.uri.fsPath));
    if (editor && editor.document && editor.document.uri)
      roots.push(path.dirname(editor.document.uri.fsPath));
  } catch (_) {}
  return [...new Set(roots)];
}

function findAnlangc() {
  const cfg = vscode.workspace.getConfiguration('anlang').get('format.command') || 'anlangc';
  if (cfg !== 'anlangc') {
    if (cfg.includes('/') || cfg.includes('\\')) {
      if (fs.existsSync(cfg)) return cfg;
    } else {
      const inPath = findInPath(cfg);
      if (inPath) return inPath;
    }
    return cfg;
  }
  const envPath = process.env.ANLANGC || process.env.ANLANG_ANLANGC;
  if (envPath && fs.existsSync(envPath)) return envPath;
  for (const root of candidateRoots()) {
    const candidates = [
      path.join(root, 'build', 'anlangc'),
      path.join(root, 'AnLangCode', 'build', 'anlangc'),
      path.join(root, '..', 'AnLangCode', 'build', 'anlangc'),
      path.join(root, '..', '..', 'AnLangCode', 'build', 'anlangc'),
    ];
    for (const c of candidates) {
      if (fs.existsSync(c)) return c;
    }
  }
  const home = process.env.HOME ? path.join(process.env.HOME, 'AnLangCode', 'build', 'anlangc') : null;
  if (home && fs.existsSync(home)) return home;
  const inPath = findInPath('anlangc');
  if (inPath) return inPath;
  return cfg;
}

function useZh() {
  const cfg = vscode.workspace.getConfiguration('anlang').get('uiLanguage', 'auto');
  if (cfg === 'zh-CN') return true;
  if (cfg === 'en') return false;
  return String(vscode.env.language || '').toLowerCase().startsWith('zh');
}

function L(en, zh) { return useZh() ? zh : en; }

function includeSearchPath(rootOverride) {
  const root = rootOverride || findProjectRoot() || workspaceRoot() || process.cwd();
  const cfg = vscode.workspace.getConfiguration('anlang');
  const dirs = [];
  const inc = cfg.get('includeDirs', ['lib', 'include']) || [];
  const libs = cfg.get('libraryDirs', ['lib']) || [];
  for (const d of [].concat(inc, libs)) {
    if (typeof d === 'string' && d.trim()) dirs.push(path.isAbsolute(d) ? d : path.join(root, d));
  }
  if (process.env.ANLANG_INCLUDE_PATH) dirs.push(process.env.ANLANG_INCLUDE_PATH);
  return [...new Set(dirs)].join(path.delimiter);
}

function compilerEnv(rootOverride) {
  const env = { ...process.env };
  const p = includeSearchPath(rootOverride);
  if (p) env.ANLANG_INCLUDE_PATH = p;
  return env;
}

// Pure helper: spawn options for `anlangc check --json` so diagnostics use the
// same project cwd/env (ANLANG_INCLUDE_PATH) as build/run.
function diagnosticSpawnOptions(root, file) {
  const cwd = root || (file ? path.dirname(file) : process.cwd());
  return { cwd, encoding: 'utf8', env: compilerEnv(cwd) };
}

function runInTerminal(argv, cwd) {
  const term = vscode.window.createTerminal({
    name: 'AnLang',
    cwd: cwd || findProjectRoot() || workspaceRoot() || undefined,
    env: compilerEnv(cwd)
  });
  term.show();
  term.sendText(argv.map(x => /[\s"'$`\\]/.test(x) ? `"${String(x).replace(/"/g, '\\"')}"` : x).join(' '));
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
let outputChannel = null;
let checkTimer = null;
let tmpSeq = 0;

function diagnosticReason(code, msg) {
  const c = String(code || '').toUpperCase();
  const m = String(msg || '');
  if (/unterminated list/i.test(m)) return "a '(' was never closed; add the matching ')' or remove the stray '('";
  if (/unexpected .*\)|unexpected \)|unmatched/i.test(m)) return "an extra or misplaced ')' was found";
  if (/trailing data/i.test(m)) return "extra ')' or stray top-level token after a complete form";
  if (/unexpected|invalid token|unterminated string/i.test(m)) return "the token/literal does not match the current syntax context";
  if (c.includes('TYPE') || c.includes('E_TYPE')) return "an expression, argument or return type does not match the expected type";
  if (c.includes('V11') || c.includes('EFFECT')) return "the operation requires an effect (io/alloc/...) not declared by the function";
  if (c.includes('V3') || c.includes('INIT')) return "ownership/initialization rule violated (moved, uninitialized or overwritten value)";
  if (c.includes('V10') || c.includes('BOUND')) return "bounds or checked-arithmetic proof failed";
  if (c.includes('IMPORT')) return "import path/name could not be resolved or is not exported";
  return "see diagnostic message and source location";
}

function hintMessage(code, msg, line, col) {
  const m = String(msg || '');
  const reason = diagnosticReason(code, m);
  return `${m} (line ${line + 1}, col ${col + 1}) — reason: ${reason}`;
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
        message: hintMessage(d.code || d.rule || 'DIAG', d.message || 'diagnostic', line0, col0)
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
  const root = findProjectRoot() || workspaceRoot() || (file ? path.dirname(file) : process.cwd());
  let r;
  try {
    r = cp.spawnSync(cmd, ['check', '--json', file], diagnosticSpawnOptions(root, file));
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

function checkFile(file, collection) {
  const abs = path.resolve(file);
  const r = runCompiler(['check', '--json', abs]);
  const parsed = parseDiagnostics((r.stdout || '') + '\n' + (r.stderr || ''));
  let text = '';
  try { text = fs.readFileSync(abs, 'utf8'); } catch (_) {}
  const lines = text.split(/\r?\n/);
  const diags = [];
  for (const d of parsed) {
    const line = Math.min(d.line, Math.max(0, lines.length - 1));
    const lineText = lines[line] || '';
    const col = Math.min(d.col, lineText.length);
    const range = new vscode.Range(line, col, line, Math.min(lineText.length, col + 1));
    const severity = d.severity === 'warning' ? vscode.DiagnosticSeverity.Warning
      : d.severity === 'info' ? vscode.DiagnosticSeverity.Information
      : vscode.DiagnosticSeverity.Error;
    const diag = new vscode.Diagnostic(range, d.message, severity);
    diag.source = 'anlangc';
    diag.code = d.code;
    diags.push(diag);
  }
  collection.set(vscode.Uri.file(abs), diags);
  return diags;
}

function scheduleCheck(document, collection) {
  if (!document) return;
  if (!['anlang', 'anlir'].includes(document.languageId)) return;
  if (checkTimer) clearTimeout(checkTimer);
  checkTimer = setTimeout(() => checkDocument(document, collection), 300);
}

const SKIP_DIRS = new Set(['build', 'dist', '.git', 'node_modules', 'third_party', '.anlang', 'target']);

function listProjectFiles(root) {
  const out = [];
  const limit = 500;
  const walk = (dir, depth) => {
    if (depth > 6 || out.length >= limit) return;
    let entries;
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch (_) { return; }
    for (const ent of entries) {
      if (ent.isSymbolicLink()) continue;
      if (ent.name === '.git' || ent.name === 'node_modules' || ent.name === 'third_party' || ent.name === 'anlang' || ent.name === '.anlang') continue;
      const full = path.join(dir, ent.name);
      if (ent.isDirectory()) {
        walk(full, depth + 1);
      } else if (ent.isFile()) {
        if (out.length < limit) out.push(full);
      }
    }
  };
  walk(root, 0);
  out.sort((a, b) => a.localeCompare(b));
  return out;
}

function listAnlFiles(root) {
  return listProjectFiles(root).filter(f => f.endsWith('.anl') || f.endsWith('.anh'));
}

function isArtifactFile(file) {
  const lower = file.toLowerCase();
  if (lower.endsWith('.anlir') || lower.endsWith('.anlo') || lower.endsWith('.anla') ||
      lower.endsWith('.anl.so') || lower.endsWith('.anl.dylib') || lower.endsWith('.anl.dll') ||
      lower.endsWith('.anl.lib') || lower.endsWith('.anlpkg') || lower.endsWith('.anlc')) return true;
  try { const st = fs.statSync(file); if ((st.mode & 0o111) !== 0) return true; } catch (_) {}
  return false;
}

function fileKindInfo(file) {
  const base = path.basename(file);
  const lower = base.toLowerCase();
  let executable = false;
  try { const st = fs.statSync(file); executable = (st.mode & 0o111) !== 0; } catch (_) {}
  if (base === 'anlang.toml') return { type: 'manifest', icon: 'settings-gear', color: 'charts.orange' };
  if (base === 'anlang.lock') return { type: 'lockfile', icon: 'lock', color: 'charts.yellow' };
  if (lower.endsWith('.anl.so') || lower.endsWith('.anl.dylib') || lower.endsWith('.anl.dll') || lower.endsWith('.anl.lib'))
    return { type: 'shared library', icon: 'library', color: 'charts.purple' };
  if (lower.endsWith('.anlpkg')) return { type: 'package', icon: 'package', color: 'charts.orange' };
  if (lower.endsWith('.anlir')) return { type: 'IR', icon: 'symbol-namespace', color: 'charts.yellow' };
  if (lower.endsWith('.anlo')) return { type: 'object', icon: 'file-binary', color: 'charts.orange' };
  if (lower.endsWith('.anla')) return { type: 'static library', icon: 'library', color: 'charts.purple' };
  if (lower.endsWith('.anh')) return { type: 'interface', icon: 'symbol-interface', color: 'charts.purple' };
  if (lower.endsWith('.anl')) return { type: 'source', icon: 'file-code', color: 'charts.blue' };
  if (lower.endsWith('.md')) return { type: 'documentation', icon: 'book', color: 'charts.green' };
  if (lower.endsWith('.json')) return { type: 'config/data', icon: 'json', color: 'charts.yellow' };
  if (lower.endsWith('.toml')) return { type: 'config', icon: 'settings-gear', color: 'charts.orange' };
  if (lower.endsWith('.c') || lower.endsWith('.h') || lower.endsWith('.cpp')) return { type: 'C/C++ source', icon: 'file-code', color: 'charts.blue' };
  if (lower.endsWith('.rs') || lower.endsWith('.go') || lower.endsWith('.py')) return { type: 'source', icon: 'file-code', color: 'charts.cyan' };
  if (executable) return { type: 'executable', icon: 'terminal', color: 'charts.green' };
  return { type: 'other', icon: 'file', color: 'descriptionForeground' };
}

function scanImports(file, rootOverride) {
  const edges = [];
  const missing = [];
  let text = '';
  try { text = fs.readFileSync(file, 'utf8'); } catch (_) { return { edges, missing }; }
  const dir = path.dirname(file);
  const root = rootOverride || findProjectRoot() || workspaceRoot() || dir;
  const re = /\(import\s+"([^"]+)"/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    const spec = m[1];
    const resolved = resolveImportSpec(spec, file, root);
    const line = text.slice(0, m.index).split(/\r?\n/).length;
    if (resolved) edges.push({ spec, resolved, line });
    else {
      const candidate = path.isAbsolute(spec) ? spec : path.resolve(dir, spec);
      missing.push({ spec, resolved: candidate, line });
    }
  }
  return { edges, missing };
}

function collectProjectInfo() {
  const cfg = projectConfig();
  const root = cfg.root;
  const entry = path.isAbsolute(cfg.entry) ? cfg.entry : path.join(root, cfg.entry);
  const files = listAnlFiles(root);
  const allFiles = listProjectFiles(root);
  const artifacts = allFiles.filter(f => isArtifactFile(f));
  const remaining = allFiles.filter(f => !artifacts.includes(f));
  const projectFiles = remaining.filter(f => !files.includes(f));
  const otherFiles = projectFiles.filter(f => !/\.(md|toml|lock|json|yaml|yml|txt|gitkeep)$/i.test(f) && path.basename(f) !== 'anlang.toml' && path.basename(f) !== 'anlang.lock');
  const graph = {};
  const missing = [];
  for (const f of files) {
    const scan = scanImports(f, root);
    graph[f] = scan.edges.map(e => e.resolved);
    for (const m of scan.missing) {
      missing.push({ file: f, spec: m.spec, resolved: m.resolved, line: m.line });
    }
  }
  // Compute transitive dependencies of the entry file (BFS).
  const deps = [];
  const seen = new Set();
  const queue = [entry];
  while (queue.length) {
    const cur = queue.shift();
    if (seen.has(cur)) continue;
    seen.add(cur);
    for (const nxt of graph[cur] || []) {
      if (!seen.has(nxt)) { deps.push(nxt); queue.push(nxt); }
    }
  }
  return { cfg, root, entry, files, projectFiles, artifacts, otherFiles, graph, missing, deps };
}

class AnlangProjectTreeProvider {
  constructor() { this._onDidChange = new vscode.EventEmitter(); this.onDidChangeTreeData = this._onDidChange.event; }
  refresh() { this._onDidChange.fire(); }
  getTreeItem(element) { return element; }
  getChildren(element) {
    const info = collectProjectInfo();
    if (!element) {
      const items = [];
      const proj = new vscode.TreeItem(`Project: ${info.cfg.name}`, vscode.TreeItemCollapsibleState.None);
      proj.iconPath = new vscode.ThemeIcon('root-folder', new vscode.ThemeColor('charts.blue'));
      proj.description = info.root;
      proj.tooltip = `AnLang project root: ${info.root}`;
      items.push(proj);
      const build = new vscode.TreeItem('Build Project (anlangc)', vscode.TreeItemCollapsibleState.None);
      build.iconPath = new vscode.ThemeIcon('play', new vscode.ThemeColor('charts.green'));
      build.description = info.cfg.out;
      build.command = { command: 'anlang.buildProject', title: 'Build Project' };
      build.tooltip = `Build ${info.cfg.entry} -> ${info.cfg.out}`;
      items.push(build);
      const entryItem = new vscode.TreeItem(`Entry: ${path.relative(info.root, info.entry)}`, vscode.TreeItemCollapsibleState.None);
      entryItem.iconPath = new vscode.ThemeIcon('debug-start', new vscode.ThemeColor('charts.green'));
      entryItem.description = 'project entry';
      if (fs.existsSync(info.entry)) entryItem.command = { command: 'vscode.open', title: 'Open Entry', arguments: [vscode.Uri.file(info.entry)] };
      items.push(entryItem);
      const sources = new vscode.TreeItem(`Source Files (${info.files.length})`, vscode.TreeItemCollapsibleState.Collapsed);
      sources.iconPath = new vscode.ThemeIcon('file-code', new vscode.ThemeColor('charts.cyan'));
      sources.description = '.anl / .anh';
      sources.contextValue = 'anlang-sources';
      items.push(sources);
      const projFiles = new vscode.TreeItem(`Project Files (${info.projectFiles.length})`, vscode.TreeItemCollapsibleState.Collapsed);
      projFiles.iconPath = new vscode.ThemeIcon('settings-gear', new vscode.ThemeColor('charts.orange'));
      projFiles.description = 'manifest / config / docs';
      projFiles.contextValue = 'anlang-projfiles';
      items.push(projFiles);
      const artFiles = new vscode.TreeItem(`Build Artifacts (${info.artifacts.length})`, vscode.TreeItemCollapsibleState.Collapsed);
      artFiles.iconPath = new vscode.ThemeIcon('package', new vscode.ThemeColor('charts.purple'));
      artFiles.description = '.anlir / .anlo / .anla / libs / executables';
      artFiles.contextValue = 'anlang-artifacts';
      items.push(artFiles);
      if (info.otherFiles.length) {
        const other = new vscode.TreeItem(`Other Files (${info.otherFiles.length})`, vscode.TreeItemCollapsibleState.Collapsed);
        other.iconPath = new vscode.ThemeIcon('file', new vscode.ThemeColor('descriptionForeground'));
        other.description = 'other formats';
        other.contextValue = 'anlang-otherfiles';
        items.push(other);
      }
      const depItem = new vscode.TreeItem(`Dependencies (${info.deps.length})`, vscode.TreeItemCollapsibleState.Collapsed);
      depItem.iconPath = new vscode.ThemeIcon('references', new vscode.ThemeColor('charts.yellow'));
      depItem.contextValue = 'anlang-deps';
      items.push(depItem);
      if (info.missing.length) {
        const mis = new vscode.TreeItem(`Missing Imports (${info.missing.length})`, vscode.TreeItemCollapsibleState.Collapsed);
        mis.iconPath = new vscode.ThemeIcon('error', new vscode.ThemeColor('charts.red'));
        mis.contextValue = 'anlang-missing';
        items.push(mis);
      }
      return items;
    }
    if (element.contextValue === 'anlang-sources') {
      return info.files.map(f => this.fileItem(f, info.root, false, 'source'));
    }
    if (element.contextValue === 'anlang-projfiles') {
      if (!info.projectFiles.length) return [new vscode.TreeItem('No manifest/config/docs files')];
      return info.projectFiles.map(f => this.fileItem(f, info.root, true));
    }
    if (element.contextValue === 'anlang-artifacts') {
      if (!info.artifacts.length) return [new vscode.TreeItem('No build artifacts yet')];
      return info.artifacts.map(f => this.fileItem(f, info.root, true, 'artifact'));
    }
    if (element.contextValue === 'anlang-otherfiles') {
      return info.otherFiles.map(f => this.fileItem(f, info.root, true));
    }
    if (element.contextValue === 'anlang-deps') {
      return info.deps.map(f => this.fileItem(f, info.root, false, 'dependency'));
    }
    if (element.contextValue === 'anlang-missing') {
      return info.missing.map(m => {
        const it = new vscode.TreeItem(`${path.relative(info.root, m.file)}:${m.line} -> ${m.spec}`, vscode.TreeItemCollapsibleState.None);
        it.iconPath = new vscode.ThemeIcon('warning', new vscode.ThemeColor('charts.red'));
        it.description = 'missing import';
        it.tooltip = `${path.relative(info.root, m.file)} line ${m.line}: missing import ${m.spec} (${m.resolved})`;
        it.command = { command: 'vscode.open', title: 'Open', arguments: [vscode.Uri.file(m.file)] };
        return it;
      });
    }
    return [];
  }
  fileItem(f, root, showKind, role) {
    const rel = path.relative(root, f);
    const kind = fileKindInfo(f);
    const it = new vscode.TreeItem(rel, vscode.TreeItemCollapsibleState.None);
    it.iconPath = new vscode.ThemeIcon(kind.icon, new vscode.ThemeColor(kind.color));
    it.description = role ? `${role} · ${kind.type}` : kind.type;
    it.command = { command: 'vscode.open', title: 'Open', arguments: [vscode.Uri.file(f)] };
    it.tooltip = `${f}\nkind: ${kind.type}`;
    return it;
  }
}

let projectTree = null;
let commentDecoration = null;

function scanCommentRanges(document) {
  const text = document.getText();
  const n = text.length;
  const out = [];
  let i = 0, inStr = false, block = 0, blockStart = -1;
  while (i < n) {
    const c = text[i], nx = i + 1 < n ? text[i + 1] : '';
    if (block > 0) {
      if (c === '#' && nx === '|') { block++; i += 2; continue; }
      if (c === '|' && nx === '#') {
        block--;
        if (block === 0 && blockStart >= 0) {
          out.push(new vscode.Range(document.positionAt(blockStart), document.positionAt(i + 2)));
          blockStart = -1;
        }
        i += 2; continue;
      }
      i++; continue;
    }
    if (inStr) {
      if (c === '\\') { i += 2; continue; }
      if (c === '"') inStr = false;
      i++; continue;
    }
    if (c === '"') { inStr = true; i++; continue; }
    if (c === ';') {
      let j = i;
      while (j < n && text[j] !== '\n') j++;
      out.push(new vscode.Range(document.positionAt(i), document.positionAt(j)));
      i = j; continue;
    }
    if (c === '#' && nx === '|') { block = 1; blockStart = i; i += 2; continue; }
    i++;
  }
  if (block > 0 && blockStart >= 0)
    out.push(new vscode.Range(document.positionAt(blockStart), document.positionAt(n)));
  return out;
}

function updateCommentDecorations(editor) {
  if (!commentDecoration || !editor || !['anlang', 'anlir'].includes(editor.document.languageId)) return;
  editor.setDecorations(commentDecoration, scanCommentRanges(editor.document));
}



function workspaceRoot() {
  const wf = vscode.workspace.workspaceFolders;
  return wf && wf.length ? wf[0].uri.fsPath : null;
}

function findProjectRoot() {
  const active = activeAnlFile();
  const folders = (vscode.workspace.workspaceFolders || []).map(f => f.uri.fsPath);
  const candidates = [];
  if (active) {
    let d = path.dirname(active);
    for (let i = 0; i < 8; i++) {
      candidates.push(d);
      const up = path.dirname(d);
      if (up === d) break;
      d = up;
    }
  }
  for (const f of folders) candidates.push(f);
  for (const c of candidates) {
    try { if (fs.existsSync(path.join(c, 'anlang.toml'))) return c; } catch (_) {}
  }
  if (active) {
    for (const f of folders) if (active === f || active.startsWith(f + path.sep)) return f;
    return path.dirname(active);
  }
  return folders[0] || process.cwd();
}

function readProjectManifest(root) {
  const res = {};
  try {
    const manifest = path.join(root, 'anlang.toml');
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
  return res;
}

function projectConfig(rootOverride) {
  const root = rootOverride || findProjectRoot() || process.cwd();
  const cfg = vscode.workspace.getConfiguration('anlang');
  const res = {
    root,
    name: path.basename(root),
    entry: cfg.get('project.entry', 'src/main.anl'),
    out: cfg.get('build.output', ''),
  };
  const manifest = readProjectManifest(root);
  if (manifest.name !== undefined) res.name = manifest.name;
  if (manifest.entry !== undefined) res.entry = manifest.entry;
  if (manifest.out !== undefined) res.out = manifest.out;
  if (!res.out) res.out = path.join('build', res.name);
  return res;
}

// Pure helper (no vscode dependency): choose the source file to build/debug.
// A requested/active file with (fn main ...) wins; otherwise fall back to the
// project entry from anlang.toml (or defaultEntry). opts:
// { root, entry, defaultEntry, hasMain, exists }
function resolveBuildTarget(file, opts) {
  opts = opts || {};
  const requested = file ? path.resolve(file) : null;
  const root = opts.root || (requested ? projectRootForSource(requested) : (opts.workspaceRoot || process.cwd()));
  const hasMain = typeof opts.hasMain === 'function' ? opts.hasMain : hasMainFunction;
  const exists = typeof opts.exists === 'function' ? opts.exists : fs.existsSync;
  const manifest = readProjectManifest(root);
  const entrySpec = opts.entry || manifest.entry || opts.defaultEntry || 'src/main.anl';
  const entry = path.isAbsolute(entrySpec) ? entrySpec : path.resolve(root, entrySpec);
  const isSource = requested && /\.(anl|anh)$/i.test(requested);
  if (requested && exists(requested) && (!isSource || hasMain(requested))) {
    return { file: requested, root, entry, fallback: false };
  }
  if (exists(entry) && (!requested || path.resolve(entry) !== requested)) {
    return { file: entry, root, entry, fallback: true, from: requested };
  }
  return { file: requested, root, entry, fallback: false };
}

// Pure helper (no vscode dependency): human-readable notice when a build or
// debug command falls back from the active file to the project entry.
function entryFallbackMessage(fromFile, entryFile, rootOverride) {
  const root = rootOverride || (entryFile ? projectRootForSource(entryFile) : process.cwd());
  const to = path.relative(root, entryFile) || entryFile;
  const from = fromFile ? (path.relative(root, fromFile) || fromFile) : null;
  return from
    ? L(`AnLang: ${from} has no (fn main ...); falling back to project entry ${to}`,
        `AnLang: ${from} 没有 (fn main ...)，已回退到项目入口 ${to}`)
    : L(`AnLang: no active .anl file; falling back to project entry ${to}`,
        `AnLang: 没有活动的 .anl 文件，已回退到项目入口 ${to}`);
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

function runCompiler(args, cwd, extraEnv) {
  const cmd = findAnlangc();
  const root = cwd || findProjectRoot() || workspaceRoot() || process.cwd();
  const env = compilerEnv(root);
  if (extraEnv) Object.assign(env, extraEnv);
  const r = cp.spawnSync(cmd, args, { cwd: root, encoding: 'utf8', env });
  const out = `${r.stdout || ''}${r.stderr || ''}`;
  if (r.error) {
    const hint = r.error.code === 'ENOENT'
      ? " (anlangc not found: set anlang.format.command to /home/zwy/AnLangCode/build/anlangc or add anlangc to PATH)"
      : '';
    return { status: 1, out: `failed to run ${cmd}: ${r.error.message}${hint}` };
  }
  return { status: r.status === null ? 1 : r.status, out };
}

function refreshOpenDiagnostics(collection) {
  for (const d of vscode.workspace.textDocuments) scheduleCheck(d, collection);
}

function hasMainFunction(file) {
  try {
    const text = fs.readFileSync(file, 'utf8');
    return /\(fn\s+main\b/.test(text);
  } catch (_) { return false; }
}

function explainBuildFailure(output) {
  const text = String(output || '');
  if (/undefined reference to [`']?main['`]?/.test(text) || /undefined symbol: _?main/.test(text)) {
    return 'undefined reference to main — reason: this source file has no (fn main ...); build the project entry (e.g. src/main.anl) instead of a library/module file';
  }
  const lines = text.split(/\r?\n/).map(x => x.trim()).filter(x => x && !/^clang: error: linker command failed/.test(x));
  return lines.length ? lines.slice(0, 2).join(' | ') : (text.trim() || 'build failed');
}

function buildFile(file, collection, outputOverride, debug) {
  const root = findProjectRoot() || (file ? path.dirname(file) : workspaceRoot() || process.cwd());
  const pc = projectConfig(root);
  const target = resolveBuildTarget(file, { root, entry: pc.entry, defaultEntry: pc.entry });
  const targetFile = target.file;
  if (!targetFile) {
    vscode.window.showErrorMessage(L('AnLang: no active .anl file', 'AnLang: 没有活动的 .anl 文件'));
    return null;
  }
  let fallbackNote = '';
  if (target.fallback) {
    fallbackNote = entryFallbackMessage(file, targetFile, root);
    vscode.window.showWarningMessage(fallbackNote);
  }
  const withFallback = (text) => fallbackNote ? `${fallbackNote}\n${text}` : text;
  if ((targetFile.endsWith('.anl') || targetFile.endsWith('.anh')) && !hasMainFunction(targetFile)) {
    const msg = `AnLang: build skipped for ${path.relative(root, targetFile)} — reason: no (fn main ...) in this file (it is a library/module, not an executable entry). Build the project entry (e.g. src/main.anl) instead.`;
    showOutput('AnLang build', withFallback(msg));
    vscode.window.showWarningMessage(msg);
    return null;
  }
  const stem = path.basename(targetFile, path.extname(targetFile));
  let out = outputOverride || path.join(root, 'build', stem);
  if (debug) out = path.join(root, 'build', 'debug', path.basename(out));
  fs.mkdirSync(path.dirname(out), { recursive: true });
  const args = ['build', targetFile, '-o', out];
  if (debug) args.push('--debug');
  const r = runCompiler(args, root);
  if (r.status !== 0) {
    const diags = checkFile(targetFile, collection);
    refreshOpenDiagnostics(collection);
    const detail = diags.map(d => `${targetFile}:${d.range.start.line + 1}:${d.range.start.character + 1} [${d.code}] ${d.message}`).join('\n');
    const reason = explainBuildFailure(r.out);
    showOutput('AnLang build', withFallback(`${r.out}${detail ? '\n' + detail : ''}\nreason: ${reason}`.trim()));
    if (diags.length === 0) {
      const msg = `clang/link failed (line 1, col 1) — ${reason}`;
      const fake = new vscode.Diagnostic(new vscode.Range(0, 0, 0, 1), msg, vscode.DiagnosticSeverity.Error);
      fake.source = 'anlangc'; fake.code = 'BUILD';
      collection.set(vscode.Uri.file(targetFile), [fake]);
    }
    const first = diags.length ? diags[0].message : reason;
    vscode.window.showErrorMessage(`AnLang build failed: ${first}`);
    return null;
  }
  showOutput('AnLang build', withFallback(r.out || `built ${path.relative(root, out)}`));
  vscode.window.showInformationMessage(L(`AnLang: built ${path.relative(root, out)}`, `AnLang: 已编译 ${path.relative(root, out)}`));
  return out;
}

function runInterpreter(file) {
  const f = pickFile(file);
  if (!f) { vscode.window.showErrorMessage(L('AnLang: no active .anl file', 'AnLang: 没有活动的 .anl 文件')); return; }
  terminalRun(['run', f]);
}

function hasDwarfSections(binary) {
  const bin = path.resolve(binary);
  if (!fs.existsSync(bin)) return false;
  const r = cp.spawnSync('readelf', ['-S', bin], { encoding: 'utf8' });
  if (!r.error) return /\.debug_line\b/.test(r.stdout || '');
  try { return fs.readFileSync(bin).includes(Buffer.from('.debug_line')); } catch (_) { return false; }
}

function projectRootForSource(source) {
  let d = path.dirname(path.resolve(source));
  for (;;) {
    if (fs.existsSync(path.join(d, 'anlang.toml'))) return d;
    const up = path.dirname(d);
    if (up === d) break;
    d = up;
  }
  return path.dirname(path.resolve(source));
}

// Pure helper (no vscode dependency): default launch configuration for a
// project. The program points at anlang.toml's entry (or opts.entry) via
// ${workspaceFolder}, or at an absolute entry path when configured absolute.
function defaultAnlangDebugConfiguration(folderRoot, opts) {
  opts = opts || {};
  const root = folderRoot || opts.workspaceRoot || '';
  const manifest = root ? readProjectManifest(root) : {};
  const entrySpec = manifest.entry || opts.entry || 'src/main.anl';
  let program;
  if (path.isAbsolute(entrySpec)) {
    program = entrySpec;
  } else {
    const rel = String(entrySpec).replace(/\\/g, '/').replace(/^\.\//, '');
    program = `\${workspaceFolder}/${rel}`;
  }
  return {
    type: 'anlang',
    request: 'launch',
    name: 'AnLang: Debug project entry',
    program,
    stopOnEntry: false
  };
}

// Pure helper (no vscode dependency) resolving an AnLang debug configuration.
// opts: { workspaceRoot, activeFile, anlangc, env, build, hasDwarf, projectEntry, onFallback }
function resolveAnlangDebugConfiguration(config, opts) {
  opts = opts || {};
  const cfg = Object.assign({}, config || {});
  const ws = opts.workspaceRoot || (opts.folder && opts.folder.uri && opts.folder.uri.fsPath) || null;
  const activeFile = opts.activeFile || null;
  if (!cfg.type) cfg.type = 'anlang';
  if (!cfg.request) cfg.request = 'launch';
  if (!cfg.name) cfg.name = 'AnLang Debug';
  let program = typeof cfg.program === 'string' ? cfg.program.trim() : '';
  if (program) {
    program = program
      .replace(/\$\{workspaceFolder\}/g, ws || '')
      .replace(/\$\{file\}/g, activeFile || '')
      .replace(/\$\{fileDirname\}/g, activeFile ? path.dirname(activeFile) : '')
      .replace(/^['"]|['"]$/g, '');
  }
  if (!program || program === '${file}') program = activeFile || '';
  const baseDir = ws || process.cwd();
  const projectEntry = (root) => {
    if (!root) return null;
    const manifest = readProjectManifest(root);
    const spec = manifest.entry || opts.projectEntry || 'src/main.anl';
    return path.isAbsolute(spec) ? spec : path.resolve(root, spec);
  };
  let fallback = null;
  if (!program) {
    const root0 = ws || (activeFile ? projectRootForSource(activeFile) : null);
    const entry = projectEntry(root0);
    if (entry && fs.existsSync(entry)) {
      program = entry;
      fallback = { from: null, to: entry };
    } else {
      throw new Error('AnLang: no program configured and no active .anl file (set "program" in launch.json)');
    }
  }
  let absProgram = path.isAbsolute(program) ? program : path.resolve(baseDir, program);
  if (/\.(anl|anh)$/i.test(absProgram)) {
    let source = path.resolve(absProgram);
    if (!fs.existsSync(source) || !hasMainFunction(source)) {
      const requestedSource = source;
      const root0 = ws && fs.existsSync(path.join(ws, 'anlang.toml'))
        ? ws
        : (projectRootForSource(requestedSource) || ws);
      const entry = projectEntry(root0);
      if (entry && path.resolve(entry) !== requestedSource && fs.existsSync(entry)) {
        source = path.resolve(entry);
        fallback = { from: requestedSource, to: source };
      } else if (!fs.existsSync(requestedSource)) {
        throw new Error(`AnLang: source file not found: ${requestedSource}`);
      }
    }
    if (fallback && typeof opts.onFallback === 'function') opts.onFallback(fallback);
    const root = ws || projectRootForSource(source);
    const stem = path.basename(source, path.extname(source));
    const out = path.resolve(root, 'build', 'debug', stem);
    if (typeof opts.build === 'function') {
      const res = opts.build(source, out, root);
      if (res && res.ok === false) {
        throw new Error(`AnLang build failed: ${res.error || res.reason || 'unknown error'}`);
      }
    } else {
      const anlangc = opts.anlangc || process.env.ANLANGC || process.env.ANLANG_ANLANGC || 'anlangc';
      fs.mkdirSync(path.dirname(out), { recursive: true });
      const env = Object.assign({}, compilerEnv(root), opts.env || {});
      const r = cp.spawnSync(anlangc, ['build', source, '-o', out, '--debug'], { cwd: root, encoding: 'utf8', env });
      if (r.error) {
        throw new Error(`AnLang build failed: failed to run ${anlangc}: ${r.error.message}`);
      }
      if (r.status !== 0) {
        const text = `${r.stdout || ''}${r.stderr || ''}`.trim();
        const lines = text.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
        const reason = lines.length ? lines.slice(0, 3).join(' | ') : `exit status ${r.status}`;
        throw new Error(`AnLang build failed: ${reason}`);
      }
      if (!fs.existsSync(out)) throw new Error(`AnLang build failed: output not found: ${out}`);
    }
    cfg.program = path.resolve(out);
    cfg.anlSource = source;
    cfg.sourcePath = source;
    cfg.source = { name: path.basename(source), path: source };
  } else {
    const bin = path.resolve(absProgram);
    if (!fs.existsSync(bin)) throw new Error(`AnLang: program not found: ${bin}`);
    const check = typeof opts.hasDwarf === 'function' ? opts.hasDwarf : hasDwarfSections;
    if (!check(bin)) {
      throw new Error(`Release build is not debuggable: ${bin} has no DWARF .debug_line section. Rebuild with --debug (anlangc build <file> -o <out> --debug).`);
    }
    cfg.program = bin;
  }
  if (!cfg.cwd || cfg.cwd === '${workspaceFolder}') cfg.cwd = ws || path.dirname(cfg.program);
  if (!Array.isArray(cfg.args)) cfg.args = [];
  if (cfg.stopOnEntry === undefined) cfg.stopOnEntry = false;
  return cfg;
}

function debugRun(file) {
  const requested = pickFile(file);
  const root = findProjectRoot() || workspaceRoot() || (requested ? path.dirname(requested) : process.cwd());
  const pc = projectConfig(root);
  const target = resolveBuildTarget(requested, { root, entry: pc.entry, defaultEntry: pc.entry });
  if (!target.file) {
    vscode.window.showErrorMessage(L('AnLang: no active .anl file', 'AnLang: 没有活动的 .anl 文件'));
    return;
  }
  if (target.fallback) {
    const msg = entryFallbackMessage(requested, target.file, root);
    showOutput('AnLang debug', msg);
    vscode.window.showWarningMessage(msg);
  }
  return vscode.debug.startDebugging(undefined, {
    type: 'anlang',
    request: 'launch',
    name: 'AnLang Debug',
    program: target.file,
    stopOnEntry: false
  });
}

function escapeHtml(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function renderMemoryHtml(res, errorText) {
  let rows = '';
  let summary = '';
  if (errorText) {
    rows = `<tr><td colspan="3" class="err">${escapeHtml(errorText)}</td></tr>`;
  } else if (res) {
    const hexParts = String(res.hex || '').trim() ? String(res.hex).trim().split(/\s+/) : [];
    const ascii = String(res.ascii || '');
    let base = null;
    try { if (/^0x[0-9a-f]+$/i.test(String(res.address))) base = BigInt(res.address); } catch (_) {}
    for (let off = 0; off < hexParts.length; off += 16) {
      const chunk = hexParts.slice(off, off + 16);
      const addrLabel = base !== null
        ? '0x' + (base + BigInt(off)).toString(16).padStart(8, '0')
        : `${res.address} + 0x${off.toString(16)}`;
      const hexLine = chunk.join(' ').padEnd(16 * 3 - 1, ' ');
      const asciiChunk = ascii.slice(off, off + 16)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
      rows += `<tr><td class="addr">${escapeHtml(addrLabel)}</td><td class="hex">${escapeHtml(hexLine)}</td><td class="ascii">${asciiChunk}</td></tr>`;
    }
    summary = `${escapeHtml(String(res.address || ''))} · ${hexParts.length} byte(s)`;
  }
  return `<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline';">
<style>
  body { background:#1e1e1e; color:#d4d4d4; font-family:var(--vscode-editor-font-family, Consolas, 'Courier New', monospace); font-size:13px; margin:0; padding:12px; }
  .bar { display:flex; align-items:center; gap:12px; margin-bottom:10px; }
  .title { color:#cccccc; font-weight:600; }
  .summary { color:#9cdcfe; }
  button { background:#0e639c; color:#ffffff; border:none; padding:4px 10px; cursor:pointer; border-radius:2px; font-family:inherit; }
  button:hover { background:#1177bb; }
  table { border-collapse:collapse; width:100%; }
  td { padding:1px 10px 1px 0; white-space:pre; vertical-align:top; }
  .addr { color:#569cd6; }
  .hex { color:#ce9178; }
  .ascii { color:#b5cea8; border-left:1px solid #3c3c3c; padding-left:12px; }
  .err { color:#f48771; }
</style></head>
<body>
  <div class="bar">
    <span class="title">AnLang Memory</span>
    <span class="summary">${summary}</span>
    <button id="refresh">Refresh</button>
  </div>
  <table><tbody>${rows}</tbody></table>
  <script>
    const vscodeApi = acquireVsCodeApi();
    document.getElementById('refresh').addEventListener('click', () => vscodeApi.postMessage('refresh'));
  </script>
</body></html>`;
}

async function inspectMemoryCommand() {
  const session = vscode.debug.activeDebugSession;
  if (!session || session.type !== 'anlang') {
    vscode.window.showWarningMessage(L('AnLang: start debugging before viewing memory', 'AnLang: 启动调试后再查看内存'));
    return;
  }
  const address = await vscode.window.showInputBox({
    prompt: L('Address or gdb expression', '地址或 gdb 表达式'),
    value: '$sp'
  });
  if (address === undefined) return;
  const lenStr = await vscode.window.showInputBox({
    prompt: L('Number of bytes (1-256)', '字节数（1-256）'),
    value: '64',
    validateInput: (v) => {
      const n = Number(v);
      return Number.isInteger(n) && n >= 1 && n <= 256
        ? null
        : L('Enter an integer between 1 and 256', '请输入 1-256 之间的整数');
    }
  });
  if (lenStr === undefined) return;
  const length = Math.max(1, Math.min(256, Number(lenStr) || 64));
  const panel = vscode.window.createWebviewPanel(
    'anlang.memory', 'AnLang Memory', vscode.ViewColumn.Beside, { enableScripts: true }
  );
  let disposed = false;
  const render = async () => {
    if (disposed) return;
    try {
      const res = await session.customRequest('anlang/readMemory', {
        address: String(address).trim() || '$sp',
        length
      });
      if (!disposed) panel.webview.html = renderMemoryHtml(res);
    } catch (err) {
      if (!disposed) panel.webview.html = renderMemoryHtml(null, (err && err.message) || String(err));
    }
  };
  panel.webview.onDidReceiveMessage((msg) => {
    if (msg === 'refresh') render();
  });
  panel.onDidDispose(() => { disposed = true; });
  await render();
}

function terminalRun(args) {
  runInTerminal([findAnlangc(), ...args], findProjectRoot() || workspaceRoot() || process.cwd());
}

function createTask(def) {
  const root = workspaceRoot() || process.cwd();
  const cfg = projectConfig();
  const cmd = findAnlangc();
  let args, label, file = def.file;
  if (def.task === 'buildProject' || def.task === 'buildProjectDebug') {
    let entry = path.isAbsolute(cfg.entry) ? cfg.entry : path.join(root, cfg.entry);
    if (!fs.existsSync(entry) && activeAnlFile() && hasMainFunction(activeAnlFile())) entry = activeAnlFile();
    let out = path.isAbsolute(cfg.out) ? cfg.out : path.join(root, cfg.out);
    if (def.task === 'buildProjectDebug') out = path.join(root, 'build', 'debug', path.basename(out));
    label = def.task === 'buildProjectDebug' ? 'AnLang: Build Project (Debug)' : 'AnLang: Build Project';
    args = ['build', entry, '-o', out];
    if (def.task === 'buildProjectDebug') args.push('--debug');
  } else if (def.task === 'build' || def.task === 'buildDebug') {
    const entry = path.isAbsolute(cfg.entry) ? cfg.entry : path.join(root, cfg.entry);
    const target = resolveBuildTarget(file || activeAnlFile(), { root, entry, defaultEntry: entry });
    file = target.file || file || activeAnlFile() || entry;
    let out = path.join(root, 'build', path.basename(file, path.extname(file)));
    if (def.task === 'buildDebug') out = path.join(root, 'build', 'debug', path.basename(file, path.extname(file)));
    label = def.task === 'buildDebug' ? 'AnLang: Build Current File (Debug)' : 'AnLang: Build Current File';
    args = ['build', file, '-o', out];
    if (def.task === 'buildDebug') args.push('--debug');
  } else if (def.task === 'run') {
    file = file || activeAnlFile() || path.join(root, cfg.entry);
    label = 'AnLang: Run Current File';
    args = ['run', file];
  } else if (def.task === 'native-run') {
    const entry = path.isAbsolute(cfg.entry) ? cfg.entry : path.join(root, cfg.entry);
    const target = resolveBuildTarget(file || activeAnlFile(), { root, entry, defaultEntry: entry });
    file = target.file || file || activeAnlFile() || entry;
    label = 'AnLang: Native Run Current File';
    args = ['native-run', file];
  } else if (def.task === 'debug-run') {
    const entry = path.isAbsolute(cfg.entry) ? cfg.entry : path.join(root, cfg.entry);
    const target = resolveBuildTarget(file || activeAnlFile(), { root, entry, defaultEntry: entry });
    file = target.file || file || activeAnlFile() || entry;
    label = 'AnLang: Build and Debug (No Optimization)';
    args = ['build', file, '-o', path.join(root, 'build', 'debug', path.basename(file, path.extname(file))), '--debug'];
  } else if (def.task === 'deps') {
    file = file || activeAnlFile() || path.join(root, cfg.entry);
    label = 'AnLang: Show Dependencies';
    args = ['deps', file];
  } else {
    file = file || activeAnlFile() || path.join(root, cfg.entry);
    label = 'AnLang: Check Current File';
    args = ['check', file];
  }
  const exec = new vscode.ShellExecution(cmd, args, { cwd: root, env: compilerEnv(root) });
  const task = new vscode.Task(def, vscode.TaskScope.Workspace, label, 'anlang', exec);
  if (def.task === 'buildProject' || def.task === 'build' || def.task === 'buildProjectDebug' || def.task === 'buildDebug') task.group = vscode.TaskGroup.Build;
  return task;
}

function interfaceOutputPath(file) {
  if (!file) return null;
  const normalized = path.normalize(String(file));
  if (!/\.anl$/i.test(normalized)) return null;
  return normalized.slice(0, -4) + '.anh';
}

async function executeEmitInterface(uri) {
  const file = pickFile(uri);
  if (!file) {
    vscode.window.showErrorMessage(L('AnLang: open an .anl file first', 'AnLang: 请先打开一个 .anl 文件'));
    return null;
  }
  const out = interfaceOutputPath(file);
  if (!out) {
    vscode.window.showErrorMessage(L('AnLang: current file is not a .anl file', 'AnLang: 当前文件不是 .anl 文件'));
    return null;
  }
  const root = findProjectRoot() || workspaceRoot() || path.dirname(file);
  const r = runCompiler(['anh', file, '-o', out], root);
  if (r.status !== 0) {
    showOutput('AnLang interface', r.out || 'anlangc anh failed');
    vscode.window.showErrorMessage(L('AnLang: failed to generate module interface', 'AnLang: 生成模块接口失败'));
    return null;
  }
  const rel = path.relative(root, out) || out;
  showOutput('AnLang interface', r.out || `generated ${rel}`);
  vscode.window.showInformationMessage(L(
    `AnLang: generated module interface: ${rel}`,
    `AnLang: 已生成模块接口: ${rel}`));
  return out;
}

function pickFile(arg) {
  if (arg && arg.fsPath) return arg.fsPath;
  if (arg && arg.filePath) return arg.filePath;
  if (arg && arg.resourceUri && arg.resourceUri.fsPath) return arg.resourceUri.fsPath;
  return activeAnlFile();
}

function resolveImportSpec(spec, fromFile, rootOverride) {
  let cand = path.isAbsolute(spec) ? spec : path.resolve(path.dirname(fromFile), spec);
  if (fs.existsSync(cand)) return cand;
  const root = rootOverride || findProjectRoot() || workspaceRoot() || path.dirname(fromFile);
  for (const d of includeSearchPath(root).split(path.delimiter)) {
    if (!d) continue;
    const base = path.isAbsolute(d) ? d : path.resolve(root, d);
    cand = path.resolve(base, spec);
    if (fs.existsSync(cand)) return cand;
  }
  return null;
}

function findDefinitionInText(text, name) {
  const esc = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const re = new RegExp('\\((?:fn|coro)\\s+' + esc + '\\b|\\(type\\s+(?:enum|struct|opaque\\s+)?' + esc + '\\b');
  const m = re.exec(text);
  if (!m) return null;
  const before = text.slice(0, m.index);
  const line = before.split(/\r?\n/).length - 1;
  const lineStart = text.lastIndexOf('\n', m.index - 1) + 1;
  const rel = m[0].lastIndexOf(name);
  const col = m.index - lineStart + Math.max(0, rel);
  return { line, col };
}

function provideDefinition(document, position) {
  const lineText = document.lineAt(position.line).text;
  const imp = lineText.match(/\(import\s+"([^"]+)"/);
  if (imp) {
    const q = lineText.indexOf('"');
    const q2 = lineText.indexOf('"', q + 1);
    if (q >= 0 && q2 >= 0 && position.character >= q + 1 && position.character <= q2) {
      const resolved = resolveImportSpec(imp[1], document.uri.fsPath);
      if (resolved) return new vscode.Location(vscode.Uri.file(resolved), new vscode.Position(0, 0));
    }
  }
  const wr = document.getWordRangeAtPosition(position, /[A-Za-z_][A-Za-z0-9_.-]*/);
  if (!wr) return null;
  const word = document.getText(wr);
  const names = [word];
  const last = word.split('.').pop();
  if (last && last !== word) names.push(last);
  const files = [document.uri.fsPath];
  try { for (const f of collectProjectInfo().files) if (!files.includes(f)) files.push(f); } catch (_) {}
  for (const name of names) {
    for (const f of files) {
      let text = '';
      try { text = fs.readFileSync(f, 'utf8'); } catch (_) { continue; }
      const loc = findDefinitionInText(text, name);
      if (loc) return new vscode.Location(vscode.Uri.file(f), new vscode.Position(loc.line, loc.col));
    }
  }
  return null;
}

function provideDocumentSymbols(document) {
  const out = [];
  for (let i = 0; i < document.lineCount; i++) {
    const text = document.lineAt(i).text;
    const fnm = text.match(/\(fn\s+([A-Za-z_][A-Za-z0-9_.-]*)/);
    if (fnm) {
      const col = text.indexOf(fnm[1], text.indexOf('fn') + 2);
      const range = new vscode.Range(i, 0, i, text.length);
      const sel = new vscode.Range(i, Math.max(0, col), i, Math.max(0, col) + fnm[1].length);
      out.push(new vscode.DocumentSymbol(fnm[1], 'fn', vscode.SymbolKind.Function, range, sel));
      continue;
    }
    const cm = text.match(/\(coro\s+([A-Za-z_][A-Za-z0-9_.-]*)/);
    if (cm) {
      const col = text.indexOf(cm[1], text.indexOf('coro') + 4);
      const range = new vscode.Range(i, 0, i, text.length);
      const sel = new vscode.Range(i, Math.max(0, col), i, Math.max(0, col) + cm[1].length);
      out.push(new vscode.DocumentSymbol(cm[1], 'coroutine', vscode.SymbolKind.Function, range, sel));
      continue;
    }
    const tm = text.match(/\(type\s+(?:enum\s+|struct\s+|opaque\s+)?([A-Za-z_][A-Za-z0-9_.-]*)/);
    if (tm) {
      const kind = /\(type\s+enum/.test(text) ? vscode.SymbolKind.Enum : /\(type\s+struct/.test(text) ? vscode.SymbolKind.Struct : vscode.SymbolKind.Class;
      const col = text.indexOf(tm[1]);
      const range = new vscode.Range(i, 0, i, text.length);
      const sel = new vscode.Range(i, Math.max(0, col), i, Math.max(0, col) + tm[1].length);
      out.push(new vscode.DocumentSymbol(tm[1], 'type', kind, range, sel));
    }
  }
  return out;
}

function buildProjectFlow(debug) {
  const info = collectProjectInfo();
  let root = info.root;
  let entry = info.entry;
  const hasManifest = fs.existsSync(path.join(root, 'anlang.toml'));
  if (!fs.existsSync(entry) && !hasManifest) {
    const active = activeAnlFile();
    if (active && fs.existsSync(active) && hasMainFunction(active) && active.startsWith(root + path.sep)) entry = active;
  }
  if (!fs.existsSync(entry)) {
    vscode.window.showErrorMessage(L(
      `AnLang: project entry not found: ${path.relative(root, entry)} (root: ${root}). Open an AnLang project folder containing anlang.toml + src/main.anl.`,
      `AnLang: 找不到项目入口 ${path.relative(root, entry)}（根目录: ${root}）。请打开包含 anlang.toml + src/main.anl 的 AnLang 项目文件夹。`));
    return null;
  }
  let out = path.isAbsolute(info.cfg.out) ? info.cfg.out : path.join(root, info.cfg.out);
  if (debug) out = path.join(root, 'build', 'debug', path.basename(out));
  const depLines = info.deps.map(d => '  - ' + path.relative(root, d)).join('\\n') || '  (no imports)';
  showOutput('AnLang project', `Project: ${info.cfg.name}\\nRoot: ${root}\\nEntry: ${path.relative(root, entry)}\\nSource files: ${info.files.length}\\nDependencies (${info.deps.length}):\\n${depLines}${info.missing.length ? '\\nMissing imports: ' + info.missing.length : ''}\\nMode: ${debug ? 'debug (-O0 -g)' : 'release (-O2)'}`);
  const result = buildFile(entry, diagnostics, out, debug);
  if (result && projectTree) projectTree.refresh();
  return result;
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

// Pure helpers for breakpoint management (take the vscode API object so they
// can be tested without the vscode singleton).
function cloneBreakpointEnabled(bp, enabled, vscodeApi) {
  if (!bp) return null;
  if (bp.enabled === enabled) return bp;
  const api = vscodeApi || vscode;
  if (typeof api.SourceBreakpoint === 'function' && bp instanceof api.SourceBreakpoint) {
    return new api.SourceBreakpoint(bp.location, enabled, bp.condition, bp.hitCondition, bp.logMessage);
  }
  if (typeof api.FunctionBreakpoint === 'function' && bp instanceof api.FunctionBreakpoint) {
    return new api.FunctionBreakpoint(bp.functionName, enabled, bp.condition, bp.hitCondition, bp.logMessage);
  }
  return null;
}

// VS Code assigns a new id to each SourceBreakpoint/FunctionBreakpoint added
// through the API, so adding the clones first and then removing the old
// instances avoids a window where the breakpoints are absent. Both calls are
// synchronous, and VS Code pushes the complete breakpoint set to sessions.
function applyBreakpointEnableAll(bps, enabled, api) {
  const vscodeApi = api || vscode;
  const list = Array.isArray(bps) ? bps : [];
  const added = [];
  const removed = [];
  for (const bp of list) {
    const next = cloneBreakpointEnabled(bp, enabled, vscodeApi);
    if (!next || next === bp) continue;
    added.push(next);
    removed.push(bp);
  }
  if (added.length > 0) {
    vscodeApi.debug.addBreakpoints(added);
    vscodeApi.debug.removeBreakpoints(removed);
  }
  return { added, removed };
}

function applyRemoveAllBreakpoints(bps, api) {
  const vscodeApi = api || vscode;
  const list = Array.isArray(bps) ? [...bps] : [];
  if (list.length > 0) vscodeApi.debug.removeBreakpoints(list);
  return list;
}

function activate(context) {
  diagnostics = vscode.languages.createDiagnosticCollection('anlang');
  context.subscriptions.push(diagnostics);
  const cfg0 = vscode.workspace.getConfiguration('anlang');
  commentDecoration = vscode.window.createTextEditorDecorationType({
    color: cfg0.get('comments.color', '#6A9955'),
    fontStyle: cfg0.get('comments.italic', true) ? 'italic' : ''
  });
  context.subscriptions.push(commentDecoration);
  context.subscriptions.push(vscode.window.onDidChangeActiveTextEditor(updateCommentDecorations));
  context.subscriptions.push(vscode.window.onDidChangeVisibleTextEditors(editors => editors.forEach(updateCommentDecorations)));
  context.subscriptions.push(vscode.workspace.onDidChangeTextDocument(ev => {
    for (const ed of vscode.window.visibleTextEditors) if (ed.document === ev.document) updateCommentDecorations(ed);
  }));
  for (const ed of vscode.window.visibleTextEditors) updateCommentDecorations(ed);
  projectTree = new AnlangProjectTreeProvider();
  context.subscriptions.push(vscode.window.registerTreeDataProvider('anlang.project', projectTree));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.refreshProject', () => projectTree.refresh()));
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
    const list = diagnostics.get(editor.document.uri) || [];
    if (list.length === 0) {
      vscode.window.showInformationMessage('AnLang check: no diagnostics');
    } else {
      const lines = list.map(d => `${editor.document.uri.fsPath}:${d.range.start.line + 1}:${d.range.start.character + 1}: [${d.code}] ${d.message}`);
      showOutput('AnLang diagnostics', lines.join('\n'));
      vscode.window.showWarningMessage(`AnLang check: ${list.length} diagnostic(s) — see Problems panel/output`);
    }
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.build', async (uri) => {
    buildFile(pickFile(uri), diagnostics, null, false);
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.buildDebug', async (uri) => {
    buildFile(pickFile(uri), diagnostics, null, true);
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.run', (uri) => {
    const file = pickFile(uri);
    if (!file) { vscode.window.showErrorMessage(L('AnLang: open an .anl file first', 'AnLang: 请先打开一个 .anl 文件')); return; }
    runInterpreter(file);
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.nativeRun', (uri) => {
    const out = buildFile(pickFile(uri), diagnostics, null, false);
    if (out) runInTerminal([out], findProjectRoot() || workspaceRoot() || path.dirname(out));
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.debugRun', (uri) => debugRun(uri)));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.emitInterface', (uri) => executeEmitInterface(uri)));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.inspectMemory', () => inspectMemoryCommand()));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.breakpoints.removeAll', () => {
    try {
      const all = vscode.debug.breakpoints || [];
      if (!all.length) {
        vscode.window.showInformationMessage(L('AnLang: no breakpoints to remove', 'AnLang: 没有断点'));
        return;
      }
      const removed = applyRemoveAllBreakpoints(all, vscode);
      vscode.window.showInformationMessage(L(
        `AnLang: removed ${removed.length} breakpoint(s)`,
        `AnLang: 已删除 ${removed.length} 个断点`));
    } catch (err) {
      vscode.window.showErrorMessage(`AnLang: failed to remove breakpoints: ${(err && err.message) || err}`);
    }
  }));
  const setAllBreakpointsEnabled = (enabled) => {
    try {
      const all = vscode.debug.breakpoints || [];
      if (!all.length) {
        vscode.window.showInformationMessage(L('AnLang: no breakpoints', 'AnLang: 没有断点'));
        return;
      }
      const res = applyBreakpointEnableAll(all, enabled, vscode);
      if (!res.added.length) {
        vscode.window.showInformationMessage(L(
          'AnLang: all breakpoints already in target state; nothing to change',
          'AnLang: 所有断点已处于目标状态，无需更改'));
        return;
      }
      vscode.window.showInformationMessage(enabled
        ? L(`AnLang: enabled ${res.added.length} breakpoint(s)`, `AnLang: 已启用 ${res.added.length} 个断点`)
        : L(`AnLang: disabled ${res.added.length} breakpoint(s)`, `AnLang: 已停用 ${res.added.length} 个断点`));
    } catch (err) {
      vscode.window.showErrorMessage(`AnLang: failed to update breakpoints: ${(err && err.message) || err}`);
    }
  };
  context.subscriptions.push(vscode.commands.registerCommand('anlang.breakpoints.disableAll', () => setAllBreakpointsEnabled(false)));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.breakpoints.enableAll', () => setAllBreakpointsEnabled(true)));
  context.subscriptions.push(vscode.debug.registerDebugAdapterDescriptorFactory('anlang', {
    createDebugAdapterDescriptor() {
      const emitter = new vscode.EventEmitter();
      let disposed = false;
      const adapter = new AnlangDebugAdapter((msg) => {
        if (disposed) return;
        try { emitter.fire(msg); } catch (_) {}
      });
      const wrapper = {
        onDidSendMessage: emitter.event,
        handleMessage(msg) { return adapter.handleMessage(msg); },
        dispose() {
          disposed = true;
          try {
            if (typeof adapter.dispose === 'function') adapter.dispose();
            else if (typeof adapter.handleMessage === 'function') {
              Promise.resolve(adapter.handleMessage({ seq: 0, type: 'request', command: 'disconnect', arguments: {} })).catch(() => {});
            }
          } catch (_) {}
          try { emitter.dispose(); } catch (_) {}
        }
      };
      return new vscode.DebugAdapterInlineImplementation(wrapper);
    }
  }));
  context.subscriptions.push(vscode.debug.registerDebugConfigurationProvider('anlang', {
    provideDebugConfigurations(folder) {
      const root = (folder && folder.uri && folder.uri.fsPath) || workspaceRoot() || '';
      const cfg = vscode.workspace.getConfiguration('anlang');
      return [defaultAnlangDebugConfiguration(root, { entry: cfg.get('project.entry', 'src/main.anl') })];
    },
    resolveDebugConfiguration(folder, config) {
      try {
        const root = (folder && folder.uri && folder.uri.fsPath) || workspaceRoot() || undefined;
        const opts = {
          workspaceRoot: root,
          folder,
          activeFile: activeAnlFile(),
          anlangc: findAnlangc(),
          env: compilerEnv(root),
          onFallback(fb) {
            const msg = entryFallbackMessage(fb.from, fb.to, root);
            showOutput('AnLang debug', msg);
            vscode.window.showWarningMessage(msg);
          }
        };
        return resolveAnlangDebugConfiguration(config || {}, opts);
      } catch (err) {
        const msg = (err && err.message) || String(err);
        vscode.window.showErrorMessage(msg);
        return undefined;
      }
    }
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.buildProject', () => buildProjectFlow(false)));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.buildProjectDebug', () => buildProjectFlow(true)));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.revealInOS', (arg) => {
    const file = pickFile(arg);
    if (file && fs.existsSync(file)) vscode.commands.executeCommand('revealFileInOS', vscode.Uri.file(file));
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.copyPath', async (arg) => {
    const file = pickFile(arg);
    if (!file) return;
    await vscode.env.clipboard.writeText(file);
    vscode.window.showInformationMessage(L(`Copied path: ${file}`, `已复制路径: ${file}`));
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.copyRelativePath', async (arg) => {
    const file = pickFile(arg);
    if (!file) return;
    const root = findProjectRoot() || workspaceRoot() || path.dirname(file);
    const rel = path.relative(root, file);
    await vscode.env.clipboard.writeText(rel);
    vscode.window.showInformationMessage(L(`Copied relative path: ${rel}`, `已复制相对路径: ${rel}`));
  }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.openSettings', () =>
    vscode.commands.executeCommand('workbench.action.openSettings', 'anlang')));
  context.subscriptions.push(vscode.languages.registerDefinitionProvider(selector, { provideDefinition }));
  context.subscriptions.push(vscode.languages.registerDocumentSymbolProvider(selector, { provideDocumentSymbols }));
  context.subscriptions.push(vscode.commands.registerCommand('anlang.showDependencies', () => {
    const info = collectProjectInfo();
    const lines = [`Project: ${info.cfg.name}`, `Root: ${info.root}`, `Entry: ${path.relative(info.root, info.entry)}`, `Source files (${info.files.length}):`];
    for (const f of info.files) lines.push('  ' + path.relative(info.root, f));
    lines.push(`Transitive dependencies (${info.deps.length}):`);
    for (const d of info.deps) lines.push('  ' + path.relative(info.root, d));
    if (info.missing.length) {
      lines.push(`Missing imports (${info.missing.length}):`);
      for (const m of info.missing) lines.push(`  ${path.relative(info.root, m.file)} -> ${m.spec}`);
    }
    showOutput('AnLang dependencies', lines.join('\n'));
  }));
  context.subscriptions.push(vscode.tasks.onDidEndTaskProcess(e => {
    if (e.execution && e.execution.task && e.execution.task.definition &&
        e.execution.task.definition.type === 'anlang' && e.exitCode !== 0) {
      refreshOpenDiagnostics(diagnostics);
      const info = collectProjectInfo();
      if (fs.existsSync(info.entry)) checkFile(info.entry, diagnostics);
      vscode.window.showErrorMessage(`AnLang task failed (exit ${e.exitCode}); see Problems/output`);
    }
  }));
  const watcher = vscode.workspace.createFileSystemWatcher('**/*.anl');
  context.subscriptions.push(watcher);
  context.subscriptions.push(watcher.onDidCreate(() => projectTree && projectTree.refresh()));
  context.subscriptions.push(watcher.onDidDelete(() => projectTree && projectTree.refresh()));
  context.subscriptions.push(vscode.workspace.onDidChangeConfiguration(e => {
    if (e.affectsConfiguration('anlang')) {
      if (e.affectsConfiguration('anlang.comments')) {
        try { commentDecoration.dispose(); } catch (_) {}
        const c = vscode.workspace.getConfiguration('anlang');
        commentDecoration = vscode.window.createTextEditorDecorationType({ color: c.get('comments.color', '#6A9955'), fontStyle: c.get('comments.italic', true) ? 'italic' : '' });
        for (const ed of vscode.window.visibleTextEditors) updateCommentDecorations(ed);
      }
      if (projectTree) projectTree.refresh();
      refreshOpenDiagnostics(diagnostics);
    }
  }));
  const statusBuild = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 90);
  statusBuild.text = '$(tools) AnLang Build';
  statusBuild.tooltip = 'AnLang: Build Project';
  statusBuild.command = 'anlang.buildProject';
  statusBuild.show();
  context.subscriptions.push(statusBuild);
  const statusRun = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 89);
  statusRun.text = '$(play) AnLang Run';
  statusRun.tooltip = 'AnLang: Run Current File (Interpreter)';
  statusRun.command = 'anlang.run';
  statusRun.show();
  context.subscriptions.push(statusRun);
  projectTree.refresh();
  context.subscriptions.push(vscode.commands.registerCommand('anlang.newProject', newProjectCommand()));
  context.subscriptions.push(vscode.tasks.registerTaskProvider('anlang', {
    provideTasks() {
      return ['buildProject', 'buildProjectDebug', 'build', 'buildDebug', 'run', 'native-run', 'debug-run', 'deps', 'check'].map(t => createTask({ type: 'anlang', task: t }));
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

module.exports = {
  activate,
  deactivate,
  checkDocument,
  resolveAnlangDebugConfiguration,
  defaultAnlangDebugConfiguration,
  diagnosticSpawnOptions,
  entryFallbackMessage,
  resolveBuildTarget,
  resolveImportSpec,
  scanImports,
  collectProjectInfo,
  interfaceOutputPath,
  executeEmitInterface,
  renderMemoryHtml,
  cloneBreakpointEnabled,
  applyBreakpointEnableAll,
  applyRemoveAllBreakpoints
};
