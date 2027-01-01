import type { Change, IncidentOut, ReplayOut } from "./types";

export type TapeEvent = {
  id: string;
  start: number; // milliseconds after the origin, on one corrected clock
  duration: number;
  service: string;
  kind: string;
  name: string;
  status: string;
  error: string | null;
  resource: string | null;
  trace_id: string;
  parent: string | null;
  queued: boolean;
  side_effect: boolean;
  on_main_chain: boolean;
};
export type Cause = {
  subject: string;
  score: number;
  explains: number;
  failures: number;
  origin_count: number;
  first_at: number;
  services: string[];
  error: string | null;
  chain: string[];
};
export type Stranded = { id: string; service: string; name: string; request: string; trace_id: string; at: number };
export type Analysis = {
  origin: string;
  truncated: boolean;
  causes: Cause[];
  suggestions: { label: string; changes: Change[] }[];
  stranded_effects: Stranded[];
  clock_offsets: Record<string, number>;
  events: TapeEvent[];
};
export type State = {
  services: Record<string, { running: string[]; finished: number; failed: number; last_error: string | null }>;
  resources: Record<string, string>;
};
type Figures = { entries: number; failed: number; p95_ms: number | null };
export type ReplayEvent = {
  id: string;
  start: number | null;
  duration: number | null;
  status: string;
  before: string;
  changed: boolean;
  inferred: boolean;
  note: string | null;
};
export type Replay = Omit<ReplayOut, "result" | "changes"> & {
  changes: Change[];
  result: {
    before: Figures;
    after: Figures;
    events: ReplayEvent[];
    outbox: { id: string; service: string; name: string; at: number; new: boolean }[];
    assumptions: string[];
    error?: string;
  } | null;
};
export type Overview = {
  services: { service: string; events: number; failed: number; last_at: string }[];
  patterns: { cause: string; incidents: number; last_at: string }[];
};
export type Incident = IncidentOut;

export const ms = (value: number | null | undefined) =>
  value == null ? "–" : value < 1000 ? `${Math.round(value)} ms` : `${(value / 1000).toFixed(value < 10_000 ? 2 : 1)} s`;

/** Wall-clock time of a point on the tape, to the millisecond. */
export function clock(origin: string, at: number): string {
  const time = new Date(new Date(origin).getTime() + at);
  return `${time.toLocaleTimeString("en", { hour12: false })}.${String(time.getMilliseconds()).padStart(3, "0")}`;
}

export function describe(change: Change): string {
  const target = change.target.resource ?? change.target.service ?? change.target.name ?? "everything";
  switch (change.type) {
    case "fix":
      return `${target} works`;
    case "fail":
      return `${target} fails`;
    case "timeout":
      return `callers of ${target} wait up to ${ms(change.ms)}`;
    case "retry":
      return `callers of ${target} try ${change.attempts} times, ${ms(change.delay_ms)} apart`;
    case "fallback":
      return `callers cope without ${target}`;
    case "latency":
      return `${target} takes ${change.factor} times as long`;
  }
}
