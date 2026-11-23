import type { SweepSummary } from '../ask/transport';
import { fmtNum, fmtUnit } from '../lib/format';

export function rangeText(s: SweepSummary) {
  return `${fmtNum(s.baseline)} ${fmtUnit(s.unit)} (${fmtNum(s.min)}–${fmtNum(s.max)})`.replace('  ', ' ');
}

