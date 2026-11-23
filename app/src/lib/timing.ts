/** Launch timing marks, logged by the Electron main process as `[timing] name +ms`. No-op in a browser. */
const sent = new Set<string>();
export function mark(name: string, at: number = Date.now()) {
  if (sent.has(name)) return;
  sent.add(name);
  (window as unknown as { anvil?: { timing?: (n: string, t: number) => void } }).anvil?.timing?.(name, at);
}
/** Backdated marks from the Performance API: page navigation and when the JS chunks finished loading. */
export function markLoad() {
  mark('nav-start', Math.round(performance.timeOrigin));
  const js = performance.getEntriesByType('resource').filter((r) => r.name.endsWith('.js')) as PerformanceResourceTiming[];
  if (js.length) mark('js-loaded', Math.round(performance.timeOrigin + Math.max(...js.map((r) => r.responseEnd))));
}
