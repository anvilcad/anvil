import { describe, it, expect } from 'vitest';
import { boxDims, boxText, massText, wallText, processes, bomCsv, exportTargetText, bytesText } from '../src/lib/bom';

describe('bill of materials facts (contract section 38)', () => {
  it('reads box sizes in the shapes the engine may send, largest side first', () => {
    expect(boxDims([10, 40, 20])).toEqual([40, 20, 10]);
    expect(boxDims({ size: ['10 mm', 40, 20] })).toEqual([40, 20, 10]);
    expect(boxDims({ min: [0, 0, 0], max: [5, 50, 2] })).toEqual([50, 5, 2]);
    expect(boxText({ size: [120, 24, 24] })).toBe('120 × 24 × 24 mm');
    expect(boxText(null)).toBe('—');
  });
  it('says why a mass is unknown', () => {
    expect(massText({ id: 'a', mass: 0.0123 })).toBe('12.3 g');
    expect(massText({ id: 'a', mass: 2.5 })).toBe('2.50 kg');
    expect(massText({ id: 'a', mass: null, mass_reason: 'no density' })).toBe('unknown (no density)');
  });
  it('reports walls as estimates, bare numbers in metres', () => {
    expect(wallText(0.00452)).toBe('≈ 4.52 mm');
    expect(wallText({ value: 10, unit: 'mm' })).toBe('≈ 10 mm');
    expect(wallText(null)).toBe('—');
  });
  it('names processes in plain words, once each', () => {
    expect(processes({ id: 'a', features: [{ id: 'e1', op: 'extrude', capability: 'milling_2_5d' }, { id: 'e2', op: 'extrude', capability: 'milling_2_5d' }, { id: 'f', op: 'fillet', capability: 'edge_radius' }] })).toEqual(['milling (2.5D)', 'edge rounds']);
  });
  it('writes a CSV with made and bought rows, quoting commas', () => {
    const csv = bomCsv({ parts: [{ id: 'body', material: { id: 'al', name: 'Aluminium 6061' }, mass: 0.1, obb: [120, 24, 24] }], purchased: [{ name: 'M3 screw', spec: 'ISO 7380, A2', qty: 4 }] });
    expect(csv.split('\n')[1]).toBe('made,body,Aluminium 6061,1,100 g,120 × 24 × 24 mm,,—,');
    expect(csv.split('\n')[2]).toBe('bought,M3 screw,,4,,,,,"ISO 7380, A2"');
  });
  it('labels targets and sizes', () => {
    expect(exportTargetText('all')).toBe('all parts');
    expect(exportTargetText({ parts: ['a', 'b'] })).toBe('2 parts');
    expect(bytesText(2048)).toBe('2 kB');
  });
});

describe('the engine geometry.bom shape (as built)', () => {
  it('reads mass_kg, oriented_bbox_mm and min_wall_estimate_mm', async () => {
    const { massText, boxText, stockBox, partWallText } = await import('../src/lib/bom');
    const p = { id: 'nozzle', mass_kg: 0.6119, oriented_bbox_mm: [66.3152, 66.3152, 105], bbox_mm: [66.5685, 66.5685, 105], min_wall_estimate_mm: 4.5231, min_wall_sampling_mm: 3.1728 };
    expect(massText(p)).toBe('612 g');
    expect(boxText(stockBox(p))).toBe('105 × 66.3 × 66.3 mm');
    expect(partWallText(p)).toBe('≈ 4.52 mm (sampled every 3.17 mm)');
  });
});
