import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes } from "react-router-dom";

import {
  api,
  currentEnv,
  currentUserEmail,
  setCurrentEnv,
  setCurrentUserEmail,
} from "./api";
import AppAdminPage from "./pages/AppAdminPage";
import AppListPage from "./pages/AppListPage";
import AppsPage from "./pages/AppsPage";
import AuditPage from "./pages/AuditPage";
import BuilderPage from "./pages/BuilderPage";
import ConnectionsPage from "./pages/ConnectionsPage";
import RecordPage from "./pages/RecordPage";

export default function App() {
  const queryClient = useQueryClient();
  const [email, setEmail] = useState(currentUserEmail());
  const [env, setEnv] = useState(currentEnv());

  const personas = useQuery({ queryKey: ["personas"], queryFn: api.personas });
  const capabilities = useQuery({
    queryKey: ["me", email],
    queryFn: api.me,
    enabled: Boolean(email),
  });
  const apps = useQuery({
    queryKey: ["apps", env, email],
    queryFn: api.apps,
    enabled: Boolean(email),
  });

  // Without a real IdP, default to the first persona so the app is usable cold.
  useEffect(() => {
    if (!email && personas.data?.length) {
      setCurrentUserEmail(personas.data[0].email);
      setEmail(personas.data[0].email);
    }
  }, [email, personas.data]);

  const me = personas.data?.find((p) => p.email === email);

  const switchTo = (nextEmail: string) => {
    setCurrentUserEmail(nextEmail);
    setEmail(nextEmail);
    queryClient.clear();
  };
  const switchEnv = (nextEnv: string) => {
    setCurrentEnv(nextEnv);
    setEnv(nextEnv);
    queryClient.clear();
  };

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          Opsdeck
          <small>internal tools platform</small>
        </div>
        <nav className="nav">
          <div className="nav-label">Workspace</div>
          <NavLink to="/apps" className={({ isActive }) => (isActive ? "active" : "")}>
            All apps
          </NavLink>
          <NavLink to="/audit" className={({ isActive }) => (isActive ? "active" : "")}>
            Audit trail
          </NavLink>
          <NavLink to="/connections" className={({ isActive }) => (isActive ? "active" : "")}>
            Connections
          </NavLink>
          {capabilities.data?.capabilities.create_app ? (
            <NavLink to="/builder" className={({ isActive }) => (isActive ? "active" : "")}>
              + Build an app
            </NavLink>
          ) : null}
          <div className="nav-label">Apps</div>
          {(apps.data ?? []).map((app) => (
            <NavLink
              key={app.app_id}
              to={`/apps/${app.app_id}`}
              className={({ isActive }) => (isActive ? "active" : "")}
            >
              {app.name}
            </NavLink>
          ))}
        </nav>
      </aside>
      <main className="main">
        <div className="topbar">
          <div className="muted" style={{ fontSize: 13 }}>
            {me ? `${me.name} · ${me.roles.join(", ") || "no roles"}` : "select a user"}
          </div>
          <div className="controls">
            <select value={env} onChange={(e) => switchEnv(e.target.value)}>
              <option value="prod">prod</option>
              <option value="dev">dev</option>
            </select>
            <select value={email} onChange={(e) => switchTo(e.target.value)}>
              {(personas.data ?? []).map((persona) => (
                <option key={persona.email} value={persona.email}>
                  {persona.name}
                </option>
              ))}
            </select>
          </div>
        </div>
        <Routes>
          <Route path="/" element={<Navigate to="/apps" replace />} />
          <Route path="/apps" element={<AppsPage />} />
          <Route path="/apps/:appId" element={<AppListPage />} />
          <Route path="/apps/:appId/admin" element={<AppAdminPage />} />
          <Route path="/apps/:appId/records/:recordId" element={<RecordPage />} />
          <Route path="/audit" element={<AuditPage />} />
          <Route path="/builder" element={<BuilderPage />} />
          <Route path="/connections" element={<ConnectionsPage />} />
        </Routes>
      </main>
    </div>
  );
}
