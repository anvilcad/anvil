#!/usr/bin/env node
// MOCK agent service for UI development: speaks the agent.ask / agent.progress /
// agent.done shapes of contract section 11, but has no model behind it. Its
// answer only reports what it was given (the question, the annotations it
// reads back from the engine, whether a snapshot is stored) and says that it
// is a mock. Port: --port (default 17877; the real service is 7879).
//   node dev/mock-agent/server.mjs [--port 17877] [--engine ws://127.0.0.1:17878]
import { WebSocketServer } from 'ws';

const arg = (k, d) => { const i = process.argv.indexOf(k); return i > 0 ? process.argv[i + 1] : d; };
const port = Number(arg('--port', 17877));
const engineUrl = arg('--engine', 'ws://127.0.0.1:17878');

function engineCall(method, params) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(engineUrl);
    // say who we are first, so the engine applies agent rules (locks, contract 23.2)
    ws.onopen = () => { ws.send(JSON.stringify({ jsonrpc: '2.0', id: 0, method: 'engine.hello', params: { client: 'agent' } })); ws.send(JSON.stringify({ jsonrpc: '2.0', id: 1, method, params })); };
    ws.onmessage = (m) => { const r = JSON.parse(m.data); if (r.id !== 1) return; ws.close(); r.error ? reject(new Error(r.error.message)) : resolve(r.result); };
    ws.onerror = () => reject(new Error(`engine not reachable at ${engineUrl}`));
  });
}

let runs = 0;
const wss = new WebSocketServer({ port, host: '127.0.0.1' });
wss.on('connection', (ws) => {
  const note = (method, params) => ws.send(JSON.stringify({ jsonrpc: '2.0', method, params }));
  ws.on('message', async (raw) => {
    const req = JSON.parse(String(raw));
    const reply = (result) => ws.send(JSON.stringify({ jsonrpc: '2.0', id: req.id, result }));
    if (req.method === 'agent.reject') return reply({ ok: true });
    if (req.method !== 'agent.ask') return ws.send(JSON.stringify({ jsonrpc: '2.0', id: req.id, error: { code: -32601, message: `mock agent has no ${req.method}` } }));
    const run_id = `mock-${++runs}`;
    reply({ run_id });
    const { question, snapshot } = req.params ?? {};
    const step = (event) => note('agent.progress', { run_id, event });
    await new Promise((r) => setTimeout(r, 300));
    step({ type: 'tool_call', tool: 'annotations_list', input: {} });
    let ann = null, err = null;
    try { ann = await engineCall('annotations.list', {}); } catch (e) { err = e.message; }
    if (snapshot) step({ type: 'tool_call', tool: 'view_snapshot', input: {} });
    // "set NAME to VALUE" makes the mock try one edit, to exercise lock refusals
    const want = /\bset\s+([A-Za-z_]\w*)\s+to\s+(.+?)\s*\??$/i.exec(question ?? '');
    let edit = null;
    if (want) {
      step({ type: 'tool_call', tool: 'param_set', input: { name: want[1], value: want[2] } });
      try { await engineCall('param.set', { name: want[1], value: want[2] }); edit = `set ${want[1]} to ${want[2]}`; step({ type: 'tool_result', tool: 'param_set', is_error: false, output: 'ok' }); }
      catch (e) { edit = `refused: ${e.message}`; step({ type: 'tool_result', tool: 'param_set', is_error: true, output: e.message }); }
    }
    await new Promise((r) => setTimeout(r, 400));
    const lines = [`**This is the mock agent service** (app/dev/mock-agent): no model ran, so there is no answer to "${question}". It reports what it received.`, ''];
    if (edit) lines.push(`- tried one edit: ${edit}`);
    if (err) lines.push(`- annotations.list failed: ${err}`);
    else {
      lines.push(`- ${ann.items.length} ${ann.items.length === 1 ? 'mark' : 'marks'} from annotations.list:`);
      ann.items.forEach((a, i) => lines.push(`  - ${i + 1}. ${a.kind}, ${a.points.length} ${a.points.length === 1 ? 'point' : 'points'}${a.faces?.length ? ` on ${a.faces.map((f) => `${f.part} ${f.ref}`).join(', ')}` : ', on no face'}${a.note ? `, note "${a.note}"` : ''}`));
      lines.push(`- snapshot requested: ${snapshot ? 'yes' : 'no'}; stored in the engine: ${ann.snapshot ? `PNG ${ann.snapshot.width}x${ann.snapshot.height}, ${Buffer.from(ann.snapshot.data_b64, 'base64').length} bytes` : 'none'}`);
    }
    note('agent.done', { run_id, final: { type: 'final', text: lines.join('\n'), is_error: false, proposals: [] } });
  });
});
console.log(`mock agent service (no model) on ws://127.0.0.1:${port}, engine ${engineUrl}`);
