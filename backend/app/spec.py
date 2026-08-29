"""Declarative app-spec schema.

An internal app is a document, not a codebase. Everything the renderer needs —
fields, list columns, filters, workflow actions, and the permissions each action
requires — lives here, so an ops lead can change a label, add a filter, or
tighten who may issue a refund without an engineer opening an editor.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

FieldType = Literal["string", "text", "number", "money", "bool", "date", "enum", "json"]


class FieldSpec(BaseModel):
    name: str
    label: str
    type: FieldType = "string"
    required: bool = False
    readonly: bool = False
    options: list[str] = Field(default_factory=list)
    help: str = ""
    # Fields marked sensitive are redacted for users without the app's
    # 'view_sensitive' permission, and never written to the audit diff in clear.
    sensitive: bool = False

    @field_validator("options")
    @classmethod
    def enum_needs_options(cls, v: list[str], info: Any) -> list[str]:
        if info.data.get("type") == "enum" and not v:
            raise ValueError("enum fields need at least one option")
        return v


class FilterSpec(BaseModel):
    field: str
    label: str = ""
    # 'select' renders the field's enum options; 'search' does substring match.
    kind: Literal["select", "search"] = "select"


class ActionSpec(BaseModel):
    """A workflow transition. Actions are the only way app data changes, which
    is what makes the audit trail complete rather than best-effort."""

    id: str
    label: str
    # Permission required to run it, e.g. 'act:approve'. Defaults to act:<id>.
    permission: str = ""
    sets: dict[str, Any] = Field(default_factory=dict)
    # Prompt the operator for free-text justification, stored on the audit event.
    requires_reason: bool = False
    # Only offered when the record currently matches every key/value here.
    when: dict[str, Any] = Field(default_factory=dict)
    # Block the actor who created/last-touched the record from also approving it.
    four_eyes: bool = False
    style: Literal["primary", "danger", "default"] = "default"

    def required_permission(self) -> str:
        return self.permission or f"act:{self.id}"


class DataSourceSpec(BaseModel):
    """Where the rows come from.

    'internal' is platform-managed storage; 'rest' proxies an existing service
    so an app can front the systems the company already runs.
    """

    kind: Literal["internal", "rest"] = "internal"
    url: str = ""
    # Name of an environment variable holding the bearer token. Secrets are
    # referenced, never stored in the spec.
    auth_env: str = ""
    id_field: str = "id"


class AppSpecModel(BaseModel):
    app_id: str
    name: str
    description: str = ""
    icon: str = "grid"
    datasource: DataSourceSpec = Field(default_factory=DataSourceSpec)
    fields: list[FieldSpec]
    list_columns: list[str] = Field(default_factory=list)
    filters: list[FilterSpec] = Field(default_factory=list)
    default_sort: str = ""
    actions: list[ActionSpec] = Field(default_factory=list)
    # Roles listed here are offered in the admin UI; grants still gate access.
    owner_role: str = ""

    @field_validator("list_columns")
    @classmethod
    def columns_exist(cls, v: list[str], info: Any) -> list[str]:
        names = {f.name for f in info.data.get("fields", [])}
        unknown = [c for c in v if c not in names]
        if unknown:
            raise ValueError(f"list_columns reference unknown fields: {unknown}")
        return v

    def field_map(self) -> dict[str, FieldSpec]:
        return {f.name: f for f in self.fields}

    def action(self, action_id: str) -> ActionSpec | None:
        return next((a for a in self.actions if a.id == action_id), None)


def validate_spec(raw: dict[str, Any]) -> AppSpecModel:
    return AppSpecModel.model_validate(raw)
