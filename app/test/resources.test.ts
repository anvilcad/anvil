import { describe, it, expect } from 'vitest';
import { fmtBytes, fmtSeconds } from '../src/panels/Resources';

describe('resources formatting', () => {
  it('bytes', () => {
    expect(fmtBytes(1.51e9)).toBe('1.41 GiB');
    expect(fmtBytes(246 * 2 ** 20)).toBe('246 MiB');
  });
  it('seconds', () => {
    expect(fmtSeconds(51.2)).toBe('51.2 s');
    expect(fmtSeconds(300)).toBe('5 min');
  });
});
