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

export interface AppSpec {
  app_id: string;
  name: string;
  description: string;
  icon: string;
  datasource: { kind: "internal" | "rest"; url: string; auth_env: string; id_field: string };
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
}

export interface Persona {
  email: string;
  name: string;
  roles: string[];
}
