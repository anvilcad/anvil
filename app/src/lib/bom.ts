// Export and bill-of-materials facts (contract section 38, r51). Pure helpers.

export type ExportFormat = 'stl' | 'step' | '3mf';
export type ExportTarget = 'all' | { part: string } | { parts: string[] };
export interface ExportFile { path: string; parts: string[]; format: ExportFormat; bytes: number; triangles?: number; tolerance?: string }

export const FORMATS: { f: ExportFormat; label: string; for: string }[] = [
  { f: 'stl', label: 'STL', for: 'Any slicer. A triangle mesh: no units inside the file (it is in mm), no names or colours.' },
  { f: '3mf', label: '3MF', for: 'Modern slicers. A mesh with units, one object per part, material and colour kept.' },
  { f: 'step', label: 'STEP', for: 'CAD and CNC. Exact surfaces, not triangles; parts named.' },
];

export interface BomFeature { id: string; op: string; capability: string; params?: Record<string, unknown> }
export interface BomPart {
  id: string; name?: string; colour?: string; color?: string | null; material?: { id: string; name?: string } | null;
  volume?: number; mass?: number | null; mass_reason?: string; area?: number;
  aabb?: unknown; obb?: unknown;
  /** the engine's reason a part has no BOM facts, e.g. "no geometry" (a part with no features yet) */
  error?: string;
  // the engine's names as built (a1cfac4/76c6516); the short ones above are the mock's first guess, kept as fallbacks
  volume_m3?: number; mass_kg?: number | null; mass_note?: string | null; surface_area_m2?: number;
  bbox_mm?: number[]; oriented_bbox_mm?: number[]; min_wall_estimate_mm?: number | null; min_wall_sampling_mm?: number;
  features?: BomFeature[];
  min_wall_estimate?: { value?: number | string; unit?: string; spacing?: number | string } | number | string | null;
}
export interface Purchased { name: string; spec: string; qty: number; url?: string }
export interface Bom { parts: BomPart[]; purchased: Purchased[] }

/** Words for the capability tags, in the user's terms ("what it takes to make"). */
export const CAPABILITY: Record<string, string> = {
  milling_2_5d: 'milling (2.5D)', turning: 'turning', drilling: 'drilling', edge_radius: 'edge rounds',
  edge_chamfer: 'chamfers', thin_wall: 'thin walls', multi_axis_or_printing: '5-axis or 3D printing',
  pocket: 'pockets', printing_or_casting: '3D printing or casting',
};
export function processes(p: BomPart): string[] {
  return [...new Set((p.features ?? []).map((f) => CAPABILITY[f.capability] ?? f.capability))];
}

/** Box sizes come as [x,y,z] in mm, or {size:[..]}, or {min,max}; sorted largest first, like stock is sold. */
export function boxDims(b: unknown): number[] | null {
  const o = b as any;
  let d: unknown = Array.isArray(o) ? o : o?.size ?? o?.dims ?? o?.extent ?? null;
  if (!d && o?.min && o?.max) d = (o.max as number[]).map((x: number, i: number) => x - o.min[i]);
  if (!Array.isArray(d) || d.length !== 3) return null;
  const n = d.map((x) => (typeof x === 'string' ? parseFloat(x) : Number(x)));
  return n.every(Number.isFinite) ? [...n].sort((a, b) => b - a) : null;
}
const mm = (x: number) => (x >= 100 ? x.toFixed(0) : x >= 10 ? x.toFixed(1) : x.toFixed(2)).replace(/\.0+$/, '');
export function boxText(b: unknown): string { const d = boxDims(b); return d ? `${d.map(mm).join(' × ')} mm` : '—'; }

export function massText(p: BomPart): string {
  const m = p.mass_kg ?? p.mass;
  const why = p.mass_note ?? p.mass_reason;
  if (m === null || m === undefined) return why ? `unknown (${why})` : 'unknown';
  return m >= 1 ? `${m.toPrecision(3)} kg` : `${(m * 1000).toPrecision(3)} g`;
}
/** The stock box: the oriented one when the engine gives it, else the axis-aligned one. */
export const stockBox = (p: BomPart): unknown => p.oriented_bbox_mm ?? p.obb ?? p.bbox_mm ?? p.aabb;
/** Thinnest wall with its sampling spacing, in mm (the engine's min_wall_estimate_mm), else the older shapes. */
export function partWallText(p: BomPart): string {
  if (typeof p.min_wall_estimate_mm === 'number') return `≈ ${mmText(p.min_wall_estimate_mm)} mm${p.min_wall_sampling_mm ? ` (sampled every ${mmText(p.min_wall_sampling_mm)} mm)` : ''}`;
  return wallText(p.min_wall_estimate);
}
const mmText = (x: number) => (x >= 100 ? x.toFixed(0) : x >= 10 ? x.toFixed(1) : x.toFixed(2)).replace(/\.0+$/, '');
export function wallText(w: BomPart['min_wall_estimate']): string {
  if (w === null || w === undefined) return '—';
  if (typeof w === 'number') return `≈ ${mm(w * 1000)} mm`; // bare number: metres, like every engine length
  if (typeof w === 'string') return `≈ ${w}`;
  const v = typeof w.value === 'number' ? (w.unit === 'mm' ? w.value : w.value * 1000) : parseFloat(String(w.value));
  return Number.isFinite(v) ? `≈ ${mm(v)} mm` : '—';
}
export function bytesText(n: number): string { return n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} kB` : `${n} B`; }

const cell = (s: string) => (/[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s);
/** CSV for a spreadsheet or an order: one row per made part, then one per bought part. */
export function bomCsv(b: Bom): string {
  const rows = [['kind', 'name', 'material', 'qty', 'mass', 'stock size', 'processes', 'thinnest wall', 'spec / url']];
  for (const p of b.parts) rows.push(['made', p.name ?? p.id, p.material?.name ?? p.material?.id ?? '', '1', massText(p), boxText(stockBox(p)), processes(p).join('; '), partWallText(p), '']);
  for (const x of b.purchased) rows.push(['bought', x.name, '', String(x.qty), '', '', '', '', [x.spec, x.url].filter(Boolean).join(' ')]);
  return rows.map((r) => r.map(cell).join(',')).join('\n') + '\n';
}

export function exportTargetText(t: ExportTarget): string {
  if (t === 'all') return 'all parts';
  if ('part' in t) return t.part;
  return t.parts.length === 1 ? t.parts[0] : `${t.parts.length} parts`;
}
