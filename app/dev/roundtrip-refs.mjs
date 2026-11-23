// Integration probe: pick every face, push/pull each planar ref by 5 mm, undo it.
// Destructive on the engine it points at; use a private engine instance.
import WebSocket from 'ws';
const ws = new WebSocket(process.argv[2]);
let id = 0; const pend = new Map();
ws.on('message', (d) => { const m = JSON.parse(String(d)); if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } });
const call = (method, params) => new Promise((r) => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ jsonrpc: '2.0', id: i, method, params })); });
ws.on('open', async () => {
  for (const part of ['body', 'nozzle']) {
    const t = (await call('geometry.tessellate', { part })).result;
    const n = Math.max(...t.face_ids) + 1;
    console.log(part, 'faces', n, 'tris', t.face_ids.length, 'errors', JSON.stringify(t.errors), 'regions', JSON.stringify(t.regions));
    for (let f = 0; f < n; f++) {
      const p = (await call('geometry.pick', { part, face_index: f })).result;
      let rt = '';
      if (p.frame) {
        const a = await call('feature.add', { part, feature: { op: 'extrude', on: p.ref, distance: '5 mm' } });
        rt = a.error ? `ADD ERR ${a.error.data?.kind}: ${a.error.message}` : `added ${a.result.id}`;
        if (!a.error) { const t2 = (await call('geometry.tessellate', { part })).result; rt += ` bbox_max_z ${(t2.bbox[1][2]*1000).toFixed(1)}mm`; await call('feature.delete', { part, id: a.result.id }); }
      }
      console.log(` ${f} ref=${p.ref} ${p.surface} area=${p.area} regions=${p.regions} frame=${p.frame ? JSON.stringify(p.frame.normal) : '-'} ${rt}`);
    }
  }
  const s = await call('feature.add', { part: 'body', feature: { op: 'sketch', plane: 'XZ', shapes: [{ type: 'rect', c: ['0 mm', '60 mm'], w: '10 mm', h: '20 mm' }] } });
  console.log('sketch XZ', JSON.stringify(s.result ?? s.error));
  ws.close();
});
