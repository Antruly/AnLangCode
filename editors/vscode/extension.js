const vscode = require('vscode');
const cp = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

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
      lower.endsWith('.anl.lib') || lower.endsWith('.anlpkg') || lower.endsWith('.uvc')) return true;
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

function scanImports(file) {
  const edges = [];
  const missing = [];
  let text = '';
  try { text = fs.readFileSync(file, 'utf8'); } catch (_) { return { edges, missing }; }
  const dir = path.dirname(file);
  const re = /\(import\s+"([^"]+)"/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    const spec = m[1];
    const resolved = path.isAbsolute(spec) ? spec : path.resolve(dir, spec);
    const line = text.slice(0, m.index).split(/\r?\n/).length;
    if (fs.existsSync(resolved)) edges.push({ spec, resolved, line });
    else missing.push({ spec, resolved, line });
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
    const scan = scanImports(f);
    graph[f] = scan.edges.map(e => e.resolved);
    for (const m of scan.missing) {
      missing.push({ file: f, spec: m.spec, resolved: m.resolved });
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

function projectConfig() {
  const root = findProjectRoot() || process.cwd();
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

function buildFile(file, collection, outputOverride) {
  if (!file) { vscode.window.showErrorMessage('AnLang: no active .anl file'); return; }
  const root = findProjectRoot() || path.dirname(file);
  if ((file.endsWith('.anl') || file.endsWith('.anh')) && !hasMainFunction(file)) {
    const msg = `AnLang: build skipped for ${path.relative(root, file)} — reason: no (fn main ...) in this file (it is a library/module, not an executable entry). Build the project entry (e.g. src/main.anl) instead.`;
    showOutput('AnLang build', msg);
    vscode.window.showWarningMessage(msg);
    return null;
  }
  const stem = path.basename(file, path.extname(file));
  const out = outputOverride || path.join(root, 'build', stem);
  fs.mkdirSync(path.dirname(out), { recursive: true });
  const r = runCompiler(['build', file, '-o', out], root);
  if (r.status !== 0) {
    const diags = checkFile(file, collection);
    refreshOpenDiagnostics(collection);
    const detail = diags.map(d => `${file}:${d.range.start.line + 1}:${d.range.start.character + 1} [${d.code}] ${d.message}`).join('\n');
    const reason = explainBuildFailure(r.out);
    showOutput('AnLang build', `${r.out}${detail ? '\n' + detail : ''}\nreason: ${reason}`.trim());
    if (diags.length === 0) {
      const msg = `clang/link failed (line 1, col 1) — ${reason}`;
      const fake = new vscode.Diagnostic(new vscode.Range(0, 0, 0, 1), msg, vscode.DiagnosticSeverity.Error);
      fake.source = 'anlangc'; fake.code = 'BUILD';
      collection.set(vscode.Uri.file(file), [fake]);
    }
    const first = diags.length ? diags[0].message : reason;
    vscode.window.showErrorMessage(`AnLang build failed: ${first}`);
    return null;
  }
  showOutput('AnLang build', r.out || `built ${path.relative(root, out)}`);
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
    let entry = path.isAbsolute(cfg.entry) ? cfg.entry : path.join(root, cfg.entry);
    if (!fs.existsSync(entry) && activeAnlFile() && hasMainFunction(activeAnlFile())) entry = activeAnlFile();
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
  commentDecoration = vscode.window.createTextEditorDecorationType({ color: '#6A9955', fontStyle: 'italic' });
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
    const info = collectProjectInfo();
    let root = info.root;
    let entry = info.entry;
    const hasManifest = fs.existsSync(path.join(root, 'anlang.toml'));
    if (!fs.existsSync(entry) && !hasManifest) {
      const active = activeAnlFile();
      if (active && fs.existsSync(active) && hasMainFunction(active) && active.startsWith(root + path.sep)) {
        entry = active;
      }
    }
    if (!fs.existsSync(entry)) {
      vscode.window.showErrorMessage(`AnLang: project entry not found: ${path.relative(root, entry)} (root: ${root}). Open an AnLang project folder containing anlang.toml + src/main.anl.`);
      return;
    }
    const out = path.isAbsolute(info.cfg.out) ? info.cfg.out : path.join(root, info.cfg.out);
    const depLines = info.deps.map(d => '  - ' + path.relative(root, d)).join('\n') || '  (no imports)';
    showOutput('AnLang project', `Project: ${info.cfg.name}\nRoot: ${root}\nEntry: ${path.relative(root, entry)}\nSource files: ${info.files.length}\nDependencies (${info.deps.length}):\n${depLines}${info.missing.length ? '\nMissing imports: ' + info.missing.length : ''}`);
    const result = buildFile(entry, diagnostics, out);
    if (result) projectTree && projectTree.refresh();
  }));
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
  context.subscriptions.push(vscode.workspace.onDidChangeConfiguration(e => { if (e.affectsConfiguration('anlang')) projectTree && projectTree.refresh(); }));
  projectTree.refresh();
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
