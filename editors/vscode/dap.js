'use strict';

// AnLang Debug Adapter (DAP) backed by gdb/MI.
// No dependency on the `vscode` module so it can be unit-tested with plain Node.

const fs = require('fs');
const path = require('path');
const { spawn, spawnSync } = require('child_process');

const MI_TIMEOUT_MS = 10000;
const LOCALS_REF_BASE = 1000;
const MAX_MEMORY_COUNT = 65536;

// ---------------------------------------------------------------------------
// gdb/MI record parser
// ---------------------------------------------------------------------------

function parseCString(s, pos) {
  // s[pos] === '"'
  let i = pos + 1;
  let out = '';
  while (i < s.length) {
    const c = s[i++];
    if (c === '"') return { value: out, next: i };
    if (c !== '\\') {
      out += c;
      continue;
    }
    const e = s[i++];
    if (e === undefined) break;
    switch (e) {
      case 'n': out += '\n'; break;
      case 't': out += '\t'; break;
      case 'r': out += '\r'; break;
      case 'b': out += '\b'; break;
      case 'f': out += '\f'; break;
      case 'v': out += '\v'; break;
      case 'a': out += '\x07'; break;
      case 'e': out += '\x1b'; break;
      case 'x': {
        let hx = '';
        while (hx.length < 2 && /[0-9a-fA-F]/.test(s[i] || '')) hx += s[i++];
        out += String.fromCharCode(parseInt(hx || '0', 16));
        break;
      }
      default:
        if (e >= '0' && e <= '7') {
          let oct = e;
          while (oct.length < 3 && s[i] >= '0' && s[i] <= '7') oct += s[i++];
          out += String.fromCharCode(parseInt(oct, 8));
        } else {
          out += e;
        }
    }
  }
  return { value: out, next: i };
}

function parseValue(s, i) {
  if (i >= s.length) return { value: '', next: i };
  const c = s[i];
  if (c === '"') return parseCString(s, i);
  if (c === '{') return parseTuple(s, i + 1, '}');
  if (c === '[') return parseList(s, i + 1);
  let j = i;
  while (j < s.length && s[j] !== ',' && s[j] !== '}' && s[j] !== ']') j++;
  return { value: s.slice(i, j), next: j };
}

function parseTuple(s, i, endChar) {
  const obj = {};
  while (i < s.length) {
    const c = s[i];
    if (endChar && c === endChar) { i++; break; }
    if (c === ',') { i++; continue; }
    if (/\s/.test(c)) { i++; continue; }
    let j = i;
    while (j < s.length && /[A-Za-z0-9_.-]/.test(s[j])) j++;
    if (j === i || s[j] !== '=') {
      // Not a key=value entry; skip one token.
      const r = parseValue(s, i);
      i = r.next > i ? r.next : i + 1;
      continue;
    }
    const key = s.slice(i, j);
    const r = parseValue(s, j + 1);
    obj[key] = r.value;
    i = r.next;
  }
  return { value: obj, next: i };
}

function parseList(s, i) {
  const items = [];
  while (i < s.length) {
    const c = s[i];
    if (c === ']') { i++; break; }
    if (c === ',' || /\s/.test(c)) { i++; continue; }
    const save = i;
    if (/[A-Za-z0-9_.-]/.test(c)) {
      let j = i;
      while (j < s.length && /[A-Za-z0-9_.-]/.test(s[j])) j++;
      if (s[j] === '=') {
        const key = s.slice(i, j);
        const r = parseValue(s, j + 1);
        items.push({ key, value: r.value });
        i = r.next;
        continue;
      }
    }
    const r = parseValue(s, save);
    if (r.next <= i) break;
    items.push({ value: r.value });
    i = r.next;
  }
  return { value: items, next: i };
}

function parseBody(text) {
  if (!text) return {};
  return parseTuple(text, 0, '').value;
}

function listValues(list) {
  if (!Array.isArray(list)) return [];
  return list.map((e) => (e && typeof e === 'object' && 'value' in e ? e.value : e));
}

function escapeMiString(s) {
  return String(s)
    .replace(/\\/g, '\\\\')
    .replace(/"/g, '\\"')
    .replace(/\n/g, '\\n')
    .replace(/\r/g, '\\r');
}

function shellQuoteArg(a) {
  const s = String(a);
  if (/^[A-Za-z0-9_./:=+,@%-]+$/.test(s)) return s;
  return "'" + s.replace(/'/g, "'\\''") + "'";
}

// ---------------------------------------------------------------------------
// Debug adapter
// ---------------------------------------------------------------------------

class AnlangDebugAdapter {
  constructor(sendMessage) {
    if (typeof sendMessage !== 'function') {
      throw new TypeError('AnlangDebugAdapter requires a sendMessage callback');
    }
    this._sendMessage = sendMessage;
    this._seq = 0;
    this._token = 0;
    this._pending = new Map(); // token -> { resolve, reject, timer, cmd }
    this._child = null;
    this._stdoutBuf = '';
    this._stderrBuf = '';
    this._alive = false;
    this._launched = false;
    this._running = false;
    this._disconnected = false;
    this._exitEmitted = false;
    this._suppressGdbOutput = false;
    this._inShutdownNoise = false;
    this._inferiorExited = false;
    this._stopOnEntry = false;
    this._seenFirstStop = false;
    this._currentThreadId = 1;
    this._cwd = process.cwd();
    this._program = null;
    this._sourceBreakpoints = new Map(); // absPath -> [gdb bp numbers]
    this._functionBreakpoints = []; // gdb bp numbers
    this._configured = false;
  }

  // ---- DAP messaging ----

  _send(msg) {
    msg.seq = ++this._seq;
    this._sendMessage(msg);
  }

  _sendResponse(req, body, success = true, message) {
    const msg = {
      type: 'response',
      request_seq: req.seq,
      command: req.command,
      success,
    };
    if (message) msg.message = message;
    if (body !== undefined) msg.body = body;
    this._send(msg);
  }

  _sendError(req, err) {
    const message = err && err.message ? err.message : String(err);
    const showUser = !(err && err.quiet);
    this._sendResponse(req, { error: { id: 1, format: message, showUser } }, false, message);
  }

  _quietError(message) {
    const err = new Error(message);
    err.quiet = true;
    return err;
  }

  _sessionEnded() {
    return this._disconnected || this._inferiorExited || !this._alive;
  }

  _sendEvent(event, body) {
    if (this._disconnected && event === 'output') return;
    if (this._suppressGdbOutput && event === 'output') return;
    this._send({ type: 'event', event, body: body || {} });
  }

  // ---- gdb/MI plumbing ----

  _mi(cmd, timeout = MI_TIMEOUT_MS) {
    return new Promise((resolve, reject) => {
      if (!this._child || !this._alive) {
        reject(new Error('gdb is not running'));
        return;
      }
      const token = ++this._token;
      const timer = setTimeout(() => {
        if (!this._pending.has(token)) return;
        this._pending.delete(token);
        reject(new Error(`gdb command timed out after ${timeout}ms: ${cmd}`));
      }, timeout);
      if (timer.unref) timer.unref();
      this._pending.set(token, { resolve, reject, timer, cmd });
      try {
        this._child.stdin.write(`${token}${cmd}\n`);
      } catch (e) {
        clearTimeout(timer);
        this._pending.delete(token);
        reject(e);
      }
    });
  }

  _failAllPending(err) {
    for (const [token, p] of this._pending) {
      clearTimeout(p.timer);
      p.reject(err);
      this._pending.delete(token);
    }
  }

  _onStdoutData(chunk) {
    this._stdoutBuf += chunk;
    let idx;
    while ((idx = this._stdoutBuf.indexOf('\n')) >= 0) {
      let line = this._stdoutBuf.slice(0, idx);
      this._stdoutBuf = this._stdoutBuf.slice(idx + 1);
      if (line.endsWith('\r')) line = line.slice(0, -1);
      this._handleMiLine(line);
    }
  }

  _handleMiLine(line) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('(gdb)')) return;

    // Result record: token^class,key=value,...
    let m = /^(\d+)\^([A-Za-z-]+)([\s\S]*)$/.exec(line);
    if (m) {
      const token = Number(m[1]);
      const cls = m[2];
      const rest = m[3] || '';
      const body = rest.startsWith(',') ? parseBody(rest.slice(1)) : parseBody(rest);
      const p = this._pending.get(token);
      if (p) {
        this._pending.delete(token);
        clearTimeout(p.timer);
        if (cls === 'error') {
          p.reject(new Error(body.msg ? String(body.msg) : `gdb error: ${p.cmd}`));
        } else {
          p.resolve(body);
        }
      }
      return;
    }

    // Async exec record: *stopped,...
    m = /^\*([A-Za-z-]+)(?:,([\s\S]*))?$/.exec(line);
    if (m) {
      this._handleAsync(m[1], parseBody(m[2] || ''));
      return;
    }

    // Notify record: =thread-created,...
    // (=thread-group-exited is ignored: normal exits are reported via *stopped.)
    if (/^=([A-Za-z-]+)/.test(line)) return;

    // Stream records: ~ stdout, & stderr/log, @ target
    if (line[0] === '~' || line[0] === '&' || line[0] === '@') {
      const r = parseCString(line, 1);
      const category = line[0] === '~' ? 'stdout' : line[0] === '&' ? 'stderr' : 'console';
      if (!r.value || this._suppressGdbOutput || this._disconnected) return;
      if (category === 'stderr' && r.value.includes('\n')) {
        for (const part of r.value.split('\n')) {
          if (this._shouldSkipGdbLine(part)) continue;
          this._sendEvent('output', { category, output: part + '\n' });
        }
        return;
      }
      if (category === 'stderr' && this._shouldSkipGdbLine(r.value.replace(/\n$/, ''))) return;
      this._sendEvent('output', { category, output: r.value });
      return;
    }
  }

  _handleAsync(name, body) {
    if (name === 'running') {
      this._running = true;
      return;
    }
    if (name === 'stopped') {
      this._handleStopped(body);
      return;
    }
  }

  _handleStopped(body) {
    this._running = false;
    if (this._exitEmitted || this._disconnected) return;
    const rawReason = body.reason ? String(body.reason) : 'unknown';
    const threadId = Number(body['thread-id']) || this._currentThreadId || 1;
    this._currentThreadId = threadId;

    if (rawReason === 'exited' || rawReason === 'exited-normally') {
      const code = body['exit-code'] !== undefined
        ? Number(body['exit-code'])
        : 0;
      this._inferiorExited = true;
      this._emitExit(Number.isFinite(code) ? code : 0);
      return;
    }

    const reasonMap = {
      'breakpoint-hit': 'breakpoint',
      'end-stepping-range': 'step',
      'function-finished': 'step',
      'signal-received': 'exception',
      'exited-normally': 'exit',
      'exited': 'exit',
      'location-reached': 'breakpoint',
      'watchpoint-trigger': 'data breakpoint',
      'read-watchpoint-trigger': 'data breakpoint',
      'access-watchpoint-trigger': 'data breakpoint',
    };
    let reason = reasonMap[rawReason] || rawReason;
    if (this._stopOnEntry && !this._seenFirstStop) {
      reason = 'entry';
    }
    this._seenFirstStop = true;

    const ev = {
      reason,
      threadId,
      allThreadsStopped: true,
      description: rawReason,
    };
    if (body.bkptno !== undefined) {
      const n = Number(body.bkptno);
      if (Number.isFinite(n)) ev.hitBreakpointIds = [n];
    }
    if (body.frame && typeof body.frame === 'object') {
      ev.frame = body.frame;
    }
    this._sendEvent('stopped', ev);
  }

  _emitExit(exitCode) {
    this._suppressGdbOutput = true;
    if (this._exitEmitted) return;
    this._exitEmitted = true;
    this._sendEvent('exited', { exitCode });
    this._sendEvent('terminated', {});
  }

  _shouldSkipGdbLine(line) {
    const trimmed = line.trim();
    if (this._inShutdownNoise) {
      // Skip indented traceback/source lines that follow a shutdown marker.
      if (/^\s+/.test(line) || !trimmed) return true;
      this._inShutdownNoise = false;
    }
    if (!trimmed) return true;
    if (trimmed.includes('warning: .debug_names not created by gdb')) return true;
    const shutdownMarker =
      trimmed === 'Exception ignored on threading shutdown:' ||
      trimmed === 'Traceback (most recent call last):' ||
      trimmed === 'KeyboardInterrupt:' ||
      /^File ".*\/threading\.py"/.test(trimmed) ||
      trimmed === 'def _shutdown():';
    if (shutdownMarker) {
      this._inShutdownNoise = true;
      return true;
    }
    return false;
  }

  _onStderrData(chunk) {
    this._stderrBuf += chunk;
    let idx;
    while ((idx = this._stderrBuf.indexOf('\n')) >= 0) {
      let line = this._stderrBuf.slice(0, idx);
      this._stderrBuf = this._stderrBuf.slice(idx + 1);
      if (line.endsWith('\r')) line = line.slice(0, -1);
      if (this._shouldSkipGdbLine(line)) continue;
      if (this._suppressGdbOutput || this._disconnected) continue;
      this._sendEvent('output', { category: 'stderr', output: line + '\n' });
    }
  }

  _onChildClose(code, signal) {
    this._alive = false;
    this._running = false;
    if (this._disconnected || this._exitEmitted) {
      this._failAllPending(this._quietError('debug session ended'));
      return;
    }
    const detail = `gdb exit code=${code}, signal=${signal || 'none'}`;
    this._failAllPending(this._quietError(`debug session ended (${detail})`));
    if (this._launched) {
      this._inferiorExited = true;
      this._exitEmitted = true;
      this._sendEvent('terminated', {});
    }
  }

  // ---- Request dispatch ----

  async handleMessage(msg) {
    if (!msg || msg.type !== 'request') return;
    try {
      const body = await this._dispatch(msg);
      this._sendResponse(msg, body === undefined ? {} : body, true);
    } catch (err) {
      this._sendError(msg, err);
    }
  }

  async _dispatch(req) {
    const args = req.arguments || {};
    if (this._sessionEnded()) {
      switch (req.command) {
        case 'threads': return { threads: [{ id: 1, name: 'Thread 1' }] };
        case 'stackTrace': return { stackFrames: [], totalFrames: 0 };
        case 'scopes': return this._scopes(args);
        case 'variables': return { variables: [] };
        case 'evaluate': return { result: '', variablesReference: 0 };
        default: break;
      }
    }
    switch (req.command) {
      case 'initialize': return this._initialize();
      case 'launch': return await this._launch(args);
      case 'setBreakpoints': return await this._setBreakpoints(args);
      case 'setFunctionBreakpoints': return await this._setFunctionBreakpoints(args);
      case 'setExceptionBreakpoints': return { breakpoints: [] };
      case 'configurationDone': return await this._configurationDone(args);
      case 'threads': return await this._threads();
      case 'stackTrace': return await this._stackTrace(args);
      case 'scopes': return this._scopes(args);
      case 'variables': return await this._variables(args);
      case 'evaluate': return await this._evaluate(args);
      case 'continue': return await this._resume('-exec-continue', args);
      case 'next': return await this._resume('-exec-next', args);
      case 'stepIn': return await this._resume('-exec-step', args);
      case 'stepOut': return await this._resume('-exec-finish', args);
      case 'pause': return await this._pause();
      case 'readMemory': return await this._readMemory(args);
      case 'anlang/readMemory': return await this._customReadMemory(args);
      case 'disconnect': return await this._disconnect(true);
      case 'terminate': return await this._disconnect(false);
      case 'source': return {};
      case 'loadedSources': return { sources: [] };
      default:
        throw new Error(`unsupported DAP request: ${req.command}`);
    }
  }

  _initialize() {
    return {
      supportsConfigurationDoneRequest: true,
      supportsFunctionBreakpoints: true,
      supportsConditionalBreakpoints: true,
      supportsReadMemoryRequest: true,
      supportsEvaluateForHovers: true,
      supportsTerminateRequest: true,
      supportsStepBack: false,
      supportsDataBreakpoints: false,
      supportsSetVariable: false,
      supportsRestartRequest: false,
      supportsExceptionOptions: false,
      supportsExceptionInfoRequest: false,
      supportsHitConditionalBreakpoints: false,
      supportsLogPoints: false,
      supportsModulesRequest: false,
      supportsGotoTargetsRequest: false,
      supportsCompletionsRequest: false,
      supportsTerminateThreadsRequest: false,
      supportsSetExpression: false,
      supportsInstructionBreakpoints: false,
      supportsDisassembleRequest: false,
      supportTerminateDebuggee: true,
    };
  }

  async _launch(args) {
    if (this._child) throw new Error('debug adapter already launched');
    if (!args.program || typeof args.program !== 'string') {
      throw new Error('launch requires "program" (path to a --debug AnLang binary)');
    }
    const program = path.resolve(args.cwd || process.cwd(), args.program);
    if (!fs.existsSync(program) || !fs.statSync(program).isFile()) {
      throw new Error(`program not found: ${program} (build it with "anlangc build --debug")`);
    }
    try {
      fs.accessSync(program, fs.constants.X_OK);
    } catch (_) {
      throw new Error(`program is not executable: ${program} (build it with "anlangc build --debug")`);
    }
    const relf = spawnSync('readelf', ['-S', program], { encoding: 'utf8' });
    if (relf.error || relf.status !== 0 || !/\.debug_line(\s|$)/.test(relf.stdout || '')) {
      throw new Error(
        `program lacks DWARF debug info (.debug_line); build it with "anlangc build --debug" so debugging works: ${program}`
      );
    }

    if (Array.isArray(args.args)) {
      for (const a of args.args) {
        if (/[\r\n]/.test(String(a))) {
          throw new Error('launch args must not contain newlines');
        }
      }
    }

    this._program = program;
    this._cwd = args.cwd ? path.resolve(args.cwd) : path.dirname(program);
    this._stopOnEntry = !!args.stopOnEntry;
    this._exitEmitted = false;
    this._suppressGdbOutput = false;
    this._inShutdownNoise = false;
    this._disconnected = false;
    this._inferiorExited = false;
    this._seenFirstStop = false;

    await new Promise((resolve, reject) => {
      let child;
      try {
        child = spawn(
          'gdb',
          ['--interpreter=mi', '--quiet', '--nx', '--nh', program],
          {
            cwd: this._cwd,
            stdio: ['pipe', 'pipe', 'pipe'],
            env: Object.assign({}, process.env, { DEBUGINFOD_URLS: '' }),
          }
        );
      } catch (e) {
        reject(new Error(`failed to spawn gdb: ${e.message}`));
        return;
      }
      this._child = child;
      this._alive = true;
      this._launched = true;
      child.on('error', (e) => {
        this._alive = false;
        this._failAllPending(new Error(`gdb process error: ${e.message}`));
        reject(new Error(`failed to spawn gdb: ${e.message}`));
      });
      child.stdout.setEncoding('utf8');
      child.stderr.setEncoding('utf8');
      child.stdout.on('data', (d) => this._onStdoutData(d));
      child.stderr.on('data', (d) => this._onStderrData(d));
      child.on('close', (code, signal) => this._onChildClose(code, signal));
      child.stdin.on('error', () => {});
      resolve();
    });

    const setup = [
      '-gdb-set pagination off',
      '-gdb-set confirm off',
      '-gdb-set breakpoint pending on',
    ];
    for (const c of setup) await this._mi(c);
    // Optional settings: failures are harmless on older gdb versions.
    for (const c of ['-gdb-set mi-async on', '-gdb-set debuginfod enabled off']) {
      try { await this._mi(c); } catch (_) { /* optional */ }
    }
    const cwdCmd = `-environment-cd "${escapeMiString(this._cwd)}"`;
    await this._mi(cwdCmd);
    if (Array.isArray(args.args) && args.args.length > 0) {
      const argStr = args.args.map(shellQuoteArg).join(' ');
      await this._mi(`-exec-arguments ${argStr}`);
    }

    this._sendEvent('initialized', {});
    return {};
  }

  async _configurationDone() {
    if (this._configured) return {};
    this._configured = true;
    if (!this._child || !this._alive) throw new Error('cannot run: gdb is not running');
    if (this._stopOnEntry) {
      try { await this._mi('-break-insert -t main'); } catch (_) { /* best effort */ }
    }
    await this._mi('-exec-run');
    return {};
  }

  async _setBreakpoints(args) {
    const source = args.source || {};
    if (!source.path) throw new Error('setBreakpoints requires source.path');
    const absPath = path.resolve(this._cwd, source.path);

    const old = this._sourceBreakpoints.get(absPath) || [];
    for (const num of old) {
      try { await this._mi(`-break-delete ${num}`); } catch (_) { /* already gone */ }
    }
    this._sourceBreakpoints.set(absPath, []);

    const results = [];
    const ids = [];
    const requested = Array.isArray(args.breakpoints) ? args.breakpoints : [];
    for (const bp of requested) {
      const line = Number(bp.line);
      const loc = `"${escapeMiString(absPath)}:${line}"`;
      try {
        const r = await this._mi(`-break-insert -f ${loc}`);
        const bk = r.bkpt;
        if (!bk || typeof bk !== 'object') {
          throw new Error('gdb returned no breakpoint');
        }
        const id = Number(bk.number);
        if (Number.isFinite(id)) ids.push(id);
        if (bp.condition) {
          if (/[\r\n]/.test(String(bp.condition))) {
            throw new Error('breakpoint condition must be a single line');
          }
          try {
            await this._mi(`-break-condition ${id} ${bp.condition}`);
          } catch (e) {
            results.push({
              id: Number.isFinite(id) ? id : undefined,
              verified: false,
              line,
              source: { name: path.basename(absPath), path: absPath },
              message: `invalid condition: ${e.message}`,
            });
            continue;
          }
        }
        const pending = bk.pending !== undefined && bk.pending !== 'false';
        const verified = !pending && bk.addr !== undefined;
        const bpPath = bk.fullname || absPath;
        const entry = {
          id: Number.isFinite(id) ? id : undefined,
          verified,
          line: bk.line !== undefined ? Number(bk.line) : line,
          source: { name: path.basename(bpPath), path: bpPath },
        };
        if (pending) entry.message = `pending: ${bk.pending}`;
        results.push(entry);
      } catch (e) {
        results.push({
          verified: false,
          line,
          source: { name: path.basename(absPath), path: absPath },
          message: e.message,
        });
      }
    }
    this._sourceBreakpoints.set(absPath, ids);
    return { breakpoints: results };
  }

  async _setFunctionBreakpoints(args) {
    for (const num of this._functionBreakpoints) {
      try { await this._mi(`-break-delete ${num}`); } catch (_) { /* ignore */ }
    }
    this._functionBreakpoints = [];
    const results = [];
    const list = Array.isArray(args.breakpoints) ? args.breakpoints : [];
    for (const fb of list) {
      const name = fb && fb.name ? String(fb.name) : '';
      try {
        const r = await this._mi(`-break-insert "${escapeMiString(name)}"`);
        const bk = r.bkpt;
        if (!bk || typeof bk !== 'object') throw new Error('gdb returned no breakpoint');
        const id = Number(bk.number);
        if (Number.isFinite(id)) this._functionBreakpoints.push(id);
        if (fb.condition) {
          if (/[\r\n]/.test(String(fb.condition))) {
            throw new Error('breakpoint condition must be a single line');
          }
          await this._mi(`-break-condition ${id} ${fb.condition}`);
        }
        const pending = bk.pending !== undefined && bk.pending !== 'false';
        const bpPath = bk.fullname;
        const entry = {
          id: Number.isFinite(id) ? id : undefined,
          verified: !pending && bk.addr !== undefined,
          line: bk.line !== undefined ? Number(bk.line) : 0,
          source: bpPath
            ? { name: path.basename(bpPath), path: bpPath }
            : undefined,
        };
        results.push(entry);
      } catch (e) {
        results.push({ verified: false, message: e.message });
      }
    }
    return { breakpoints: results };
  }

  async _threads() {
    if (this._sessionEnded()) return { threads: [{ id: 1, name: 'Thread 1' }] };
    let threads = [];
    try {
      const r = await this._mi('-thread-info');
      const items = listValues(r.threads);
      for (const t of items) {
        if (!t || typeof t !== 'object' || t.id === undefined) continue;
        const id = Number(t.id);
        threads.push({
          id: Number.isFinite(id) ? id : 1,
          name: t.name || t['target-id'] || `Thread ${t.id}`,
        });
      }
    } catch (_) {
      // Fall back to a single thread if gdb has no thread info yet.
    }
    if (threads.length === 0) threads = [{ id: 1, name: 'Thread 1' }];
    return { threads };
  }

  async _stackTrace(args) {
    if (this._sessionEnded()) return { stackFrames: [], totalFrames: 0 };
    const r = await this._mi('-stack-list-frames');
    const rawFrames = listValues(r.stack)
      .map((item) => {
        if (item && typeof item === 'object' && item.frame && typeof item.frame === 'object') {
          return item.frame;
        }
        return item;
      })
      .filter((f) => f && typeof f === 'object' && f.level !== undefined);

    let frames = rawFrames.map((f) => {
      const level = Number(f.level);
      const out = {
        id: Number.isFinite(level) ? level : 0,
        name: f.func ? String(f.func) : '<unknown>',
        line: f.line !== undefined ? Number(f.line) : 0,
        column: 0,
      };
      const rawPath = f.fullname || f.file;
      if (rawPath) {
        const abs = path.isAbsolute(rawPath) ? rawPath : path.resolve(this._cwd, rawPath);
        out.source = {
          name: path.basename(abs),
          path: abs,
        };
      }
      return out;
    });

    const start = Number(args.startFrame) || 0;
    if (start > 0) frames = frames.slice(start);
    const levels = Number(args.levels) || 0;
    if (levels > 0) frames = frames.slice(0, levels);
    return { stackFrames: frames, totalFrames: rawFrames.length };
  }

  _scopes(args) {
    const frameId = Number(args.frameId) || 0;
    return {
      scopes: [
        {
          name: 'Locals',
          variablesReference: LOCALS_REF_BASE + frameId,
          expensive: false,
        },
      ],
    };
  }

  async _variables(args) {
    if (this._sessionEnded()) return { variables: [] };
    const ref = Number(args.variablesReference) || 0;
    if (ref < LOCALS_REF_BASE) return { variables: [] };
    const frame = ref - LOCALS_REF_BASE;
    const r = await this._mi(
      `-stack-list-variables --thread ${this._currentThreadId || 1} --frame ${frame} --all-values`
    );
    const vars = [];
    for (const item of listValues(r.variables)) {
      if (!item || typeof item !== 'object') continue;
      const value = item.value === undefined ? '' : String(item.value);
      const entry = {
        name: String(item.name),
        value,
        variablesReference: 0,
      };
      if (item.type !== undefined) entry.type = String(item.type);
      vars.push(entry);
    }
    return { variables: vars };
  }

  async _evaluate(args) {
    if (this._sessionEnded()) return { result: '', variablesReference: 0 };
    const expr = args.expression;
    if (typeof expr !== 'string' || expr.length === 0) {
      throw new Error('evaluate requires a non-empty expression');
    }
    if (args.frameId !== undefined && args.frameId !== null) {
      const level = Number(args.frameId);
      if (Number.isFinite(level)) {
        try { await this._mi(`-stack-select-frame ${level}`); } catch (_) { /* keep current */ }
      }
    }
    const r = await this._mi(`-data-evaluate-expression "${escapeMiString(expr)}"`);
    const result = r.value === undefined || r.value === null ? '' : String(r.value);
    return { result, variablesReference: 0 };
  }

  async _resume(miCmd, args) {
    if (!this._child || !this._alive) throw new Error('cannot resume: gdb is not running');
    const tid = args && args.threadId !== undefined ? Number(args.threadId) : null;
    const cmd = Number.isFinite(tid) ? `${miCmd} --thread ${tid}` : miCmd;
    try {
      await this._mi(cmd);
    } catch (e) {
      throw new Error(`failed to execute ${cmd}: ${e.message}`);
    }
    this._running = true;
    return { allThreadsContinued: true };
  }

  async _pause() {
    if (!this._child || !this._alive) throw new Error('cannot pause: gdb is not running');
    try {
      await this._mi('-exec-interrupt', 3000);
    } catch (e) {
      // mi-async may be unavailable; fall back to SIGINT to gdb.
      if (this._child && this._alive) {
        try { this._child.kill('SIGINT'); } catch (_) { /* ignore */ }
      } else {
        throw e;
      }
    }
    return {};
  }

  _addressExpression(memoryReference, offset) {
    const ref = String(memoryReference).trim();
    if (!offset) return ref;
    const off = typeof offset === 'string' && /^0x[0-9a-fA-F]+$/.test(offset)
      ? BigInt(offset)
      : BigInt(Number(offset) || 0);
    if (/^0x[0-9a-fA-F]+$/.test(ref)) {
      return '0x' + (BigInt(ref) + off).toString(16);
    }
    if (/^\d+$/.test(ref)) {
      return '0x' + (BigInt(ref) + off).toString(16);
    }
    return `(char *)(${ref}) + (${offset})`;
  }

  async _readMemoryRaw(memoryReference, offset, count) {
    const n = Math.floor(Number(count));
    if (!Number.isFinite(n) || n < 1 || n > MAX_MEMORY_COUNT) {
      throw new Error(`memory count must be between 1 and ${MAX_MEMORY_COUNT}`);
    }
    if (memoryReference === undefined || memoryReference === null || String(memoryReference).trim() === '') {
      throw new Error('memoryReference/address is required');
    }
    const expr = this._addressExpression(memoryReference, offset);
    const r = await this._mi(
      `-data-read-memory-bytes "${escapeMiString(expr)}" ${n}`
    );
    const entries = listValues(r.memory).filter((m) => m && typeof m === 'object');
    let hex = '';
    let address = '';
    for (const m of entries) {
      if (!address && m.begin !== undefined) address = String(m.begin);
      if (m.contents !== undefined) hex += String(m.contents);
    }
    const buf = Buffer.from(hex, 'hex');
    if (!address) address = expr;
    return {
      address,
      buffer: buf,
      unreadableBytes: Math.max(0, n - buf.length),
    };
  }

  async _readMemory(args) {
    const memRef = args.memoryReference;
    if (memRef === undefined || memRef === null || String(memRef).trim() === '') {
      throw new Error('readMemory requires memoryReference');
    }
    const count = Number(args.count);
    if (!Number.isFinite(count) || count < 1 || count > MAX_MEMORY_COUNT) {
      throw new Error(`readMemory count must be between 1 and ${MAX_MEMORY_COUNT}`);
    }
    const offset = args.offset !== undefined ? args.offset : 0;
    const raw = await this._readMemoryRaw(String(memRef), offset, count);
    return {
      address: raw.address,
      unreadableBytes: raw.unreadableBytes,
      data: raw.buffer.toString('base64'),
    };
  }

  async _customReadMemory(args) {
    const addr = args.address;
    if (addr === undefined || addr === null || String(addr).trim() === '') {
      throw new Error('anlang/readMemory requires address');
    }
    const len = Number(args.length !== undefined ? args.length : args.count);
    if (!Number.isFinite(len) || len < 1 || len > MAX_MEMORY_COUNT) {
      throw new Error(`anlang/readMemory length must be between 1 and ${MAX_MEMORY_COUNT}`);
    }
    const raw = await this._readMemoryRaw(String(addr), 0, len);
    const bytes = [];
    for (const b of raw.buffer) bytes.push(b);
    const hex = bytes.map((b) => b.toString(16).padStart(2, '0')).join(' ');
    const ascii = bytes
      .map((b) => (b >= 0x20 && b <= 0x7e ? String.fromCharCode(b) : '.'))
      .join('');
    return {
      address: raw.address,
      hex,
      ascii,
      bytes: raw.buffer.length,
    };
  }

  _killChild() {
    const child = this._child;
    if (!child) return Promise.resolve();
    if (child.exitCode !== null || child.signalCode !== null) {
      this._alive = false;
      return Promise.resolve();
    }
    return new Promise((resolve) => {
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        resolve();
      };
      child.once('close', finish);
      const timer = setTimeout(() => {
        try { child.kill('SIGKILL'); } catch (_) { /* ignore */ }
        finish();
      }, 1000);
      if (timer.unref) timer.unref();
      try { child.kill('SIGTERM'); } catch (_) { finish(); }
    });
  }

  async _disconnect(isDisconnect) {
    this._suppressGdbOutput = true;
    if (this._disconnected) return {};
    this._disconnected = true;
    this._inferiorExited = true;
    this._running = false;
    const child = this._child;
    if (child && this._alive) {
      try { await this._mi('-gdb-exit', 800); } catch (_) { /* gdb may close first */ }
    }
    await this._killChild();
    if (!isDisconnect && this._launched && !this._exitEmitted) this._emitExit(0);
    this._failAllPending(this._quietError('debug session ended'));
    this._child = null;
    this._alive = false;
    return {};
  }
}

module.exports = { AnlangDebugAdapter };
