// Shapes from docs/CONTRACT.md (sections 3-6 and 9). Engine-side numbers are SI.
export type Vec3 = [number, number, number];
export type Value = string | { value: number; unit: string };

export interface Shape { type: 'rect' | 'circle' | 'line' | 'polygon' | 'arc'; [k: string]: unknown }
export interface Feature { op: string; id: string; [k: string]: unknown }
/** Contract section 40: an item a link owns; `override` means a user edit the next update leaves alone. */
export interface Origin { link: string; ref: string; override?: boolean }
export interface Part { id: string; material?: string; features: Feature[]; origin?: Origin }
/** Contract section 40 (r53): parts and parameters generated from another service's document. */
export interface Link {
  id: string; service: string; kind: string;
  source: { file: string; hash?: string; label?: string };
  parts: string[]; parameters: string[]; basis?: Record<string, string>;
  status: 'fresh' | 'stale' | 'broken'; status_detail?: string; updated?: string;
}
export interface Region { part: string; select: string }
export interface Project {
  contract_version: number; name: string;
  parameters: Record<string, Value>;
  parts: Part[];
  regions: Record<string, Region>;
  studies: string[];
  links?: Link[];
  /** r58: human labels for parameters ({name: {label, group?}}); values stay plain quantities */
  parameter_labels?: Record<string, { label?: string; group?: string }>;
  /** section 40 as built (anvil-f8): a parameter's link ownership and source sit beside its value */
  parameter_meta?: Record<string, { origin?: Origin; source?: string }>;
}

export interface FeatureError { kind: string; message: string }
export interface Tessellation {
  part: string; unit: 'm';
  positions: number[]; normals: number[]; indices: number[];
  face_ids: number[]; edges: number[]; bbox: [Vec3, Vec3] | null; // null for a part with no geometry yet (a new part, or a mesh solid still building)
  regions?: Record<string, number[]>;
  sketch_faces?: number[];
  edge_ids?: number[];
  consumed_by?: string | null;
  errors?: Record<string, FeatureError>;
  /** built, but not entirely: a fillet with skip_failing that skipped edges (engine 05292b0, contract r94) */
  warnings?: Record<string, FeatureError & { applied?: number; skipped?: number; skipped_edges?: string[]; skipped_edge_indices?: (number | null)[]; unmatched_edges?: number }>;
}
export interface Frame { origin: Vec3; x_dir: Vec3; normal: Vec3 }
export interface Pick {
  part: string; face_index: number; ref: string; feature: string;
  surface: string; area: string; regions: string[]; frame?: Frame; sketch?: boolean;
}

export interface StudySummary { id: string; question?: string; has_result?: boolean; stale?: boolean }
export interface Study { id: string; question?: string; outputs?: { quantity: string; viz?: string; display_unit?: string }[]; [k: string]: unknown }
export type CheckStatus = 'pass' | 'fail' | string;
export interface Check { name: string; status: CheckStatus; detail?: string; /** where the check applies, e.g. an interp() call site (section 34) */ where?: string; value?: number; x_min?: number; x_max?: number }
/** Contract r32/r33: a field steps over times (transient) or over modes (eigen); participation is per mode for displacement fields. */
export interface FieldInfo { region: string | string[]; unit: string; mesh: string; times: number[]; range: [number, number]; axis?: 'times' | 'modes'; modes?: number[]; participation?: { x: number; y: number; z: number }[] }
/** A scalar: real (optionally one value per mode, r32) or complex {re, im, abs, phase in radians} (r33). */
export type ScalarValue = { value: number; unit: string; modes?: number[] } | { re: number; im: number; abs: number; phase: number; unit: string; value?: undefined };
/** Picard loop report (r32); transient loops (r43) report per time step, residuals then belong to worst_step. */
export interface CouplingReport {
  loop: string[]; residuals: number[]; relax: number | string; tol?: number;
  iterations?: number;
  transient?: boolean; steps?: number; iterations_per_step?: number[]; mean_iterations?: number; max_iterations?: number; step0_iterations?: number; worst_step?: number;
}
export interface Result {
  /** manager 2026-11-24 (anvil-f8 to stamp): which engine and which version of the checks produced this */
  engine_rev?: string; checks_version?: number;
  study: string; status: 'ok' | 'failed_checks' | 'error' | string;
  scalars: Record<string, ScalarValue>;
  fields: Record<string, FieldInfo>;
  checks: Check[];
  error?: string | { kind?: string; message?: string };
  /** strings in early engines; {where, message} since validate-style warnings reached results */
  warnings?: (string | { where?: string; message: string })[];
  stale?: boolean;
  resources?: Resources;
  coupling?: CouplingReport[];
  /** contract r37: a what-if solve, with the project parameter values it assumed */
  what_if?: boolean;
  overrides?: Record<string, string | number>;
  /** r38: locked parameters this what-if overrode (allowed: nothing in the model changes) */
  overridden_locks?: string[];
}

/** Contract 23.1: what a solve cost. Bytes and seconds. */
/** A slow iterative solve re-solved directly (engine 05d8d9a); max_rel_difference null = the direct solve did not fit, not checked */
export interface DirectCheck { iterations: number; residual: number; max_rel_difference: number | null; note?: string }
/** tol is the relative residual ACCEPTED as converged, tol_target what the iterative solver was asked for (05d8d9a) */
export interface EquationResources { equation: string; elements: number; method: string; dofs: number; estimate_bytes: number; tol?: number; tol_target?: number; max_iterations?: number; final_residual_max?: number; direct_checks?: DirectCheck[];
  /** inexact Newton (73003cf): each inner solve had its own tolerance; the worst residual as a share of its own (<= 1 met) */
  worst_residual_over_tol?: number; inexact_newton?: boolean }
/** result.plasticity (05d8d9a): per-increment Newton convergence and the inner CG's worst residual */
export interface PlasticityReport { equation?: string; increments?: number; cutbacks?: number; newton_tol?: number | null; newton_final_residual?: (number | null)[]; inner_cg?: { tol?: number; accepted_below?: number; worst_residual?: number | null } }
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
