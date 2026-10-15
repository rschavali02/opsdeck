import type {
  AppSpec,
  AppSummary,
  AuditItem,
  AvailableAction,
  Connection,
  ConnectionTest,
  InferredSchema,
  Me,
  Persona,
  RecordRow,
  Template,
} from "./types";

export interface DraftRequest {
  name: string;
  app_id?: string;
  description?: string;
  owner_role?: string;
  template_id?: string;
  kind?: "internal" | "rest";
  sample_text?: string;
  connection_id?: string;
  resource?: string;
  url?: string;
  auth_env?: string;
}

const USER_KEY = "opsdeck.user";
const ENV_KEY = "opsdeck.env";

export function currentUserEmail(): string {
  return localStorage.getItem(USER_KEY) ?? "";
}

export function setCurrentUserEmail(email: string): void {
  localStorage.setItem(USER_KEY, email);
}

export function currentEnv(): string {
  return localStorage.getItem(ENV_KEY) ?? "prod";
}

export function setCurrentEnv(env: string): void {
  localStorage.setItem(ENV_KEY, env);
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-Opsdeck-User": currentUserEmail(),
      ...(init.headers ?? {}),
    },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail));
  }
  return (await response.json()) as T;
}

const withEnv = (path: string) =>
  `${path}${path.includes("?") ? "&" : "?"}env=${encodeURIComponent(currentEnv())}`;

export const api = {
  personas: () => request<Persona[]>("/api/users"),
  me: () => request<Me>("/api/me"),
  apps: () => request<AppSummary[]>(withEnv("/api/apps")),
  app: (appId: string) =>
    request<{ spec: AppSpec; version: number; env: string; permissions: string[] }>(
      withEnv(`/api/apps/${appId}`),
    ),
  records: (appId: string, q: string) =>
    request<{ items: RecordRow[]; count: number }>(
      withEnv(`/api/apps/${appId}/records?q=${encodeURIComponent(q)}`),
    ),
  record: (appId: string, recordId: string) =>
    request<{ record: RecordRow; actions: AvailableAction[] }>(
      withEnv(`/api/apps/${appId}/records/${recordId}`),
    ),
  runAction: (appId: string, recordId: string, actionId: string, reason: string) =>
    request<{ record: RecordRow }>(
      withEnv(`/api/apps/${appId}/records/${recordId}/actions/${actionId}`),
      { method: "POST", body: JSON.stringify({ reason, values: {} }) },
    ),
  patchRecord: (appId: string, recordId: string, values: RecordRow, reason: string) =>
    request<{ record: RecordRow }>(withEnv(`/api/apps/${appId}/records/${recordId}`), {
      method: "PATCH",
      body: JSON.stringify({ values, reason }),
    }),
  audit: (params: { appId?: string; recordId?: string } = {}) => {
    const search = new URLSearchParams();
    if (params.appId) search.set("app_id", params.appId);
    if (params.recordId) search.set("record_id", params.recordId);
    return request<{ items: AuditItem[] }>(`/api/audit?${search.toString()}`);
  },
  verifyAudit: () =>
    request<{ valid: boolean; checked: number; broken_at: number | null }>("/api/audit/verify"),
  versions: (appId: string) =>
    request<{
      items: {
        id: number;
        env: string;
        version: number;
        edited_by: string;
        note: string;
        created_at: string;
      }[];
    }>(`/api/admin/apps/${appId}/versions`),
  saveSpec: (appId: string, spec: AppSpec, note: string) =>
    request<{ env: string; version: number }>(`/api/admin/apps/${appId}/spec`, {
      method: "PUT",
      body: JSON.stringify({ spec, note }),
    }),
  promote: (appId: string) =>
    request<{ env: string; version: number }>(`/api/admin/apps/${appId}/promote`, {
      method: "POST",
    }),
  rollback: (appId: string) =>
    request<{ env: string; version: number; restored_from: number }>(
      withEnv(`/api/admin/apps/${appId}/rollback`),
      { method: "POST" },
    ),
  grants: (appId: string) =>
    request<{ items: { id: number; role: string; app_id: string; permission: string }[] }>(
      `/api/admin/grants?app_id=${appId}`,
    ),
  addGrant: (role: string, appId: string, permission: string) =>
    request<{ ok: boolean }>("/api/admin/grants", {
      method: "POST",
      body: JSON.stringify({ role, app_id: appId, permission }),
    }),
  removeGrant: (grantId: number) =>
    request<{ ok: boolean }>(`/api/admin/grants/${grantId}`, { method: "DELETE" }),

  templates: () => request<{ items: Template[] }>("/api/admin/templates"),
  inferSchema: (body: Omit<DraftRequest, "name">) =>
    request<InferredSchema>("/api/admin/schema/infer", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  draftApp: (body: DraftRequest) =>
    request<{ spec: AppSpec; sample: RecordRow[]; rows: RecordRow[] }>("/api/admin/apps/draft", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  createApp: (body: {
    spec: AppSpec;
    grants?: { role: string; permission: string }[];
    rows?: RecordRow[];
    publish_to_prod?: boolean;
    note?: string;
  }) =>
    request<{ app_id: string; envs: string[]; version: number; rows_imported: number }>(
      "/api/admin/apps",
      { method: "POST", body: JSON.stringify(body) },
    ),
  createRecord: (appId: string, values: RecordRow, reason: string) =>
    request<{ record: RecordRow }>(withEnv(`/api/apps/${appId}/records`), {
      method: "POST",
      body: JSON.stringify({ values, reason }),
    }),
  // Imports target dev by design: prod rows arrive by promotion, not by paste.
  importRows: (appId: string, sampleText: string, note: string) =>
    request<{ imported: number; env: string }>(`/api/admin/apps/${appId}/import?env=dev`, {
      method: "POST",
      body: JSON.stringify({ rows: [], sample_text: sampleText, note }),
    }),

  connections: () => request<{ items: Connection[] }>("/api/connections"),
  createConnection: (body: {
    name: string;
    base_url: string;
    auth_env: string;
    note: string;
  }) => request<{ id: string }>("/api/connections", { method: "POST", body: JSON.stringify(body) }),
  testConnection: (connectionId: string, resource: string) =>
    request<ConnectionTest>(`/api/connections/${connectionId}/test`, {
      method: "POST",
      body: JSON.stringify({ resource }),
    }),
  deleteConnection: (connectionId: string) =>
    request<{ ok: boolean }>(`/api/connections/${connectionId}`, { method: "DELETE" }),
};
