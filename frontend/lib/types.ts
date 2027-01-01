// Generated from the backend's OpenAPI document. Do not edit by hand.

export type BatchIn = {
  events: EventIn[];
};

export type Change = {
  type: "fix" | "fail" | "timeout" | "retry" | "fallback" | "latency";
  target: Target;
  ms?: number | null;
  factor?: number | null;
  attempts?: number | null;
  delay_ms?: number | null;
};

export type EventIn = {
  id: string;
  ts: string;
  duration_ms?: number;
  service: string;
  kind: "request" | "call" | "db" | "cache" | "publish" | "job" | "task" | "log";
  name: string;
  status?: "ok" | "error";
  error?: string | null;
  resource?: string | null;
  trace_id: string;
  parent_id?: string | null;
  message_id?: string | null;
  side_effect?: boolean;
  attributes?: Record<string, unknown>;
};

export type EventOut = {
  id: string;
  ts: string;
  duration_ms: number;
  service: string;
  kind: string;
  name: string;
  status: string;
  error: string | null;
  resource: string | null;
  trace_id: string;
  parent_id: string | null;
  side_effect: boolean;
  attributes: Record<string, unknown>;
};

export type IncidentIn = {
  title: string;
  started_at: string;
  ended_at: string;
};

export type IncidentOut = {
  id: string;
  project_id: string;
  title: string;
  status: string;
  source: string;
  started_at: string;
  ended_at: string;
  notes: string;
};

export type IncidentPatch = {
  title?: string | null;
  notes?: string | null;
  status?: "open" | "closed" | null;
};

export type KeyCreated = {
  id: string;
  name: string;
  hint: string;
  created_at: string;
  revoked_at: string | null;
  key: string;
};

export type KeyIn = {
  name: string;
};

export type KeyOut = {
  id: string;
  name: string;
  hint: string;
  created_at: string;
  revoked_at: string | null;
};

export type LoginIn = {
  email: string;
  password: string;
};

export type MemberIn = {
  email: string;
  role?: "member" | "owner";
};

export type ProjectIn = {
  name: string;
};

export type ProjectOut = {
  id: string;
  name: string;
  role: string;
};

export type RegisterIn = {
  email: string;
  name: string;
  password: string;
};

export type ReplayIn = {
  changes: Change[];
};

export type ReplayOut = {
  id: string;
  incident_id: string;
  changes: Record<string, unknown>[];
  status: string;
  result: Record<string, unknown> | null;
  digest: string | null;
  created_at: string;
};

export type SessionOut = {
  access_token: string;
  token_type?: string;
  user: UserOut;
};

export type Target = {
  service?: string | null;
  name?: string | null;
  resource?: string | null;
};

export type UserOut = {
  id: string;
  email: string;
  name: string;
  role: string;
};
