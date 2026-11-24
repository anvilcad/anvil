import { create } from 'zustand';

// Open state of the Export / bill of materials sheet, apart from the sheet so the sheet loads lazily.
export const useExportOpen = create<{ open: boolean; tab: 'export' | 'bom' | 'drawing' }>(() => ({ open: false, tab: 'export' }));
/** Open on a tab, switch tabs, or close when the same tab is asked for again. */
export function openExport(tab?: 'export' | 'bom' | 'drawing') {
  const s = useExportOpen.getState();
  if (s.open && (!tab || tab === s.tab)) useExportOpen.setState({ open: false });
  else useExportOpen.setState({ open: true, tab: tab ?? s.tab });
}
