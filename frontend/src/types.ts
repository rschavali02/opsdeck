export type FieldType =
  | "string"
  | "text"
  | "number"
  | "money"
  | "bool"
  | "date"
  | "enum"
  | "json";

export interface FieldSpec {
  name: string;
  label: string;
  type: FieldType;
  required: boolean;
  readonly: boolean;
  options: string[];
  help: string;
  sensitive: boolean;
}

export interface FilterSpec {
  field: string;
  label: string;
  kind: "select" | "search";
}

export interface ActionSpec {
  id: string;
  label: string;
  permission: string;
  sets: Record<string, unknown>;
  requires_reason: boolean;
  when: Record<string, unknown>;
  four_eyes: boolean;
  style: "primary" | "danger" | "default";
}

export interface DataSource {
  kind: "internal" | "rest";
  connection_id: string;
  resource: string;
  url: string;
  auth_env: string;
  id_field: string;
}

export interface AppSpec {
  app_id: string;
  name: string;
  description: string;
  icon: string;
  datasource: DataSource;
  fields: FieldSpec[];
  list_columns: string[];
  filters: FilterSpec[];
  default_sort: string;
  actions: ActionSpec[];
  owner_role: string;
}

export interface AppSummary {
  app_id: string;
  name: string;
  description: string;
  icon: string;
  version: number;
  permissions: string[];
}

export type RecordRow = Record<string, unknown>;

export interface AvailableAction extends ActionSpec {
  enabled: boolean;
  disabled_reason: string;
}

export interface AuditItem {
  id: number;
  ts: string;
  env: string;
  actor: string;
  app_id: string;
  record_id: string;
  action: string;
  outcome: string;
  reason: string;
  changes: Record<string, { from: unknown; to: unknown }>;
  hash: string;
}

export interface Me {
  id: string;
  email: string;
  name: string;
  roles: string[];
  capabilities: { create_app: boolean; manage_connections: boolean };
}

export interface Connection {
  id: string;
  name: string;
  kind: string;
  base_url: string;
  auth_env: string;
  credential_present: boolean;
  note: string;
  created_by: string;
  created_at: string;
  used_by: string[];
}

export interface ConnectionTest {
  ok: boolean;
  url: string;
  status?: number;
  rows?: number;
  sample?: RecordRow[];
  error?: string;
}

export interface Template {
  id: string;
  name: string;
  summary: string;
  governance: string;
  spec: Partial<AppSpec>;
}

export interface InferredSchema {
  fields: FieldSpec[];
  id_field: string;
  list_columns: string[];
  filters: FilterSpec[];
  default_sort: string;
  status_field: string;
  sample: RecordRow[];
}

export interface Persona {
  email: string;
  name: string;
  roles: string[];
}
