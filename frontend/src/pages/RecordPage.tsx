import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { api, currentEnv } from "../api";
import { ErrorBanner, formatValue } from "../components/common";
import AuditList from "../components/AuditList";

export default function RecordPage() {
  const { appId = "", recordId = "" } = useParams();
  const env = currentEnv();
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("");

  const appQuery = useQuery({ queryKey: ["app", appId, env], queryFn: () => api.app(appId) });
  const recordQuery = useQuery({
    queryKey: ["record", appId, recordId, env],
    queryFn: () => api.record(appId, recordId),
  });
  const auditQuery = useQuery({
    queryKey: ["audit", appId, recordId],
    queryFn: () => api.audit({ appId, recordId }),
  });

  const runAction = useMutation({
    mutationFn: (actionId: string) => api.runAction(appId, recordId, actionId, reason),
    onSuccess: () => {
      setReason("");
      queryClient.invalidateQueries({ queryKey: ["record", appId, recordId, env] });
      queryClient.invalidateQueries({ queryKey: ["audit", appId, recordId] });
      queryClient.invalidateQueries({ queryKey: ["records", appId, env] });
    },
  });

  const spec = appQuery.data?.spec;
  const record = recordQuery.data?.record;
  const actions = recordQuery.data?.actions ?? [];

  return (
    <div className="content">
      <p className="sub">
        <Link to={`/apps/${appId}`}>← {spec?.name ?? appId}</Link>
      </p>
      <h1>{recordId}</h1>
      <ErrorBanner error={appQuery.error ?? recordQuery.error ?? runAction.error} />
      {spec && record ? (
        <div className="row">
          <div className="grow panel">
            <div className="kv">
              {spec.fields.map((field) => (
                <Fragment key={field.name}>
                  <div className="k">
                    {field.label}
                    {field.sensitive ? (
                      <span className="pill" style={{ marginLeft: 6 }}>
                        PII
                      </span>
                    ) : null}
                  </div>
                  <div>{formatValue(field, record[field.name])}</div>
                </Fragment>
              ))}
            </div>
          </div>
          <div style={{ width: 330 }} className="panel">
            <h2 style={{ marginTop: 0 }}>Actions</h2>
            <textarea
              placeholder="Reason (required for most actions, stored on the audit event)"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
            <div style={{ display: "flex", flexDirection: "column", gap: 8, marginTop: 10 }}>
              {actions.map((action) => (
                <div key={action.id}>
                  <button
                    className={action.style === "primary" ? "primary" : action.style === "danger" ? "danger" : ""}
                    style={{ width: "100%" }}
                    disabled={!action.enabled || runAction.isPending}
                    onClick={() => runAction.mutate(action.id)}
                  >
                    {action.label}
                  </button>
                  {!action.enabled && action.disabled_reason ? (
                    <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                      {action.disabled_reason}
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          </div>
        </div>
      ) : null}
      <h2>History for this record</h2>
      <div className="panel">
        <AuditList items={auditQuery.data?.items ?? []} />
      </div>
    </div>
  );
}
