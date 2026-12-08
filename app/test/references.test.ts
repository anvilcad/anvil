import { describe, it, expect } from 'vitest';
import { referencesOf, deleteWithReferences, useReferenceAsk, referenceText } from '../src/state/references';
import { RpcError } from '../src/rpc/client';

const refused = () => new RpcError('part cuff is used by suit trial2-o2 part cuff; pass remove_references: true to remove those too', -32000, 'referenced',
  { kind: 'referenced', references: [{ kind: 'suit_part', id: 'trial2-o2/cuff' }] });

describe('a delete refused for its references (contract 57)', () => {
  it('reads the references from the error data, and nothing from other errors', () => {
    expect(referencesOf(refused())).toEqual([{ kind: 'suit_part', id: 'trial2-o2/cuff' }]);
    expect(referencesOf(new RpcError('no such part', -32000, 'validation'))).toBeNull();
    expect(referencesOf(new Error('x'))).toBeNull();
    expect(referenceText({ kind: 'suit_part', id: 'trial2-o2/cuff' })).toBe('suit part trial2-o2/cuff');
  });
  const run = async (answer: boolean) => {
    const calls: any[] = [];
    const call = async (m: string, p: Record<string, unknown>) => { calls.push([m, p]); if (!p.remove_references) throw refused(); return { removed: ['trial2-o2/cuff'] }; };
    const pending = deleteWithReferences(call, 'part.delete', { part: 'cuff' }, 'cuff');
    await new Promise((r) => setTimeout(r, 0));
    const ask = useReferenceAsk.getState().ask!;
    expect(ask.what).toBe('cuff');
    ask.resolve(answer);
    return { result: await pending, calls, after: useReferenceAsk.getState().ask };
  };
  it('asks, and on "Remove them too" retries with remove_references', async () => {
    const r = await run(true);
    expect(r.calls).toEqual([['part.delete', { part: 'cuff' }], ['part.delete', { part: 'cuff', remove_references: true }]]);
    expect(r.result).toEqual({ removed: ['trial2-o2/cuff'] });
    expect(r.after).toBeNull();
  });
  it('on Cancel deletes nothing and says so (null)', async () => {
    const r = await run(false);
    expect(r.calls.length).toBe(1);
    expect(r.result).toBeNull();
  });
  it('any other error reaches the caller, so it is shown, never swallowed', async () => {
    await expect(deleteWithReferences(async () => { throw new RpcError('engine busy', -1, 'busy'); }, 'part.delete', { part: 'x' }, 'x')).rejects.toThrow('engine busy');
  });
});
