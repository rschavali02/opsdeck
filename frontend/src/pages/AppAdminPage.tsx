import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";

import { api } from "../api";
import { ErrorBanner } from "../components/common";
import SpecEditor from "../components/SpecEditor";
import type { AppSpec } from "../types";

const PERMISSIONS = ["view", "view_sensitive", "edit", "admin"];

export default function AppAdminPage() {
  const { appId = "" } = useParams();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<AppSpec | null>(null);
  const [json, setJson] = useState(false);
  const [jsonDraft, setJsonDraft] = useState("");
  const [jsonError, setJsonError] = useState("");
  const [note, setNote] = useState("");
  const [message, setMessage] = useState("");
  const [role, setRole] = useState("");
  const [permission, setPermission] = useState("view");
  const [importText, setImportText] = useState("");

  // Config always starts from dev: prod is only reachable through promote.
  const devSpec = useQuery({
    queryKey: ["dev-spec", appId],
    queryFn: async () => {
      const stored = localStorage.getItem("opsdeck.env");
      localStorage.setItem("opsdeck.env", "dev");
      try {
        return await api.app(appId);
      } finally {
        localStorage.setItem("opsdeck.env", stored ?? "prod");
      }
    },
  });
  const versions = useQuery({ queryKey: ["versions", appId], queryFn: () => api.versions(appId) });
  const grants = useQuery({ queryKey: ["grants", appId], queryFn: () => api.grants(appId) });
  const connections = useQuery({ queryKey: ["connections"], queryFn: api.connections });
  const personas = useQuery({ queryKey: ["personas"], queryFn: api.personas });
  const roles = [...new Set((personas.data ?? []).flatMap((p) => p.roles))].sort();

  useEffect(() => {
    if (devSpec.data) setDraft(devSpec.data.spec);
  }, [devSpec.data]);

  // The JSON view is an escape hatch, not a second source of truth: it hands
  // the parsed document back to the same draft the form edits.
  const openJson = () => {
    setJsonDraft(JSON.stringify(draft, null, 2));
    setJsonError("");
    setJson(true);
  };
  const applyJson = () => {
    try {
      setDraft(JSON.parse(jsonDraft) as AppSpec);
      setJsonError("");
      setJson(false);
    } catch (error) {
      setJsonError(error instanceof Error ? error.message : String(error));
    }
  };

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["dev-spec", appId] });
    queryClient.invalidateQueries({ queryKey: ["versions", appId] });
    queryClient.invalidateQueries({ queryKey: ["apps"] });
  };

  const save = useMutation({
    mutationFn: () => api.saveSpec(appId, draft as AppSpec, note),
    onSuccess: (result) => {
      setMessage(`Saved to dev as v${result.version}. Promote when you're ready for prod.`);
      setNote("");
      refresh();
    },
  });
  const promote = useMutation({
    mutationFn: () => api.promote(appId),
    onSuccess: (result) => {
      setMessage(`Promoted to prod v${result.version}.`);
      refresh();
    },
  });
  const rollback = useMutation({
    mutationFn: () => api.rollback(appId),
    onSuccess: (result) => {
      setMessage(`Rolled back to v${result.restored_from} (published as v${result.version}).`);
      refresh();
    },
  });
  const addGrant = useMutation({
    mutationFn: () => api.addGrant(role, appId, permission),
    onSuccess: () => {
      setRole("");
      queryClient.invalidateQueries({ queryKey: ["grants", appId] });
    },
  });
  const removeGrant = useMutation({
    mutationFn: (grantId: number) => api.removeGrant(grantId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["grants", appId] }),
  });
  const importRows = useMutation({
    mutationFn: () => api.importRows(appId, importText, "bulk import"),
    onSuccess: (result) => {
      setMessage(`Imported ${result.imported} rows into ${result.env}.`);
      setImportText("");
      queryClient.invalidateQueries({ queryKey: ["records", appId] });
    },
  });

  const actionPermissions = (devSpec.data?.spec.actions ?? []).map((a) => `act:${a.id}`);

  return (
    <div className="content">
      <h1>Configure · {devSpec.data?.spec.name ?? appId}</h1>
      <p className="sub">
        Changes save to <strong>dev</strong> and take effect for dev users immediately — no build, no
        deploy. Promotion to prod is a separate, audited step.
      </p>
      <ErrorBanner
        error={
          save.error ??
          promote.error ??
          rollback.error ??
          addGrant.error ??
          importRows.error ??
          devSpec.error
        }
      />
      {jsonError ? <div className="banner error">{jsonError}</div> : null}
      {message ? <div className="banner ok">{message}</div> : null}

      <div className="row">
        <div className="grow">
          <div className="toolbar">
            <h2 style={{ marginRight: "auto" }}>App definition</h2>
            <button onClick={() => (json ? applyJson() : openJson())}>
              {json ? "Apply JSON" : "Edit as JSON"}
            </button>
          </div>
          {json ? (
            <textarea
              className="spec-editor"
              value={jsonDraft}
              onChange={(e) => setJsonDraft(e.target.value)}
              spellCheck={false}
            />
          ) : draft ? (
            <SpecEditor
              spec={draft}
              onChange={setDraft}
              connections={connections.data?.items ?? []}
              roles={roles}
              lockIdentity
            />
          ) : null}
          <div className="toolbar" style={{ marginTop: 10 }}>
            <input
              placeholder="What changed and why"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              style={{ minWidth: 280 }}
            />
            <button className="primary" onClick={() => save.mutate()} disabled={save.isPending}>
              Save to dev
            </button>
            <button onClick={() => promote.mutate()} disabled={promote.isPending}>
              Promote dev → prod
            </button>
            <button className="danger" onClick={() => rollback.mutate()}>
              Roll back dev
            </button>
          </div>

          {draft?.datasource.kind === "internal" ? (
            <>
              <h2>Load data</h2>
              <div className="panel">
                <p className="muted">
                  Paste CSV or JSON rows to bulk-load them into <strong>dev</strong>. One audit event
                  records who imported how many rows.
                </p>
                <textarea
                  className="spec-editor"
                  style={{ minHeight: 120 }}
                  value={importText}
                  onChange={(e) => setImportText(e.target.value)}
                  spellCheck={false}
                />
                <button
                  style={{ marginTop: 10 }}
                  disabled={!importText.trim() || importRows.isPending}
                  onClick={() => importRows.mutate()}
                >
                  Import rows
                </button>
              </div>
            </>
          ) : null}
        </div>

        <div style={{ width: 340 }}>
          <h2>Who can do what</h2>
          <div className="panel">
            <table>
              <thead>
                <tr>
                  <th>Role</th>
                  <th>Permission</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {(grants.data?.items ?? []).map((grant) => (
                  <tr key={grant.id}>
                    <td>{grant.role}</td>
                    <td>
                      <code>{grant.permission}</code>
                    </td>
                    <td>
                      <button className="danger" onClick={() => removeGrant.mutate(grant.id)}>
                        ×
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="toolbar" style={{ marginTop: 10 }}>
              <input
                placeholder="role"
                value={role}
                onChange={(e) => setRole(e.target.value)}
                style={{ width: 110 }}
              />
              <select value={permission} onChange={(e) => setPermission(e.target.value)}>
                {[...PERMISSIONS, ...actionPermissions].map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
              <button onClick={() => addGrant.mutate()} disabled={!role}>
                Grant
              </button>
            </div>
          </div>

          <h2>Version history</h2>
          <div className="panel">
            {(versions.data?.items ?? []).slice(0, 12).map((version) => (
              <div className="audit-item" key={version.id}>
                <div>
                  <span className={`pill ${version.env === "prod" ? "accent" : ""}`}>
                    {version.env}
                  </span>{" "}
                  v{version.version} · {version.note || "no note"}
                </div>
                <div className="audit-meta">
                  <span>{version.edited_by}</span>
                  <span>{new Date(version.created_at).toLocaleString()}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
