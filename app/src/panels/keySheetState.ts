import { create } from 'zustand';

// Open/capture state of the ? sheet, apart from the sheet itself so the sheet can load lazily.
export const useSheet = create<{ open: boolean; capturing: string | null }>(() => ({ open: false, capturing: null }));
export function toggleKeySheet() { useSheet.setState((s) => ({ open: !s.open, capturing: null })); }
/** True while the sheet waits for a new key; the global handler stays out of the way. */
export function keySheetCapturing() { return !!useSheet.getState().capturing; }
