import { describe, it, expect } from 'vitest';
import { whereNow, setCircuitsSelection } from '../src/ask/where';
import { useStore } from '../src/state/store';
import { useWorkspace } from '../src/state/workspace';

describe('where (contract section 41, r55)', () => {
  it('model: the picked face, and the link that owns its part', () => {
    useWorkspace.setState({ active: 'model' });
    useStore.setState({ activePart: 'blinky.pcb', selection: { part: 'blinky.pcb', face_index: 3, pick: { ref: 'e1.top', surface: 'plane' } } as any,
      project: { contract_version: 1, name: 'x', parameters: {}, regions: {}, studies: [], parts: [{ id: 'blinky.pcb', features: [], origin: { link: 'blinky', ref: 'pcb' } }] } });
    expect(whereNow()).toEqual({ workspace: 'model', selection: [{ service: 'engine', kind: 'face', id: 'blinky.pcb e1.top', label: 'plane' }], link: 'blinky' });
  });
  it('electronics: the stage and the circuits selection', () => {
    useWorkspace.setState({ active: 'electronics', stage: 'run' });
    setCircuitsSelection([{ service: 'anvil-circuits', kind: 'diagram_part', id: 'led1' }]);
    expect(whereNow()).toEqual({ workspace: 'electronics', stage: 'run', selection: [{ service: 'anvil-circuits', kind: 'diagram_part', id: 'led1' }] });
  });
});
