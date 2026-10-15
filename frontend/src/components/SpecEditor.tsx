/**
 * The form an ops manager uses instead of hand-editing JSON.
 *
 * It edits the same document the API validates, so a non-engineer changing a
 * label and an engineer changing a state machine go through one code path,
 * one versioned save, and one audit event. Anything the form cannot express
 * is still reachable through the JSON view — the form is a nicer keyboard,
 * not a smaller product.
 */
import type {
  ActionSpec,
  AppSpec,
  Connection,
  FieldSpec,
  FieldType,
} from "../types";

const FIELD_TYPES: FieldType[] = [
  "string",
  "text",
  "number",
  "money",
  "bool",
  "date",
  "enum",
  "json",
];

export function slugify(value: string, fallback = "field"): string {
  const slug = value
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return /^[a-z]/.test(slug)
    ? slug.slice(0, 40)
    : `${fallback}_${slug}`.slice(0, 40);
}

/** Editing a field name would orphan every reference to it, so rename the
 * references too rather than leaving the author with a broken spec. */
function renameEverywhere(spec: AppSpec, from: string, to: string): AppSpec {
  const swapKey = (record: Record<string, unknown>) =>
    Object.fromEntries(
      Object.entries(record).map(([k, v]) => [k === from ? to : k, v]),
    );
  return {
    ...spec,
    list_columns: spec.list_columns.map((c) => (c === from ? to : c)),
    filters: spec.filters.map((f) =>
      f.field === from ? { ...f, field: to } : f,
    ),
    default_sort:
      spec.default_sort.replace(/^-/, "") === from
        ? `${spec.default_sort.startsWith("-") ? "-" : ""}${to}`
        : spec.default_sort,
    actions: spec.actions.map((a) => ({
      ...a,
      sets: swapKey(a.sets),
      when: swapKey(a.when),
    })),
    datasource: {
      ...spec.datasource,
      id_field:
        spec.datasource.id_field === from ? to : spec.datasource.id_field,
    },
  };
}

function coerce(field: FieldSpec | undefined, raw: string): unknown {
  if (field?.type === "bool") return raw === "true";
  if (field?.type === "number" || field?.type === "money") {
    const n = Number(raw);
    return Number.isNaN(n) ? raw : n;
  }
  return raw;
}

interface Props {
  spec: AppSpec;
  onChange: (spec: AppSpec) => void;
  connections?: Connection[];
  /** app_id and datasource are fixed once an app exists and holds records. */
  lockIdentity?: boolean;
  roles?: string[];
}

export default function SpecEditor({
  spec,
  onChange,
  connections = [],
  lockIdentity = false,
  roles = [],
}: Props) {
  const set = (patch: Partial<AppSpec>) => onChange({ ...spec, ...patch });
  const setField = (index: number, patch: Partial<FieldSpec>) =>
    set({
      fields: spec.fields.map((f, i) => (i === index ? { ...f, ...patch } : f)),
    });
  const setAction = (index: number, patch: Partial<ActionSpec>) =>
    set({
      actions: spec.actions.map((a, i) =>
        i === index ? { ...a, ...patch } : a,
      ),
    });

  const toggleColumn = (name: string) =>
    set({
      list_columns: spec.list_columns.includes(name)
        ? spec.list_columns.filter((c) => c !== name)
        : [...spec.list_columns, name],
    });
  const toggleFilter = (field: FieldSpec) =>
    set({
      filters: spec.filters.some((f) => f.field === field.name)
        ? spec.filters.filter((f) => f.field !== field.name)
        : [
            ...spec.filters,
            {
              field: field.name,
              label: field.label,
              kind: field.type === "enum" ? "select" : "search",
            },
          ],
    });

  const renameField = (index: number, key: string) => {
    const field = spec.fields[index];
    // Keep a separator the author just typed, so snake_case can be typed straight through.
    const trailing = /[^a-z0-9]$/i.test(key) ? "_" : "";
    const next = (slugify(key) + trailing).slice(0, 40);
    const taken = spec.fields.some((f, i) => i !== index && f.name === next);
    if (!key.trim() || taken || field.name === next) return;
    const renamed = renameEverywhere(spec, field.name, next);
    onChange({
      ...renamed,
      fields: renamed.fields.map((f, i) =>
        i === index ? { ...f, name: next } : f,
      ),
    });
  };

  const addField = () =>
    set({
      fields: [
        ...spec.fields,
        {
          name: slugify(`field ${spec.fields.length + 1}`),
          label: `Field ${spec.fields.length + 1}`,
          type: "string",
          required: false,
          readonly: false,
          options: [],
          help: "",
          sensitive: false,
        },
      ],
    });

  const removeField = (index: number) => {
    const name = spec.fields[index].name;
    set({
      fields: spec.fields.filter((_, i) => i !== index),
      list_columns: spec.list_columns.filter((c) => c !== name),
      filters: spec.filters.filter((f) => f.field !== name),
    });
  };

  const addAction = () =>
    set({
      actions: [
        ...spec.actions,
        {
          id: slugify(`action ${spec.actions.length + 1}`, "action"),
          label: `Action ${spec.actions.length + 1}`,
          permission: "",
          sets: {},
          when: {},
          requires_reason: true,
          four_eyes: false,
          style: "default",
        },
      ],
    });

  const writableFields = spec.fields.filter(
    (f) => f.name !== "last_actor_email",
  );

  return (
    <div className="spec-form">
      <section className="panel">
        <h3>Basics</h3>
        <div className="form-grid">
          <label>
            Name
            <input
              value={spec.name}
              onChange={(e) => set({ name: e.target.value })}
            />
          </label>
          <label>
            App ID
            <input
              value={spec.app_id}
              disabled={lockIdentity}
              onChange={(e) => set({ app_id: slugify(e.target.value, "app") })}
            />
          </label>
          <label>
            Owner role
            <input
              list="opsdeck-roles"
              value={spec.owner_role}
              onChange={(e) => set({ owner_role: e.target.value })}
            />
            <datalist id="opsdeck-roles">
              {roles.map((role) => (
                <option key={role} value={role} />
              ))}
            </datalist>
          </label>
          <label className="wide">
            Description
            <input
              value={spec.description}
              onChange={(e) => set({ description: e.target.value })}
            />
          </label>
        </div>
      </section>

      <section className="panel">
        <h3>Data</h3>
        <div className="form-grid">
          <label>
            Stored
            <select
              value={spec.datasource.kind}
              disabled={lockIdentity}
              onChange={(e) =>
                set({
                  datasource: {
                    ...spec.datasource,
                    kind: e.target.value as "internal" | "rest",
                  },
                })
              }
            >
              <option value="internal">In Opsdeck</option>
              <option value="rest">In an upstream service</option>
            </select>
          </label>
          {spec.datasource.kind === "rest" ? (
            <>
              <label>
                Connection
                <select
                  value={spec.datasource.connection_id}
                  disabled={lockIdentity}
                  onChange={(e) =>
                    set({
                      datasource: {
                        ...spec.datasource,
                        connection_id: e.target.value,
                        url: "",
                      },
                    })
                  }
                >
                  <option value="">— direct URL —</option>
                  {connections.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                {spec.datasource.connection_id ? "Resource path" : "URL"}
                <input
                  value={
                    spec.datasource.connection_id
                      ? spec.datasource.resource
                      : spec.datasource.url
                  }
                  disabled={lockIdentity}
                  onChange={(e) =>
                    set({
                      datasource: spec.datasource.connection_id
                        ? { ...spec.datasource, resource: e.target.value }
                        : { ...spec.datasource, url: e.target.value },
                    })
                  }
                />
              </label>
            </>
          ) : null}
          <label>
            Identifier field
            <select
              value={spec.datasource.id_field}
              disabled={lockIdentity}
              onChange={(e) =>
                set({
                  datasource: { ...spec.datasource, id_field: e.target.value },
                })
              }
            >
              {spec.fields.map((f) => (
                <option key={f.name} value={f.name}>
                  {f.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Default sort
            <select
              value={spec.default_sort}
              onChange={(e) => set({ default_sort: e.target.value })}
            >
              <option value="">— none —</option>
              {spec.fields.flatMap((f) => [
                <option key={f.name} value={f.name}>
                  {f.label} ↑
                </option>,
                <option key={`-${f.name}`} value={`-${f.name}`}>
                  {f.label} ↓
                </option>,
              ])}
            </select>
          </label>
        </div>
      </section>

      <section className="panel">
        <h3>Fields</h3>
        <table className="field-table">
          <thead>
            <tr>
              <th>Label</th>
              <th>Type</th>
              <th>Choices</th>
              <th title="Shown as a column in the list">List</th>
              <th title="Offered as a filter above the list">Filter</th>
              <th>Required</th>
              <th title="Only editable by an action, never typed in">
                Read-only
              </th>
              <th title="Hidden unless the viewer has view_sensitive">
                Sensitive
              </th>
              <th />
            </tr>
          </thead>
          <tbody>
            {spec.fields.map((field, index) => (
              <tr key={index}>
                <td>
                  <input
                    value={field.label}
                    onChange={(e) => setField(index, { label: e.target.value })}
                  />
                  {lockIdentity ? (
                    <div className="muted mono">{field.name}</div>
                  ) : (
                    <input
                      className="mono"
                      value={field.name}
                      title="Storage key. Renaming it after records exist orphans their values."
                      onChange={(e) => renameField(index, e.target.value)}
                    />
                  )}
                </td>
                <td>
                  <select
                    value={field.type}
                    onChange={(e) =>
                      setField(index, { type: e.target.value as FieldType })
                    }
                  >
                    {FIELD_TYPES.map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                </td>
                <td>
                  {field.type === "enum" ? (
                    <input
                      value={field.options.join(", ")}
                      placeholder="pending, approved"
                      onChange={(e) =>
                        setField(index, {
                          options: e.target.value
                            .split(",")
                            .map((o) => o.trim())
                            .filter(Boolean),
                        })
                      }
                    />
                  ) : (
                    <span className="muted">—</span>
                  )}
                </td>
                <td>
                  <input
                    type="checkbox"
                    checked={spec.list_columns.includes(field.name)}
                    onChange={() => toggleColumn(field.name)}
                  />
                </td>
                <td>
                  <input
                    type="checkbox"
                    checked={spec.filters.some((f) => f.field === field.name)}
                    onChange={() => toggleFilter(field)}
                  />
                </td>
                <td>
                  <input
                    type="checkbox"
                    checked={field.required}
                    onChange={(e) =>
                      setField(index, { required: e.target.checked })
                    }
                  />
                </td>
                <td>
                  <input
                    type="checkbox"
                    checked={field.readonly}
                    onChange={(e) =>
                      setField(index, { readonly: e.target.checked })
                    }
                  />
                </td>
                <td>
                  <input
                    type="checkbox"
                    checked={field.sensitive}
                    onChange={(e) =>
                      setField(index, { sensitive: e.target.checked })
                    }
                  />
                </td>
                <td>
                  <button className="danger" onClick={() => removeField(index)}>
                    ×
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="toolbar" style={{ marginTop: 10 }}>
          <button onClick={addField}>Add field</button>
          <span className="muted">
            Sensitive fields are redacted for anyone without{" "}
            <code>view_sensitive</code>, and the redaction is recorded.
          </span>
        </div>
      </section>

      <section className="panel">
        <h3>Actions</h3>
        <p className="muted">
          An action is the only way a record changes state. Each one becomes its
          own permission (<code>act:id</code>) and its own audit event.
        </p>
        {spec.actions.map((raw, index) => {
          // A hand-written spec may omit optional keys; the editor reads them all.
          const action: ActionSpec = {
            ...raw,
            style: raw.style ?? "default",
            sets: raw.sets ?? {},
            when: raw.when ?? {},
            requires_reason: raw.requires_reason ?? false,
            four_eyes: raw.four_eyes ?? false,
          };
          return (
            <div className="action-card" key={index}>
              <div className="form-grid">
                <label>
                  Button label
                  <input
                    value={action.label}
                    onChange={(e) =>
                      setAction(index, { label: e.target.value })
                    }
                  />
                </label>
                {lockIdentity ? null : (
                  <label>
                    Permission
                    <input
                      className="mono"
                      value={action.id}
                      title="Grants reference this id, so it is fixed once the app exists."
                      onChange={(e) =>
                        setAction(index, {
                          id: slugify(e.target.value, "action"),
                        })
                      }
                    />
                  </label>
                )}
                <label>
                  Style
                  <select
                    value={action.style}
                    onChange={(e) =>
                      setAction(index, {
                        style: e.target.value as ActionSpec["style"],
                      })
                    }
                  >
                    <option value="default">default</option>
                    <option value="primary">primary</option>
                    <option value="danger">danger</option>
                  </select>
                </label>
                <label>
                  Sets field
                  <select
                    value={Object.keys(action.sets)[0] ?? ""}
                    onChange={(e) => {
                      const name = e.target.value;
                      setAction(index, {
                        sets: name
                          ? { [name]: Object.values(action.sets)[0] ?? "" }
                          : {},
                      });
                    }}
                  >
                    <option value="">— nothing —</option>
                    {writableFields.map((f) => (
                      <option key={f.name} value={f.name}>
                        {f.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  to value
                  <ValueInput
                    field={spec.fields.find(
                      (f) => f.name === Object.keys(action.sets)[0],
                    )}
                    value={Object.values(action.sets)[0]}
                    onChange={(value) => {
                      const name = Object.keys(action.sets)[0];
                      if (name) setAction(index, { sets: { [name]: value } });
                    }}
                  />
                </label>
                <label>
                  Only when
                  <select
                    value={Object.keys(action.when)[0] ?? ""}
                    onChange={(e) => {
                      const name = e.target.value;
                      setAction(index, {
                        when: name
                          ? { [name]: Object.values(action.when)[0] ?? "" }
                          : {},
                      });
                    }}
                  >
                    <option value="">— always available —</option>
                    {spec.fields.map((f) => (
                      <option key={f.name} value={f.name}>
                        {f.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  equals
                  <ValueInput
                    field={spec.fields.find(
                      (f) => f.name === Object.keys(action.when)[0],
                    )}
                    value={Object.values(action.when)[0]}
                    onChange={(value) => {
                      const name = Object.keys(action.when)[0];
                      if (name) setAction(index, { when: { [name]: value } });
                    }}
                  />
                </label>
              </div>
              <div className="toolbar">
                <label className="inline">
                  <input
                    type="checkbox"
                    checked={action.requires_reason}
                    onChange={(e) =>
                      setAction(index, { requires_reason: e.target.checked })
                    }
                  />
                  Require a written reason
                </label>
                <label className="inline">
                  <input
                    type="checkbox"
                    checked={action.four_eyes}
                    onChange={(e) =>
                      setAction(index, { four_eyes: e.target.checked })
                    }
                  />
                  Four-eyes (a second person must act)
                </label>
                <code>act:{action.id}</code>
                <button
                  className="danger"
                  onClick={() =>
                    set({ actions: spec.actions.filter((_, i) => i !== index) })
                  }
                >
                  Remove
                </button>
              </div>
            </div>
          );
        })}
        <button onClick={addAction}>Add action</button>
      </section>
    </div>
  );
}

function ValueInput({
  field,
  value,
  onChange,
}: {
  field: FieldSpec | undefined;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  if (!field) return <input disabled placeholder="pick a field first" />;
  if (field.type === "bool") {
    return (
      <select
        value={String(Boolean(value))}
        onChange={(e) => onChange(e.target.value === "true")}
      >
        <option value="true">true</option>
        <option value="false">false</option>
      </select>
    );
  }
  if (field.type === "enum") {
    return (
      <select
        value={String(value ?? "")}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">— pick —</option>
        {field.options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    );
  }
  return (
    <input
      value={String(value ?? "")}
      onChange={(e) => onChange(coerce(field, e.target.value))}
    />
  );
}
