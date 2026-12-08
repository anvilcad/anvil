import { mark, markLoad } from './lib/timing';
markLoad();
mark('script');
import { createRoot } from 'react-dom/client';
import '@fontsource/barlow/400.css';
import '@fontsource/barlow/500.css';
import '@fontsource/barlow/600.css';
import './styles.css';
import { App } from './App';
import { connect, useStore, applyUiCommand, askStart, askAppend, refreshAll, toast } from './state/store';
import { setAgentUrl } from './ask/transport';
import { setCircuitsUrl, setCircuitsDir } from './state/circuits';
import { setMotionUrl, useMotion, seekRun } from './state/motion';
import { useWearer } from './state/wearer';
import { setInput } from './state/live';
import { setMode } from './lib/words';
import { Boundary } from './panels/Boundary';

async function boot() {
  const qs = new URLSearchParams(location.search);
  const cfg = await (window as any).anvil?.config?.().catch(() => null);
  const url = qs.get('engine') || cfg?.engineUrl || 'ws://127.0.0.1:7878';
  setAgentUrl(qs.get('agent') || cfg?.agentUrl || 'ws://127.0.0.1:7879');
  setCircuitsUrl(qs.get('circuits') || cfg?.circuitsUrl || 'ws://127.0.0.1:7880');
  setCircuitsDir(qs.get('circuitsDir') || cfg?.circuitsDir || null);
  setMotionUrl(qs.get('motion') || cfg?.motionUrl || 'ws://127.0.0.1:7881');
  const presetMode = qs.get('mode') || cfg?.mode;
  if (presetMode === 'plain' || presetMode === 'engineer') setMode(presetMode);
  await connect(url);
  // dev/test handle: lets a test harness inspect state and replay ui commands
  (window as any).__anvil = { ...(window as any).__anvil, useStore, applyUiCommand, useMotion, useWearer, setLiveInput: setInput, seekRun };
  if (cfg?.injectAsk) {
    // DEV ONLY (ANVIL_INJECT_ASK): a recorded answer, labelled as such in the question line
    const a = cfg.injectAsk;
    const id = askStart(`[recorded, dev fixture] ${a.question}`);
    askAppend(id, { state: 'done', runId: a.run_id, final: a.final?.text ?? '', plain: a.final?.plain, make: a.final?.make, proposals: (a.final?.proposals ?? []).map((p: any) => ({ p, state: 'open' })) });
    useStore.setState({ askDrawer: true });
  }
  if (cfg?.injectSweep) {
    // DEV ONLY (ANVIL_INJECT_SWEEP): a recorded-shape sweep result for drawing the Sensitivity section
    const w = cfg.injectSweep;
    useStore.setState((s) => ({ sweeps: { ...s.sweeps, [w.study]: { study: w.study, params: [], total: w.final.points.length, points: w.final.points, final: w.final, state: 'done' } } }));
  }
  // a last-resort boundary: a render error anywhere shows a message instead of a blank window
  createRoot(document.getElementById('root')!).render(<Boundary name="app"><App /></Boundary>);
  // Ctrl+R / F5 (main process): re-read everything from the engine instead of reloading the page
  (window as any).anvil?.onRefresh?.(() => { void refreshAll().then(() => toast('Refreshed from the engine.')); });
  const crashed = qs.get('recovered');
  if (crashed) toast(`The window crashed (${crashed === 'oom' ? 'out of memory' : crashed}) and was reopened. Your project is intact in the engine; unsent questions and the last answer were lost.`, 'error');
}
void boot();
