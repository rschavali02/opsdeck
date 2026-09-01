import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { api, currentEnv } from "../api";
import { ErrorBanner } from "../components/common";
import type { AppSummary } from "../types";

export default function AppsPage() {
  const { data, error } = useQuery<AppSummary[]>({
    queryKey: ["apps", currentEnv()],
    queryFn: api.apps,
  });
  const me = useQuery({ queryKey: ["me"], queryFn: api.me });

  return (
    <div className="content">
      <h1>Internal apps</h1>
      <p className="sub">
        Every app below is a spec plus grants — not a codebase. Adding the fourth app is a document,
        and it inherits the same auth, audit trail, and deploy pipeline as the first three.
      </p>
      {me.data?.capabilities.create_app ? (
        <div className="toolbar">
          <Link to="/builder">
            <button className="primary">Build an app</button>
          </Link>
          <Link to="/connections">
            <button>Connections</button>
          </Link>
        </div>
      ) : null}
      <ErrorBanner error={error} />
      <div className="cards">
        {(data ?? []).map((app) => (
          <div className="card" key={app.app_id}>
            <h3>{app.name}</h3>
            <p>{app.description}</p>
            <div className="toolbar">
              <Link to={`/apps/${app.app_id}`}>
                <button className="primary">Open</button>
              </Link>
              {app.permissions.includes("admin") || app.permissions.includes("*") ? (
                <Link to={`/apps/${app.app_id}/admin`}>
                  <button>Configure</button>
                </Link>
              ) : null}
              <span className="pill">v{app.version}</span>
            </div>
          </div>
        ))}
      </div>
      {data && data.length === 0 ? (
        <div className="banner">Your roles do not grant access to any app in this environment.</div>
      ) : null}
    </div>
  );
}
