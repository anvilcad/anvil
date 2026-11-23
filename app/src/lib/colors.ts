/**
 * Display colours for parts. Matched on the material id and name, because
 * the materials database only says "solid" or "fluid". These are looks, not
 * data: nothing here affects a solve.
 */
const TABLE: [RegExp, string, string][] = [
  [/brass|c36\d|cuzn/i, '#c9a64e', 'brass'],
  [/bronze/i, '#b0824a', 'bronze'],
  [/copper|c1[01]\d\b|^cu\b|cu-/i, '#c27a52', 'copper'],
  [/ceramic|alumina|zirconia/i, '#e6e1d8', 'ceramic'],
  [/alumin|^al[-\d]|\bal-/i, '#b9c1ca', 'aluminium'],
  [/stainless|steel|^ss[-\d]|aisi|^s\d{3}/i, '#959ea8', 'steel'],
  [/titan|^ti[-\d]/i, '#8d929b', 'titanium'],
  [/\babs\b|^abs/i, '#dcd6c8', 'ABS'],
  [/\bpla\b|^pla/i, '#e4dfd0', 'PLA'],
  [/peek/i, '#c9b48a', 'PEEK'],
  [/nylon|\bpa\d|polyamide/i, '#e8e3d6', 'nylon'],
  [/silicone|gap[- ]?pad|thermal pad/i, '#7f90b6', 'silicone pad'],
  [/silicon/i, '#596072', 'silicon'],
  [/glass|quartz/i, '#a8cad6', 'glass'],
  [/wood|oak|pine|ply/i, '#b38b5d', 'wood'],
];
export const UNSET = '#aab2bd'; // the neutral clay used when a part has no recognised material

export function materialLook(id?: string | null, name?: string | null): { color: string; family: string | null } {
  const s = `${id ?? ''} ${name ?? ''}`;
  for (const [re, color, family] of TABLE) if (re.test(s)) return { color, family };
  return { color: UNSET, family: null };
}

/** Distinct, calm colours for "colour by part", in part order. */
const PART_PALETTE = ['#7aa2f7', '#e0af68', '#9ece6a', '#f7768e', '#bb9af7', '#7dcfff', '#ff9e64', '#73daca'];
export function partColor(index: number): string { return PART_PALETTE[((index % PART_PALETTE.length) + PART_PALETTE.length) % PART_PALETTE.length]; }

/** Swatches offered for a part's own colour: every material look, then the part palette. */
export const SWATCHES: { color: string; label: string }[] = [
  ...TABLE.map(([, color, family]) => ({ color, label: family })),
  ...PART_PALETTE.map((color, i) => ({ color, label: `colour ${i + 1}` })),
];
