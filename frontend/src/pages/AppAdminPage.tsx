import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";

import { api } from "../api";
import { ErrorBanner } from "../components/common";
import type { AppSpec } from "../types";

const PERMISSIONS = ["view", "view_sensitive", "edit", "admin"];

export default function AppAdminPage() {
  const { appId = "" } = useParams();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  const [message, setMessage] = useState("");
  const [role, setRole] = useState("");
  const [permission, setPermission] = useState("view");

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

  useEffect(() => {
    if (devSpec.data) setDraft(JSON.stringify(devSpec.data.spec, null, 2));
  }, [devSpec.data]);

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["dev-spec", appId] });
    queryClient.invalidateQueries({ queryKey: ["versions", appId] });
    queryClient.invalidateQueries({ queryKey: ["apps"] });
  };

  const save = useMutation({
    mutationFn: () => api.saveSpec(appId, JSON.parse(draft) as AppSpec, note),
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

  const actionPermissions = (devSpec.data?.spec.actions ?? []).map((a) => `act:${a.id}`);

  return (
    <div className="content">
      <h1>Configure · {devSpec.data?.spec.name ?? appId}</h1>
      <p className="sub">
        Changes save to <strong>dev</strong> and take effect for dev users immediately — no build, no
        deploy. Promotion to prod is a separate, audited step.
      </p>
      <ErrorBanner
        error={save.error ?? promote.error ?? rollback.error ?? addGrant.error ?? devSpec.error}
      />
      {message ? <div className="banner ok">{message}</div> : null}

      <div className="row">
        <div className="grow">
          <h2>App definition</h2>
          <textarea
            className="spec-editor"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            spellCheck={false}
          />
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
