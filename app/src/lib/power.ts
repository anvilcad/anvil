// power.table (anvil-circuits docs/AGENT_TOOLS.md): {components: {ref: {P_W, basis, notes, source?}}, duty, states}.
export interface PowerRow { P_W: number; basis: string; notes?: string; source?: string | string[] }
export interface PowerTable { components: Record<string, PowerRow>; duty?: Record<string, number>; states?: unknown }

/** "+12V = 12, VBAT=3.7 V" -> {"+12V": 12, "VBAT": 3.7}; returns null with the bad piece when it does not parse. */
export function parseSupplies(text: string): { ok: true; supplies: Record<string, number> } | { ok: false; bad: string } {
  const out: Record<string, number> = {};
  for (const piece of text.split(/[,;\n]/).map((x) => x.trim()).filter(Boolean)) {
    const m = /^([^=\s]+)\s*=\s*([-+]?\d*\.?\d+)\s*V?$/i.exec(piece);
    if (!m) return { ok: false, bad: piece };
    out[m[1]] = Number(m[2]);
  }
  return { ok: true, supplies: out };
}

/** 3.06 W, 120 mW, 2.2 µW: whichever reads without a string of zeros. */
export function wattText(w: number): string {
  const a = Math.abs(w);
  if (a >= 1) return `${w.toPrecision(3)} W`;
  if (a >= 1e-3) return `${(w * 1e3).toPrecision(3)} mW`;
  if (a === 0) return '0 W';
  if (a < 1e-9) return '≈ 0 W'; // solver noise (2.26e-63 µW was printed in full)
  return `${(w * 1e6).toPrecision(3)} µW`;
}

/** Rows largest first, with the total. */
export function powerRows(t: PowerTable): { rows: [string, PowerRow][]; total: number } {
  // a component with no estimate (P_W null, basis "not estimated": real circuitsd, 2026-11-26) goes last; a NaN
  // comparison used to leave the order undefined
  const val = (r: PowerRow) => (Number.isFinite(r.P_W) ? r.P_W : -Infinity);
  const rows = Object.entries(t.components ?? {}).sort((a, b) => val(b[1]) - val(a[1]));
  return { rows, total: rows.reduce((s, [, r]) => s + (Number.isFinite(r.P_W) ? r.P_W : 0), 0) };
}
