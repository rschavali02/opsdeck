import type { FieldSpec, RecordRow } from "../types";

const STATUS_TONE: Record<string, string> = {
  approved: "ok",
  paid: "ok",
  enabled: "ok",
  pending: "warn",
  requested: "warn",
  needs_info: "warn",
  rejected: "bad",
  denied: "bad",
  disabled: "bad",
};

export function StatusPill({ value }: { value: string }) {
  return <span className={`pill ${STATUS_TONE[value] ?? ""}`}>{value.replace(/_/g, " ")}</span>;
}

export function formatValue(field: FieldSpec | undefined, value: unknown) {
  if (value === null || value === undefined || value === "") return <span className="muted">—</span>;
  if (value === "[redacted]") return <span className="pill">restricted</span>;
  if (field?.type === "money") {
    const n = Number(value);
    return Number.isNaN(n) ? String(value) : `$${n.toLocaleString(undefined, { minimumFractionDigits: 2 })}`;
  }
  if (field?.type === "bool" || typeof value === "boolean") {
    return <StatusPill value={value ? "enabled" : "disabled"} />;
  }
  if (field?.name === "status" || field?.type === "enum") return <StatusPill value={String(value)} />;
  if (typeof value === "object") return <code>{JSON.stringify(value)}</code>;
  return String(value);
}

export function recordId(row: RecordRow): string {
  return String(row.id ?? "");
}

export function ErrorBanner({ error }: { error: unknown }) {
  if (!error) return null;
  return <div className="banner error">{error instanceof Error ? error.message : String(error)}</div>;
}
