/**
 * Create app #4 through #13 without writing code.
 *
 * The wizard's only output is a spec plus a handful of grants, which is the
 * same thing the seeded apps are. There is no scaffold, no repository, and no
 * deploy: "create" is one audited insert, and the new app inherits RBAC,
 * redaction, the audit chain, and dev→prod promotion on its first day.
 */
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../api";
import { ErrorBanner, formatValue } from "../components/common";
import SpecEditor, { slugify } from "../components/SpecEditor";
import type { AppSpec, RecordRow } from "../types";

const STEPS = ["Basics", "Data", "Design", "Access", "Review"] as const;
const PERMISSIONS = ["view", "view_sensitive", "edit", "admin"];
const SOURCES = [
  {
    id: "blank",
    label: "Start from the template",
    hint: "Opsdeck stores the records.",
  },
  {
    id: "paste",
    label: "Paste sample data",
    hint: "CSV or JSON — fields are inferred.",
  },
  {
    id: "connection",
    label: "Read a connected service",
    hint: "Live data; nothing is copied.",
  },
] as const;

type Source = (typeof SOURCES)[number]["id"];

export default function BuilderPage() {
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const [name, setName] = useState("");
  const [appId, setAppId] = useState("");
  const [description, setDescription] = useState("");
  const [ownerRole, setOwnerRole] = useState("");
  const [templateId, setTemplateId] = useState("approval_queue");
  const [source, setSource] = useState<Source>("blank");
  const [sampleText, setSampleText] = useState("");
  const [connectionId, setConnectionId] = useState("");
  const [resource, setResource] = useState("");
  const [spec, setSpec] = useState<AppSpec | null>(null);
  const [rows, setRows] = useState<RecordRow[]>([]);
  const [grants, setGrants] = useState<{ role: string; permission: string }[]>(
    [],
  );
  const [grantRole, setGrantRole] = useState("");
  const [grantPermission, setGrantPermission] = useState("view");
  const [publishToProd, setPublishToProd] = useState(false);

  const me = useQuery({ queryKey: ["me"], queryFn: api.me });
  const templates = useQuery({
    queryKey: ["templates"],
    queryFn: api.templates,
  });
  const personas = useQuery({ queryKey: ["personas"], queryFn: api.personas });
  const connections = useQuery({
    queryKey: ["connections"],
    queryFn: api.connections,
  });
  const roles = [
    ...new Set((personas.data ?? []).flatMap((p) => p.roles)),
  ].sort();

  const draft = useMutation({
    mutationFn: () =>
      api.draftApp({
        name,
        app_id: appId || slugify(name, "app"),
        description,
        owner_role: ownerRole,
        template_id: templateId,
        kind: source === "connection" ? "rest" : "internal",
        sample_text: source === "paste" ? sampleText : "",
        connection_id: source === "connection" ? connectionId : "",
        resource: source === "connection" ? resource : "",
      }),
    onSuccess: (result) => {
      setSpec(result.spec);
      setRows(source === "paste" ? result.rows : []);
      setStep(2);
    },
  });

  /** Renaming a field's storage key would leave the pending sample rows keyed
   * by the old name, so move the values with it. */
  const editSpec = (next: AppSpec) => {
    const renames = (spec?.fields ?? [])
      .map((field, index) => [field.name, next.fields[index]?.name] as const)
      .filter(([from, to]) => to && from !== to);
    if (renames.length) {
      setRows(
        rows.map((row) =>
          Object.fromEntries(
            Object.entries(row).map(([key, value]) => [
              renames.find(([from]) => from === key)?.[1] ?? key,
              value,
            ]),
          ),
        ),
      );
    }
    setSpec(next);
  };

  const create = useMutation({
    mutationFn: () =>
      api.createApp({
        spec: spec as AppSpec,
        grants,
        rows,
        publish_to_prod: publishToProd,
        note: `created in the builder from the ${templateId} template`,
      }),
    onSuccess: (result) => navigate(`/apps/${result.app_id}/admin`),
  });

  if (me.data && !me.data.capabilities.create_app) {
    return (
      <div className="content">
        <h1>Build an app</h1>
        <div className="banner">
          Creating apps needs the <code>create_app</code> platform permission.
          Switch to Priya (ops manager) or Dev (platform engineering) to try it
          — the attempt you just made is in the audit trail either way.
        </div>
      </div>
    );
  }

  const canAdvance =
    (step === 0 && name.trim().length > 1) ||
    (step === 1 && (source !== "connection" || Boolean(connectionId))) ||
    step > 1;

  return (
    <div className="content">
      <h1>Build an app</h1>
      <p className="sub">
        Five steps, no code. What you produce is a spec — the same document the
        three seeded apps are made of — so app #13 costs a form, not a
        repository.
      </p>
      <div className="steps">
        {STEPS.map((label, index) => (
          <button
            key={label}
            className={`step ${index === step ? "active" : ""} ${index < step ? "done" : ""}`}
            disabled={index > step}
            onClick={() => setStep(index)}
          >
            {index + 1}. {label}
          </button>
        ))}
      </div>
      <ErrorBanner error={draft.error ?? create.error} />

      {step === 0 ? (
        <section className="panel">
          <div className="form-grid">
            <label>
              App name
              <input
                value={name}
                placeholder="Vendor reviews"
                onChange={(e) => {
                  setName(e.target.value);
                  setAppId(slugify(e.target.value, "app"));
                }}
              />
            </label>
            <label>
              App ID
              <input
                value={appId}
                onChange={(e) => setAppId(slugify(e.target.value, "app"))}
              />
            </label>
            <label>
              Owner role
              <select
                value={ownerRole}
                onChange={(e) => setOwnerRole(e.target.value)}
              >
                <option value="">— choose a role —</option>
                {roles.map((role) => (
                  <option key={role} value={role}>
                    {role}
                  </option>
                ))}
              </select>
            </label>
            <label className="wide">
              What is it for
              <input
                value={description}
                placeholder="Annual vendor risk reviews, approved by finance."
                onChange={(e) => setDescription(e.target.value)}
              />
            </label>
          </div>
          <h3>Start from</h3>
          <div className="cards">
            {(templates.data?.items ?? []).map((template) => (
              <button
                key={template.id}
                className={`card choice ${templateId === template.id ? "chosen" : ""}`}
                onClick={() => setTemplateId(template.id)}
              >
                <h3>{template.name}</h3>
                <p>{template.summary}</p>
                <span className="pill">{template.governance}</span>
              </button>
            ))}
          </div>
        </section>
      ) : null}

      {step === 1 ? (
        <section className="panel">
          <div className="cards">
            {SOURCES.map((option) => (
              <button
                key={option.id}
                className={`card choice ${source === option.id ? "chosen" : ""}`}
                onClick={() => setSource(option.id)}
              >
                <h3>{option.label}</h3>
                <p>{option.hint}</p>
              </button>
            ))}
          </div>
          {source === "paste" ? (
            <label className="wide">
              Sample rows
              <textarea
                className="spec-editor"
                style={{ minHeight: 180 }}
                placeholder={
                  "vendor_id,vendor_name,tier,status\nV-1,Northwind,strategic,active"
                }
                value={sampleText}
                onChange={(e) => setSampleText(e.target.value)}
              />
              <span className="muted">
                Types, list columns, filters, and likely PII are inferred from
                what you paste. Every guess is editable on the next step.
              </span>
            </label>
          ) : null}
          {source === "connection" ? (
            <div className="form-grid">
              <label>
                Connection
                <select
                  value={connectionId}
                  onChange={(e) => setConnectionId(e.target.value)}
                >
                  <option value="">— choose —</option>
                  {(connections.data?.items ?? []).map((connection) => (
                    <option key={connection.id} value={connection.id}>
                      {connection.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Resource path
                <input
                  value={resource}
                  placeholder="flags"
                  onChange={(e) => setResource(e.target.value)}
                />
              </label>
              <span className="muted wide">
                The app reads and writes the service directly. Opsdeck keeps no
                copy, and the credential stays an environment variable name.
              </span>
            </div>
          ) : null}
        </section>
      ) : null}

      {step === 2 && spec ? (
        <>
          <SpecEditor
            spec={spec}
            onChange={editSpec}
            connections={connections.data?.items ?? []}
            roles={roles}
          />
          {rows.length ? (
            <div className="banner ok">
              {rows.length} row{rows.length === 1 ? "" : "s"} will be imported
              into dev on create.
            </div>
          ) : null}
        </>
      ) : null}

      {step === 3 && spec ? (
        <section className="panel">
          <h3>Who can use it</h3>
          <p className="muted">
            <strong>{spec.owner_role || "nobody"}</strong> gets view, edit,
            admin and every action on create. Everyone else sees nothing until
            you add them here — a new app is not born open.
          </p>
          <table>
            <thead>
              <tr>
                <th>Role</th>
                <th>Permission</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {grants.map((grant, index) => (
                <tr key={`${grant.role}-${grant.permission}`}>
                  <td>{grant.role}</td>
                  <td>
                    <code>{grant.permission}</code>
                  </td>
                  <td>
                    <button
                      className="danger"
                      onClick={() =>
                        setGrants(grants.filter((_, i) => i !== index))
                      }
                    >
                      ×
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="toolbar" style={{ marginTop: 10 }}>
            <select
              value={grantRole}
              onChange={(e) => setGrantRole(e.target.value)}
            >
              <option value="">— role —</option>
              {roles.map((role) => (
                <option key={role} value={role}>
                  {role}
                </option>
              ))}
            </select>
            <select
              value={grantPermission}
              onChange={(e) => setGrantPermission(e.target.value)}
            >
              {[...PERMISSIONS, ...spec.actions.map((a) => `act:${a.id}`)].map(
                (permission) => (
                  <option key={permission} value={permission}>
                    {permission}
                  </option>
                ),
              )}
            </select>
            <button
              disabled={!grantRole}
              onClick={() => {
                if (
                  !grants.some(
                    (g) =>
                      g.role === grantRole && g.permission === grantPermission,
                  )
                )
                  setGrants([
                    ...grants,
                    { role: grantRole, permission: grantPermission },
                  ]);
              }}
            >
              Add
            </button>
          </div>
        </section>
      ) : null}

      {step === 4 && spec ? (
        <section className="panel">
          <h3>{spec.name}</h3>
          <ul className="review">
            <li>
              <code>{spec.app_id}</code> · owned by{" "}
              <strong>{spec.owner_role || "nobody"}</strong>
            </li>
            <li>
              {spec.datasource.kind === "internal"
                ? `Stored in Opsdeck${rows.length ? `, seeded with ${rows.length} rows` : ""}`
                : `Reads ${spec.datasource.connection_id || spec.datasource.url}/${spec.datasource.resource}`}
            </li>
            <li>
              {spec.fields.length} fields (
              {spec.fields.filter((f) => f.sensitive).length} sensitive),{" "}
              {spec.actions.length} actions
            </li>
            <li>
              {spec.actions.filter((a) => a.four_eyes).length} action(s) require
              a second person;{" "}
              {spec.actions.filter((a) => a.requires_reason).length} require a
              written reason
            </li>
            <li>{grants.length} extra grant(s) beyond the owner role</li>
          </ul>
          {rows.length ? (
            <table>
              <thead>
                <tr>
                  {spec.list_columns.map((column) => (
                    <th key={column}>{column}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.slice(0, 3).map((row, index) => (
                  <tr key={index}>
                    {spec.list_columns.map((column) => (
                      <td key={column}>
                        {formatValue(
                          spec.fields.find((f) => f.name === column),
                          row[column],
                        )}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          <label className="inline" style={{ marginTop: 12 }}>
            <input
              type="checkbox"
              checked={publishToProd}
              onChange={(e) => setPublishToProd(e.target.checked)}
            />
            Publish to prod as well (otherwise it lands in dev and you promote
            it later)
          </label>
        </section>
      ) : null}

      <div className="toolbar" style={{ marginTop: 16 }}>
        {step > 0 ? (
          <button onClick={() => setStep(step - 1)}>Back</button>
        ) : null}
        {step === 1 ? (
          <button
            className="primary"
            onClick={() => draft.mutate()}
            disabled={draft.isPending}
          >
            {draft.isPending ? "Reading…" : "Build the draft"}
          </button>
        ) : null}
        {step !== 1 && step < STEPS.length - 1 ? (
          <button
            className="primary"
            disabled={!canAdvance || (step > 1 && !spec)}
            onClick={() => setStep(step + 1)}
          >
            Next
          </button>
        ) : null}
        {step === STEPS.length - 1 ? (
          <button
            className="primary"
            onClick={() => create.mutate()}
            disabled={create.isPending}
          >
            {create.isPending ? "Creating…" : "Create app"}
          </button>
        ) : null}
      </div>
    </div>
  );
}
