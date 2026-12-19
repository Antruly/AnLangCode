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
const RELEASE_BIN = '/tmp/hello_rel';

// Minimal vscode stub so extension.js can be required from plain Node.
const vscodeStub = new Proxy({
  workspace: {
    workspaceFolders: [{ uri: { fsPath: ROOT } }],
    getConfiguration: () => ({ get: (_k, d) => d }),
    textDocuments: [],
    visibleTextEditors: [],
    onDidChangeTextDocument: () => ({ dispose() {} }),
    onDidChangeConfiguration: () => ({ dispose() {} }),
    onDidOpenTextDocument: () => ({ dispose() {} }),
    onDidSaveTextDocument: () => ({ dispose() {} }),
    onDidCloseTextDocument: () => ({ dispose() {} }),
    createFileSystemWatcher: () => ({ onDidCreate: () => ({ dispose() {} }), onDidDelete: () => ({ dispose() {} }), dispose() {} }),
  },
  window: { activeTextEditor: null, visibleTextEditors: [] },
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

function main() {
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

  // 3. package.json debugger contribution.
  const pkg = JSON.parse(fs.readFileSync(path.join(EXT_DIR, 'package.json'), 'utf8'));
  assert.ok(Array.isArray(pkg.contributes.debuggers) && pkg.contributes.debuggers.length > 0);
  assert.strictEqual(pkg.contributes.debuggers[0].type, 'anlang');
  assert.ok(pkg.contributes.debuggers[0].breakpoints.some((b) => b.language === 'anlang'));
  assert.ok(pkg.contributes.commands.some((c) => c.command === 'anlang.inspectMemory'));

  console.log('extension smoke ok');
}

try {
  main();
} catch (err) {
  console.error('EXTENSION SMOKE TEST FAILED:', err && err.stack ? err.stack : err);
  process.exitCode = 1;
}
