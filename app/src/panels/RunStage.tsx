import { createElement, useEffect, useLayoutEffect, useRef, useState } from 'react';
import '@wokwi/elements'; // registers the wokwi-* custom elements (MIT); this module loads with the Electronics workspace only
import { pinSide, routePoints, pathOf, type Side, type XY } from '../lib/route';
import { useCircuits, wiringOp, clickPin, select, simInput, wiringUndo, wiringRedo, type DPart, type DWire } from '../state/circuits';

type Pin = { name: string; x: number; y: number };
// anvil-heater is anvil-circuits' own part (MOSFET + heater, first-order thermal model), not a wokwi-element:
// drawn here as a box with its pins and a live temperature (sim.frame heaters)
const CUSTOM_PINS: Record<string, Pin[]> = { 'anvil-heater': [{ name: 'IN', x: 0, y: 20 }, { name: 'GND', x: 0, y: 44 }] };
const DRAG_PX = 4;

/** Stage 4: the wiring diagram (the one in-app editor, v1) and the running board. */
export function RunCanvas() {
  const wiring = useCircuits((s) => s.wiring);
  const running = useCircuits((s) => s.sim.state === 'running');
  const selection = useCircuits((s) => s.selection);
  const pending = useCircuits((s) => s.pending);
  const [pins, setPins] = useState<Record<string, Pin[]>>({});
  const [sizes, setSizes] = useState<Record<string, [number, number]>>({});
  const [drag, setDrag] = useState<{ id: string; dx: number; dy: number } | null>(null);

  // Delete / Backspace removes the selection; Ctrl+Z / Ctrl+Shift+Z go to the service's undo
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t?.tagName === 'INPUT' || t?.tagName === 'TEXTAREA') return;
      const sel = useCircuits.getState().selection;
      if ((e.key === 'Delete' || e.key === 'Backspace') && sel && !running) { e.preventDefault(); void wiringOp(sel.kind === 'wire' ? { op: 'wire.delete', id: sel.id } : { op: 'part.delete', id: sel.id }); select(null); }
      else if (e.key === 'Escape') { useCircuits.setState({ pending: null }); select(null); }
      else if (e.ctrlKey && e.key.toLowerCase() === 'z' && !running) { e.preventDefault(); void (e.shiftKey ? wiringRedo() : wiringUndo()); }
    };
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, [running]);

  if (!wiring) return <p className="empty">Reading the wiring…</p>;
  const posOf = (p: DPart) => (drag?.id === p.id ? { x: p.x + drag.dx, y: p.y + drag.dy } : { x: p.x, y: p.y });
  const pinAt = (end: string): { xy: XY; side: Side; key: string } | null => {
    const [pid, pin] = end.split(/:(.*)/s);
    const part = wiring.parts.find((p) => p.id === pid);
    const info = pins[pid]?.find((q) => q.name === pin);
    if (!part || !info) return null;
    const o = posOf(part);
    const [w, h] = sizes[pid] ?? [0, 0];
    const side: Side = w && h ? pinSide(info.x, info.y, w, h) : 'up';
    return { xy: [o.x + info.x, o.y + info.y], side, key: `${pid}/${side}` };
  };
  // a wire's lane: its place among the wires leaving the same side of the same part
  const laneCount: Record<string, number> = {};
  const routes = wiring.wires.map((wire) => {
    const a = pinAt(wire.from), b = pinAt(wire.to);
    if (!a || !b) return { wire, d: null };
    const lane = Math.max(laneCount[a.key] ?? 0, laneCount[b.key] ?? 0);
    laneCount[a.key] = (laneCount[a.key] ?? 0) + 1; laneCount[b.key] = (laneCount[b.key] ?? 0) + 1;
    return { wire, d: pathOf(routePoints(a.xy, a.side, b.xy, b.side, lane)) };
  });
  const w = Math.max(900, ...wiring.parts.map((p) => p.x + 320));
  const h = Math.max(560, ...wiring.parts.map((p) => p.y + 260));
  return (
    <div className={`run-canvas${running ? ' is-running' : ''}${pending ? ' is-wiring' : ''}`} onPointerDown={(e) => { if (e.target === e.currentTarget) select(null); }}>
      <div className="run-sheet" style={{ width: w, height: h }} onPointerDown={(e) => { if (e.target === e.currentTarget) select(null); }}>
        {wiring.parts.map((p) => (
          <PartBox key={p.id} part={p} pos={posOf(p)} running={running} selected={selection?.kind === 'diagram_part' && selection.id === p.id}
            pending={pending} onPins={(list, size) => { setPins((m) => (m[p.id] === list ? m : { ...m, [p.id]: list })); setSizes((m) => ({ ...m, [p.id]: size })); }}
            onDrag={(dx, dy) => setDrag({ id: p.id, dx, dy })}
            onDrop={(dx, dy) => { setDrag(null); if (dx || dy) void wiringOp({ op: 'part.move', id: p.id, x: Math.round(p.x + dx), y: Math.round(p.y + dy) }); }} />
        ))}
        <svg className="run-wires" width={w} height={h}>
          {routes.map(({ wire, d }) => <Wire key={wire.id} wire={wire} d={d} selected={selection?.kind === 'wire' && selection.id === wire.id} />)}
        </svg>
      </div>
    </div>
  );
}

function Wire({ wire, d, selected }: { wire: DWire; d: string | null; selected: boolean }) {
  // routed in lib/route.ts: out of each pin the way it faces, a stub clear of the part, one turn
  if (!d) return null;
  return (
    <g className={`wire${selected ? ' is-sel' : ''}`} onPointerDown={(e) => { e.stopPropagation(); select({ kind: 'wire', id: wire.id }); }}>
      <path d={d} className="wire-hit" />
      <path d={d} className="wire-line" style={{ stroke: wire.color ?? '#7aa2ff' }} />
      <title>{`${wire.from} → ${wire.to}`}</title>
    </g>
  );
}

function PartBox({ part, pos, running, selected, pending, onPins, onDrag, onDrop }: {
  part: DPart; pos: { x: number; y: number }; running: boolean; selected: boolean; pending: string | null;
  onPins: (p: Pin[], size: [number, number]) => void; onDrag: (dx: number, dy: number) => void; onDrop: (dx: number, dy: number) => void;
}) {
  const ref = useRef<HTMLElement | null>(null);
  const led = useCircuits((s) => s.leds[part.id]);
  const servo = useCircuits((s) => s.servos[part.id]);
  const [pinList, setPinList] = useState<Pin[]>([]);

  // pins come from the element itself, once it is defined and laid out
  useLayoutEffect(() => {
    let live = true;
    if (CUSTOM_PINS[part.type]) { setPinList(CUSTOM_PINS[part.type]); onPins(CUSTOM_PINS[part.type], [110, 64]); return; }
    void customElements.whenDefined(part.type).then(() => requestAnimationFrame(() => {
      const info = ((ref.current as any)?.pinInfo ?? []) as Pin[];
      const list = info.map((q) => ({ name: q.name, x: q.x, y: q.y }));
      const el = ref.current as HTMLElement | null;
      if (live) { setPinList(list); onPins(list, [el?.offsetWidth ?? 0, el?.offsetHeight ?? 0]); }
    }));
    return () => { live = false; };
  }, [part.type]);

  // static attributes, then live outputs, as element properties
  useEffect(() => { const el = ref.current as any; if (!el) return; for (const [k, v] of Object.entries(part.attrs ?? {})) el[k] = v; }, [part.attrs]);
  useEffect(() => { const el = ref.current as any; if (!el || led === undefined) return; el.value = led > 0; el.brightness = led; }, [led]);
  useEffect(() => { const el = ref.current as any; if (!el || servo === undefined) return; el.angle = servo; }, [servo]);
  // a paused board keeps its last state (as Wokwi does); Reset or a new run clears it, via the store
  useEffect(() => { const el = ref.current as any; if (el && led === undefined && part.type === 'wokwi-led') { el.value = false; el.brightness = 0; } }, [led]);

  // inputs while running: the elements fire their own events
  useEffect(() => {
    const el = ref.current; if (!el) return;
    const down = () => running && void simInput(part.id, 'pressed', true);
    const up = () => running && void simInput(part.id, 'pressed', false);
    const val = (e: Event) => { if (!running) return; const v = Number((e as CustomEvent).detail ?? (el as any).value); void simInput(part.id, 'value', Math.max(0, Math.min(1, v / ((el as any).max || 1023)))); };
    el.addEventListener('button-press', down); el.addEventListener('button-release', up); el.addEventListener('input', val);
    return () => { el.removeEventListener('button-press', down); el.removeEventListener('button-release', up); el.removeEventListener('input', val); };
  }, [running, part.id]);

  const begin = (e: React.PointerEvent) => {
    if (running || (e.target as HTMLElement).closest('.pin-dot')) return;
    e.stopPropagation();
    select({ kind: 'diagram_part', id: part.id });
    const x0 = e.clientX, y0 = e.clientY;
    let moved = false;
    const move = (ev: PointerEvent) => { const dx = ev.clientX - x0, dy = ev.clientY - y0; if (moved || Math.hypot(dx, dy) > DRAG_PX) { moved = true; onDrag(dx, dy); } };
    const up = (ev: PointerEvent) => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); onDrop(moved ? ev.clientX - x0 : 0, moved ? ev.clientY - y0 : 0); };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
  };

  return (
    <div className={`run-part${selected ? ' is-sel' : ''}`} style={{ left: pos.x, top: pos.y }} onPointerDown={begin} title={part.id}>
      {part.type === 'anvil-heater' ? <HeaterBox id={part.id} attrs={part.attrs} /> : createElement(part.type, { ref })}
      <span className="run-part-id">{part.id}</span>
      {!running && pinList.map((q) => {
        const end = `${part.id}:${q.name}`;
        return <button key={q.name} className={`pin-dot${pending === end ? ' is-pending' : ''}`} style={{ left: q.x, top: q.y }} title={end}
          onPointerDown={(e) => { e.stopPropagation(); void clickPin(end); }} />;
      })}
    </div>
  );
}

function HeaterBox({ id, attrs }: { id: string; attrs?: Record<string, unknown> }) {
  const h = useCircuits((s) => s.heaters[id]);
  const p = Number(attrs?.power_W);
  return (
    <div className={`heater-box${h?.on ? ' is-on' : ''}`} title={String(attrs?.note ?? 'Heater with a MOSFET switch')}>
      <span className="heater-zigzag" aria-hidden>/\/\/\</span>
      <span className="heater-name">Heater{Number.isFinite(p) ? `, ${p} W` : ''}</span>
      <span className="heater-t">{h ? `${h.T_C.toFixed(1)} °C` : '— °C'}{h?.on ? ' · on' : ''}</span>
    </div>
  );
}
