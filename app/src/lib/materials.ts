// materials.get normalisation (contract r17): with all_rows, properties[name]
// is a list of rows; older engines return one row object per property.
export interface MatRow { row_id?: string | number; value: number | string; unit?: string; conditions?: Record<string, string>; source?: string; added_by?: string }
export interface MatDoc { id: string; name?: string; kind?: string; properties?: Record<string, MatRow | MatRow[]> }

export function propertyRows(m: MatDoc | null): [string, MatRow[]][] {
  if (!m?.properties) return [];
  return Object.entries(m.properties)
    .map(([k, v]): [string, MatRow[]] => [k, Array.isArray(v) ? v : [v]])
    .sort(([a], [b]) => a.localeCompare(b));
}

/** The reference a study constant uses to pin one row (section 17). */
export const rowRef = (materialId: string, prop: string, row: MatRow) => `materials:${materialId}#${prop}${row.row_id !== undefined ? `@${row.row_id}` : ''}`;

export const conditionText = (c?: Record<string, string>) =>
  c ? Object.entries(c).filter(([k]) => k !== 'note').map(([k, v]) => (k === 'T' ? `@ ${v}` : `${k}: ${v}`)).join(', ') : '';
