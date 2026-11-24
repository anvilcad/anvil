import { lazy, type ComponentType } from 'react';

// lazy() with retries and a fallback. A lazy chunk can fail to load: on 2026-11-24 a dev rebuild
// deleted hash-named chunks under a running window ("Failed to fetch dynamically imported module")
// and the window blanked. The app now loads from its own copy of the build (electron/main.cjs), and
// this is the second line: retry twice, then render a message in place instead of throwing.
export function lazyPart<T extends ComponentType<any>>(load: () => Promise<{ default: T }>, name = 'this panel') {
  return lazy<T>(async () => {
    let last: unknown;
    for (let k = 0; k < 3; k++) {
      try { return await load(); }
      catch (e) { last = e; await new Promise((r) => setTimeout(r, 300 * (k + 1))); }
    }
    console.error(`[lazyPart] ${name} failed to load`, last);
    const Failed = () => <div className="lazy-failed" role="alert">{`Part of the app (${name}) could not load. Restart anvil to get it back; your project is safe in the engine.`}</div>;
    return { default: Failed as unknown as T };
  });
}
