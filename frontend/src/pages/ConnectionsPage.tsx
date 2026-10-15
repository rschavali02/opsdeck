/**
 * The registry of systems apps are allowed to read and write.
 *
 * A connection is registered once by platform engineering and reused by every
 * app, so credentials are reviewed in one place instead of pasted into each
 * app's config. Only the *name* of the environment variable is stored — the
 * value never enters the database, the spec, or this page.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "../api";
import { ErrorBanner } from "../components/common";
import type { ConnectionTest } from "../types";

export default function ConnectionsPage() {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [authEnv, setAuthEnv] = useState("");
  const [note, setNote] = useState("");
  const [resource, setResource] = useState<Record<string, string>>({});
  const [results, setResults] = useState<Record<string, ConnectionTest>>({});

  const me = useQuery({ queryKey: ["me"], queryFn: api.me });
  const connections = useQuery({ queryKey: ["connections"], queryFn: api.connections });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["connections"] });

  const create = useMutation({
    mutationFn: () =>
      api.createConnection({ name, base_url: baseUrl, auth_env: authEnv, note }),
    onSuccess: () => {
      setName("");
      setBaseUrl("");
      setAuthEnv("");
      setNote("");
      refresh();
    },
  });
  const test = useMutation({
    mutationFn: (connectionId: string) =>
      api.testConnection(connectionId, resource[connectionId] ?? ""),
    onSuccess: (result, connectionId) => setResults({ ...results, [connectionId]: result }),
  });
  const remove = useMutation({
    mutationFn: (connectionId: string) => api.deleteConnection(connectionId),
    onSuccess: refresh,
  });

  const canManage = me.data?.capabilities.manage_connections ?? false;

  return (
    <div className="content">
      <h1>Connections</h1>
      <p className="sub">
        Systems the apps may talk to. Registered once by platform engineering, referenced by name in
        any number of specs. Credentials live in the environment; only the variable name is stored.
      </p>
      <ErrorBanner error={create.error ?? remove.error ?? connections.error} />

      <div className="panel">
        <table>
          <thead>
            <tr>
              <th>Connection</th>
              <th>Base URL</th>
              <th>Credential</th>
              <th>Used by</th>
              <th>Check</th>
            </tr>
          </thead>
          <tbody>
            {(connections.data?.items ?? []).map((connection) => {
              const result = results[connection.id];
              return (
                <tr key={connection.id}>
                  <td>
                    <strong>{connection.name}</strong>
                    <div className="muted mono">{connection.id}</div>
                    {connection.note ? <div className="muted">{connection.note}</div> : null}
                  </td>
                  <td className="mono">{connection.base_url}</td>
                  <td>
                    {connection.auth_env ? (
                      <>
                        <code>${connection.auth_env}</code>{" "}
                        <span className={`pill ${connection.credential_present ? "ok" : "warn"}`}>
                          {connection.credential_present ? "set" : "missing here"}
                        </span>
                      </>
                    ) : (
                      <span className="muted">none</span>
                    )}
                  </td>
                  <td>
                    {connection.used_by.length ? (
                      connection.used_by.map((appId) => (
                        <span className="pill" key={appId}>
                          {appId}
                        </span>
                      ))
                    ) : (
                      <span className="muted">unused</span>
                    )}
                  </td>
                  <td>
                    {canManage ? (
                      <div className="toolbar">
                        <input
                          placeholder="resource"
                          style={{ width: 110 }}
                          value={resource[connection.id] ?? ""}
                          onChange={(e) =>
                            setResource({ ...resource, [connection.id]: e.target.value })
                          }
                        />
                        <button onClick={() => test.mutate(connection.id)}>Test</button>
                        <button className="danger" onClick={() => remove.mutate(connection.id)}>
                          Delete
                        </button>
                      </div>
                    ) : (
                      <span className="muted">read-only</span>
                    )}
                    {result ? (
                      <div className={`banner ${result.ok ? "ok" : "error"}`}>
                        {result.ok
                          ? `${result.status} · ${result.rows} rows from ${result.url}`
                          : `${result.error ?? result.status} · ${result.url}`}
                      </div>
                    ) : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {canManage ? (
        <>
          <h2>Register a connection</h2>
          <div className="panel">
            <div className="form-grid">
              <label>
                Name
                <input value={name} onChange={(e) => setName(e.target.value)} />
              </label>
              <label>
                Base URL
                <input
                  value={baseUrl}
                  placeholder="https://ledger.internal/api"
                  onChange={(e) => setBaseUrl(e.target.value)}
                />
              </label>
              <label>
                Credential env var
                <input
                  value={authEnv}
                  placeholder="LEDGER_TOKEN"
                  onChange={(e) => setAuthEnv(e.target.value)}
                />
              </label>
              <label className="wide">
                Note
                <input value={note} onChange={(e) => setNote(e.target.value)} />
              </label>
            </div>
            <button
              className="primary"
              disabled={!name || !baseUrl || create.isPending}
              onClick={() => create.mutate()}
            >
              Register
            </button>
          </div>
        </>
      ) : (
        <div className="banner">
          Registering connections needs the <code>manage_connections</code> permission — deliberately
          an engineering capability, since it decides which systems the ops team can reach.
        </div>
      )}
    </div>
  );
}
