"""Authoring helpers: templates, schema inference, and spec assembly.

Creating an app is the same operation as editing one — write a spec — so the
builder produces a spec and hands it to the ordinary validate/publish path
rather than owning a second way into the platform. Everything here is pure
functions over data: the wizard in the UI is a thin caller, and so is any
future "ask Devin for an app" entry point.
"""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

from .spec import ActionSpec, FieldSpec, FilterSpec

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ].*)?$")
BOOLISH = {"true", "false", "yes", "no"}
# Column names that are personal data in every fintech schema we have seen.
# Marking them sensitive by default is a safer error than the reverse: an
# author can always clear the box, and the redaction is audited either way.
SENSITIVE_HINTS = (
    "ssn",
    "tax_id",
    "taxid",
    "dob",
    "birth",
    "card",
    "pan",
    "iban",
    "account_number",
    "routing",
    "passport",
    "national_id",
    "address",
    "phone",
)
MONEY_HINTS = ("amount", "price", "total", "cost", "fee", "balance", "usd", "refund")
# Platform-managed columns. 'last_actor_email' is what four-eyes compares
# against, so every authored app gets it whether or not the sample data had it.
RESERVED = ("id", "last_actor_email")


def slugify(value: str, fallback: str = "app") -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")
    slug = re.sub(r"_+", "_", slug)
    if not slug or not slug[0].isalpha():
        slug = f"{fallback}_{slug}".strip("_")
    return slug[:40]


def humanize(name: str) -> str:
    words = name.replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def parse_sample(text: str) -> list[dict[str, Any]]:
    """Accepts pasted CSV, a JSON array, or a JSON object with an items list."""
    text = text.strip()
    if not text:
        return []
    if text[0] in "[{":
        body = json.loads(text)
        if isinstance(body, dict):
            for key in ("items", "data", "results", "rows"):
                if isinstance(body.get(key), list):
                    body = body[key]
                    break
            else:
                body = [body]
        return [row for row in body if isinstance(row, dict)]
    rows = list(csv.DictReader(io.StringIO(text)))
    return [{k: _coerce(v) for k, v in row.items() if k} for row in rows]


def _coerce(value: Any) -> Any:
    """CSV gives strings; recover the obvious scalars so inference and the
    rendered app agree on types."""
    if not isinstance(value, str):
        return value
    raw = value.strip()
    if raw.lower() in ("true", "yes"):
        return True
    if raw.lower() in ("false", "no"):
        return False
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    if re.fullmatch(r"-?\d*\.\d+", raw):
        return float(raw)
    return raw


def infer_type(name: str, values: list[Any]) -> tuple[str, list[str]]:
    present = [v for v in values if v not in (None, "")]
    lowered = name.lower()
    if not present:
        return "string", []
    if all(isinstance(v, bool) for v in present):
        return "bool", []
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in present):
        return ("money" if any(h in lowered for h in MONEY_HINTS) else "number"), []
    if all(isinstance(v, (dict, list)) for v in present):
        return "json", []
    strings = [str(v) for v in present]
    if all(DATE.match(s) for s in strings):
        return "date", []
    if all(s.lower() in BOOLISH for s in strings):
        return "bool", []
    distinct = sorted({s for s in strings})
    if len(distinct) <= 8 and len(distinct) < len(strings) and all(len(s) <= 32 for s in distinct):
        return "enum", distinct
    if max(len(s) for s in strings) > 80:
        return "text", []
    return "string", []


def infer_fields(rows: list[dict[str, Any]], id_field: str = "") -> list[dict[str, Any]]:
    columns: list[str] = []
    for row in rows:
        for key in row:
            if key not in columns:
                columns.append(key)
    fields: list[dict[str, Any]] = []
    for column in columns:
        kind, options = infer_type(column, [row.get(column) for row in rows])
        lowered = column.lower()
        fields.append(
            {
                "name": column,
                "label": humanize(column),
                "type": kind,
                "options": options,
                "required": False,
                "readonly": column in RESERVED or column == id_field,
                "sensitive": any(hint in lowered for hint in SENSITIVE_HINTS),
                "help": "",
            }
        )
    return fields


def pick_id_field(rows: list[dict[str, Any]]) -> str:
    columns = [key for row in rows for key in row]
    for candidate in ("id", "key", "uuid", "slug", "name"):
        if candidate in columns:
            return candidate
    return next((c for c in columns if c.endswith("_id")), columns[0] if columns else "id")


def with_platform_fields(fields: list[dict[str, Any]], id_field: str) -> list[dict[str, Any]]:
    out = list(fields)
    names = {f["name"] for f in out}
    if id_field not in names and "id" not in names:
        out.insert(
            0,
            {
                "name": "id",
                "label": "ID",
                "type": "string",
                "readonly": True,
                "options": [],
                "required": False,
                "sensitive": False,
                "help": "",
            },
        )
    if "last_actor_email" not in names:
        out.append(
            {
                "name": "last_actor_email",
                "label": "Last actor",
                "type": "string",
                "readonly": True,
                "options": [],
                "required": False,
                "sensitive": False,
                "help": "Set by the platform on every action; four-eyes checks it.",
            }
        )
    return out


def suggest_layout(fields: list[dict[str, Any]]) -> dict[str, Any]:
    visible = [f for f in fields if f["name"] != "last_actor_email" and f["type"] != "text"]
    columns = [f["name"] for f in visible][:6]
    filters = [
        {"field": f["name"], "label": f["label"], "kind": "select"}
        for f in visible
        if f["type"] == "enum"
    ][:3]
    status = next((f for f in fields if f["name"] == "status"), None)
    return {
        "list_columns": columns,
        "filters": filters,
        "default_sort": columns[0] if columns else "",
        "status_field": status["name"] if status else "",
    }


def infer_schema(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """One call for the wizard: sample rows in, a proposed app shape out."""
    id_field = pick_id_field(rows)
    fields = with_platform_fields(infer_fields(rows, id_field), id_field)
    return {"fields": fields, "id_field": id_field, **suggest_layout(fields), "sample": rows[:5]}


def _field(
    name: str,
    label: str,
    kind: str = "string",
    options: list[str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "name": name,
        "label": label,
        "type": kind,
        "options": options or [],
        "required": extra.get("required", False),
        "readonly": extra.get("readonly", False),
        "sensitive": extra.get("sensitive", False),
        "help": extra.get("help", ""),
    }


# Starter shapes for the app classes an internal-tools team actually builds.
# A template is a spec fragment, so "start from a template" and "start from
# your data" converge on the same editable document.
TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "approval_queue",
        "name": "Approval queue",
        "summary": "Items a human must approve or reject, with four-eyes and a written reason.",
        "governance": "Four-eyes on approve, mandatory reason, state machine.",
        "spec": {
            "icon": "shield",
            "fields": [
                _field("id", "Reference", readonly=True),
                _field("subject", "Subject", required=True),
                _field("requested_by", "Requested by"),
                _field("amount_usd", "Amount", "money"),
                _field(
                    "status",
                    "Status",
                    "enum",
                    ["pending", "needs_info", "approved", "rejected"],
                    readonly=True,
                ),
                _field("notes", "Notes", "text"),
                _field("last_actor_email", "Last actor", readonly=True),
            ],
            "list_columns": ["id", "subject", "requested_by", "amount_usd", "status"],
            "filters": [{"field": "status", "label": "Status", "kind": "select"}],
            "default_sort": "-id",
            "actions": [
                {
                    "id": "request_info",
                    "label": "Request more info",
                    "sets": {"status": "needs_info"},
                    "when": {"status": "pending"},
                    "requires_reason": True,
                },
                {
                    "id": "approve",
                    "label": "Approve",
                    "style": "primary",
                    "sets": {"status": "approved"},
                    "requires_reason": True,
                    "four_eyes": True,
                },
                {
                    "id": "reject",
                    "label": "Reject",
                    "style": "danger",
                    "sets": {"status": "rejected"},
                    "requires_reason": True,
                },
            ],
        },
    },
    {
        "id": "request_tracker",
        "name": "Request tracker",
        "summary": "Work items moving through a simple state machine with an owner.",
        "governance": "State machine, audited transitions.",
        "spec": {
            "icon": "list",
            "fields": [
                _field("id", "Ticket", readonly=True),
                _field("title", "Title", required=True),
                _field("owner", "Owner"),
                _field("priority", "Priority", "enum", ["low", "normal", "high", "urgent"]),
                _field(
                    "status",
                    "Status",
                    "enum",
                    ["new", "in_progress", "blocked", "done"],
                    readonly=True,
                ),
                _field("notes", "Notes", "text"),
                _field("last_actor_email", "Last actor", readonly=True),
            ],
            "list_columns": ["id", "title", "owner", "priority", "status"],
            "filters": [
                {"field": "status", "label": "Status", "kind": "select"},
                {"field": "priority", "label": "Priority", "kind": "select"},
            ],
            "default_sort": "status",
            "actions": [
                {
                    "id": "start",
                    "label": "Start",
                    "style": "primary",
                    "sets": {"status": "in_progress"},
                    "when": {"status": "new"},
                },
                {
                    "id": "block",
                    "label": "Block",
                    "sets": {"status": "blocked"},
                    "requires_reason": True,
                },
                {
                    "id": "complete",
                    "label": "Complete",
                    "sets": {"status": "done"},
                    "requires_reason": True,
                },
            ],
        },
    },
    {
        "id": "service_admin",
        "name": "Service admin panel",
        "summary": "Read and write an existing HTTP service; the platform copies no data.",
        "governance": "Per-action grants, audited write-through, credential by env-var name.",
        "spec": {
            "icon": "toggle",
            "datasource": {"kind": "rest", "id_field": "id"},
            "fields": [],
            "actions": [],
        },
    },
    {
        "id": "blank",
        "name": "Blank app",
        "summary": "Start from your own fields, or from pasted sample data.",
        "governance": "Inherits RBAC, audit, and dev→prod promotion like every app.",
        "spec": {
            "icon": "grid",
            "fields": [
                _field("id", "ID", readonly=True),
                _field("name", "Name", required=True),
                _field("notes", "Notes", "text"),
                _field("last_actor_email", "Last actor", readonly=True),
            ],
            "list_columns": ["id", "name"],
            "actions": [],
        },
    },
]


def template(template_id: str) -> dict[str, Any] | None:
    return next((t for t in TEMPLATES if t["id"] == template_id), None)


def draft_spec(
    *,
    app_id: str,
    name: str,
    description: str = "",
    owner_role: str = "",
    template_id: str = "blank",
    rows: list[dict[str, Any]] | None = None,
    datasource: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Builds a complete, validatable spec from a template and/or sample rows."""
    base = dict((template(template_id) or template("blank"))["spec"])
    spec: dict[str, Any] = {
        "app_id": app_id,
        "name": name,
        "description": description,
        "owner_role": owner_role,
        "icon": base.get("icon", "grid"),
        "datasource": {**base.get("datasource", {"kind": "internal"}), **(datasource or {})},
        "fields": [dict(f) for f in base.get("fields", [])],
        "list_columns": list(base.get("list_columns", [])),
        "filters": [dict(f) for f in base.get("filters", [])],
        "default_sort": base.get("default_sort", ""),
        "actions": [dict(a) for a in base.get("actions", [])],
    }
    if rows:
        inferred = infer_schema(rows)
        spec["datasource"] = {**spec["datasource"], "id_field": inferred["id_field"]}
        known = {f["name"] for f in spec["fields"]}
        spec["fields"] += [f for f in inferred["fields"] if f["name"] not in known]
        if not spec["list_columns"]:
            spec["list_columns"] = inferred["list_columns"]
            spec["filters"] = inferred["filters"]
            spec["default_sort"] = inferred["default_sort"]
    # Templates are written sparsely, so fill every optional key through the
    # models: a draft is edited as a whole document, and the editor should not
    # have to guess what a missing key meant.
    spec["fields"] = [FieldSpec(**f).model_dump() for f in spec["fields"]]
    spec["filters"] = [FilterSpec(**f).model_dump() for f in spec["filters"]]
    spec["actions"] = [ActionSpec(**a).model_dump() for a in spec["actions"]]
    return spec
