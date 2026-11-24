import { create } from 'zustand';
import { rpc } from './store';
import type { Workshop, PatchOp } from '../lib/workshop';

// The workshop profile (contract section 37) is user-level and engine-owned.
// Every edit is one workshop.patch; the profile is then read back, so what
// is on screen is what the engine accepted, not what the app hoped for.
interface WorkshopState {
  open: boolean;
  profile: Workshop | null;
  revision: number | null;
  loading: boolean;
  /** engine refused the last edit, or the methods do not exist yet */
  error: string | null;
  unsupported: boolean;
  /** bumps on every read, so a field holding refused text resets even when the engine's value is unchanged */
  epoch: number;
}
export const useWorkshop = create<WorkshopState>(() => ({ open: false, profile: null, revision: null, loading: false, error: null, unsupported: false, epoch: 0 }));

export function toggleWorkshop(open?: boolean) {
  const next = open ?? !useWorkshop.getState().open;
  useWorkshop.setState({ open: next, error: null });
  if (next) void loadWorkshop();
}

export async function loadWorkshop() {
  useWorkshop.setState({ loading: true });
  try {
    const r = await rpc<{ profile: Workshop; revision: number }>('workshop.get', {});
    const p = r.profile ?? ({} as Workshop);
    // the engine may omit empty lists; the editor wants them present
    const profile: Workshop = { ...p, machines: p.machines ?? [], stock: p.stock ?? [], parts: p.parts ?? [], skills: p.skills ?? [], safety: p.safety ?? [] };
    useWorkshop.setState((s) => ({ profile, revision: r.revision ?? null, loading: false, unsupported: false, epoch: s.epoch + 1 }));
  } catch (e) {
    const msg = (e as Error).message;
    const missing = /method not found|unknown method|no workshop|-32601/i.test(msg);
    useWorkshop.setState({ loading: false, unsupported: missing, error: missing ? null : msg });
  }
}

/** One field edit. Resolves true when the engine accepted it. */
export async function patchWorkshop(op: PatchOp): Promise<boolean> {
  try {
    await rpc('workshop.patch', op);
    useWorkshop.setState({ error: null });
    await loadWorkshop();
    return true;
  } catch (e) {
    useWorkshop.setState({ error: (e as Error).message });
    await loadWorkshop(); // the field snaps back to what the engine holds
    return false;
  }
}
