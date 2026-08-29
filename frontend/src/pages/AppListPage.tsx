import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, currentEnv } from "../api";
import { ErrorBanner, formatValue, recordId } from "../components/common";

export default function AppListPage() {
  const { appId = "" } = useParams();
  const navigate = useNavigate();
  const [search, setSearch] = useState("");
  const [selections, setSelections] = useState<Record<string, string>>({});
  const env = currentEnv();

  const appQuery = useQuery({ queryKey: ["app", appId, env], queryFn: () => api.app(appId) });
  const recordsQuery = useQuery({
    queryKey: ["records", appId, env, search],
    queryFn: () => api.records(appId, search),
    enabled: Boolean(appQuery.data),
  });

  const spec = appQuery.data?.spec;
  const fields = useMemo(
    () => Object.fromEntries((spec?.fields ?? []).map((f) => [f.name, f])),
    [spec],
  );

  const rows = (recordsQuery.data?.items ?? []).filter((row) =>
    Object.entries(selections).every(([field, value]) => !value || String(row[field]) === value),
  );

  const canConfigure =
    appQuery.data?.permissions.includes("admin") || appQuery.data?.permissions.includes("*");

  return (
    <div className="content">
      <ErrorBanner error={appQuery.error ?? recordsQuery.error} />
      {spec ? (
        <>
          <h1>{spec.name}</h1>
          <p className="sub">
            {spec.description} · source:{" "}
            <code>{spec.datasource.kind === "rest" ? spec.datasource.url : "platform storage"}</code>
          </p>
          <div className="toolbar">
            <input
              placeholder="Search all fields…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={{ minWidth: 240 }}
            />
            {spec.filters
              .filter((f) => f.kind === "select")
              .map((filter) => (
                <select
                  key={filter.field}
                  value={selections[filter.field] ?? ""}
                  onChange={(e) =>
                    setSelections({ ...selections, [filter.field]: e.target.value })
                  }
                >
                  <option value="">All {filter.label.toLowerCase()}</option>
                  {(fields[filter.field]?.options ?? []).map((option) => (
                    <option key={option} value={option}>
                      {option}
                    </option>
                  ))}
                </select>
              ))}
            <span className="pill">{rows.length} records</span>
            <div className="grow" />
            <Link to={`/audit?app=${appId}`}>
              <button>Audit trail</button>
            </Link>
            {canConfigure ? (
              <Link to={`/apps/${appId}/admin`}>
                <button>Configure</button>
              </Link>
            ) : null}
          </div>
          <table>
            <thead>
              <tr>
                {spec.list_columns.map((column) => (
                  <th key={column}>{fields[column]?.label ?? column}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr
                  key={recordId(row)}
                  onClick={() => navigate(`/apps/${appId}/records/${recordId(row)}`)}
                >
                  {spec.list_columns.map((column) => (
                    <td key={column}>{formatValue(fields[column], row[column])}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
    </div>
  );
}
