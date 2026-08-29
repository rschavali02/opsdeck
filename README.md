# Opsdeck — a spec-driven internal tools platform

A prototype answer to "can we replace Power Apps with something we build?". The bet: don't build 13
internal apps, build one platform whose apps are declarative specs. Governance, audit, and lifecycle
are platform properties, so every new app inherits them instead of reimplementing them.

Three apps ship seeded, matching the ones currently on Power Apps:

- **KYC Review Queue** — PII redaction by permission, four-eyes approval, mandatory reason.
- **Refunds Dashboard** — state machine (`requested → approved → paid`), separation of duties.
- **Feature Flag Admin** — a REST passthrough to an existing service; no data is copied.

None of them contains app-specific code. Each is a JSON document — see `backend/app/seed.py`.

## Run it

```bash
cd backend && python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m app.seed --reset
.venv/bin/uvicorn app.main:app --port 8000

cd ../frontend && npm install && npm run dev    # http://localhost:5173
```

Tests and lint:

```bash
cd backend && .venv/bin/python -m pytest && .venv/bin/ruff check app tests
cd frontend && npm run lint && npm run build
```

## Try the governance story in 3 minutes

The top-right selector switches persona (an IdP stand-in) and environment.

1. **RBAC** — as *Sam Rivera* (support) only the refunds app is visible. As *Jordan Blake*
   (ops analyst) the KYC queue is visible but Approve is disabled: no `act:approve` grant.
2. **PII** — open `KYC-1041` as Jordan: Tax ID reads `restricted`. As *Priya Nair* (ops manager,
   `view_sensitive`) it's in the clear, and the read itself is logged.
3. **Four-eyes** — approve a refund as Priya, then try to approve the same record again: refused,
   because she made the previous change.
4. **Audit** — the Audit trail page shows every action, denial, and PII read with actor, reason, and
   a before/after diff, hash-chained. The banner is a live re-verification of the chain.
5. **Change without deploy** — as Priya, open *Configure* on the KYC queue, rename it or add a
   filter, save. Dev shows it immediately; prod is unchanged until you promote. Both steps are
   audited and reversible.
6. **Connectivity** — the feature-flag app's rows come from `/demo/flag-service/flags` over HTTP;
   disabling a flag writes through to that service, and its token is referenced by env-var name so
   no credential lives in the spec.

## How it fits together

```
spec (JSON, versioned per env)  ──►  renderer (generic React screens)
        │                                    │
        ▼                                    ▼
   RBAC grants  ──────────────────►  API: list / read / act
        │                                    │
        ▼                                    ▼
  connector (internal | REST)        hash-chained audit event
```

- `backend/app/spec.py` — the app-spec schema. This is the contract everything else reads.
- `backend/app/rbac.py` — `(role, app, permission)` grants; `act:<id>` gates individual workflow actions.
- `backend/app/audit.py` — append-only, hash-chained events plus `verify_chain`.
- `backend/app/connectors.py` — internal storage and REST passthrough behind one interface.
- `backend/app/main.py` — the API; all data changes flow through spec-declared actions, which is what
  makes the audit trail complete rather than best-effort.
- `frontend/src/pages/` — one renderer per screen type, driven entirely by the spec.

## What's deliberately not built

Prototype boundaries, listed so nobody mistakes them for oversights:

- Auth is an `X-Opsdeck-User` header standing in for OIDC; roles would come from a group claim.
- SQLite, not Postgres; no migrations.
- The spec editor is validated JSON, not a form builder — see `MEMO.md` §3 for why that gap matters.
- No scheduled jobs, notifications, file uploads, or per-row data-level permissions.

`MEMO.md` holds the build-vs-buy analysis this prototype supports.
