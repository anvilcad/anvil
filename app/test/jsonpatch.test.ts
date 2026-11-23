import { describe, it, expect } from 'vitest';
import { applyPatch, PatchError } from '../src/lib/jsonpatch';
// cases from RFC 6902 appendix A
describe('RFC 6902', () => {
  it('A.1 add an object member', () => expect(applyPatch({ foo: 'bar' }, [{ op: 'add', path: '/baz', value: 'qux' }])).toEqual({ baz: 'qux', foo: 'bar' }));
  it('A.2 add an array element', () => expect(applyPatch({ foo: ['bar', 'baz'] }, [{ op: 'add', path: '/foo/1', value: 'qux' }])).toEqual({ foo: ['bar', 'qux', 'baz'] }));
  it('A.4 remove an array element', () => expect(applyPatch({ foo: ['bar', 'qux', 'baz'] }, [{ op: 'remove', path: '/foo/1' }])).toEqual({ foo: ['bar', 'baz'] }));
  it('A.5 replace', () => expect(applyPatch({ baz: 'qux', foo: 'bar' }, [{ op: 'replace', path: '/baz', value: 'boo' }])).toEqual({ baz: 'boo', foo: 'bar' }));
  it('A.6 move a value', () => expect(applyPatch({ foo: { bar: 'baz', waldo: 'fred' }, qux: { corge: 'grault' } }, [{ op: 'move', from: '/foo/waldo', path: '/qux/thud' }])).toEqual({ foo: { bar: 'baz' }, qux: { corge: 'grault', thud: 'fred' } }));
  it('A.9 failed test leaves the doc untouched', () => {
    const doc = { baz: 'qux' };
    expect(() => applyPatch(doc, [{ op: 'replace', path: '/baz', value: 'x' }, { op: 'test', path: '/baz', value: 'bar' }])).toThrow(PatchError);
    expect(doc).toEqual({ baz: 'qux' });
  });
  it('A.10 add a nested member object', () => expect(applyPatch({ foo: 'bar' }, [{ op: 'add', path: '/child', value: { grandchild: {} } }])).toEqual({ foo: 'bar', child: { grandchild: {} } }));
  it('A.12 adding to a nonexistent target fails', () => expect(() => applyPatch({ foo: 'bar' }, [{ op: 'add', path: '/baz/bat', value: 'qux' }])).toThrow(PatchError));
  it('A.14 ~ escapes', () => expect(applyPatch({ '/': 9, '~1': 10 }, [{ op: 'test', path: '/~01', value: 10 }])).toEqual({ '/': 9, '~1': 10 }));
  it('A.16 append with -', () => expect(applyPatch({ foo: ['bar'] }, [{ op: 'add', path: '/foo/-', value: ['abc', 'def'] }])).toEqual({ foo: ['bar', ['abc', 'def']] }));
  it('copy', () => expect(applyPatch({ a: { b: 1 } }, [{ op: 'copy', from: '/a', path: '/c' }])).toEqual({ a: { b: 1 }, c: { b: 1 } }));
});
