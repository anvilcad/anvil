#!/usr/bin/env node
// Drive the UI the way an agent would: through the engine's ui.* methods.
// Usage: node dev/drive-ui.mjs [ws-url] '<method>' '<json params>' [...]
import WebSocket from 'ws';
const args = process.argv.slice(2);
const url = args[0]?.startsWith('ws') ? args.shift() : 'ws://127.0.0.1:7878';
const ws = new WebSocket(url);
let id = 0;
const call = (method, params) => new Promise((res, rej) => {
  const my = ++id;
  const h = (d) => { const m = JSON.parse(String(d)); if (m.id === my) { ws.off('message', h); m.error ? rej(new Error(`${method}: ${m.error.message}`)) : res(m.result); } };
  ws.on('message', h);
  ws.send(JSON.stringify({ jsonrpc: '2.0', id: my, method, params }));
});
ws.on('open', async () => {
  try {
    for (let i = 0; i + 1 < args.length; i += 2) console.log(args[i], JSON.stringify(await call(args[i], JSON.parse(args[i + 1]))).slice(0, 300));
  } catch (e) { console.error(String(e)); process.exitCode = 1; }
  ws.close();
});
ws.on('error', (e) => { console.error(`cannot reach ${url}: ${e.message}`); process.exit(1); });
