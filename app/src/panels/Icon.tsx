// 20px stroke icons, drawn for this app.
const paths: Record<string, string> = {
  select: 'M5 3l10 6-4.5 1.5L13 16l-2 1-2.5-5.5L5 15z',
  sketch: 'M3 17l3.5-1 9-9-2.5-2.5-9 9zM12 5.5l2.5 2.5',
  rect: 'M4 6h12v8H4z',
  circle: 'M10 4a6 6 0 1 0 0 12a6 6 0 1 0 0-12z',
  line: 'M4 15L16 5M4 15h.01M16 5h.01',
  undo: 'M7 6L4 9l3 3M4 9h8a4 4 0 0 1 0 8h-3',
  check: 'M4 10.5l4 4 8-9',
  close: 'M5 5l10 10M15 5L5 15',
  fit: 'M3 7V3h4M13 3h4v4M17 13v4h-4M7 17H3v-4',
  sketchOp: 'M4 16l3-1 8-8-2-2-8 8z',
  extrude: 'M5 14h10M10 14V4M6.5 7.5L10 4l3.5 3.5',
  part: 'M10 3l6 3.5v7L10 17l-6-3.5v-7zM10 10l6-3.5M10 10v7M10 10L4 6.5',
  trash: 'M5 6h10M8 6V4h4v2M6.5 6l.7 10h5.6l.7-10',
  play: 'M7 5l8 5-8 5z',
  pause: 'M7 5v10M13 5v10',
  send: 'M4 10h11M11 6l4 4-4 4',
  plus: 'M10 4v12M4 10h12',
  eye: 'M2.5 10s3-5.5 7.5-5.5S17.5 10 17.5 10 14.5 15.5 10 15.5 2.5 10 2.5 10zM10 8a2 2 0 1 0 0 4a2 2 0 1 0 0-4z',
  chevronUp: 'M5 12.5l5-5 5 5',
  chevronDown: 'M5 7.5l5 5 5-5',
  section: 'M3 15L15 3M5 5h10v10H5z',
  arrows: 'M4 16L12 8M12 8H8M12 8v4M10 17l6-6M16 11h-3M16 11v3',
  deform: 'M3 14c3-6 5-6 7-2s4 4 7-2M3 7h14',
  details: 'M4 5h12M4 10h12M4 15h7',
  redo: 'M13 6l3 3-3 3M16 9H8a4 4 0 0 0 0 8h3',
  move: 'M10 2v16M2 10h16M10 2l-2.5 2.5M10 2l2.5 2.5M10 18l-2.5-2.5M10 18l2.5-2.5M2 10l2.5-2.5M2 10l2.5 2.5M18 10l-2.5-2.5M18 10l-2.5 2.5',
  combine: 'M3 7a4 4 0 1 0 8 0a4 4 0 1 0-8 0zM9 13a4 4 0 1 0 8 0a4 4 0 1 0-8 0z',
  measure: 'M3 14l11-11 3 3-11 11zM6 11l1.5 1.5M8 9l1.5 1.5M10 7l1.5 1.5',
  xray: 'M4 6.5L10 3l6 3.5v7L10 17l-6-3.5zM10 3v14M4 6.5l12 7M16 6.5l-12 7',
  isolate: 'M7 7h6v6H7zM3 3h2M15 3h2M3 17h2M15 17h2M3 3v2M17 3v2M3 15v2M17 15v2',
  eyeoff: 'M3 3l14 14M8.2 5a8 8 0 0 1 1.8-.5c4.5 0 7.5 5.5 7.5 5.5a14 14 0 0 1-2.2 2.8M12 15.2a7 7 0 0 1-2 .3C5.5 15.5 2.5 10 2.5 10a14 14 0 0 1 3-3.4',
  flip: 'M10 3v14M7 6L4 10l3 4M13 6l3 4-3 4',
  keys: 'M3 6h14v9H3zM6 9h.01M9 9h.01M12 9h.01M15 9h.01M7 12h6',
  stroke: 'M3 14c2-4 4-6 6-3s3 2 5-2 3-3 3-3',
  pin: 'M10 17s5-5 5-9a5 5 0 0 0-10 0c0 4 5 9 5 9zM10 6.5a1.5 1.5 0 1 0 0 3a1.5 1.5 0 1 0 0-3z',
  arrow: 'M4 16L15 5M15 5H9M15 5v6',
  markup: 'M4 16l2.5-.6 8.3-8.3-1.9-1.9-8.3 8.3zM3 6c2-1.5 4-1.5 5 0',
  lock: 'M6 9V7a4 4 0 0 1 8 0v2M5 9h10v8H5z',
  wrench: 'M12.5 3.5a3.5 3.5 0 0 0-3.3 4.7L3.5 13.9a1.4 1.4 0 0 0 2 2l5.7-5.7a3.5 3.5 0 0 0 4.7-3.3l-2.1 2.1-2-.5-.5-2z',
  unlock: 'M6 9V7a4 4 0 0 1 7.6-1.7M5 9h10v8H5z',
  rollback: 'M3 10h14M7 6l-4 4 4 4',
};
export function Icon({ name, size = 20 }: { name: string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d={paths[name] ?? paths.part} />
    </svg>
  );
}
