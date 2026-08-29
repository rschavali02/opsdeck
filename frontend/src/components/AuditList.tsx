import type { AuditItem } from "../types";

export default function AuditList({ items }: { items: AuditItem[] }) {
  if (items.length === 0) return <div className="muted">No events yet.</div>;
  return (
    <div>
      {items.map((item) => (
        <div className="audit-item" key={item.id}>
          <div>
            <strong>{item.actor}</strong> · {item.action}{" "}
            {item.outcome === "denied" ? <span className="pill bad">denied</span> : null}{" "}
            {item.record_id ? <span className="pill">{item.record_id}</span> : null}
          </div>
          {item.reason ? <div style={{ marginTop: 3 }}>“{item.reason}”</div> : null}
          {Object.keys(item.changes).length > 0 ? (
            <div style={{ marginTop: 3 }}>
              {Object.entries(item.changes).map(([field, change]) => (
                <div key={field} className="muted">
                  <code>{field}</code>: {String(change.from ?? "—")} → {String(change.to ?? "—")}
                </div>
              ))}
            </div>
          ) : null}
          <div className="audit-meta" style={{ marginTop: 4 }}>
            <span>{new Date(item.ts).toLocaleString()}</span>
            <span>env {item.env}</span>
            <span>{item.app_id}</span>
            <span>hash {item.hash}</span>
          </div>
        </div>
      ))}
    </div>
  );
}
