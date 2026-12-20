'use strict';

// Smoke test for editors/vscode/extension.js debug-configuration wiring.
// Usage: node editors/vscode/test/extension_smoke.js

const assert = require('assert');
const cp = require('child_process');
const fs = require('fs');
const Module = require('module');
const path = require('path');

const ROOT = path.resolve(__dirname, '../../..');
const EXT_DIR = path.join(ROOT, 'editors/vscode');
const SOURCE = path.join(ROOT, 'tests/cases/debug_demo.anl');
const ANLANGC = path.join(ROOT, 'build/anlangc');
const os = require('os');
const RELEASE_BIN = path.join(os.tmpdir(), `anlang_release_fixture_${process.pid}`);

// Minimal vscode stub so extension.js can be required from plain Node.
const stubConfig = {};
const vscodeStub = new Proxy({
  workspace: {
    workspaceFolders: [{ uri: { fsPath: ROOT } }],
    getConfiguration: (section) => ({
      get: (k, d) => section === 'anlang' && Object.prototype.hasOwnProperty.call(stubConfig, k) ? stubConfig[k] : d,
    }),
    textDocuments: [],
    visibleTextEditors: [],
    onDidChangeTextDocument: () => ({ dispose() {} }),
    onDidChangeConfiguration: () => ({ dispose() {} }),
    onDidOpenTextDocument: () => ({ dispose() {} }),
    onDidSaveTextDocument: () => ({ dispose() {} }),
    onDidCloseTextDocument: () => ({ dispose() {} }),
    createFileSystemWatcher: () => ({ onDidCreate: () => ({ dispose() {} }), onDidDelete: () => ({ dispose() {} }), dispose() {} }),
  },
  window: {
    activeTextEditor: null,
    visibleTextEditors: [],
    showInformationMessage: () => undefined,
    showErrorMessage: () => undefined,
    createOutputChannel: () => ({ clear() {}, appendLine() {}, show() {}, dispose() {} }),
  },
  env: { language: 'en' },
  commands: {},
  languages: {},
  tasks: {},
  debug: {},
}, {
  get(target, prop) {
    if (prop in target) return target[prop];
    return function () { return { dispose() {} }; };
  }
});
const origLoad = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === 'vscode') return vscodeStub;
  return origLoad.apply(this, arguments);
};

const ext = require('../extension.js');
Module._load = origLoad;

function hasDebugLine(binary) {
  const r = cp.spawnSync('readelf', ['-S', binary], { encoding: 'utf8' });
  return !r.error && /\.debug_line\b/.test(r.stdout || '');
}

async function main() {
  assert.strictEqual(typeof ext.resolveAnlangDebugConfiguration, 'function');

  // 1. Source file: build with --debug and resolve to a DWARF-bearing binary.
  assert.ok(fs.existsSync(SOURCE), `missing fixture ${SOURCE}`);
  const resolved = ext.resolveAnlangDebugConfiguration(
    { type: 'anlang', request: 'launch', name: 'test', program: SOURCE },
    { workspaceRoot: ROOT, anlangc: ANLANGC }
  );
  assert.ok(path.isAbsolute(resolved.program), `program must be absolute: ${resolved.program}`);
  assert.ok(fs.existsSync(resolved.program), `built program missing: ${resolved.program}`);
  assert.ok(hasDebugLine(resolved.program), `program lacks .debug_line: ${resolved.program}`);
  assert.strictEqual(path.resolve(resolved.anlSource), SOURCE, 'anlSource must point to the .anl source');
  assert.strictEqual(path.resolve(resolved.source.path), SOURCE, 'source.path must point to the .anl source');
  console.log('resolved program:', resolved.program);

  // 2. Release binary: must be rejected with an explicit message.
  const releaseBuild = cp.spawnSync(ANLANGC, ['build', 'examples/hello/hello.anl', '-o', RELEASE_BIN], {
    cwd: ROOT, encoding: 'utf8',
  });
  assert.strictEqual(releaseBuild.status, 0, `release fixture build failed: ${releaseBuild.stderr}`);
  assert.ok(fs.existsSync(RELEASE_BIN), `missing release fixture ${RELEASE_BIN}`);
  let thrown = null;
  try {
    ext.resolveAnlangDebugConfiguration(
      { type: 'anlang', request: 'launch', name: 'test', program: RELEASE_BIN },
      { workspaceRoot: ROOT }
    );
  } catch (err) {
    thrown = err;
  }
  assert.ok(thrown, 'release binary must be rejected');
  const msg = String(thrown.message || thrown);
  assert.ok(msg.includes('Release build is not debuggable'), `message missing release phrase: ${msg}`);
  assert.ok(msg.includes('--debug'), `message missing --debug: ${msg}`);
  console.log('release rejected:', msg);

  // 3. package.json debugger and breakpoint contributions.
  const pkg = JSON.parse(fs.readFileSync(path.join(EXT_DIR, 'package.json'), 'utf8'));
  assert.ok(/^\d+\.\d+\.\d+$/.test(pkg.version), `invalid version: ${pkg.version}`);
  assert.ok(Array.isArray(pkg.contributes.debuggers) && pkg.contributes.debuggers.length > 0);
  assert.strictEqual(pkg.contributes.debuggers[0].type, 'anlang');
  assert.strictEqual(pkg.contributes.debuggers[0].breakpoints, undefined,
    'debuggers[0].breakpoints is not a valid contribution');
  assert.ok(Array.isArray(pkg.contributes.breakpoints) &&
    pkg.contributes.breakpoints.some((b) => b.language === 'anlang'),
    'top-level contributes.breakpoints must declare language anlang');
  assert.ok(pkg.contributes.commands.some((c) => c.command === 'anlang.inspectMemory'));
  for (const id of ['anlang.breakpoints.removeAll', 'anlang.breakpoints.disableAll', 'anlang.breakpoints.enableAll']) {
    assert.ok(pkg.contributes.commands.some((c) => c.command === id), `missing command ${id}`);
    assert.ok(Array.isArray(pkg.activationEvents) && pkg.activationEvents.includes(`onCommand:${id}`),
      `missing activationEvent onCommand:${id}`);
  }
  assert.ok(pkg.contributes.menus['debug/breakpoints/context'].some((m) => m.command === 'anlang.breakpoints.removeAll'));
  assert.ok(pkg.contributes.commands.some((c) => c.command === 'anlang.emitInterface'),
    'missing command anlang.emitInterface');
  assert.ok(Array.isArray(pkg.activationEvents) &&
    pkg.activationEvents.includes('onCommand:anlang.emitInterface'),
    'missing activationEvent onCommand:anlang.emitInterface');

  // 3b. Module interface helper and command execution against a temp project copy.
  assert.strictEqual(ext.interfaceOutputPath('/x/a/util.anl'), '/x/a/util.anh');
  assert.strictEqual(ext.interfaceOutputPath('/x/a/util.anlr'), null);
  const tmpRoot = fs.mkdtempSync(path.join(require('os').tmpdir(), 'anlang_iface_'));
  fs.mkdirSync(path.join(tmpRoot, 'src'), { recursive: true });
  fs.writeFileSync(path.join(tmpRoot, 'anlang.toml'),
    'name = "anlang_demo"\nentry = "src/main.anl"\n\n[build]\nout = "build/anlang_demo"\n');
  const tmpUtil = path.join(tmpRoot, 'src/util.anl');
  fs.writeFileSync(tmpUtil,
    '(anl 1\n' +
    '  (module anlang_demo.util)\n' +
    '  (fn add_two\n' +
    '    (params (x u32)) (ret u32) (effects)\n' +
    '    (return (add x (const u32 2)))))\n');
  const savedAnlangc = process.env.ANLANGC;
  const savedFolders = vscodeStub.workspace.workspaceFolders;
  process.env.ANLANGC = ANLANGC;
  vscodeStub.workspace.workspaceFolders = [{ uri: { fsPath: tmpRoot } }];
  try {
    const tmpOut = ext.interfaceOutputPath(tmpUtil);
    assert.strictEqual(tmpOut, path.join(tmpRoot, 'src/util.anh'));
    const emitRes = await ext.executeEmitInterface({ fsPath: tmpUtil });
    assert.strictEqual(emitRes, path.join(tmpRoot, 'src/util.anh'));
    const outFile = path.join(tmpRoot, 'src/util.anh');
    assert.ok(fs.existsSync(outFile), `missing generated interface ${outFile}`);
    const anhText = fs.readFileSync(outFile, 'utf8');
    assert.ok(anhText.includes('(module anlang_demo.util)'), `unexpected interface content: ${anhText}`);
    const missingRes = await ext.executeEmitInterface({ fsPath: path.join(tmpRoot, 'src/missing.anl') });
    assert.strictEqual(missingRes, null);
  } finally {
    if (savedAnlangc === undefined) delete process.env.ANLANGC; else process.env.ANLANGC = savedAnlangc;
    vscodeStub.workspace.workspaceFolders = savedFolders;
    fs.rmSync(tmpRoot, { recursive: true, force: true });
  }

  // 3c. Include-path diagnostics and import scanning helpers.
  assert.strictEqual(typeof ext.diagnosticSpawnOptions, 'function');
  assert.strictEqual(typeof ext.scanImports, 'function');
  assert.strictEqual(typeof ext.collectProjectInfo, 'function');
  assert.strictEqual(typeof ext.defaultAnlangDebugConfiguration, 'function');
  const incProj = fs.mkdtempSync(path.join(os.tmpdir(), 'anlang_incproj_'));
  const incStd = fs.mkdtempSync(path.join(os.tmpdir(), 'anlang_includestd_'));
  const savedFolders2 = vscodeStub.workspace.workspaceFolders;
  const savedActive2 = vscodeStub.window.activeTextEditor;
  const savedEnvInc = process.env.ANLANG_INCLUDE_PATH;
  const savedConfig = { ...stubConfig };
  try {
    fs.mkdirSync(path.join(incProj, 'src'), { recursive: true });
    fs.writeFileSync(path.join(incProj, 'anlang.toml'),
      'name = "incproj"\nentry = "src/main.anl"\n\n[build]\nout = "build/incproj"\n');
    const incMain = path.join(incProj, 'src/main.anl');
    const incUi = path.join(incProj, 'src/ui.anl');
    fs.writeFileSync(incMain,
      '(anl 1\n' +
      '  (module incproj.main)\n' +
      '  (import "fs.anl" (only read_file))\n' +
      '  (fn main (params) (ret u32) (effects io) (return (const u32 0))))\n');
    fs.writeFileSync(incUi,
      '(anl 1\n' +
      '  (module incproj.ui)\n' +
      '  (import "fs.anl" (only read_file)))\n');
    const incStdFs = path.join(incStd, 'fs.anl');
    fs.writeFileSync(incStdFs,
      '(anl 1\n' +
      '  (module std.fs)\n' +
      '  (fn read_file (params) (ret i64) (effects) (return (const i64 0))))\n');

    stubConfig.includeDirs = [incStd];
    stubConfig.libraryDirs = [];
    delete process.env.ANLANG_INCLUDE_PATH;
    vscodeStub.workspace.workspaceFolders = [{ uri: { fsPath: incProj } }];
    vscodeStub.window.activeTextEditor = null;

    const scan = ext.scanImports(incMain);
    assert.strictEqual(scan.missing.length, 0, `unexpected missing imports: ${JSON.stringify(scan.missing)}`);
    assert.strictEqual(scan.edges.length, 1);
    assert.strictEqual(path.resolve(scan.edges[0].resolved), path.resolve(incStdFs));

    const info = ext.collectProjectInfo();
    assert.strictEqual(path.resolve(info.root), path.resolve(incProj));
    assert.strictEqual(info.missing.length, 0, `collectProjectInfo missing imports: ${JSON.stringify(info.missing)}`);
    assert.ok((info.graph[incMain] || []).some((p) => path.resolve(p) === path.resolve(incStdFs)),
      `graph missing include-resolved import: ${JSON.stringify(info.graph)}`);
    assert.ok(info.deps.some((p) => path.resolve(p) === path.resolve(incStdFs)),
      `deps missing include-resolved import: ${JSON.stringify(info.deps)}`);

    const spawnOpts = ext.diagnosticSpawnOptions(incProj, incMain);
    assert.strictEqual(path.resolve(spawnOpts.cwd), path.resolve(incProj));
    assert.strictEqual(spawnOpts.encoding, 'utf8');
    const includeEntries = String(spawnOpts.env.ANLANG_INCLUDE_PATH || '').split(path.delimiter);
    assert.ok(includeEntries.some((d) => path.resolve(d) === path.resolve(incStd)),
      `ANLANG_INCLUDE_PATH missing configured include dir: ${spawnOpts.env.ANLANG_INCLUDE_PATH}`);

    // Debug configuration falls back to the project entry (active module / no active file),
    // while an active file with (fn main ...) keeps the original behavior.
    const buildStub = (source, out) => {
      fs.mkdirSync(path.dirname(out), { recursive: true });
      fs.writeFileSync(out, '');
      return { ok: true };
    };
    let fb = null;
    const cfgFromModule = ext.resolveAnlangDebugConfiguration(
      { type: 'anlang', request: 'launch', name: 't', program: incUi },
      { workspaceRoot: incProj, activeFile: incUi, build: buildStub, onFallback: (x) => { fb = x; } }
    );
    assert.strictEqual(path.resolve(cfgFromModule.anlSource), path.resolve(incMain));
    assert.ok(fb && path.resolve(fb.to) === path.resolve(incMain), `expected fallback info: ${JSON.stringify(fb)}`);

    fb = null;
    const cfgNoActive = ext.resolveAnlangDebugConfiguration(
      { type: 'anlang', request: 'launch', name: 't' },
      { workspaceRoot: incProj, activeFile: null, build: buildStub, onFallback: (x) => { fb = x; } }
    );
    assert.strictEqual(path.resolve(cfgNoActive.anlSource), path.resolve(incMain));
    assert.ok(fb && fb.from === null && path.resolve(fb.to) === path.resolve(incMain),
      `expected no-active fallback info: ${JSON.stringify(fb)}`);

    fb = null;
    const cfgFromMain = ext.resolveAnlangDebugConfiguration(
      { type: 'anlang', request: 'launch', name: 't', program: incMain },
      { workspaceRoot: incProj, activeFile: incMain, build: buildStub, onFallback: (x) => { fb = x; } }
    );
    assert.strictEqual(path.resolve(cfgFromMain.anlSource), path.resolve(incMain));
    assert.strictEqual(fb, null, `active main file must not fall back: ${JSON.stringify(fb)}`);

    const defCfg = ext.defaultAnlangDebugConfiguration(incProj);
    assert.strictEqual(defCfg.type, 'anlang');
    assert.strictEqual(defCfg.request, 'launch');
    assert.strictEqual(defCfg.program, '${workspaceFolder}/src/main.anl');
  } finally {
    vscodeStub.workspace.workspaceFolders = savedFolders2;
    vscodeStub.window.activeTextEditor = savedActive2;
    if (savedEnvInc === undefined) delete process.env.ANLANG_INCLUDE_PATH; else process.env.ANLANG_INCLUDE_PATH = savedEnvInc;
    for (const k of Object.keys(stubConfig)) delete stubConfig[k];
    Object.assign(stubConfig, savedConfig);
    fs.rmSync(incProj, { recursive: true, force: true });
    fs.rmSync(incStd, { recursive: true, force: true });
  }

  // 4. Breakpoint helpers and command logic with a stub API.
  class FakeSourceBreakpoint {
    constructor(location, enabled = true, condition, hitCondition, logMessage) {
      this.location = location;
      this.enabled = enabled;
      this.condition = condition;
      this.hitCondition = hitCondition;
      this.logMessage = logMessage;
      this.__id = ++FakeSourceBreakpoint.nextId;
    }
  }
  FakeSourceBreakpoint.nextId = 0;
  class FakeFunctionBreakpoint {
    constructor(functionName, enabled = true, condition, hitCondition, logMessage) {
      this.functionName = functionName;
      this.enabled = enabled;
      this.condition = condition;
      this.hitCondition = hitCondition;
      this.logMessage = logMessage;
      this.__id = ++FakeFunctionBreakpoint.nextId;
    }
  }
  FakeFunctionBreakpoint.nextId = 1000;

  let store = [
    new FakeSourceBreakpoint({ file: 'a.anl', line: 1 }, true, 'x > 0', '3', undefined),
    new FakeSourceBreakpoint({ file: 'a.anl', line: 5 }, true, undefined, undefined, 'log {x}'),
    new FakeFunctionBreakpoint('main', false, 'y', '2', 'fn log')
  ];
  const calls = { add: 0, remove: 0, added: [], removed: [], order: [] };
  const api = {
    SourceBreakpoint: FakeSourceBreakpoint,
    FunctionBreakpoint: FakeFunctionBreakpoint,
    debug: {
      addBreakpoints(list) {
        calls.add++;
        calls.order.push('add');
        calls.added.push(list.slice());
        const known = new Set(store.map((b) => b.__id));
        for (const b of list) if (!known.has(b.__id)) store.push(b);
      },
      removeBreakpoints(list) {
        calls.remove++;
        calls.order.push('remove');
        calls.removed.push(list.slice());
        const ids = new Set(list.map((b) => b.__id));
        store = store.filter((b) => !ids.has(b.__id));
      }
    }
  };

  assert.strictEqual(ext.cloneBreakpointEnabled(store[0], true, api), store[0],
    'unchanged breakpoint should return original instance');
  assert.strictEqual(ext.cloneBreakpointEnabled({ enabled: true }, false, api), null,
    'unsupported breakpoint type should return null');
  const cloned = ext.cloneBreakpointEnabled(store[0], false, api);
  assert.notStrictEqual(cloned, store[0]);
  assert.strictEqual(cloned.enabled, false);
  assert.strictEqual(cloned.condition, 'x > 0');
  assert.strictEqual(cloned.hitCondition, '3');

  // disableAll: 2 enabled source + 1 disabled function -> only 2 changed.
  const disableRes = ext.applyBreakpointEnableAll(store, false, api);
  assert.strictEqual(disableRes.added.length, 2);
  assert.strictEqual(disableRes.removed.length, 2);
  assert.strictEqual(store.length, 3);
  assert.ok(store.every((b) => b.enabled === false), 'all breakpoints must be disabled');
  assert.strictEqual(calls.add, 1);
  assert.strictEqual(calls.remove, 1);
  assert.strictEqual(calls.added[0].length, 2);
  assert.strictEqual(calls.removed[0].length, 2);
  assert.deepStrictEqual(calls.order.slice(0, 2), ['add', 'remove'], 'add must precede remove');
  const line1 = store.find((b) => b.location && b.location.line === 1);
  const line5 = store.find((b) => b.location && b.location.line === 5);
  const fnMain = store.find((b) => b.functionName === 'main');
  assert.strictEqual(line1.condition, 'x > 0');
  assert.strictEqual(line1.hitCondition, '3');
  assert.strictEqual(line5.logMessage, 'log {x}');
  assert.strictEqual(fnMain.condition, 'y');
  assert.strictEqual(fnMain.hitCondition, '2');
  assert.strictEqual(fnMain.logMessage, 'fn log');

  // disableAll again: already in target state -> no API calls.
  const noopRes = ext.applyBreakpointEnableAll(store, false, api);
  assert.strictEqual(noopRes.added.length, 0);
  assert.strictEqual(noopRes.removed.length, 0);
  assert.strictEqual(calls.add, 1);
  assert.strictEqual(calls.remove, 1);

  // enableAll: all 3 change.
  const enableRes = ext.applyBreakpointEnableAll(store, true, api);
  assert.strictEqual(enableRes.added.length, 3);
  assert.strictEqual(enableRes.removed.length, 3);
  assert.ok(store.every((b) => b.enabled === true), 'all breakpoints must be enabled');
  assert.strictEqual(calls.add, 2);
  assert.strictEqual(calls.remove, 2);

  // removeAll passes all N breakpoints.
  const before = store.length;
  const removedAll = ext.applyRemoveAllBreakpoints(store, api);
  assert.strictEqual(removedAll.length, before);
  assert.strictEqual(calls.remove, 3);
  assert.strictEqual(calls.removed[2].length, before);
  assert.strictEqual(store.length, 0);

  console.log('extension smoke ok');
}

main().catch((err) => {
  console.error('EXTENSION SMOKE TEST FAILED:', err && err.stack ? err.stack : err);
  process.exitCode = 1;
});
