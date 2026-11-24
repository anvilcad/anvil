import { useEffect, useState } from 'react';
import { useStore, startSketch, openExample, NAMED_PLANES, openProject } from '../state/store';
import { keyHint } from '../lib/keymap';

/** Three ways in for an empty project. Not a wizard: it disappears with the first part. */
export function EmptyStart() {
  const empty = useStore((s) => s.status === 'open' && !!s.project && s.project.parts.length === 0 && !s.sketch);
  const [hasTorch, setHasTorch] = useState(false);
  useEffect(() => {
    const b = (window as unknown as { anvil?: { hasExample?: (n: string) => Promise<boolean> } }).anvil;
    void b?.hasExample?.('torch').then((ok) => setHasTorch(!!ok)).catch(() => {});
  }, []);
  if (!empty) return null;
  const askFocus = () => {
    const el = document.querySelector('input[aria-label="Ask the agent"]') as HTMLInputElement | null;
    if (!el) return;
    el.focus();
    if (!el.value) el.placeholder = 'Describe what to build, e.g. a 40 mm tube, 120 mm long, with a 1.5 mm wall';
  };
  return (
    <div className="empty-start" role="region" aria-label="Start">
      <p className="empty-title">Nothing here yet.</p>
      <ul>
        <li><button className="link" onClick={() => startSketch('XY', NAMED_PLANES.XY)}>Sketch on the XY plane</button><span>, then pull the shape into a solid. <kbd>{keyHint('tool.sketch')}</kbd></span></li>
        <li><button className="link" onClick={() => void openProject()}>Open a project</button><span> you saved before. <kbd>Ctrl+O</kbd></span></li>
        {hasTorch && <li><button className="link" onClick={() => void openExample('torch')}>Open the example torch</button><span>: a body and a brass nozzle with a heat study.</span></li>}
        <li><button className="link" onClick={askFocus}>Ask Claude to build something</button><span>: describe it in the box below. <kbd>{keyHint('ask.focus')}</kbd></span></li>
      </ul>
      <p className="empty-hint">Press <kbd>?</kbd> for every shortcut.</p>
    </div>
  );
}
