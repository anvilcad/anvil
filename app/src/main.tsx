import { createRoot } from 'react-dom/client';
import '@fontsource/barlow/400.css';
import '@fontsource/barlow/500.css';
import '@fontsource/barlow/600.css';
import './styles.css';
import { App } from './App';
import { connect, useStore, applyUiCommand } from './state/store';
import { setAgentUrl } from './ask/transport';

async function boot() {
  const qs = new URLSearchParams(location.search);
  const cfg = await (window as any).anvil?.config?.().catch(() => null);
  const url = qs.get('engine') || cfg?.engineUrl || 'ws://127.0.0.1:7878';
  setAgentUrl(qs.get('agent') || cfg?.agentUrl || 'ws://127.0.0.1:7879');
  await connect(url);
  // dev/test handle: lets a test harness inspect state and replay ui commands
  (window as any).__anvil = { useStore, applyUiCommand };
  createRoot(document.getElementById('root')!).render(<App />);
}
void boot();
