import { useEffect, useMemo, useRef, useState } from 'react';
import { useLive, setInput, sendSerial, type LiveInput } from '../state/live';
import { useMotion } from '../state/motion';
import { useStore } from '../state/store';
import { loadBindings, saveBindings, bindingText, deadzone, axisToRange, isTypingTarget, type Binding } from '../lib/bindings';
import { fmtNum } from '../lib/format';

// Live control during Play (CONTRACT 55.4): a widget per input, each bindable to a key or a gamepad stick or button,
// and what the board is doing (serial, pins, servos, line trace, watched globals, the input timeline).

const projectKey = () => { const s = useStore.getState(); return s.projectPath ?? s.project?.name ?? ''; };

export function LiveControls() {
  const inputs = useLive((s) => s.inputs);
  const values = useLive((s) => s.values);
  const project = useStore((s) => s.projectPath ?? s.project?.name ?? '');
  const [bindings, setBindings] = useState<Record<string, Binding>>(() => loadBindings(projectKey()));
  const [listening, setListening] = useState<string | null>(null);
  useEffect(() => setBindings(loadBindings(project)), [project]);
  const bind = (key: string, b: Binding | null) => {
    const next = { ...bindings };
    if (b) { for (const [k, v] of Object.entries(next)) if (JSON.stringify(v) === JSON.stringify(b)) delete next[k]; next[key] = b; } else delete next[key];
    setBindings(next); saveBindings(project, next); setListening(null);
  };
  useBoundInputs(inputs, bindings, listening, bind);
  // a joystick part (x and y) gets one pad; its other controls (pressed) stay ordinary widgets
  const pads = useMemo(() => {
    const byPart: Record<string, LiveInput[]> = {};
    for (const i of inputs) if (i.part && (i.control === 'x' || i.control === 'y') && i.kind === 'range') (byPart[i.part] ??= []).push(i);
    return Object.fromEntries(Object.entries(byPart).filter(([, v]) => v.length === 2));
  }, [inputs]);
  if (!inputs.length) return <p className="muted live-none">This run has nothing to press: the study declares no controls and the board has no buttons, switches or knobs.</p>;
  return (
    <div className="live-controls">
      {Object.entries(pads).map(([part, xy]) => <JoystickPad key={part} part={part} x={xy.find((i) => i.control === 'x')!} y={xy.find((i) => i.control === 'y')!} values={values} />)}
      {inputs.filter((i) => !(i.part && pads[i.part] && (i.control === 'x' || i.control === 'y'))).map((i) => (
        <div key={i.key} className={`live-row${i.kind === 'range' ? ' is-range' : ''}`}>
          <span className="live-label" title={i.key}>{i.label}</span>
          <InputWidget i={i} value={values[i.key]} />
          <button className={`live-bind${listening === i.key ? ' is-listening' : ''}`} title={bindings[i.key] ? 'Click to rebind; right-click to clear' : 'Bind a key or a gamepad stick or button'}
            onClick={() => setListening(listening === i.key ? null : i.key)} onContextMenu={(e) => { e.preventDefault(); bind(i.key, null); }}>
            {listening === i.key ? 'press a key or move the pad…' : bindingText(bindings[i.key]) || 'bind'}
          </button>
        </div>
      ))}
    </div>
  );
}

function InputWidget({ i, value }: { i: LiveInput; value: number | boolean | undefined }) {
  if (i.kind === 'bool') {
    // switches stay where they are put; buttons are held
    if (/switch|toggle/i.test(i.type ?? '')) return <input type="checkbox" checked={!!value} aria-label={i.label} onChange={(e) => setInput(i.key, e.target.checked)} />;
    const up = () => { if (value) setInput(i.key, false); };
    return <button className={`live-hold${value ? ' is-down' : ''}`} aria-pressed={!!value} onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); setInput(i.key, true); }} onPointerUp={up} onPointerCancel={up}>{value ? 'pressed' : 'hold'}</button>;
  }
  const [lo, hi] = i.range ?? [0, 1];
  const v = typeof value === 'number' ? value : Number(i.def);
  return (
    <span className="live-slider">
      <input type="range" min={lo} max={hi} step={(hi - lo) / 200} value={v} aria-label={i.label} onChange={(e) => setInput(i.key, Number(e.target.value))} />
      <output>{fmtNum(v, 3)}{i.unit && i.unit !== '1' ? ` ${i.unit}` : ''}</output>
    </span>
  );
}

function JoystickPad({ part, x, y, values }: { part: string; x: LiveInput; y: LiveInput; values: Record<string, number | boolean> }) {
  const ref = useRef<HTMLDivElement>(null);
  const xv = Number(values[x.key] ?? 0), yv = Number(values[y.key] ?? 0);
  const [xr, yr] = [x.range ?? [-1, 1], y.range ?? [-1, 1]];
  const at = (e: React.PointerEvent) => {
    const r = ref.current!.getBoundingClientRect();
    const nx = Math.max(-1, Math.min(1, ((e.clientX - r.left) / r.width) * 2 - 1)), ny = Math.max(-1, Math.min(1, 1 - ((e.clientY - r.top) / r.height) * 2));
    setInput(x.key, axisToRange(nx, xr as [number, number])); setInput(y.key, axisToRange(ny, yr as [number, number]));
  };
  const centre = () => { setInput(x.key, axisToRange(0, xr as [number, number])); setInput(y.key, axisToRange(0, yr as [number, number])); };
  const px = ((xv - xr[0]) / (xr[1] - xr[0])) * 100, py = 100 - ((yv - yr[0]) / (yr[1] - yr[0])) * 100;
  return (
    <div className="live-row live-pad-row">
      <span className="live-label">{x.label.replace(/: x$/, '')}</span>
      <div ref={ref} className="live-pad" role="application" aria-label={`Joystick ${part}`}
        onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); at(e); }} onPointerMove={(e) => { if (e.buttons) at(e); }} onPointerUp={centre} onPointerCancel={centre}>
        <span className="live-pad-dot" style={{ left: `${px}%`, top: `${py}%` }} />
      </div>
      <output className="muted">x {fmtNum(xv, 2)}, y {fmtNum(yv, 2)}</output>
    </div>
  );
}

/** Keys and gamepads drive bound inputs; in listening mode the next key or pad movement becomes the binding. */
function useBoundInputs(inputs: LiveInput[], bindings: Record<string, Binding>, listening: string | null, bind: (key: string, b: Binding | null) => void) {
  const ref = useRef({ inputs, bindings, listening, bind });
  ref.current = { inputs, bindings, listening, bind };
  useEffect(() => {
    const keyed = (code: string) => Object.entries(ref.current.bindings).filter(([, b]) => b.type === 'key' && b.code === code).map(([k]) => ref.current.inputs.find((i) => i.key === k)).filter(Boolean) as LiveInput[];
    const down = (e: KeyboardEvent) => {
      const { listening: l } = ref.current;
      if (l) { e.preventDefault(); e.stopPropagation(); if (e.code === 'Escape') ref.current.bind(l, ref.current.bindings[l] ?? null); else ref.current.bind(l, { type: 'key', code: e.code }); return; }
      if (isTypingTarget(e.target) || e.repeat) return;
      const hit = keyed(e.code);
      if (!hit.length) return;
      e.preventDefault(); e.stopPropagation();
      // a held key: a button pressed, a slider at its top
      for (const i of hit) setInput(i.key, i.kind === 'bool' ? (/switch|toggle/i.test(i.type ?? '') ? !useLive.getState().values[i.key] : true) : (i.range ?? [0, 1])[1]);
    };
    const up = (e: KeyboardEvent) => {
      if (ref.current.listening || isTypingTarget(e.target)) return;
      for (const i of keyed(e.code)) { if (/switch|toggle/i.test(i.type ?? '')) continue; setInput(i.key, i.kind === 'bool' ? false : Number(i.def)); }
    };
    // capture phase: a bound key must not also trigger the app's own shortcuts
    window.addEventListener('keydown', down, true); window.addEventListener('keyup', up, true);
    return () => { window.removeEventListener('keydown', down, true); window.removeEventListener('keyup', up, true); };
  }, []);
  useEffect(() => {
    const hasPad = listening || Object.values(bindings).some((b) => b.type === 'pad');
    if (!hasPad || typeof navigator === 'undefined' || !navigator.getGamepads) return;
    let raf = 0; const last: Record<string, number | boolean> = {};
    const base: Record<string, number[]> = {};
    const poll = () => {
      const pads = navigator.getGamepads();
      const { listening: l, bindings: bs, inputs: ins } = ref.current;
      for (const p of pads) {
        if (!p) continue;
        base[p.index] ??= p.axes.map((a) => a);
        if (l) {
          const b = p.buttons.findIndex((x) => x.pressed);
          if (b >= 0) { ref.current.bind(l, { type: 'pad', pad: p.index, button: b }); break; }
          const a = p.axes.findIndex((x, k) => Math.abs(x - (base[p.index][k] ?? 0)) > 0.5);
          if (a >= 0) { ref.current.bind(l, { type: 'pad', pad: p.index, axis: a }); break; }
          continue;
        }
        for (const [key, b] of Object.entries(bs)) {
          if (b.type !== 'pad' || b.pad !== p.index) continue;
          const i = ins.find((x) => x.key === key); if (!i) continue;
          let v: number | boolean;
          if ('axis' in b) { const raw = deadzone(p.axes[b.axis] ?? 0) * (b.invert ? -1 : 1); v = i.kind === 'bool' ? raw > 0.5 : axisToRange(raw, i.range ?? [-1, 1]); }
          else { const pressed = !!p.buttons[b.button]?.pressed; v = i.kind === 'bool' ? pressed : pressed ? (i.range ?? [0, 1])[1] : Number(i.def); }
          if (typeof v === 'number' ? Math.abs(v - Number(last[key] ?? NaN)) > 1e-3 || last[key] === undefined : v !== last[key]) { last[key] = v; setInput(key, v); }
        }
      }
      raf = requestAnimationFrame(poll);
    };
    raf = requestAnimationFrame(poll);
    return () => cancelAnimationFrame(raf);
  }, [listening, bindings]);
}

export function LiveWatch() {
  const serial = useLive((s) => s.serial);
  const partial = useLive((s) => s.partial);
  const fw = useLive((s) => s.firmware);
  const timeline = useLive((s) => s.timeline);
  const slow = useLive((s) => s.slow);
  const run = useMotion((s) => s.run);
  const [text, setText] = useState('');
  const box = useRef<HTMLPreElement>(null);
  useEffect(() => { const b = box.current; if (b) b.scrollTop = b.scrollHeight; }, [serial.length, partial]);
  const outs = [
    ...Object.entries(fw.servos ?? {}).map(([k, v]) => `${k} ${fmtNum(v, 3)}°`),
    ...Object.entries(fw.leds ?? {}).map(([k, v]) => `${k} ${typeof v === 'number' ? `${Math.round(v * 100)} %` : String(v)}`),
    ...Object.entries(fw.pins ?? {}).map(([k, v]) => { const name = /^\d+$/.test(k) ? `D${k}` : k; const d = fw.duty?.[name] ?? fw.duty?.[k]; return d != null ? `${name} ${Math.round(d * 1000) / 10} % duty` : `${name} ${v ? 'high' : 'low'}`; }),
  ];
  const T = run?.duration ?? Math.max(run?.t ?? 0, 1e-3);
  // text sent before the sketch's Serial.begin() is lost (as on hardware): open the box on first output or after 1 s
  const serialReady = serial.length > 0 || !!partial || (run?.t ?? 0) > 1;
  return (
    <div className="live-watch">
      {slow && <p className="muted live-slow" title={slow.detail}>Running live at {slow.rate < 0.1 ? fmtNum(slow.rate, 2) : fmtNum(slow.rate, 2)}x real time: an input still lands at the next step, in simulated time.</p>}
      {outs.length > 0 && <p className="live-outs">{outs.map((o) => <span key={o} className="live-chip">{o}</span>)}</p>}
      {fw.vars && Object.keys(fw.vars).length > 0 && <p className="live-outs">{Object.entries(fw.vars).map(([k, v]) => <span key={k} className="live-chip mono">{k} = {String(v)}</span>)}</p>}
      {fw.lines && fw.lines.length > 0 && (
        <p className="live-lines muted" title="Source lines that ran in the last step">{fw.lines.slice().sort((a, b) => b.hits - a.hits).slice(0, 6).map((l) => `${l.line == null ? l.file : `${l.file}:${l.line}`} ×${l.hits}`).join('  ')}</p>
      )}
      <div className="live-serial">
        <pre ref={box} aria-label="Serial monitor">{serial.join('\n')}{partial ? `${serial.length ? '\n' : ''}${partial}` : ''}{!serial.length && !partial ? <span className="muted">Nothing printed yet</span> : null}</pre>
        <form onSubmit={(e) => { e.preventDefault(); if (text) { void sendSerial(text); setText(''); } }}>
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Send to the board's serial port" aria-label="Serial input" disabled={!run || run.state === 'done' || run.state === 'failed' || !serialReady}
            title={serialReady ? undefined : 'Waiting for the sketch to open its serial port: text sent before Serial.begin() is lost, as on the real board'} />
        </form>
      </div>
      {timeline.length > 0 && (
        <svg className="live-timeline" viewBox="0 0 100 10" preserveAspectRatio="none" role="img" aria-label={`${timeline.length} inputs`}>
          <line x1="0" y1="5" x2="100" y2="5" />
          {timeline.map((t, k) => <rect key={k} x={Math.min(99.5, (t.t_sim / T) * 100)} y={1} width={0.5} height={8}><title>{`${fmtNum(t.t_sim, 4)} s: ${t.part ? `${t.part} ${t.control}` : t.name ?? t.control ?? t.kind} = ${JSON.stringify(t.value ?? t.serial)}`}</title></rect>)}
          {run && <line className="live-cursor" x1={(run.t / T) * 100} x2={(run.t / T) * 100} y1="0" y2="10" />}
        </svg>
      )}
    </div>
  );
}
