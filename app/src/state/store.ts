// App state. The engine owns the model; this store only caches what the
// engine last said plus purely visual state (selection, tool, camera wishes).
import { create } from 'zustand';
import { modeNow } from '../lib/words';
import { deleteWithReferences, referenceText, REFUSING_DELETES, type Reference } from './references';
import { EngineClient, RpcError } from '../rpc/client';
import { stepsOf, fieldGroups, phaseBlob } from '../lib/results';
import type { EdgePick, Frame, Pick, Project, Result, Study, StudySummary, Tessellation, UiCommand, Vec3 } from '../rpc/types';
import { base64ToArrayBuffer, parseFieldBlob, type FieldBlob } from '../lib/fieldBlob';

export type Tool = 'select' | 'rect' | 'circle' | 'line' | 'move' | 'measure';
export interface MeasurePick { part: string; face_index?: number; edge_index?: number; point: Vec3; pick?: Pick; edge?: EdgePick }
export interface MeasureState { picks: MeasurePick[]; partInfo?: Record<string, string | string[]>; lines: string[]; busy?: boolean }
/** Live preview of a transform being dragged (mm / degrees), applied to one part's display. */
export interface TransformPreview { part: string; translate: Vec3; rotate?: { axis: Vec3; origin: Vec3; angle: number } }
export interface FaceRef { part: string; face_index: number }
/** Sketch shapes in the plane's 2D frame, in millimetres (UI units). */
/** A dimension bound to a parameter or expression keeps that text; the number is its current value. */
export type DimExpr = { w?: string; h?: string; r?: string; len?: string };
export type SketchShape =
  | { type: 'rect'; c: [number, number]; w: number; h: number; expr?: DimExpr }
  | { type: 'circle'; c: [number, number]; r: number; expr?: DimExpr }
  | { type: 'line'; a: [number, number]; b: [number, number]; expr?: DimExpr };
export interface SketchSession { part: string; plane: string; frame: Frame; shapes: SketchShape[] }
export interface Highlight { faces: FaceRef[]; color: string; label?: string }
export interface CameraWish { position?: Vec3; target?: Vec3; up?: Vec3; fitBox?: [Vec3, Vec3]; dir?: Vec3; seq: number }
export interface LoadedField { name: string; blob: FieldBlob; info: Result['fields'][string]; /** computed in the app, not sent by the engine (complex phase) */ derived?: boolean }
/** A probe pin on a field: a point inside one triangle of the field mesh, with barycentric weights. */
export interface Probe { id: number; field: string; source: 'surface' | 'section'; tri: [number, number, number]; w: [number, number, number]; pos: Vec3 }
export interface SectionState { axis: 'x' | 'y' | 'z'; offset: number; flip: boolean }
export interface VectorView { arrows: boolean; deform: boolean; scale: number; /** mode shapes: oscillate the deformation */ animate?: boolean }
export interface EngineProgress { op: string; phase: 'start' | 'done'; message?: string; typical_s?: number; elapsed_s?: number; part?: string; [k: string]: unknown }
export interface EngineWait { op: string; message: string; typical_s?: number; started: number; /** hidden until this old, so quick loads do not flicker */ quiet_ms?: number }
export function applyEngineProgress(waits: Record<string, EngineWait>, p: EngineProgress, now: number): Record<string, EngineWait> {
  const key = `${p.op}:${p.part ?? ''}`;
  const out = { ...waits };
  if (p.phase === 'done') delete out[key];
  else out[key] = { op: p.op, message: p.message ?? p.op, typical_s: p.typical_s, started: now };
  return out;
}
export function engineWaitText(w: EngineWait, now: number): string {
  const s = Math.max(0, Math.floor((now - w.started) / 1000));
  return `${w.message}: ${s} s${w.typical_s !== undefined && !/typically/i.test(w.message) ? ` (typically ${w.typical_s < 10 ? w.typical_s.toFixed(1) : Math.round(w.typical_s)} s)` : ''}`;
}
export interface SweepRun { study: string; params: string[]; total: number; current?: { k: number; n: number; param: string; value: unknown; eta_s?: number | null }; points: import('../ask/transport').SweepPoint[]; final?: import('../ask/transport').SweepFinal; state: 'running' | 'done' | 'error' | 'unavailable'; error?: string; cancel?: () => void; stale?: boolean }
export interface Toast { id: number; text: string; tone: 'info' | 'error' }
export interface ProposalCard { p: import('../ask/transport').Proposal; state: 'open' | 'applying' | 'applied' | 'dismissed' | 'failed'; message?: string }
export interface AskEntry { id: number; started?: number; waiting?: import('../ask/transport').Waiting; kind: 'ask' | 'research' | 'advise'; gaps?: import('../lib/workshop').Gap[]; advice?: import('../lib/workshop').Advice; plain?: string; make?: import('../ask/transport').MakeList; namedRegions?: { name: string; part: string; select?: string }[]; runId?: string; question: string; text: string; steps: string[]; final?: string; proposals: ProposalCard[]; state: 'running' | 'done' | 'unavailable' | 'error'; cancel?: () => void; snapshot?: string; marks?: { n: number; notes: string[] } }

// Named planes, build123d conventions (contract section 9). Metres.
export const NAMED_PLANES: Record<string, Frame> = {
  XY: { origin: [0, 0, 0], x_dir: [1, 0, 0], normal: [0, 0, 1] },
  XZ: { origin: [0, 0, 0], x_dir: [1, 0, 0], normal: [0, -1, 0] },
  YZ: { origin: [0, 0, 0], x_dir: [0, 1, 0], normal: [1, 0, 0] },
};

interface State {
  client: EngineClient | null;
  status: 'connecting' | 'open' | 'closed';
  project: Project | null;
  meshes: Record<string, Tessellation>;
  scrub: Record<string, string | null>; // part -> feature id the view is rolled back to
  activePart: string | null;
  hover: FaceRef | null;
  selection: (FaceRef & { pick?: Pick }) | null;
  tool: Tool;
  sketch: SketchSession | null;
  highlights: Highlight[];
  cameraWish: CameraWish | null;
  studies: StudySummary[];
  progress: Record<string, { fraction: number; message?: string }>;
  /** engine.progress (CONTRACT 53): long non-solve waits in flight, keyed by op and part */
  engineWaits: Record<string, EngineWait>;
  activeStudy: string | null;
  /** the result id actually loaded: the study's own, or a what-if scratch id <study>~whatif-<k> (r37) */
  resultId: string | null;
  study: Study | null;
  result: Result | null;
  fields: Record<string, LoadedField>;
  activeField: string | null;
  timeIndex: number;
  probes: Probe[];
  resultsDrawer: boolean;
  preview: { part: string; tess?: Tessellation; error?: string; supported: boolean };
  /** while set, the next face click goes here instead of selecting (e.g. extrude "up to face") */
  facePickHook: ((p: Pick) => void) | null;
  /** while a hole is placed from edges, an edge click goes here instead of selecting */
  edgePickHook: ((p: EdgePick) => void) | null;
  sweeps: Record<string, SweepRun>;
  /** Tab cycles what a click under the cursor takes: 0 edge (if one is near), 1 face, 2 whole part. */
  pickCycle: 0 | 1 | 2;
  edgeCandidate: { part: string; edge_index: number } | null;
  measure: MeasureState | null;
  hoverEdge: { part: string; edge_index: number } | null;
  edgeSel: { part: string; edges: { edge_index: number; pick?: EdgePick }[] } | null;
  /** a partial fillet's skipped edges, drawn in amber (not a selection: no fillet widget). `mesh` is the tessellation
   *  they were found on; a rebuild makes a new one and the marks stop drawing. */
  skippedMarks: { part: string; feature: string; edges: number[]; unmatched: string[]; mesh: unknown } | null;
  /** Shift/Ctrl-click faces (design note 2): one part at a time, refs filled in by geometry.pick */
  faceMulti: { part: string; faces: { face_index: number; ref?: string }[] } | null;
  transformPreview: TransformPreview | null;
  history: { entries: { revision: number; label: string; source?: string }[]; cursor: number } | null;
  revision: number | null;
  savedRevision: number | null;
  projectPath: string | null;
  askDrawer: boolean;
  section: SectionState | null;
  sectionBlob: { key: string; blob: FieldBlob } | null;
  sectionStatus: 'idle' | 'loading' | 'unsupported' | 'error';
  vectorView: VectorView;
  showResult: boolean;
  /** the last Solve was refused by validation: shown under the results bar until the next solve (ux review: a toast was missed) */
  invalid: { study: string; errors: string[] } | null;
  /** the engine's current checks version (engine.hello), null when it does not report one */
  engineChecksVersion: number | null;
  toasts: Toast[];
  ask: AskEntry[];
}

const initial: State = {
  client: null, status: 'closed', project: null, meshes: {}, scrub: {}, activePart: null,
  hover: null, selection: null, tool: 'select', sketch: null, highlights: [], cameraWish: null,
  studies: [], progress: {}, engineWaits: {}, activeStudy: null, resultId: null, study: null, result: null, fields: {}, activeField: null,
  timeIndex: 0, showResult: true, invalid: null, engineChecksVersion: null, toasts: [], ask: [],
  probes: [], resultsDrawer: false, askDrawer: false, preview: { part: '', supported: true }, facePickHook: null, edgePickHook: null, skippedMarks: null, sweeps: {}, pickCycle: 0, edgeCandidate: null, measure: null, hoverEdge: null, edgeSel: null, faceMulti: null, transformPreview: null, history: null, revision: null, savedRevision: null, projectPath: null, section: null, sectionBlob: null, sectionStatus: 'idle', vectorView: { arrows: false, deform: false, scale: 0 },
};

export const useStore = create<State>(() => initial);
const set = useStore.setState;
const get = useStore.getState;

let toastSeq = 0, camSeq = 0;
/** An engine warning or message as text: a string, or {where, message} (study.validate since r66). */
export function warnText(w: unknown): string {
  if (typeof w === 'string') return w;
  if (w && typeof w === 'object' && 'message' in w) { const o = w as { where?: string; message: unknown }; return `${o.where ? `${o.where}: ` : ''}${String(o.message)}`; }
  try { return JSON.stringify(w); } catch { return String(w); }
}
export function toast(text: string, tone: Toast['tone'] = 'info') {
  const id = ++toastSeq;
  // never store a non-string: rendering an object here blanked the whole window (React #31, rocket-wall Solve)
  set((s) => ({ toasts: [...s.toasts, { id, text: warnText(text), tone }].slice(-4) }));
  setTimeout(() => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })), tone === 'error' ? 7000 : 3500);
}
function fail(e: unknown, what: string) {
  const msg = e instanceof RpcError ? `${what}: ${e.message}${e.kind !== 'internal' ? ` (${e.kind})` : ''}` : `${what}: ${String(e)}`;
  toast(msg, 'error');
}
export function rpc<T = any>(method: string, params?: unknown): Promise<T> {
  const c = get().client;
  if (!c) return Promise.reject(new RpcError('no engine client', -1, 'internal'));
  return c.call<T>(method, params);
}

// ---------- connection ----------
export async function connect(url: string) {
  const c = new EngineClient(url);
  set({ client: c });
  c.onStatus((status) => {
    set({ status });
    if (status === 'open') { c.call<any>('engine.hello', { client: 'ui' }).then((h) => set({ engineChecksVersion: typeof h?.checks_version === 'number' ? h.checks_version : null })).catch(() => {}); void refreshAll(); void refreshHistory(); }
  });
  c.on('project.changed', (p: { parts?: string[]; reason?: string }) => void onProjectChanged(p));
  // engine sweeps (section 56): their own state; imported lazily to keep the store free of a circular import
  void import('./engineSweep').then((m) => m.wireEngineSweep(c));
  c.on('engine.progress', (p: EngineProgress) => set((s) => ({ engineWaits: applyEngineProgress(s.engineWaits, p, Date.now()) })));
  c.on('study.progress', (p: { id: string; fraction: number; message?: string }) => set((s) => ({ progress: { ...s.progress, [p.id]: { fraction: p.fraction, message: p.message } } })));
  c.on('study.done', (p: { id: string; status?: string }) => {
    set((s) => { const pr = { ...s.progress }; delete pr[p.id]; return { progress: pr }; });
    void refreshStudies();
    if (p.id === get().activeStudy) void loadResult(p.id);
    // plain mode: two plain sentences about the result (not for cancelled or failed runs)
    if (p.status !== 'cancelled' && p.status !== 'error' && modeNow() === 'plain') void import('./explain').then((m) => m.requestExplain(p.id));
  });
  c.on('ui.command', (p: UiCommand) => void applyUiCommand(p));
  c.connect();
}

/** project.get returns {document, ...} on the real engine; the bare document is accepted too. */
async function getProject(): Promise<Project> {
  const r = await rpc<any>('project.get');
  if (r && r.document) set({ revision: r.revision ?? null, savedRevision: r.saved_revision ?? null, projectPath: r.path ?? null });
  return (r && r.document ? r.document : r) as Project;
}
/** Engine-side history (contract r13): cursor = number of applied entries. */
export async function refreshHistory() {
  try { set({ history: await rpc('history.list') }); } catch { set({ history: null }); }
}
export async function undo() {
  try { const r = await rpc<{ label: string }>('history.undo'); toast(`Undid ${r.label}`); } catch (e) { fail(e, 'undo'); }
}
export async function redo() {
  try { const r = await rpc<{ label: string }>('history.redo'); toast(`Redid ${r.label}`); } catch (e) { fail(e, 'redo'); }
}
export async function refreshAll() {
  try {
    const prev = get().project ? { path: get().projectPath, name: get().project!.name } : null;
    const project = await getProject();
    // a different project (opened from the engine side, an agent, another client): the old result, its field
    // overlay and the camera belong to the old one (manager: the torch's temperatures stayed drawn over the rocket)
    if (prev && (prev.path !== get().projectPath || prev.name !== project.name)) { resetView(); set({ resultId: null, cameraWish: null }); }
    const activePart = get().activePart && project.parts.some((p) => p.id === get().activePart) ? get().activePart : project.parts[0]?.id ?? null;
    set({ project, activePart });
    switchThread();
    // shapes for every part: about 2.8 s per 5120-triangle mesh part, so a project of several says how far it got
    // (each call is under the engine's own announcement threshold, the sum is not)
    const n = project.parts.length; let k = 0;
    const loadMsg = () => `Loading shapes: ${k} of ${n} parts`;
    if (n > 1) set((s) => ({ engineWaits: { ...s.engineWaits, 'load:': { op: 'load', message: loadMsg(), started: Date.now(), quiet_ms: 1000 } } }));
    try {
      await Promise.all(project.parts.map((p) => tessellatePart(p.id).finally(() => {
        k++;
        if (n > 1) set((s) => (s.engineWaits['load:'] ? { engineWaits: { ...s.engineWaits, 'load:': { ...s.engineWaits['load:'], message: loadMsg() } } } : {}));
      })));
    } finally {
      set((s) => { const w = { ...s.engineWaits }; delete w['load:']; return { engineWaits: w }; });
    }
    const gone = Object.keys(get().meshes).filter((id) => !project.parts.some((p) => p.id === id));
    if (gone.length) set((s) => { const m = { ...s.meshes }; gone.forEach((g) => delete m[g]); return { meshes: m }; });
    await refreshStudies();
    // a live fit (or an agent's camera) is kept across rebuilds; a project switch clears it first (ux review: the torch
    // example opened framed for the previous project)
    if (!get().cameraWish) fitAll();
  } catch (e) { fail(e, 'loading project'); }
}

async function onProjectChanged(p: { parts?: string[]; reason?: string; revision?: number }) {
  // what-if results are dropped by the engine on any project change (r37): leave one rather than show a stale scratch
  if (get().resultId?.includes('~whatif-')) { void backToModelResult(); toast('The model changed, so the what-if result was dropped.'); }
  if (typeof p.revision === 'number') set({ revision: p.revision });
  void refreshHistory();
  try {
    const project = await getProject();
    set({ project });
    // contract r21: project.changed names every part whose geometry or consumed_by changed
    const parts = p.parts?.length ? [...p.parts] : project.parts.map((q) => q.id);
    await Promise.all(parts.filter((id) => project.parts.some((q) => q.id === id)).map(tessellatePart));
    set((s) => { const m = { ...s.meshes }; for (const id of Object.keys(m)) if (!project.parts.some((q) => q.id === id)) delete m[id]; return { meshes: m }; });
    // face indices may have shifted: re-pick the selection rather than trust it
    const sel = get().selection;
    if (sel && parts.includes(sel.part)) set({ selection: null });
    if (p.reason === 'study' || p.reason === 'param' || p.reason === 'history') await refreshStudies();
  } catch (e) { fail(e, 'refreshing after change'); }
}

export async function tessellatePart(part: string) {
  const upto = get().scrub[part] ?? undefined;
  const t = await rpc<Tessellation>('geometry.tessellate', upto ? { part, upto } : { part });
  set((s) => ({ meshes: { ...s.meshes, [part]: t } }));
}

// ---------- selection / ui.report ----------
let reportTimer: ReturnType<typeof setTimeout> | null = null;
let lastCamera: { position: Vec3; target: Vec3 } | null = null;
export function reportCamera(position: Vec3, target: Vec3) { lastCamera = { position, target }; scheduleReport(); }
function scheduleReport() {
  if (reportTimer) clearTimeout(reportTimer);
  reportTimer = setTimeout(() => {
    const sel = get().selection;
    // metres on the wire; the viewport works in millimetres
    const cam = lastCamera && { position: lastCamera.position.map((x) => x / 1000), target: lastCamera.target.map((x) => x / 1000) };
    rpc('ui.report', { selection: sel ? [{ part: sel.part, face_index: sel.face_index, ref: sel.pick?.ref }] : [], camera: cam }).catch(() => {});
  }, 400);
}

export async function selectFace(f: FaceRef | null) {
  if (!f) { set({ selection: null, faceMulti: null }); scheduleReport(); return; }
  set({ selection: f, activePart: f.part, faceMulti: null });
  try {
    const pick = await rpc<Pick>('geometry.pick', f);
    const cur = get().selection;
    if (cur && cur.part === f.part && cur.face_index === f.face_index) set({ selection: { ...f, pick } });
  } catch (e) { fail(e, 'pick'); }
  scheduleReport();
}

// ---------- features ----------
export async function addFeature(part: string, feature: Record<string, unknown>) {
  try {
    const r = await rpc<{ id: string; part?: string }>('feature.add', { part, feature });
    // contract 23.4: mode "new_part" answers with the part it made
    if (r.part && r.part !== part) { toast(`Made part ${r.part} (${feature.op} ${r.id})`); set({ activePart: r.part, selection: null }); }
    else toast(`Added ${feature.op} ${r.id}`);
    return r.id;
  } catch (e) { fail(e, `${feature.op}`); return null; }
}
export async function updateFeature(part: string, id: string, patch: Record<string, unknown>) {
  try { await rpc('feature.update', { part, id, patch }); return true; } catch (e) { fail(e, `editing ${id}`); return false; }
}
export async function deleteFeature(part: string, id: string) {
  try { await rpc('feature.delete', { part, id }); } catch (e) { fail(e, `deleting ${id}`); }
}
export async function setParam(name: string, value: string) {
  try {
    const r = await rpc<{ warnings?: unknown[] }>('param.set', { name, value });
    // section 44: a centre-placed hole that moved with its face says so here; the hole's Edit offers the fix
    for (const w of r?.warnings ?? []) toast(warnText(w));
    return true;
  } catch (e) { fail(e, `parameter ${name}`); return false; }
}
export async function setScrub(part: string, upto: string | null) {
  set((s) => ({ scrub: { ...s.scrub, [part]: upto }, selection: null }));
  try { await tessellatePart(part); } catch (e) { fail(e, 'rolling back history'); }
}
export async function addPart(id: string, material?: string) {
  try { await rpc('part.add', { part: id, material }); set({ activePart: id }); } catch (e) { fail(e, 'new part'); }
}

// ---------- sketch ----------
let preSketchCamera: { position: Vec3; target: Vec3 } | null = null;
function restoreCamera() {
  if (preSketchCamera) wishCamera({ ...preSketchCamera, up: [0, 0, 1] });
  preSketchCamera = null;
}
/** part1, part2, ... the first id not taken. */
export function freePartId(taken: string[]): string { let n = 1; while (taken.includes(`part${n}`)) n++; return `part${n}`; }
export function startSketch(plane: string, frameMetres: Frame) {
  const part = get().activePart ?? get().project?.parts[0]?.id;
  if (!part) {
    // an empty project: make the part the sketch will belong to, then sketch (ux review: "Create a part first")
    const id = freePartId([]);
    void addPart(id).then(() => { if (get().activePart === id) { toast(`Made ${id} for this sketch; pick its material in the panel when you like.`); startSketch(plane, frameMetres); } });
    return;
  }
  preSketchCamera = lastCamera;
  const sel = get().selection;
  set({ sketch: { part, plane, frame: frameMetres, shapes: [] }, tool: 'rect', selection: null });
  const o = frameMetres.origin.map((x) => x * 1000) as Vec3, n = frameMetres.normal;
  let dist: number;
  const faceBox = sel && sel.pick?.ref === plane ? boxOfFaces(sel.part, [sel.face_index]) : null;
  if (faceBox) {
    // on a face: frame the face (parts are see-through while sketching, so nothing can hide it);
    // an 8 mm nozzle tip framed for the whole torch was ~40 px across (walkthrough take)
    const size = Math.max(...[0, 1, 2].map((a) => faceBox[1][a] - faceBox[0][a]));
    dist = Math.max(30, size * 3);
  } else {
    // on a named plane: stand back far enough to clear the whole model along the normal
    let box: [Vec3, Vec3] | null = null;
    for (const id of Object.keys(get().meshes)) box = union(box, boxOfFaces(id, null));
    const reach = box ? Math.max(...[0, 1, 2].map((a) => Math.max(Math.abs(box![0][a] - o[a]), Math.abs(box![1][a] - o[a])))) : 0;
    dist = Math.max(160, reach * 2.2);
  }
  // look straight down the plane normal; keep the sketch's x axis pointing right
  const up = cross(n, frameMetres.x_dir);
  wishCamera({ target: o, position: [o[0] + n[0] * dist, o[1] + n[1] * dist, o[2] + n[2] * dist], up });
}
export function addSketchShape(s: SketchShape) { set((st) => (st.sketch ? { sketch: { ...st.sketch, shapes: [...st.sketch.shapes, s] } } : {})); }
export function updateSketchShape(i: number, s: SketchShape) { set((st) => (st.sketch ? { sketch: { ...st.sketch, shapes: st.sketch.shapes.map((x, j) => (j === i ? s : x)) } } : {})); }
export function undoSketchShape() { set((st) => (st.sketch ? { sketch: { ...st.sketch, shapes: st.sketch.shapes.slice(0, -1) } } : {})); }
export function cancelSketch() { set({ sketch: null, tool: 'select' }); restoreCamera(); }
const mmStr = (x: number) => `${Number(x.toFixed(3))} mm`;
export function shapeToContract(s: SketchShape) {
  const e = s.expr ?? {};
  if (s.type === 'rect') return { type: 'rect', c: s.c.map(mmStr), w: e.w ?? mmStr(s.w), h: e.h ?? mmStr(s.h) };
  if (s.type === 'circle') return { type: 'circle', c: s.c.map(mmStr), r: e.r ?? mmStr(s.r) };
  if (e.len) {
    // a bound line length keeps its direction: b = a + unit * (len)
    const L = Math.hypot(s.b[0] - s.a[0], s.b[1] - s.a[1]) || 1;
    const u = [(s.b[0] - s.a[0]) / L, (s.b[1] - s.a[1]) / L];
    return { type: 'line', a: s.a.map(mmStr), b: [0, 1].map((k) => `${mmStr(s.a[k])} + ${Number(u[k].toFixed(6))}*(${e.len})`) };
  }
  return { type: 'line', a: s.a.map(mmStr), b: s.b.map(mmStr) };
}
export async function finishSketch() {
  const sk = get().sketch;
  if (!sk) return;
  if (!sk.shapes.length) { cancelSketch(); return; }
  const id = await addFeature(sk.part, { op: 'sketch', plane: sk.plane, shapes: sk.shapes.map(shapeToContract) });
  if (id) { set({ sketch: null, tool: 'select' }); restoreCamera(); }
}

// ---------- camera ----------
export function wishCamera(w: Omit<CameraWish, 'seq'>) { set({ cameraWish: { ...w, seq: ++camSeq } }); }
function boxOfFaces(part: string, faces: number[] | null): [Vec3, Vec3] | null {
  const t = get().meshes[part];
  if (!t) return null;
  const min: Vec3 = [Infinity, Infinity, Infinity], max: Vec3 = [-Infinity, -Infinity, -Infinity];
  const want = faces && new Set(faces);
  for (let tri = 0; tri < t.face_ids.length; tri++) {
    if (want && !want.has(t.face_ids[tri])) continue;
    for (let k = 0; k < 3; k++) {
      const vi = t.indices[tri * 3 + k];
      for (let a = 0; a < 3; a++) { const x = t.positions[vi * 3 + a] * 1000; min[a] = Math.min(min[a], x); max[a] = Math.max(max[a], x); }
    }
  }
  return Number.isFinite(min[0]) ? [min, max] : null;
}
function union(a: [Vec3, Vec3] | null, b: [Vec3, Vec3] | null): [Vec3, Vec3] | null {
  if (!a) return b; if (!b) return a;
  return [a[0].map((x, i) => Math.min(x, b[0][i])) as Vec3, a[1].map((x, i) => Math.max(x, b[1][i])) as Vec3];
}
export function fitAll() {
  let box: [Vec3, Vec3] | null = null;
  for (const part of Object.keys(get().meshes)) box = union(box, boxOfFaces(part, null));
  if (box) wishCamera({ fitBox: box });
}
/** Look along `dir` (from the camera towards the model) and fit everything. */
export function viewFrom(dir: Vec3, up: Vec3 = [0, 0, 1]) {
  let box: [Vec3, Vec3] | null = null;
  for (const part of Object.keys(get().meshes)) box = union(box, boxOfFaces(part, null));
  if (box) wishCamera({ fitBox: box, dir: [-dir[0], -dir[1], -dir[2]], up });
}
export function regionFaces(name: string): FaceRef[] {
  const out: FaceRef[] = [];
  for (const [part, t] of Object.entries(get().meshes)) for (const fi of t.regions?.[name] ?? []) out.push({ part, face_index: fi });
  return out;
}

// ---------- ui.* from the engine (agents driving the UI) ----------
export async function applyUiCommand(cmd: UiCommand) {
  const a: any = cmd.args ?? {};
  const toFaces = (): FaceRef[] => [...(a.faces ?? []), ...((a.regions ?? []) as string[]).flatMap(regionFaces)];
  switch (cmd.command) {
    case 'camera': {
      if (a.fit) {
        const box = get().meshes[a.fit] ? boxOfFaces(a.fit, null)
          : regionFaces(a.fit).reduce<[Vec3, Vec3] | null>((b, f) => union(b, boxOfFaces(f.part, [f.face_index])), null);
        if (box) wishCamera({ fitBox: box }); else toast(`ui.camera: nothing called "${a.fit}"`, 'error');
      } else {
        const m = (v?: Vec3) => v && (v.map((x) => x * 1000) as Vec3);
        wishCamera({ position: m(a.position), target: m(a.target), up: a.up });
      }
      break;
    }
    case 'highlight':
      if (a.clear) set({ highlights: [] });
      if (a.faces || a.regions) {
        const faces = toFaces();
        if (!faces.length && a.regions?.length) toast(`ui.highlight: region ${a.regions.join(', ')} has no faces in view`, 'error');
        set((s) => ({ highlights: [...s.highlights, { faces, color: a.color || '#f5b83d', label: a.label }] }));
      }
      break;
    case 'select': {
      const faces = toFaces();
      await selectFace(faces[0] ?? null);
      break;
    }
    case 'show_result':
      set({ activeStudy: parentStudy(a.study), showResult: true });
      await loadResult(a.study, { fit: false }); // an agent's own ui.camera wins
      if (typeof a.time === 'number') {
        const f = Object.values(get().fields)[0];
        if (f) set({ timeIndex: nearest(f.info.times, a.time) });
      }
      break;
    default:
      console.warn('[anvil] unknown ui.command', cmd);
  }
}
const nearest = (arr: number[], x: number) => arr.reduce((best, v, i) => (Math.abs(v - x) < Math.abs(arr[best] - x) ? i : best), 0);

// ---------- studies & results ----------
/** Stop a running solve (study.cancel, being added by the engine builder). An engine without it says so plainly. */
export async function cancelSolve(id: string) {
  try {
    await rpc('study.cancel', { id });
    set((s) => { const pr = { ...s.progress }; delete pr[id]; return { progress: pr }; });
    toast(`Cancelled the ${id} solve. The last finished result, if any, is unchanged.`);
  } catch (e) {
    const m = (e as Error).message;
    toast(/not found|not_supported|-32601/i.test(m) ? 'This engine cannot cancel a solve yet (study.cancel is coming); it will finish on its own.' : `Could not cancel: ${m}`, 'error');
  }
}
export async function refreshStudies() {
  try {
    const r = await rpc<any>('study.list');
    const studies: StudySummary[] = Array.isArray(r) ? r : r?.studies ?? [];
    set({ studies });
    if (get().activeStudy && !studies.some((x) => x.id === get().activeStudy)) set({ activeStudy: null, result: null, fields: {}, activeField: null, study: null });
    const active = get().activeStudy;
    if (!active && studies.length) { set({ activeStudy: studies[0].id }); if (studies[0].has_result) await loadResult(studies[0].id); }
  } catch (e) { fail(e, 'listing studies'); }
}
export async function selectStudy(id: string) {
  set({ activeStudy: id, resultId: null, result: null, fields: {}, activeField: null, timeIndex: 0, study: null });
  try { const r = await rpc<any>('study.get', { id }); set({ study: (r?.study ?? r) as Study }); } catch { /* optional */ }
  const s = get().studies.find((x) => x.id === id);
  if (s?.has_result) await loadResult(id);
}
export async function solveStudy(id: string) {
  set((s) => ({ progress: { ...s.progress, [id]: { fraction: 0, message: 'validating' } }, invalid: null }));
  const clear = () => set((s) => { const p = { ...s.progress }; delete p[id]; return { progress: p }; });
  try {
    const v = await rpc<{ valid?: boolean; ok?: boolean; errors?: { where?: string; message: string; hint?: string }[]; warnings?: unknown[] }>('study.validate', { id });
    if (v && (v.valid === false || v.ok === false)) {
      const errs = (v.errors ?? []).map((e) => `${e.where ? `${e.where}: ` : ''}${e.message}${e.hint ? ` (${e.hint})` : ''}`);
      set({ invalid: { study: id, errors: errs.length ? errs : ['the engine gave no detail'] } });
      clear(); return;
    }
    for (const w of v?.warnings ?? []) toast(warnText(w));
    // contract section 10: solve replies at start; study.done finishes it (handled in connect())
    const r = await rpc<any>('study.solve', { id });
    if (r && r.status && !r.started) { clear(); await loadResult(id); await refreshStudies(); }
    else set({ activeStudy: id });
  } catch (e) { fail(e, `solving ${id}`); clear(); }
}
export async function deleteStudy(id: string) {
  try {
    await rpc('study.delete', { id });
    if (get().activeStudy === id) set({ activeStudy: null, result: null, fields: {}, activeField: null, study: null });
    toast(`Deleted study ${id}`);
    await refreshStudies();
  } catch (e) { fail(e, `deleting ${id}`); }
}
export async function loadResult(id: string, opts: { fit?: boolean } = {}) {
  try {
    const result = await rpc<Result>('study.result', { id });
    const fields: Record<string, LoadedField> = {};
    await Promise.all(Object.entries(result.fields ?? {}).map(async ([name, info]) => {
      const { data_b64 } = await rpc<{ data_b64: string }>('study.field', { id, quantity: name });
      // a mode field steps over modes (r32); the scrubber, probes and plots index steps, so give them the mode numbers
      const norm = info.axis === 'modes' ? { ...info, times: stepsOf(info) } : info;
      fields[name] = { name, info: norm, blob: parseFieldBlob(base64ToArrayBuffer(data_b64)) };
    }));
    // complex fields come as X.re / X.im / X.abs; phase is derived here (degrees, wraps at ±180)
    for (const g of fieldGroups(Object.keys(fields))) {
      if (!g.members || g.members.phase) continue;
      const re = fields[g.members.re], im = fields[g.members.im];
      const blob = re && im ? phaseBlob(re.blob, im.blob) : null;
      if (blob) fields[`${g.label}.phase`] = { name: `${g.label}.phase`, info: { ...re.info, unit: 'deg', range: [-180, 180] }, blob, derived: true };
    }
    const first = Object.keys(fields).find((n) => !/\.(re|im|phase)$/.test(n)) ?? Object.keys(fields)[0] ?? null;
    const keep = get().activeField && fields[get().activeField!] ? get().activeField : first;
    const steps = first ? fields[first].blob.timeSteps : 1;
    set({ probes: [], sectionBlob: null });
    // transients open on the last time; mode results open on mode 1 (the lowest frequency)
    const modal = keep ? fields[keep].info.axis === 'modes' : false;
    // a what-if result (r37) belongs to its parent study: the parent stays selected, the scratch id is what was loaded
    set({ activeStudy: parentStudy(id), resultId: id, result, fields, activeField: keep, timeIndex: modal ? 0 : Math.min(get().timeIndex, steps - 1) || steps - 1 });
    // the whole model stays in view when a result opens; the heatmap is on one part of it
    if (keep && opts.fit !== false) fitAll();
    if (!get().study || get().study?.id !== id) rpc<any>('study.get', { id }).then((r) => set({ study: (r?.study ?? r) as Study })).catch(() => {});
  } catch (e) { fail(e, `loading result ${id}`); }
}

// ---------- ask ----------
let askSeq = 0;
// Bounds on the conversation, so a long session or a runaway answer cannot grow the renderer without
// limit (ux review: the renderer hit its 4 GB heap; the cause was a Markdown loop, these are the second guard).
export const ASK_LIMITS = { entries: 50, steps: 200, text: 200_000 };
const clip = (t: string) => (t.length > ASK_LIMITS.text ? `${t.slice(0, ASK_LIMITS.text)}\n\n[answer cut at ${ASK_LIMITS.text.toLocaleString('en-US')} characters]` : t);
export function askAppend(id: number, patch: Partial<AskEntry>, appendText?: string) {
  set((s) => ({ ask: s.ask.map((a) => (a.id === id ? { ...a, ...patch, ...(patch.final !== undefined ? { final: clip(patch.final) } : {}), text: clip(appendText !== undefined ? a.text + appendText : patch.text ?? a.text) } : a)) }));
  saveThread();
}
export function askStart(question: string, kind: AskEntry['kind'] = 'ask') {
  const id = ++askSeq;
  set((s) => ({ ask: [...s.ask, { id, started: Date.now(), kind, question, text: '', steps: [], proposals: [], state: 'running' as const }].slice(-ASK_LIMITS.entries) }));
  return id;
}
export function askStep(id: number, step: string) { set((s) => ({ ask: s.ask.map((a) => (a.id === id ? { ...a, steps: [...a.steps, step].slice(-ASK_LIMITS.steps) } : a)) })); }

// One conversation per project, kept on this computer (text only: no pictures, no live handles).
const THREADS = 'anvil.threads.v1';
// only a saved project has a thread to come back to: two unsaved "untitled" projects must not share one
const threadKey = () => get().projectPath;
let threadOf: string | null = null;
const memThreads: Record<string, AskEntry[]> = {}; // this session; localStorage carries them across launches when it works
function readThreads(): Record<string, AskEntry[]> { try { return JSON.parse(globalThis.localStorage?.getItem(THREADS) ?? '{}'); } catch { return {}; } }
function saveThread() {
  const k = threadOf; if (!k) return;
  const keep = get().ask.filter((a) => a.state !== 'running').map(({ cancel: _c, snapshot: _s, ...a }) => ({ ...a, proposals: a.proposals.map((c) => ({ ...c, state: c.state === 'applying' ? 'open' as const : c.state })) }));
  memThreads[k] = keep;
  try { const all = readThreads(); all[k] = keep; globalThis.localStorage?.setItem(THREADS, JSON.stringify(all)); } catch { /* storage full or blocked: the thread lasts this session */ }
}
/** A new project starts an empty conversation, whatever the last one was. */
function parkThread() { if (threadOf) saveThread(); threadOf = null; set({ ask: [], askDrawer: false }); }
/** Called when the open project may have changed: park this thread, bring back that project's. */
export function switchThread() {
  const k = threadKey();
  if (k === threadOf) return;
  if (threadOf) saveThread();
  threadOf = k;
  const back = k ? memThreads[k] ?? readThreads()[k] ?? [] : [];
  askSeq = Math.max(askSeq, ...back.map((a) => a.id));
  set({ ask: back, askDrawer: false });
}

function cross(a: Vec3, b: Vec3): Vec3 { return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]; }

// ---------- result reading: probes, section ----------
let probeSeq = 0;
export function addProbe(p: Omit<Probe, 'id'>) { set((s) => ({ probes: [...s.probes, { ...p, id: ++probeSeq }].slice(-6) })); }
export function removeProbe(id: number) { set((s) => ({ probes: s.probes.filter((p) => p.id !== id) })); }
export function clearProbes() { set({ probes: [] }); }

/** Plane of the current section, in metres (the wire unit). The kept side is opposite the normal. */
export function sectionPlane(sec: SectionState): { origin: Vec3; normal: Vec3 } {
  const a = { x: 0, y: 1, z: 2 }[sec.axis];
  const origin: Vec3 = [0, 0, 0]; origin[a] = sec.offset / 1000;
  const normal: Vec3 = [0, 0, 0]; normal[a] = sec.flip ? -1 : 1;
  return { origin, normal };
}
export function setSection(sec: SectionState | null) {
  set({ section: sec });
  if (!sec) set({ sectionBlob: null, sectionStatus: 'idle', probes: get().probes.filter((p) => p.source !== 'section') });
}
/** Ask the engine for the interior cut (contract r13 study.section). Called on release, not per frame. */
export async function fetchSection() {
  const { section, activeField } = get();
  const activeStudy = get().resultId ?? get().activeStudy; // a what-if's interior is its own scratch result
  if (!section || !activeStudy || !activeField) return;
  const plane = sectionPlane(section);
  const key = `${activeStudy}/${activeField}/${plane.origin.join(',')}/${plane.normal.join(',')}`;
  if (get().sectionBlob?.key === key) return;
  set({ sectionStatus: 'loading', probes: get().probes.filter((p) => p.source !== 'section') });
  try {
    const { data_b64 } = await rpc<{ data_b64: string }>('study.section', { id: activeStudy, quantity: activeField, plane });
    if (get().section !== section) return;
    set({ sectionBlob: { key, blob: parseFieldBlob(base64ToArrayBuffer(data_b64)) }, sectionStatus: 'idle' });
  } catch (e) {
    const unsupported = e instanceof RpcError && (e.code === -32601 || e.kind === 'not_supported');
    set({ sectionBlob: null, sectionStatus: unsupported ? 'unsupported' : 'error' });
    if (!unsupported) fail(e, 'section');
  }
}

// ---------- proposals (agent.done.final.proposals, agreed with the agent layer) ----------
function setCard(entryId: number, pid: string, patch: Partial<ProposalCard>) {
  set((s) => ({ ask: s.ask.map((a) => (a.id !== entryId ? a : { ...a, proposals: a.proposals.map((c) => (c.p.id === pid ? { ...c, ...patch } : c)) })) }));
}
async function revalidateAll(): Promise<string> {
  const r = await rpc<any>('study.list');
  const studies: StudySummary[] = Array.isArray(r) ? r : r?.studies ?? [];
  const bad: string[] = [];
  for (const st of studies) {
    const v = await rpc<any>('study.validate', { id: st.id }).catch((e) => ({ valid: false, errors: [{ message: String(e.message ?? e) }] }));
    if (v.valid === false) bad.push(`${st.id}: ${(v.errors ?? []).map((e: any) => e.message).join('; ')}`);
  }
  if (!studies.length) return 'No studies to re-validate.';
  return bad.length ? `Applied, but ${bad.length} of ${studies.length} ${studies.length === 1 ? 'study does' : 'studies do'} not validate: ${bad.join(' | ')}` : `Applied. ${studies.length === 1 ? 'The study still validates' : `All ${studies.length} studies still validate`}.`;
}
export async function applyProposal(entryId: number, pid: string, startRun: (kind: 'research' | 'advise', q: string) => void) {
  const entry = get().ask.find((a) => a.id === entryId);
  const card = entry?.proposals.find((c) => c.p.id === pid);
  if (!entry || !card || card.state === 'applying') return;
  const p = card.p;
  setCard(entryId, pid, { state: 'applying', message: undefined });
  try {
    if (p.kind === 'calls') {
      for (const [i, c] of p.calls.entries()) {
        try {
          if (REFUSING_DELETES.has(c.method)) {
            const params = (c.params ?? {}) as Record<string, unknown>;
            const done = await deleteWithReferences((m, q) => rpc<{ removed?: Reference[] }>(m, q), c.method, params, String(params.part ?? params.id ?? 'This'));
            if (done === null) throw new Error('cancelled: what uses it was left in place');
            if (done?.removed?.length) toast(`${String(params.part ?? params.id)} went, and with it: ${done.removed.map(referenceText).join('; ')}`);
          } else await rpc(c.method, c.params);
        }
        catch (e) { throw new Error(`step ${i + 1} of ${p.calls.length} (${c.method}) failed: ${(e as Error).message}${i ? '; earlier steps were applied' : ''}`); }
      }
      setCard(entryId, pid, { state: 'applied', message: await revalidateAll() });
    } else if (p.kind === 'study_patch') {
      const { applyPatch } = await import('../lib/jsonpatch');
      const r = await rpc<any>('study.get', { id: p.study });
      const doc = r?.study ?? r;
      const next = applyPatch(doc, p.patch);
      await rpc('study.put', { study: next });
      const v = await rpc<any>('study.validate', { id: p.study });
      if (v.valid === false) setCard(entryId, pid, { state: 'failed', message: `Patched, but ${p.study} does not validate: ${(v.errors ?? []).map((e: any) => `${e.where ? `${e.where}: ` : ''}${e.message}`).join('; ')}` });
      else setCard(entryId, pid, { state: 'applied', message: `Applied to ${p.study}; it validates${(v.warnings ?? []).length ? ` with ${v.warnings.length} warning(s)` : ''}. Solve it again to see the effect.` });
      await refreshStudies();
    } else if (p.kind === 'circuits_calls') {
      // the circuits service's own calls (circuitsd, ws 7880), in order, stopping at the first error, as the engine's kind does
      const allowed = new Set(['fw.write', 'fw.build', 'wiring.op', 'wiring.undo', 'wiring.redo', 'link.push']);
      const { crpc, loadWiring } = await import('./circuits');
      for (const [i, c] of p.calls.entries()) {
        if (!allowed.has(c.method)) throw new Error(`step ${i + 1} (${c.method}) is not a call the circuits service accepts from a proposal`);
        const params = c.method === 'link.push' ? { ...(c.params as object), engine: get().client?.url } : c.params;
        try { await crpc(c.method, params); }
        catch (e) { throw new Error(`step ${i + 1} of ${p.calls.length} (${c.method}) failed: ${(e as Error).message}${i ? '; earlier steps were applied' : ''}`); }
      }
      await loadWiring();
      if (p.calls.some((c) => c.method === 'link.push')) await refreshAll();
      setCard(entryId, pid, { state: 'applied', message: `Applied ${p.calls.length} ${p.calls.length === 1 ? 'step' : 'steps'} on the electronics side.` });
    } else if (p.kind === 'advise') {
      startRun('advise', p.need);
      setCard(entryId, pid, { state: 'applied' });
    } else if (p.kind === 'research') {
      startRun('research', p.question);
      setCard(entryId, pid, { state: 'applied', message: 'Research started below.' });
    }
  } catch (e) {
    setCard(entryId, pid, { state: 'failed', message: (e as Error).message });
  }
}
export function dismissProposal(entryId: number, pid: string, reject: (runId: string, id: string) => void) {
  const entry = get().ask.find((a) => a.id === entryId);
  setCard(entryId, pid, { state: 'dismissed' });
  if (entry?.runId) reject(entry.runId, pid);
}

// ---------- project files (native dialogs via the Electron bridge) ----------
const bridge = () => (globalThis as any).window?.anvil;
/**
 * Unsaved changes: the revision differs from the last saved one. A project
 * that was never saved (saved_revision null) only counts once it has edits in
 * its history, so a fresh "New" does not nag.
 */
/** What to call the project: its file's name once saved ("bracket"), else the document's name. */
export function projectTitle(s: { project: Project | null; projectPath: string | null }): string {
  const file = s.projectPath?.split('/').pop()?.replace(/\.anvil\.json$|\.json$/, '');
  return file || s.project?.name || 'untitled';
}
export const isDirtyState = (s: State) => (s.revision === null ? false : s.savedRevision === null ? (s.history?.cursor ?? 0) > 0 : s.revision !== s.savedRevision);
const isDirty = () => isDirtyState(get());
/** Before replacing the open project: ask to save unsaved changes. Returns false to abort. */
async function settleUnsaved(): Promise<boolean> {
  if (!isDirty()) return true;
  const b = bridge();
  if (!b?.confirmDiscard) return true;
  const choice = await b.confirmDiscard(get().project?.name ?? 'this project');
  if (choice === 'cancel') return false;
  if (choice === 'save') return await saveProject();
  return true;
}
function resetView() {
  set({ selection: null, scrub: {}, result: null, fields: {}, activeField: null, activeStudy: null, study: null, probes: [], section: null, sectionBlob: null, highlights: [], resultsDrawer: false, askDrawer: false });
}
export async function newProject() {
  if (!(await settleUnsaved())) return;
  try { await rpc('project.new', {}); resetView(); parkThread(); set({ cameraWish: null }); await refreshAll(); toast('New project'); } catch (e) { fail(e, 'new project'); }
}
export async function openProject() {
  if (!(await settleUnsaved())) return;
  const path = await bridge()?.openDialog?.();
  if (!path) return;
  try { await rpc('project.open', { path }); resetView(); set({ cameraWish: null }); await refreshAll(); toast(`Opened ${path.split('/').pop()}`); } catch (e) { fail(e, 'open'); }
}
/** Open a bundled example as a temporary copy (Electron only); Save as keeps it somewhere real. */
export async function openExample(name: string) {
  if (!(await settleUnsaved())) return;
  const path = await (bridge() as { example?: (n: string) => Promise<string | null> } | null)?.example?.(name);
  if (!path) { toast(`The ${name} example is not available here.`, 'error'); return; }
  try { await rpc('project.open', { path }); resetView(); set({ cameraWish: null }); await refreshAll(); toast(`Opened the ${name} example (a copy; Save as to keep it)`); } catch (e) { fail(e, 'open the example'); }
}
export async function saveProject(as = false): Promise<boolean> {
  let path = get().projectPath;
  if (as || !path) {
    path = await bridge()?.saveDialog?.(path ?? `${get().project?.name ?? 'untitled'}.anvil.json`);
    if (!path) return false;
  }
  try {
    const r = await rpc<{ path: string }>('project.save', { path });
    await getProject().then((project) => set({ project }));
    toast(`Saved ${String(r?.path ?? path).split('/').pop()}`);
    return true;
  } catch (e) { fail(e, 'save'); return false; }
}

// ---------- transform (move/rotate gizmo) ----------
const fmtMm = (x: number) => `${Number(x.toFixed(3))} mm`;
/**
 * Commit a gizmo drag as a transform feature. A plain move right after a plain
 * move on the same part folds into that feature instead of adding a new one.
 */
export async function commitTransform(part: string, t: { translate?: Vec3; rotate?: { axis: Vec3; origin: Vec3; angle: number } }) {
  const p = get().project?.parts.find((q) => q.id === part);
  const last = p?.features[p.features.length - 1];
  const scrubbed = !!get().scrub[part];
  try {
    if (t.translate && !t.rotate && !scrubbed && last?.op === 'transform' && !last.rotate && Array.isArray(last.translate)) {
      const prev = (last.translate as string[]).map((v) => Number(String(v).replace(/\s*mm$/, '')));
      if (prev.every(Number.isFinite) && (last.translate as string[]).every((v) => /^-?[\d.e+-]+\s*mm$/.test(String(v)))) {
        await rpc('feature.update', { part, id: last.id, patch: { translate: prev.map((x, i) => fmtMm(x + t.translate![i])) } });
        return;
      }
    }
    const feature: Record<string, unknown> = { op: 'transform' };
    if (t.rotate) feature.rotate = { axis: t.rotate.axis, origin: t.rotate.origin.map(fmtMm), angle: `${Number(t.rotate.angle.toFixed(4))} deg` };
    if (t.translate) feature.translate = t.translate.map(fmtMm);
    await addFeature(part, feature);
  } catch (e) { fail(e, 'transform'); }
  finally { set({ transformPreview: null }); }
}

// ---------- edges (contract r19 section 18) ----------
export async function selectEdge(part: string, edge_index: number, add: boolean) {
  const cur = get().edgeSel;
  let edges = add && cur?.part === part ? [...cur.edges] : [];
  const i = edges.findIndex((e) => e.edge_index === edge_index);
  if (i >= 0) edges.splice(i, 1); else edges.push({ edge_index });
  set({ edgeSel: edges.length ? { part, edges } : null, selection: null, activePart: part });
  if (i >= 0) return;
  try {
    const pick = await rpc<EdgePick>('geometry.pick_edge', { part, edge_index });
    set((s) => (s.edgeSel?.part === part ? { edgeSel: { part, edges: s.edgeSel.edges.map((e) => (e.edge_index === edge_index ? { ...e, pick } : e)) } } : {}));
  } catch (e) { fail(e, 'edge pick'); }
}
export async function applyEdgeOp(kind: 'fillet' | 'chamfer', size: number) {
  const sel = get().edgeSel;
  if (!sel) return;
  const refs = sel.edges.map((e) => e.pick?.ref).filter(Boolean) as string[];
  if (!refs.length) { toast('Edges are still being identified, try again', 'error'); return; }
  const v = `${Number(size.toFixed(3))} mm`;
  const id = await addFeature(sel.part, kind === 'fillet' ? { op: 'fillet', edges: refs, r: v } : { op: 'chamfer', edges: refs, d: v });
  if (id) set({ edgeSel: null, hoverEdge: null });
}

// ---------- measure tool ----------
const dot3 = (a: number[], b: number[]) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const sub3 = (a: number[], b: number[]) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const len3 = (a: number[]) => Math.hypot(a[0], a[1], a[2]);
const deg = (r: number) => (r * 180) / Math.PI;
const mmFromQty = (q?: string) => { if (!q) return null; const m = /^\s*([-+0-9.eE]+)\s*m$/.exec(q); return m ? parseFloat(m[1]) * 1000 : null; };

/** Add a picked face or edge to the measurement (two at most; a third starts over). */
/** Tab: next pick candidate under the cursor, skipping "edge" when no edge is near. */
export function cyclePick() {
  const s = get();
  let next = ((s.pickCycle + 1) % 3) as 0 | 1 | 2;
  if (next === 0 && !s.edgeCandidate) next = 1;
  set({ pickCycle: next, hoverEdge: next === 0 ? s.edgeCandidate : null });
}
export async function measurePick(mp: Omit<MeasurePick, 'pick' | 'edge'>) {
  const prev = get().measure?.picks ?? [];
  const picks: MeasurePick[] = prev.length >= 2 ? [{ ...mp }] : [...prev, { ...mp }];
  set({ measure: { picks, lines: [], busy: true } });
  try {
    for (const p of picks) {
      if (p.face_index !== undefined && !p.pick) p.pick = await rpc<Pick>('geometry.pick', { part: p.part, face_index: p.face_index });
      if (p.edge_index !== undefined && !p.edge) p.edge = await rpc<EdgePick>('geometry.pick_edge', { part: p.part, edge_index: p.edge_index });
    }
    const lines: string[] = [];
    const describeOne = (p: MeasurePick) => {
      if (p.pick) return `${p.pick.ref}: ${p.pick.surface}, area ${fmtQtyStore(p.pick.area)}`;
      if (p.edge?.circle) return `${p.edge.ref}: circle, diameter ${fmtNumStore(p.edge.circle.radius * 2000)} mm`;
      if (p.edge) return `${p.edge.ref}: ${p.edge.curve}, length ${fmtNumStore(mmFromQty(p.edge.length) ?? NaN)} mm`;
      return '';
    };
    picks.forEach((p) => lines.push(describeOne(p)));
    let partInfo: Record<string, string | string[]> | undefined;
    if (picks.length === 1) {
      partInfo = await rpc<any>('geometry.measure', { part: picks[0].part }).catch(() => undefined);
    } else {
      const [a, b] = picks;
      lines.push(`straight line between the picked points: ${fmtNumStore(len3(sub3(a.point, b.point)))} mm`);
      const ref = (p: MeasurePick) => ({ part: p.part, ...(p.face_index !== undefined ? { face: p.face_index } : {}), ...(p.edge_index !== undefined ? { edge: p.edge_index } : {}) });
      const r = await rpc<any>('geometry.measure', { a: ref(a), b: ref(b) }).catch(() => null);
      if (r?.distance) lines.push(`minimum distance (engine): ${fmtQtyStore(r.distance)}`);
      if (r?.angle !== undefined && r.angle !== null) lines.push(`angle (engine): ${typeof r.angle === 'string' ? r.angle : `${fmtNumStore(r.angle)} deg`}`);
      if (!r) {
        // older engine without two-entity measure (contract r19 item 4): same-part face distance, parallel-plane gap from frames
        const fa = a.pick?.frame, fb = b.pick?.frame;
        if (a.pick && b.pick && a.part === b.part) {
          const rr = await rpc<any>('geometry.measure', { part: a.part, faces: [a.face_index, b.face_index] }).catch(() => null);
          if (rr?.distance) lines.push(`minimum distance between the faces (engine): ${fmtQtyStore(rr.distance)}`);
        }
        if (fa && fb) {
          const c = Math.abs(dot3(fa.normal, fb.normal));
          lines.push(`angle between the faces: ${fmtNumStore(deg(Math.acos(Math.min(1, c))))} deg`);
          if (c > 0.9999 && a.part !== b.part) lines.push(`gap between the parallel planes (from face frames): ${fmtNumStore(Math.abs(dot3(fa.normal, sub3(fb.origin, fa.origin))) * 1000)} mm`);
        }
      }
    }
    set({ measure: { picks, lines, partInfo, busy: false } });
  } catch (e) { fail(e, 'measure'); set({ measure: { picks, lines: [], busy: false } }); }
}
const fmtNumStore = (x: number) => (Number.isFinite(x) ? String(Number(x.toPrecision(5))) : '?');
const fmtQtyStore = (q: string) => {
  const m = /^\s*([-+0-9.eE]+)\s*(\S*)$/.exec(q ?? '');
  if (!m) return q;
  const v = parseFloat(m[1]), u = m[2];
  if (u === 'm') return `${fmtNumStore(v * 1e3)} mm`;
  if (u === 'm**2') return `${fmtNumStore(v * 1e6)} mm²`;
  if (u === 'm**3') return `${fmtNumStore(v * 1e9)} mm³`;
  if (u === 'kg') return v < 1 ? `${fmtNumStore(v * 1e3)} g` : `${fmtNumStore(v)} kg`;
  return q;
};
export const fmtMeasureQty = fmtQtyStore;

// ---------- sensitivity sweeps (agent.sweep, contract section 11) ----------
/** Inputs a one-click sweep varies: study constants/parameters that carry a range. */
export function sweepableInputs(study: Study | null): { name: string; low: string; high: string }[] {
  const out: { name: string; low: string; high: string }[] = [];
  const add = (name: string, r: unknown) => { if (Array.isArray(r) && r.length === 2) out.push({ name, low: String(r[0]), high: String(r[1]) }); };
  for (const c of ((study as any)?.constants ?? []) as any[]) add(c.name, c.range);
  for (const [k, v] of Object.entries(((study as any)?.parameters ?? {}) as Record<string, any>)) if (v && typeof v === 'object') add(k, v.range);
  return out;
}
export async function startSweep(studyId: string, inputs: { name: string; low: string; high: string }[], n = 2) {
  const { sweep } = await import('../ask/transport');
  // the agent sweeps each input's declared range (contract r24); only the point count is ours
  const params = inputs.map((i) => (n > 2 ? `${i.name}=:${n}` : i.name));
  const total = 1 + inputs.length * n;
  set((s) => ({ sweeps: { ...s.sweeps, [studyId]: { study: studyId, params, total, points: [], state: 'running' } } }));
  const upd = (patch: Partial<SweepRun>) => set((s) => ({ sweeps: { ...s.sweeps, [studyId]: { ...s.sweeps[studyId], ...patch } } }));
  const h = await sweep(studyId, params, (ev) => {
    if (ev.kind === 'sweep_point') set((s) => ({ sweeps: { ...s.sweeps, [studyId]: { ...s.sweeps[studyId], points: [...s.sweeps[studyId].points, ev.point] } } }));
    if (ev.kind === 'sweep_start') upd({ current: { k: ev.k, n: ev.n, param: ev.param, value: ev.value, eta_s: ev.eta_s } });
    else if (ev.kind === 'unavailable') upd({ state: 'unavailable', error: ev.text });
    else if (ev.kind === 'done') upd(ev.sweep ? { state: 'done', final: ev.sweep } : { state: 'error', error: ev.text });
    else if (ev.kind === 'error') upd({ error: ev.text });
  });
  upd({ cancel: h.cancel });
}

// ---------- live previews (contract r23 section 20) ----------
let pvTimer: ReturnType<typeof setTimeout> | null = null;
let pvSeq = 0, pvInFlight = false, pvQueued: (() => void) | null = null;
/**
 * Ask the engine what `part` would look like with `feature` (null clears).
 * Debounced ~120 ms, one request in flight, the newest request wins; a
 * `busy` reply (engine solving) is retried; an engine without the method
 * marks previews unsupported and the UI keeps its own lightweight ghosts.
 */
export function requestPreview(part: string, feature: Record<string, unknown> | null, extra: { replace?: string } = {}) {
  if (pvTimer) clearTimeout(pvTimer);
  if (!feature) { pvSeq++; set({ preview: { part: '', supported: get().preview.supported } }); return; }
  if (!get().preview.supported) return;
  pvTimer = setTimeout(() => {
    const seq = ++pvSeq;
    const go = async () => {
      pvInFlight = true;
      try {
        const tess = await rpc<Tessellation>('feature.preview', { part, feature, ...extra });
        if (seq === pvSeq) set({ preview: { part, tess, supported: true } });
      } catch (e) {
        const err = e as RpcError;
        if (err.code === -32601) set({ preview: { part: '', supported: false } });
        else if (/busy/i.test(err.message)) { if (seq === pvSeq) setTimeout(() => requestPreview(part, feature, extra), 250); }
        else if (seq === pvSeq) set({ preview: { part, error: err.message, supported: true } });
      } finally {
        pvInFlight = false;
        const q = pvQueued; pvQueued = null; q?.();
      }
    };
    if (pvInFlight) pvQueued = go; else void go();
  }, 120);
}

/** <study>~whatif-<k> belongs to <study> (contract r37). */
export function parentStudy(id: string): string { const i = id.indexOf('~whatif-'); return i < 0 ? id : id.slice(0, i); }
/** Leave a what-if result: show the study's own result again, or nothing if it has none. */
export async function backToModelResult() {
  const id = get().activeStudy;
  if (!id) return;
  const s = get().studies.find((x) => x.id === id);
  if (s?.has_result) await loadResult(id);
  else set({ result: null, resultId: null, fields: {}, activeField: null });
}

// ---------- multi-select faces (design note 2) ----------
/** Shift/Ctrl-click: toggle a face in the multi-selection. Another part starts a new one (regions are per part). */
export async function toggleFace(part: string, face_index: number) {
  const cur = get().faceMulti?.part === part ? get().faceMulti! : null;
  let faces = cur ? [...cur.faces] : [];
  const sel = get().selection;
  if (!cur && sel && sel.part === part && sel.face_index !== face_index) faces.push({ face_index: sel.face_index, ref: sel.pick?.ref });
  const i = faces.findIndex((f) => f.face_index === face_index);
  if (i >= 0) faces.splice(i, 1); else faces.push({ face_index });
  if (get().faceMulti && !cur) toast(`Started a new selection on ${part}: one part at a time.`);
  set({ faceMulti: faces.length ? { part, faces } : null, selection: null, edgeSel: null, activePart: part });
  for (const f of faces.filter((x) => !x.ref)) {
    try {
      const pick = await rpc<Pick>('geometry.pick', { part, face_index: f.face_index });
      set((s) => (s.faceMulti?.part === part ? { faceMulti: { part, faces: s.faceMulti.faces.map((x) => (x.face_index === f.face_index ? { ...x, ref: pick.ref } : x)) } } : {}));
    } catch (e) { fail(e, 'pick'); }
  }
}
export function clearFaceMulti() { set({ faceMulti: null }); }

/** A region name not taken yet: body.load1, body.load2, ... */
export function freeRegionName(part: string, stem: string): string {
  const taken = get().project?.regions ?? {};
  let n = 1; while (`${part}.${stem}${n}` in taken) n++;
  return `${part}.${stem}${n}`;
}
/** Name the selected faces as one region; their stable refs joined with "|" (the engine's selector union). */
export async function nameFaces(name: string, part: string, refs: string[]): Promise<boolean> {
  try { await rpc('region.set', { name, part, select: refs.join(' | ') }); await refreshAll(); toast(`Named ${refs.length} ${refs.length === 1 ? 'face' : 'faces'} "${name}"`); return true; }
  catch (e) { fail(e, 'naming faces'); return false; }
}
/** Append a boundary condition to a study (study.put + validate, the path proposals use); returns the validate errors. */
export function addBoundaryCondition(studyId: string, bc: Record<string, unknown>): Promise<string[] | null> {
  return changeBoundaryConditions(studyId, (list) => [...list, bc]);
}
/** Replace (bc) or delete (null) the condition at `index`; the region it used stays (other conditions may use it). */
export function setBoundaryCondition(studyId: string, index: number, bc: Record<string, unknown> | null): Promise<string[] | null> {
  return changeBoundaryConditions(studyId, (list) => (bc ? list.map((x, i) => (i === index ? bc : x)) : list.filter((_, i) => i !== index)));
}
async function changeBoundaryConditions(studyId: string, change: (list: Record<string, unknown>[]) => Record<string, unknown>[]): Promise<string[] | null> {
  try {
    const r = await rpc<any>('study.get', { id: studyId });
    const doc = r?.study ?? r;
    doc.boundary_conditions = change(doc.boundary_conditions ?? []);
    await rpc('study.put', { study: doc });
    const v = await rpc<any>('study.validate', { id: studyId });
    const fresh = await rpc<any>('study.get', { id: studyId });
    set({ study: (fresh?.study ?? fresh) as Study });
    await refreshStudies();
    return v?.valid === false ? (v.errors ?? []).map((e: any) => `${e.where ? `${e.where}: ` : ''}${e.message}`) : [];
  } catch (e) { fail(e, 'adding to the study'); return null; }
}

/** A result checked by older rules than the engine now applies (e.g. before 6a8afee a balance with nothing to balance
 *  read PASS). A result with no stamp counts as older, but only when the engine reports a version at all. */
export function checksOutdated(result: { checks_version?: number } | null, engineVersion: number | null): boolean {
  if (!result || engineVersion === null) return false;
  return result.checks_version === undefined || result.checks_version < engineVersion;
}

// ---------- a partial fillet's skipped edges ----------
/**
 * Find a skip_failing fillet's skipped edges (its warning names them by edge ref) among the part's solid edges and
 * mark them for the 3D view. The tessellation has edge indices, not refs, so each solid edge is named with
 * geometry.pick_edge (the same edge table the warning's names come from) and matched. A ref with no edge left on the
 * built part (e.g. an "[k]" suffix that moved once the fillet changed the faces) is reported, never silently dropped.
 * Calling it again for the same step hides the marks.
 */
export async function toggleSkippedEdges(part: string, feature: string) {
  const cur = get().skippedMarks;
  if (cur && cur.part === part && cur.feature === feature) { set({ skippedMarks: null }); return; }
  const t = get().meshes[part];
  const w = t?.warnings?.[feature];
  const names = w?.skipped_edges ?? [];
  // contract r96: indices on the BUILT body, parallel to the names; null = not found there, never guessed
  const idx = w?.skipped_edge_indices;
  if (t && Array.isArray(idx) && idx.length === names.length && names.length) {
    const edges = [...new Set(idx.filter((i): i is number => typeof i === 'number' && i >= 0))].sort((a, b) => a - b);
    const unmatched = names.filter((_, k) => typeof idx[k] !== 'number');
    set({ skippedMarks: { part, feature, edges, unmatched, mesh: t }, activePart: part });
    return;
  }
  // engines before r96: match the pre-fillet names against the built body's edges
  const want = new Set(names);
  if (!t || !want.size) return;
  const solid = [...new Set((t.edge_ids ?? []).filter((i) => i >= 0))];
  const found = new Map<string, number>();
  try {
    for (let k = 0; k < solid.length; k += 16) {
      const picks = await Promise.all(solid.slice(k, k + 16).map((i) => rpc<EdgePick>('geometry.pick_edge', { part, edge_index: i })));
      for (const p of picks) if (p?.ref && want.has(p.ref) && !found.has(p.ref)) found.set(p.ref, p.edge_index);
    }
  } catch (e) { fail(e, 'finding the skipped edges'); return; }
  const unmatched = [...want].filter((r) => !found.has(r));
  set({ skippedMarks: { part, feature, edges: [...found.values()].sort((a, b) => a - b), unmatched, mesh: t }, activePart: part });
}
