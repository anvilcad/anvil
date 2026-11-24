import { useEffect, useState } from 'react';

/** Seconds since `since` (ms), updated every second while `active`; null in the first 5 s, so quick waits stay quiet
 *  (Bogdan: any wait over about 5 s shows progress, or elapsed time when no total is knowable). */
export function useElapsed(since: number | undefined, active: boolean): number | null {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { if (!active) return; const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, [active]);
  if (!active || since === undefined) return null;
  const s = Math.floor((now - since) / 1000);
  return s >= 5 ? s : null;
}
export const elapsedText = (s: number | null) => (s === null ? '' : s < 120 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`);
