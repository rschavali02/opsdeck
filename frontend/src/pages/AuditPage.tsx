import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";

import { api } from "../api";
import AuditList from "../components/AuditList";
import { ErrorBanner } from "../components/common";

export default function AuditPage() {
  const [params, setParams] = useSearchParams();
  const appId = params.get("app") ?? "";

  const auditQuery = useQuery({
    queryKey: ["audit", appId],
    queryFn: () => api.audit({ appId: appId || undefined }),
  });
  const verifyQuery = useQuery({ queryKey: ["audit-verify"], queryFn: api.verifyAudit });
  const appsQuery = useQuery({ queryKey: ["apps-any"], queryFn: api.apps });

  return (
    <div className="content">
      <h1>Audit trail</h1>
      <p className="sub">
        Every action, denial, and PII read across all apps, hash-chained so gaps and edits are
        detectable. This is the artifact you hand an auditor.
      </p>
      <ErrorBanner error={auditQuery.error} />
      {verifyQuery.data ? (
        <div className={`banner ${verifyQuery.data.valid ? "ok" : "error"}`}>
          {verifyQuery.data.valid
            ? `Chain verified over ${verifyQuery.data.checked} events — no gaps or rewrites.`
            : `Chain broken at event ${verifyQuery.data.broken_at}.`}
        </div>
      ) : null}
      <div className="toolbar">
        <select
          value={appId}
          onChange={(e) => setParams(e.target.value ? { app: e.target.value } : {})}
        >
          <option value="">All apps</option>
          {(appsQuery.data ?? []).map((app) => (
            <option key={app.app_id} value={app.app_id}>
              {app.name}
            </option>
          ))}
        </select>
      </div>
      <div className="panel">
        <AuditList items={auditQuery.data?.items ?? []} />
      </div>
    </div>
  );
}
