import { mark, markLoad } from './lib/timing';
markLoad();
mark('script');
import { createRoot } from 'react-dom/client';
import '@fontsource/barlow/400.css';
import '@fontsource/barlow/500.css';
import '@fontsource/barlow/600.css';
import './styles.css';
import { App } from './App';
import { connect, useStore, applyUiCommand, askStart, askAppend } from './state/store';
import { setAgentUrl } from './ask/transport';
import { setCircuitsUrl } from './state/circuits';

async function boot() {
  const qs = new URLSearchParams(location.search);
  const cfg = await (window as any).anvil?.config?.().catch(() => null);
  const url = qs.get('engine') || cfg?.engineUrl || 'ws://127.0.0.1:7878';
  setAgentUrl(qs.get('agent') || cfg?.agentUrl || 'ws://127.0.0.1:7879');
  setCircuitsUrl(qs.get('circuits') || cfg?.circuitsUrl || 'ws://127.0.0.1:7880');
  await connect(url);
  // dev/test handle: lets a test harness inspect state and replay ui commands
  (window as any).__anvil = { useStore, applyUiCommand };
  if (cfg?.injectAsk) {
    // DEV ONLY (ANVIL_INJECT_ASK): a recorded answer, labelled as such in the question line
    const a = cfg.injectAsk;
    const id = askStart(`[recorded, dev fixture] ${a.question}`);
    askAppend(id, { state: 'done', runId: a.run_id, final: a.final?.text ?? '', proposals: (a.final?.proposals ?? []).map((p: any) => ({ p, state: 'open' })) });
    useStore.setState({ askDrawer: true });
  }
  if (cfg?.injectSweep) {
    // DEV ONLY (ANVIL_INJECT_SWEEP): a recorded-shape sweep result for drawing the Sensitivity section
    const w = cfg.injectSweep;
    useStore.setState((s) => ({ sweeps: { ...s.sweeps, [w.study]: { study: w.study, params: [], total: w.final.points.length, points: w.final.points, final: w.final, state: 'done' } } }));
  }
  createRoot(document.getElementById('root')!).render(<App />);
}
void boot();
