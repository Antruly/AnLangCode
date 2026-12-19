'use strict';

// Smoke test for editors/vscode/dap.js driven by plain Node (no VS Code).
// Usage: node editors/vscode/test/dap_smoke.js

const assert = require('assert');
const path = require('path');
const fs = require('fs');
const { AnlangDebugAdapter } = require('../dap.js');

const ROOT = path.resolve(__dirname, '../../..');
const PROGRAM = path.join(ROOT, 'build/debug/debug_demo');
const SOURCE = path.join(ROOT, 'tests/cases/debug_demo.anl');

let nextSeq = 1;

function log(...a) {
  console.log(...a);
}

class FakeClient {
  constructor() {
    this.messages = [];
    this.pending = new Map();
    this.eventBacklog = [];
    this.eventWaiters = [];
    this.adapter = new AnlangDebugAdapter((msg) => this._onMessage(msg));
  }

  _onMessage(msg) {
    this.messages.push(msg);
    if (msg.type === 'response') {
      const p = this.pending.get(msg.request_seq);
      if (p) {
        this.pending.delete(msg.request_seq);
        clearTimeout(p.timer);
        p.resolve(msg);
      }
      return;
    }
    if (msg.type === 'event') {
      for (let i = 0; i < this.eventWaiters.length; i++) {
        const w = this.eventWaiters[i];
        if (w.event === msg.event && (!w.predicate || w.predicate(msg.body || {}))) {
          this.eventWaiters.splice(i, 1);
          clearTimeout(w.timer);
          w.resolve(msg.body || {});
          return;
        }
      }
      this.eventBacklog.push({ event: msg.event, body: msg.body || {}, consumed: false });
    }
  }

  sendRaw(command, args) {
    return new Promise((resolve, reject) => {
      const seq = nextSeq++;
      const timer = setTimeout(() => {
        this.pending.delete(seq);
        reject(new Error(`response timeout for ${command}`));
      }, 12000);
      if (timer.unref) timer.unref();
      this.pending.set(seq, { resolve, reject, timer });
      this.adapter.handleMessage({
        seq,
        type: 'request',
        command,
        arguments: args || {},
      });
    });
  }

  async request(command, args) {
    const resp = await this.sendRaw(command, args);
    if (!resp.success) {
      console.error(`RAW FAILED DAP RESPONSE for ${command}:`);
      console.error(JSON.stringify(resp, null, 2));
      throw new Error(`${command} failed: ${resp.message}`);
    }
    return resp;
  }

  waitEvent(event, predicate, timeoutMs = 10000) {
    for (const item of this.eventBacklog) {
      if (item.consumed || item.event !== event) continue;
      if (!predicate || predicate(item.body)) {
        item.consumed = true;
        return Promise.resolve(item.body);
      }
    }
    return new Promise((resolve, reject) => {
      const waiter = { event, predicate, resolve };
      waiter.timer = setTimeout(() => {
        const idx = this.eventWaiters.indexOf(waiter);
        if (idx >= 0) this.eventWaiters.splice(idx, 1);
        reject(new Error(`timeout waiting for event ${event}`));
      }, timeoutMs);
      if (waiter.timer.unref) waiter.timer.unref();
      this.eventWaiters.push(waiter);
    });
  }
}

async function main() {
  if (!fs.existsSync(PROGRAM)) {
    throw new Error(`missing ${PROGRAM}; build it first with --debug`);
  }
  const client = new FakeClient();
  try {
    // 1. initialize
    const init = await client.request('initialize', { adapterID: 'anlang', linesStartAt1: true, columnsStartAt1: true });
    const caps = init.body;
    for (const k of [
      'supportsConfigurationDoneRequest',
      'supportsFunctionBreakpoints',
      'supportsConditionalBreakpoints',
      'supportsReadMemoryRequest',
      'supportsEvaluateForHovers',
      'supportsTerminateRequest',
    ]) {
      assert.strictEqual(caps[k], true, `capability ${k} must be true`);
    }

    // 2. launch
    const launch = await client.request('launch', {
      program: PROGRAM,
      cwd: ROOT,
      sourcePath: SOURCE,
    });
    log('launch:', JSON.stringify(launch.body));

    // 3. setBreakpoints at source line 18
    const sb = await client.request('setBreakpoints', {
      source: { name: path.basename(SOURCE), path: SOURCE },
      breakpoints: [{ line: 18 }],
    });
    log('setBreakpoints:', JSON.stringify(sb.body));
    assert.strictEqual(sb.body.breakpoints.length, 1);
    assert.strictEqual(sb.body.breakpoints[0].verified, true);
    assert.strictEqual(sb.body.breakpoints[0].line, 18);
    const bpId = sb.body.breakpoints[0].id;

    // 4. configurationDone -> wait stopped
    await client.request('configurationDone', {});
    const stopped1 = await client.waitEvent('stopped');
    log('stopped#1:', JSON.stringify(stopped1));
    assert.strictEqual(stopped1.reason, 'breakpoint');
    assert.deepStrictEqual(stopped1.hitBreakpointIds, [bpId]);

    // 5. threads
    const threads = await client.request('threads', {});
    log('threads:', JSON.stringify(threads.body));
    assert.ok(threads.body.threads.length >= 1);
    const tid = threads.body.threads[0].id;

    // 6. stackTrace
    const st = await client.request('stackTrace', { threadId: tid });
    log('stackTrace:', JSON.stringify(st.body.stackFrames.slice(0, 2)));
    assert.ok(st.body.stackFrames.length >= 1);
    const top = st.body.stackFrames[0];
    assert.strictEqual(path.basename(top.source.path), 'debug_demo.anl');
    assert.strictEqual(top.line, 18);

    // 7. scopes + variables
    const scopes = await client.request('scopes', { frameId: top.id });
    log('scopes:', JSON.stringify(scopes.body));
    assert.strictEqual(scopes.body.scopes.length, 1);
    assert.strictEqual(scopes.body.scopes[0].name, 'Locals');
    const varsRef = scopes.body.scopes[0].variablesReference;
    assert.ok(varsRef > 0);

    const vars = await client.request('variables', { variablesReference: varsRef });
    log('variables:', JSON.stringify(vars.body));
    const varMap = new Map(vars.body.variables.map((v) => [v.name, v.value]));
    assert.strictEqual(varMap.get('i'), '0', `expected i=0, got ${JSON.stringify(vars.body)}`);
    assert.strictEqual(varMap.get('acc'), '0', `expected acc=0, got ${JSON.stringify(vars.body)}`);

    // 8. evaluate
    const evI = await client.request('evaluate', { expression: 'i', frameId: top.id });
    log('evaluate i:', JSON.stringify(evI.body));
    assert.strictEqual(evI.body.result, '0');
    assert.strictEqual(evI.body.variablesReference, 0);

    const evAddr = await client.request('evaluate', { expression: '&acc', frameId: top.id });
    log('evaluate &acc:', JSON.stringify(evAddr.body));
    const addrMatch = /0x[0-9a-fA-F]+/.exec(evAddr.body.result);
    assert.ok(addrMatch, `expected address in ${evAddr.body.result}`);
    const addr = addrMatch[0];

    // 9. readMemory (standard) + anlang/readMemory
    const rm = await client.request('readMemory', { memoryReference: addr, offset: 0, count: 4 });
    const rmBytes = Buffer.from(rm.body.data, 'base64');
    log('readMemory:', JSON.stringify(rm.body), 'decodedBytes=', rmBytes.length);
    assert.strictEqual(rmBytes.length, 4);
    assert.strictEqual(rm.body.unreadableBytes, 0);
    assert.ok(rm.body.address);

    const crm = await client.request('anlang/readMemory', { address: addr, length: 4 });
    log('anlang/readMemory:', JSON.stringify(crm.body));
    assert.strictEqual(crm.body.bytes, 4);
    assert.strictEqual(crm.body.ascii.length, 4);
    assert.strictEqual(crm.body.hex.split(' ').length, 4);
    assert.ok(/^([0-9a-f]{2} ){3}[0-9a-f]{2}$/.test(crm.body.hex), `bad hex: ${crm.body.hex}`);

    // 10. next -> stops at line 19
    await client.request('next', { threadId: tid });
    const stopped2 = await client.waitEvent('stopped');
    log('stopped#2 (next):', JSON.stringify(stopped2));
    assert.strictEqual(stopped2.reason, 'step');
    const st2 = await client.request('stackTrace', { threadId: tid });
    log('stackTrace after next top:', JSON.stringify(st2.body.stackFrames[0]));
    assert.strictEqual(st2.body.stackFrames[0].line, 19);

    // 11. continue -> stops again at line 18
    await client.request('continue', { threadId: tid });
    const stopped3 = await client.waitEvent('stopped');
    log('stopped#3 (continue):', JSON.stringify(stopped3));
    assert.strictEqual(stopped3.reason, 'breakpoint');
    const st3 = await client.request('stackTrace', { threadId: tid });
    log('stackTrace after continue top:', JSON.stringify(st3.body.stackFrames[0]));
    assert.strictEqual(st3.body.stackFrames[0].line, 18);

    // 12. continue until exit
    let exitStop = null;
    for (let iter = 0; iter < 250; iter++) {
      await client.request('continue', { threadId: tid });
      const s = await client.waitEvent('stopped');
      if (s.reason === 'exit') {
        exitStop = s;
        break;
      }
    }
    assert.ok(exitStop, 'program never exited');
    log('stopped#exit:', JSON.stringify(exitStop));
    const exited = await client.waitEvent('exited');
    const terminated = await client.waitEvent('terminated');
    log('exited:', JSON.stringify(exited), 'terminated:', JSON.stringify(terminated));
    assert.strictEqual(exited.exitCode, 0);

    // 13. disconnect
    const disc = await client.request('disconnect', {});
    log('disconnect:', JSON.stringify(disc.body));

    // Every response received must have been successful.
    const responses = client.messages.filter((m) => m.type === 'response');
    const failed = responses.filter((m) => !m.success);
    assert.strictEqual(failed.length, 0, `failed responses: ${JSON.stringify(failed)}`);
    log(`responses=${responses.length} all success`);
    log('dap smoke ok');
  } catch (err) {
    console.error('SMOKE TEST FAILED:', err && err.stack ? err.stack : err);
    if (err && err.failedResponse) console.error(JSON.stringify(err.failedResponse, null, 2));
    process.exitCode = 1;
  }
}

main();
