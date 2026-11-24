// The one function the Ask box talks through: JSON-RPC to the agent service
// (`anvil serve`, contract section 11, default ws://127.0.0.1:7879). The
// socket is opened on first use and reused; if the service is not running the
// box says so instead of pretending.
import { EngineClient } from '../rpc/client';
import type { Gap, Advice } from '../lib/workshop';
import { whereNow } from './where';
import { modeNow } from '../lib/words';
/** r58: the same numbers and checks, worded for this reader */
const audience = () => (modeNow() === 'plain' ? 'plain' : 'engineer');

export type Proposal =
  | { id: string; title: string; why?: string; kind: 'calls'; calls: { method: string; params: unknown }[]; sources?: string[] }
  | { id: string; title: string; why?: string; kind: 'study_patch'; study: string; patch: import('../lib/jsonpatch').PatchOp[]; sources?: string[] }
  | { id: string; title: string; why?: string; kind: 'research'; question: string }
  /** r50: hand a workshop gap to the tool-gap advisor (agent.advise) */
  | { id: string; title: string; why?: string; kind: 'advise'; need: string }
  /** anvil-circuits AGENT_TOOLS section 3: calls run in order against circuitsd (fw.write, fw.build, wiring.*, link.push) */
  | { id: string; title: string; why?: string; kind: 'circuits_calls'; calls: { method: string; params: unknown }[] };

/** r58 / anvil-ba: what to buy, what to cut, in what order */
export interface MakeList { buy?: { item: string; spec?: string; qty?: number | string; why?: string; stock_standard?: boolean; source?: string }[]; cut?: { part: string; from?: string; length?: string; qty?: number | string }[]; steps?: string[]; notes?: string[] }

/** agent.sweep final (contract section 11, r22). */
export interface SweepSummary { output: string; unit: string; baseline: number; min: number; max: number; swing_by_param: Record<string, number>; dominant?: string; text: string }
export interface SweepFinal { type: 'sweep'; study: string; params: { name: string; baseline: unknown; values: unknown[] }[]; points: SweepPoint[]; summary: SweepSummary[] }
export interface SweepPoint { k: number; param: string | null; value: unknown; status: string; failed_checks?: string[]; outputs: Record<string, { value: number; unit: string }> }

export interface Waiting { label?: string; step_s?: number; elapsed_s?: number; typical?: { median_s?: number; p90_s?: number; source?: string } }
/** "Solving X: 40 s (typical answer 38 s, 90% within 221 s)" */
export function waitingText(w: Waiting): string {
  const sec = (x: number) => (x < 120 ? `${Math.round(x)} s` : `${Math.floor(x / 60)} min ${Math.round(x % 60)} s`);
  const head = w.label ? `${w.label}: ${sec(w.step_s ?? w.elapsed_s ?? 0)}` : `${sec(w.elapsed_s ?? 0)}`;
  const t = w.typical;
  const typ = t?.median_s !== undefined ? ` (typical answer ${sec(t.median_s)}${t.p90_s !== undefined ? `, 90% within ${sec(t.p90_s)}` : ''})` : '';
  return `${head}${typ}${w.label && w.elapsed_s !== undefined && w.step_s !== undefined && w.elapsed_s > w.step_s + 1 ? `, ${sec(w.elapsed_s)} in all` : ''}`;
}

export type AskEvent =
  | { kind: 'started'; runId: string }
  | { kind: 'sweep_point'; point: SweepPoint }
  /** anvil-ba 05392a9: during silence, every 5 s: the step, its time, the total, and a measured typical duration */
  | { kind: 'waiting'; w: Waiting }
  | { kind: 'sweep_start'; k: number; n: number; param: string; value: unknown; elapsed_s: number; eta_s?: number | null }
  | { kind: 'text'; text: string }
  | { kind: 'step'; text: string }      // tool calls and results, one line each
  | { kind: 'error'; text: string }
  | { kind: 'done'; text: string; ok: boolean; proposals?: Proposal[]; research?: { rows?: unknown[]; not_found?: unknown[] }; sweep?: SweepFinal; gaps?: Gap[]; advice?: Advice; plain?: string; make?: MakeList; namedRegions?: { name: string; part: string; select?: string }[]; unmatched?: unknown[] }
  | { kind: 'unavailable'; text: string };

let client: EngineClient | null = null;
let agentUrl = 'ws://127.0.0.1:7879';
export function setAgentUrl(url: string) { agentUrl = url; }

async function open(): Promise<EngineClient | null> {
  if (!client) { client = new EngineClient(agentUrl); client.connect(); }
  if (client.status === 'open') return client;
  await new Promise<void>((r) => { const t = setTimeout(r, 1500); const off = client!.onStatus((s) => { if (s === 'open') { clearTimeout(t); off(); r(); } }); });
  return (client.status as string) === 'open' ? client : null;
}

const short = (x: unknown, n = 160) => { const s = typeof x === 'string' ? x : JSON.stringify(x); return s && s.length > n ? `${s.slice(0, n)}…` : s ?? ''; };

/** Calls on the agent service itself (agent.reject, agent.runs). */
export async function agentCall<T = any>(method: string, params: unknown): Promise<T> {
  const c = await open();
  if (!c) throw new Error(`The agent service is not running (${agentUrl}).`);
  return c.call<T>(method, params);
}

/** `snapshot: true` asks the agent to look at the marked-up viewport the UI just stored with annotations.set (contract 23.3). */
export function ask(question: string, onEvent: (e: AskEvent) => void, opts: { snapshot?: boolean } = {}) { return run('agent.ask', question, onEvent, { question, ...(opts.snapshot ? { snapshot: true } : {}), where: whereNow(), audience: audience() }); }
export function research(question: string, onEvent: (e: AskEvent) => void) { return run('agent.research', question, onEvent); }
/** Tool-gap advisor (section 37): options to buy, borrow or build what the workshop lacks. */
export function advise(need: string, onEvent: (e: AskEvent) => void, context?: string) { return run('agent.advise', need, onEvent, { need, ...(context ? { context } : {}), where: whereNow(), audience: audience() }); }
/** anvil-ba 55d3085: two plain sentences about a finished result; numbers come from the result, screened */
export function explain(study: string, onEvent: (e: AskEvent) => void) { return run('agent.explain', study, onEvent, { study, audience: audience() }); }
export function sweep(study: string, params: string[], onEvent: (e: AskEvent) => void, outputs?: string[]) { return run('agent.sweep', study, onEvent, { study, params, ...(outputs ? { outputs } : {}) }); }

async function run(method: 'agent.ask' | 'agent.research' | 'agent.sweep' | 'agent.advise' | 'agent.explain', question: string, onEvent: (e: AskEvent) => void, body?: Record<string, unknown>): Promise<{ cancel: () => void }> {
  const c = await open();
  if (!c) { onEvent({ kind: 'unavailable', text: `The agent service is not running (${agentUrl}). Start it with: anvil serve` }); return { cancel: () => {} }; }
  let runId: string | null = null;
  const early: any[] = [];
  const handle = (method: string, p: any) => {
    if (method === 'agent.progress') {
      const ev = p.event ?? {};
      if (ev.type === 'text') onEvent({ kind: 'text', text: ev.text });
      // anvil-ba 55d3085: tool calls carry a readable label; the raw tool and input are the fallback
      else if (ev.type === 'tool_call') onEvent({ kind: 'step', text: ev.label ? `→ ${ev.label}` : `→ ${ev.tool} ${short(ev.input, 120)}` });
      else if (ev.type === 'tool_result' && ev.is_error) onEvent({ kind: 'step', text: `✗ ${ev.tool}: ${short(ev.output)}` });
      else if (ev.type === 'error') onEvent({ kind: 'error', text: ev.message ?? 'error' });
      else if (ev.type === 'sweep_point') onEvent({ kind: 'sweep_point', point: ev as SweepPoint });
      else if (ev.type === 'waiting') onEvent({ kind: 'waiting', w: ev as Waiting });
      else if (ev.type === 'sweep_start') onEvent({ kind: 'sweep_start', k: ev.k, n: ev.n, param: ev.param, value: ev.value, elapsed_s: ev.elapsed_s, eta_s: ev.eta_s });
      else if (ev.type === 'source_audit' && ev.unverified?.length) onEvent({ kind: 'step', text: `unverified sources: ${short(ev.unverified)}` });
    } else if (method === 'agent.done') {
      const f = p.final ?? {};
      onEvent(f.type === 'final'
        ? { kind: 'done', text: f.text ?? '', ok: !f.is_error, proposals: Array.isArray(f.proposals) ? f.proposals : [], research: f.research,
            gaps: Array.isArray(f.gaps) ? f.gaps : undefined,
            advice: Array.isArray(f.options) ? { options: f.options, recommendation: f.recommendation, why: f.why, safety: Array.isArray(f.safety) ? f.safety : [] } : undefined,
            plain: typeof f.plain === 'string' ? f.plain : undefined, make: f.make && typeof f.make === 'object' ? f.make : undefined,
            namedRegions: Array.isArray(f.named_regions) ? f.named_regions : undefined, unmatched: Array.isArray(f.unmatched_numbers) ? f.unmatched_numbers : undefined }
        : f.type === 'sweep'
          ? { kind: 'done', text: '', ok: true, sweep: f as SweepFinal }
          : { kind: 'done', text: f.message ?? 'agent run failed', ok: false });
      offP(); offD();
    }
  };
  const route = (method: string) => (p: any) => { if (runId === null) early.push([method, p]); else if (p.run_id === runId) handle(method, p); };
  const offP = c.on('agent.progress', route('agent.progress'));
  const offD = c.on('agent.done', route('agent.done'));
  try {
    const r = await c.call<{ run_id: string }>(method, body ?? { question });
    runId = r.run_id;
    onEvent({ kind: 'started', runId });
    for (const [m, p] of early) if (p.run_id === runId) handle(m, p);
  } catch (e) {
    offP(); offD();
    onEvent({ kind: 'done', text: `${method} failed: ${(e as Error).message}`, ok: false });
  }
  return { cancel: () => { if (runId) void c.call('agent.cancel', { run_id: runId }).catch(() => {}); } };
}
