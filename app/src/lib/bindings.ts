// Key and gamepad bindings for live inputs (CONTRACT 55.4). Stored per project in the app, not in the project
// document: they describe this person's keyboard and controller, not the design.
export type Binding =
  | { type: 'key'; code: string }
  | { type: 'pad'; pad: number; axis: number; invert?: boolean }
  | { type: 'pad'; pad: number; button: number };

const storeKey = (project: string) => `anvil.live-bindings.${project || 'untitled'}`;
export function loadBindings(project: string): Record<string, Binding> {
  try { return JSON.parse(localStorage.getItem(storeKey(project)) ?? '{}') ?? {}; } catch { return {}; }
}
export function saveBindings(project: string, b: Record<string, Binding>) {
  try { localStorage.setItem(storeKey(project), JSON.stringify(b)); } catch { /* storage off: bindings last this session */ }
}

export const DEADZONE = 0.12;
/** A stick axis, deadzone removed and rescaled so the edge of the zone is 0 and full travel is still 1. */
export function deadzone(v: number, dz = DEADZONE): number {
  const a = Math.abs(v);
  if (a <= dz) return 0;
  return Math.sign(v) * Math.min(1, (a - dz) / (1 - dz));
}
/** -1..1 onto an input's range. */
export function axisToRange(v: number, range: [number, number] = [-1, 1]): number {
  const [lo, hi] = range;
  return lo + ((v + 1) / 2) * (hi - lo);
}

export function bindingText(b: Binding | undefined): string {
  if (!b) return '';
  if (b.type === 'key') return b.code === 'Space' ? 'Space' : b.code.replace(/^Key/, '').replace(/^Digit/, '').replace(/^Arrow/, '');
  return 'axis' in b ? `pad ${b.pad + 1} stick ${b.axis + 1}${b.invert ? ' (inverted)' : ''}` : `pad ${b.pad + 1} button ${b.button + 1}`;
}

/** Keys never captured from a focused text field or button: typing and button presses keep working. */
export function isTypingTarget(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  if (!el || !el.tagName) return false;
  const tag = el.tagName.toLowerCase();
  return tag === 'input' || tag === 'textarea' || tag === 'select' || tag === 'button' || !!el.isContentEditable;
}
