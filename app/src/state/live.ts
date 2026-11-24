import { create } from 'zustand';
import { mrpc, useMotion } from './motion';
import { toast } from './store';

// Live control during Play (CONTRACT 55). An interactive run declares what the user can drive: board inputs (parts on
// the emulated board, from circuits sim.inputs) and study controls (values the study reads as control("name")). The
// app sends what changed at most once per frame, as one batch, so a joystick's x and y land at the same step (55.2).
export interface InputControl { control: string; kind: 'bool' | 'range'; range?: [number, number]; unit?: string; note?: string }
export interface BoardInput { part: string; type: string; label?: string; board_pins?: string[]; controls: InputControl[] }
export interface StudyControl { name: string; unit: string; range?: [number, number]; default?: number; label?: string }
export interface AppliedInput { t_sim: number; step?: number; kind: string; part?: string; control?: string; name?: string; value?: unknown; serial?: string }
export interface Firmware {
  serial?: string; pins?: Record<string, number>;
  /** PWM duty per pin over the last exchange (fbdb901): a servo pin's level reads low at the sample instant */
  duty?: Record<string, number>; leds?: Record<string, unknown>; servos?: Record<string, number>;
  lines?: { file: string; line: number; hits: number }[]; vars?: Record<string, unknown>;
}

/** One thing the user can drive, flattened: `board:<part>.<control>` or `study:<name>`. */
export interface LiveInput { key: string; label: string; kind: 'bool' | 'range'; range?: [number, number]; unit?: string; def: number | boolean; part?: string; control: string; type?: string }

export const SERIAL_LINES = 2000;

interface LiveState {
  /** the Live checkbox: the next Play is interactive */
  wanted: boolean;
  /** the current run is interactive */
  on: boolean;
  inputs: LiveInput[];
  values: Record<string, number | boolean>;
  serial: string[];
  /** text after the last newline, still being written */
  partial: string;
  firmware: Firmware;
  timeline: AppliedInput[];
  /** 55.2: an interactive run that cannot keep up runs live but slowed */
  slow: { rate: number; detail?: string } | null;
}
export const useLive = create<LiveState>(() => ({ wanted: false, on: false, inputs: [], values: {}, serial: [], partial: '', firmware: {}, timeline: [], slow: null }));

const pretty = (s: string) => s.replace(/^wokwi-/, '').replace(/[-_]/g, ' ');
export function flattenInputs(board: BoardInput[] = [], controls: StudyControl[] = []): LiveInput[] {
  const out: LiveInput[] = [];
  for (const b of board) for (const c of b.controls) {
    out.push({ key: `board:${b.part}.${c.control}`, label: `${b.label ?? `${pretty(b.type)} ${b.part}`}${b.controls.length > 1 ? `: ${c.control}` : ''}`,
      kind: c.kind, range: c.range, unit: c.unit, def: c.kind === 'bool' ? false : (c.range ? (c.range[0] + c.range[1]) / 2 : 0), part: b.part, control: c.control, type: b.type });
  }
  for (const c of controls) {
    out.push({ key: `study:${c.name}`, label: c.label ?? c.name, kind: 'range', range: c.range, unit: c.unit, def: c.default ?? (c.range ? c.range[0] : 0), control: c.name });
  }
  return out;
}

/** Serial text arrives in pieces: complete lines go to the log (at most `max`), the rest waits for its newline. */
export function appendSerial(lines: string[], partial: string, text: string, max = SERIAL_LINES): { lines: string[]; partial: string } {
  if (!text) return { lines, partial };
  const parts = (partial + text).replace(/\r/g, '').split('\n');
  const rest = parts.pop() ?? '';
  const next = parts.length ? [...lines, ...parts] : lines;
  return { lines: next.length > max ? next.slice(next.length - max) : next, partial: rest };
}

/** The run.input batch for what changed since the last send (55.2 inputs: [...]). */
export function batchOf(pending: Record<string, number | boolean>, inputs: LiveInput[]): Record<string, unknown>[] {
  const out: Record<string, unknown>[] = [];
  for (const [key, value] of Object.entries(pending)) {
    const i = inputs.find((x) => x.key === key);
    if (!i) continue;
    out.push(i.part ? { part: i.part, control: i.control, value } : { control: i.control, value });
  }
  return out;
}

/** A new run: what it declares it can be driven by. */
export function beginLive(reply: { board_inputs?: BoardInput[]; controls?: StudyControl[] } | null, interactive: boolean) {
  const inputs = interactive ? flattenInputs(reply?.board_inputs, reply?.controls) : [];
  queue = [];
  useLive.setState({ on: interactive, inputs, values: Object.fromEntries(inputs.map((i) => [i.key, i.def])), serial: [], partial: '', firmware: {}, timeline: [], slow: null });
}

/** Every frame of the current run: firmware outputs and the inputs that took effect (at t_apply). */
export function liveFrame(f: { firmware?: Firmware; inputs_applied?: AppliedInput[]; playback?: boolean }) {
  if (!f.firmware && !f.inputs_applied?.length) return;
  useLive.setState((s) => {
    const ser = appendSerial(s.serial, s.partial, f.firmware?.serial ?? '');
    const fw = f.firmware ? { ...s.firmware, ...f.firmware, serial: undefined } : s.firmware;
    // a playback replays the recorded frames: their inputs are already on the timeline
    const tl = !f.playback && f.inputs_applied?.length ? [...s.timeline, ...f.inputs_applied].slice(-5000) : s.timeline;
    return { serial: ser.lines, partial: ser.partial, firmware: fw, timeline: tl };
  });
}
export function liveSlow(rate: number | null, detail?: string) { useLive.setState({ slow: rate == null ? null : { rate, detail } }); }

// ---- sending: the latest value per input, at most one batch per frame ----
// Batches queue in order. A boolean that flips back before its batch goes (a tap shorter than a frame) starts a new
// batch instead of overwriting: latest-only would send just the release and the board would never see the press.
let queue: Record<string, number | boolean>[] = [];
let timer: ReturnType<typeof setTimeout> | null = null;
let inFlight = false;
const FRAME_MS = 16;

/** Pure: where a new value goes in the queue of unsent batches. */
export function enqueue(q: Record<string, number | boolean>[], key: string, value: number | boolean): Record<string, number | boolean>[] {
  const last = q[q.length - 1];
  if (!last) return [{ [key]: value }];
  if (typeof value === 'boolean' && key in last && last[key] !== value) return [...q, { [key]: value }];
  return [...q.slice(0, -1), { ...last, [key]: value }];
}

export function setInput(key: string, value: number | boolean) {
  useLive.setState((s) => ({ values: { ...s.values, [key]: value } }));
  queue = enqueue(queue, key, value);
  if (!timer && !inFlight) timer = setTimeout(flush, FRAME_MS);
}
async function flush() {
  timer = null;
  const run = useMotion.getState().run;
  if (!run || (run.state !== 'running' && run.state !== 'paused') || !useLive.getState().on) { queue = []; return; }
  const next = queue.shift();
  if (!next) return;
  const inputs = batchOf(next, useLive.getState().inputs);
  if (inputs.length) {
    inFlight = true;
    try {
      const r = await mrpc<{ queued?: boolean; clamped?: unknown[] }>('run.input', { run_id: run.id, inputs });
      if (r?.clamped?.length) toast(`Clamped to its range: ${(r.clamped as any[]).map((c) => (typeof c === 'string' ? c : c?.control ?? c?.name ?? JSON.stringify(c))).join(', ')}`, 'info');
    } catch (e) { toast(`Input not sent: ${(e as Error).message}`, 'error'); }
    inFlight = false;
  }
  if (queue.length) timer = setTimeout(flush, FRAME_MS);
}

/** Text into the board's serial port at the next exchange. */
export async function sendSerial(text: string) {
  const run = useMotion.getState().run;
  if (!run) return;
  try { await mrpc('run.input', { run_id: run.id, serial: text.endsWith('\n') ? text : `${text}\n` }); }
  catch (e) { toast(`Serial not sent: ${(e as Error).message}`, 'error'); }
}
