// Workshop profile and tool-gap advice (contract section 37, r50). Pure
// helpers: the engine owns the profile and validates every edit; the app
// sends one RFC 6902 operation per field change (workshop.patch).

export type MachineKind = 'printer_fdm' | 'printer_resin' | 'cnc_mill' | 'lathe' | 'laser' | 'welder' | 'soldering' | 'furnace' | 'hand';
export type SkillLevel = 'none' | 'basic' | 'competent' | 'expert';

export interface Machine { id: string; kind: MachineKind; name: string; envelope?: string[]; materials?: string[]; params?: Record<string, string | number> }
export interface StockItem { material_id: string; form: string; size: string; qty: number; unit: string }
export interface BoughtPart { name: string; spec: string; qty: number }
export interface Skill { skill: string; level: SkillLevel }
export interface SafetyRule { rule: string; text: string }
export interface Workshop { currency?: string; budget?: string; machines: Machine[]; stock: StockItem[]; parts: BoughtPart[]; skills: Skill[]; safety: SafetyRule[] }

export interface PatchOp { op: 'add' | 'remove' | 'replace'; path: string; value?: unknown }

export const SKILL_LEVELS: SkillLevel[] = ['none', 'basic', 'competent', 'expert'];

/** Kinds in the order a hobbyist meets them, with the parameters the engine knows how to check.
 *  Only the printer's are named by the contract; the others start empty and take any key. */
export const KINDS: { kind: MachineKind; label: string; envelope: boolean; mats?: string; params: { key: string; label: string; example: string }[] }[] = [
  { kind: 'printer_fdm', label: '3D printer (filament)', mats: 'PLA, PETG', envelope: true, params: [
    { key: 'nozzle_d', label: 'Nozzle', example: '0.4 mm' },
    { key: 'min_wall', label: 'Thinnest wall', example: '0.8 mm' },
    { key: 'max_overhang_deg', label: 'Steepest overhang, degrees', example: '45' }] },
  { kind: 'printer_resin', label: '3D printer (resin)', mats: 'standard resin, tough resin', envelope: true, params: [{ key: 'min_wall', label: 'Thinnest wall', example: '0.5 mm' }] },
  { kind: 'laser', label: 'Laser cutter', mats: 'plywood 3 mm, acrylic 5 mm', envelope: true, params: [] },
  { kind: 'cnc_mill', label: 'CNC mill', mats: 'aluminium, wood, plastics', envelope: true, params: [] },
  { kind: 'lathe', label: 'Lathe', mats: 'steel, brass, aluminium', envelope: true, params: [] },
  { kind: 'soldering', label: 'Soldering', envelope: false, params: [] },
  { kind: 'welder', label: 'Welder', mats: 'mild steel', envelope: false, params: [] },
  { kind: 'furnace', label: 'Furnace or kiln', mats: 'aluminium, bronze', envelope: true, params: [] },
  { kind: 'hand', label: 'Hand tools', envelope: false, params: [] },
];
export const kindInfo = (k: string) => KINDS.find((x) => x.kind === k) ?? { kind: k as MachineKind, label: k, envelope: true, params: [] };

/** RFC 6901 pointer escaping: "~" -> "~0", "/" -> "~1". */
export function pointer(...parts: (string | number)[]): string {
  return parts.map((p) => `/${String(p).replace(/~/g, '~0').replace(/\//g, '~1')}`).join('');
}

/** A new machine of a kind, with an id that does not clash and the kind's parameters pre-filled as examples. */
export function newMachine(kind: MachineKind, taken: string[]): Machine {
  const info = kindInfo(kind);
  const base = kind.replace(/_.*/, '');
  let id = base, n = 1;
  while (taken.includes(id)) id = `${base}${++n}`;
  const m: Machine = { id, kind, name: info.label };
  if (info.envelope) m.envelope = ['200 mm', '200 mm', '200 mm'];
  if (info.params.length) m.params = Object.fromEntries(info.params.map((p) => [p.key, /^\d+$/.test(p.example) ? Number(p.example) : p.example]));
  return m;
}

export const emptyWorkshop = (): Workshop => ({ machines: [], stock: [], parts: [], skills: [], safety: [] });

/** One line for the model panel: what the agent will design for. */
export function workshopSummary(w: Workshop | null): string {
  if (!w) return 'Not set up: the agent assumes nothing about your tools.';
  const bits: string[] = [];
  const m = w.machines.length;
  if (m) bits.push(m <= 2 ? w.machines.map((x) => x.name).join(', ') : `${m} machines`);
  if (w.stock.length) bits.push(`${w.stock.length} stock ${w.stock.length === 1 ? 'item' : 'items'}`);
  if (w.budget) bits.push(`budget ${w.budget}`);
  if (w.safety.length) bits.push(`${w.safety.length} safety ${w.safety.length === 1 ? 'rule' : 'rules'}`);
  return bits.length ? bits.join(', ') : 'Empty: add the machines and stock you have.';
}

// ---- tool-gap advisor (agent.advise) ----

export type Route = 'buy' | 'borrow_or_service' | 'build';
export interface Cost { low: number; high: number; currency: string; as_of?: string; note?: string; sources?: string[]; estimate?: boolean }
export interface AdviceOption { route: Route; what: string; cost?: Cost | 'estimate' | null; lead_time?: string; skills_needed?: string[]; safety_level?: 'low' | 'medium' | 'high' }
export interface Hazard { hazard: string; mitigation: string; source?: string }
export interface Advice { options: AdviceOption[]; recommendation?: string; why?: string; safety: Hazard[] }
export interface Gap { need: string; why: string; severity: string }

export const ROUTE_LABEL: Record<string, string> = { buy: 'Buy', borrow_or_service: 'Borrow it or pay a service', build: 'Build it' };

/** "120–250 EUR, as of 2026-11-24, from 2 sources" or "about 120–250 EUR (an estimate, no source)".
 *  The agent layer marks unsourced costs as estimates (section 37); the app says so in words, never shows a bare number. */
export function costText(c: AdviceOption['cost']): string {
  if (!c || c === 'estimate') return 'cost not known';
  const n = (x: number) => (Number.isFinite(x) ? Math.round(x).toLocaleString('en-US') : '?');
  const range = c.low === c.high ? `${n(c.low)} ${c.currency}` : `${n(c.low)}–${n(c.high)} ${c.currency}`;
  const src = c.sources?.length ?? 0;
  if (c.estimate || !src) return `about ${range} (an estimate, no source)`;
  return `${range}${c.as_of ? `, as of ${c.as_of}` : ''}, from ${src} ${src === 1 ? 'source' : 'sources'}`;
}

/** Hazards that the contract says must carry a safety block; if an option at that level has none, the app says so. */
export function missingSafety(a: Advice): boolean {
  return a.options.some((o) => o.safety_level === 'high') && a.safety.length === 0;
}

export const SEVERITY_ORDER: Record<string, number> = { blocker: 0, high: 0, hard: 0, medium: 1, warn: 1, low: 2, soft: 2, info: 3 };
export function sortGaps(g: Gap[]): Gap[] { return [...g].sort((a, b) => (SEVERITY_ORDER[a.severity] ?? 1) - (SEVERITY_ORDER[b.severity] ?? 1)); }
