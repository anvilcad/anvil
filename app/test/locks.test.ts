import { describe, it, expect } from 'vitest';
import { touches, isLocked } from '../src/lib/locks';

describe('lock targets', () => {
  it('maps mutating calls to the targets they change', () => {
    expect(touches('param.set', { name: 'nozzle_d', value: '1 mm' })).toEqual(['param:nozzle_d']);
    expect(touches('feature.update', { part: 'nozzle', id: 'f1', patch: {} })).toEqual(['part:nozzle', 'feature:nozzle#f1']);
    expect(touches('part.set_material', { id: 'body', material: 'x' })).toEqual(['part:body']);
    expect(touches('study.put', {})).toEqual([]);
  });
  it('a locked part locks its features', () => {
    expect(isLocked(['part:nozzle'], 'feature:nozzle#f1')).toBe(true);
    expect(isLocked(['feature:nozzle#f1'], 'part:nozzle')).toBe(false);
  });
});
