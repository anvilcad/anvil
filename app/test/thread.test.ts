import { describe, it, expect } from 'vitest';
import { askStart, askAppend, askStep, switchThread, useStore, ASK_LIMITS } from '../src/state/store';

const proj = (name: string) => ({ contract_version: 1, name, parameters: {}, parts: [], regions: {}, studies: [] });

describe('conversation (ux review)', () => {
  it('keeps every question and caps the thread, steps and text', () => {
    useStore.setState({ ask: [] });
    for (let i = 0; i < ASK_LIMITS.entries + 5; i++) askStart(`q${i}`);
    const a = useStore.getState().ask;
    expect(a.length).toBe(ASK_LIMITS.entries);
    expect(a[a.length - 1].question).toBe(`q${ASK_LIMITS.entries + 4}`);
    const id = a[a.length - 1].id;
    for (let i = 0; i < ASK_LIMITS.steps + 10; i++) askStep(id, `s${i}`);
    askAppend(id, { state: 'done', final: 'x'.repeat(ASK_LIMITS.text + 100) });
    const e = useStore.getState().ask.find((x) => x.id === id)!;
    expect(e.steps.length).toBe(ASK_LIMITS.steps);
    expect(e.final!.length).toBeLessThan(ASK_LIMITS.text + 100);
    expect(e.final).toMatch(/answer cut at/);
  });
  it('keeps one thread per project', () => {
    useStore.setState({ projectPath: '/p/a.anvil.json', project: proj('a'), ask: [] });
    switchThread();
    const id = askStart('about a'); askAppend(id, { state: 'done', final: 'A' });
    useStore.setState({ projectPath: '/p/b.anvil.json', project: proj('b') });
    switchThread();
    expect(useStore.getState().ask).toEqual([]);
    useStore.setState({ projectPath: '/p/a.anvil.json', project: proj('a') });
    switchThread();
    expect(useStore.getState().ask.map((x) => x.question)).toEqual(['about a']);
  });
  it('a new unsaved project starts empty (Ctrl+N used to carry the last answer over)', () => {
    useStore.setState({ projectPath: null, project: proj('untitled'), ask: [] });
    switchThread();
    askStart('about the old untitled');
    useStore.setState({ projectPath: null, project: proj('untitled') });
    switchThread(); // same key (none): nothing swaps, so newProject must clear explicitly
    expect(useStore.getState().ask.length).toBe(1);
  });
});

import { refreshAll } from '../src/state/store';
describe('a project switched from the engine side', () => {
  it('drops the old result and its overlay', async () => {
    const torch = { contract_version: 0, name: 'torch', parameters: {}, parts: [], regions: {}, studies: [] };
    const rocket = { ...torch, name: 'rocket' };
    useStore.setState({ project: torch as any, projectPath: '/x/torch.anvil.json', activeStudy: 'torch-heat', result: { study: 'torch-heat' } as any, fields: { T: {} as any }, activeField: 'T',
      client: { call: async (m: string) => (m === 'project.get' ? { document: rocket, path: '/x/rocket.anvil.json', revision: 1 } : m === 'study.list' ? { studies: [] } : {}) } as any });
    await refreshAll();
    const s = useStore.getState();
    expect(s.project?.name).toBe('rocket');
    expect(s.result).toBeNull();
    expect(s.fields).toEqual({});
    expect(s.activeField).toBeNull();
  });
});
