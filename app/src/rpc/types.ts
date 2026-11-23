// Shapes from docs/CONTRACT.md (sections 3-6 and 9). Engine-side numbers are SI.
export type Vec3 = [number, number, number];
export type Value = string | { value: number; unit: string };

export interface Shape { type: 'rect' | 'circle' | 'line' | 'polygon' | 'arc'; [k: string]: unknown }
export interface Feature { op: string; id: string; [k: string]: unknown }
export interface Part { id: string; material?: string; features: Feature[] }
export interface Region { part: string; select: string }
export interface Project {
  contract_version: number; name: string;
  parameters: Record<string, Value>;
  parts: Part[];
  regions: Record<string, Region>;
  studies: string[];
}

export interface FeatureError { kind: string; message: string }
export interface Tessellation {
  part: string; unit: 'm';
  positions: number[]; normals: number[]; indices: number[];
  face_ids: number[]; edges: number[]; bbox: [Vec3, Vec3];
  regions?: Record<string, number[]>;
  sketch_faces?: number[];
  edge_ids?: number[];
  consumed_by?: string | null;
  errors?: Record<string, FeatureError>;
}
export interface Frame { origin: Vec3; x_dir: Vec3; normal: Vec3 }
export interface Pick {
  part: string; face_index: number; ref: string; feature: string;
  surface: string; area: string; regions: string[]; frame?: Frame; sketch?: boolean;
}

export interface StudySummary { id: string; question?: string; has_result?: boolean; stale?: boolean }
export interface Study { id: string; question?: string; outputs?: { quantity: string; viz?: string; display_unit?: string }[]; [k: string]: unknown }
export type CheckStatus = 'pass' | 'fail' | string;
export interface Check { name: string; status: CheckStatus; detail?: string }
export interface FieldInfo { region: string; unit: string; mesh: string; times: number[]; range: [number, number] }
export interface Result {
  study: string; status: 'ok' | 'failed_checks' | 'error' | string;
  scalars: Record<string, { value: number; unit: string }>;
  fields: Record<string, FieldInfo>;
  checks: Check[];
  error?: string | { kind?: string; message?: string };
  warnings?: string[];
  stale?: boolean;
  resources?: Resources;
}

/** Contract 23.1: what a solve cost. Bytes and seconds. */
export interface EquationResources { equation: string; elements: number; method: string; dofs: number; estimate_bytes: number; tol?: number; max_iterations?: number }
export interface Resources {
  peak_rss: number; peak_rss_over_start: number; budget: number; method: string; dofs: number; elements: number; wall_s: number;
  per_equation: EquationResources[];
  refined?: { refine_factor: number; peak_rss: number; per_equation: EquationResources[] };
}

export type UiCommand =
  | { command: 'camera'; args: { position?: Vec3; target?: Vec3; up?: Vec3; fit?: string } }
  | { command: 'highlight'; args: { regions?: string[]; faces?: { part: string; face_index: number }[]; color?: string; label?: string; clear?: boolean } }
  | { command: 'select'; args: { regions?: string[]; faces?: { part: string; face_index: number }[] } }
  | { command: 'show_result'; args: { study: string; time?: number } };

export interface EdgePick {
  part: string; edge_index: number; ref: string; curve: string; length: string; faces: string[];
  line?: { origin: Vec3; dir: Vec3 }; circle?: { center: Vec3; normal: Vec3; radius: number };
}
