# Replacing Power Apps with a Devin-built internal tools platform

Audience: VP Engineering. Question on the table: can 13 internal apps live off Power Apps without
inheriting more cost than the $250K license?

## 1. Where I agree with your evaluation

The five axes are the right ones, and the two you ranked hardest are the two that actually matter.
Specifically:

- **Governance is the real product.** RBAC, audit trails, and environment separation are what you're
  buying. As a fintech you carry SOC 2 plus whatever your money-transmitter or bank-partner exams
  ask for, and "the tool did it" is a cheap answer to give an examiner.
- **Non-engineer editability is the most under-modeled cost.** Agreed, and it's under-modeled in
  both directions — teams overvalue it when buying (most internal apps end up edited by one or two
  power users, not by "ops") and undervalue it when leaving (those one or two people become ticket
  filers overnight).
- **Speed to first app favors Devin.** True but close to irrelevant: nobody renews a $250K contract
  over how fast app #1 shipped.

## 2. Where I'd reframe it

**a. The right comparison is app #13, not app #1.** Thirteen hand-built apps is thirteen codebases,
thirteen auth integrations, thirteen audit implementations, and thirteen on-call surfaces — that is
a losing trade against Power Apps even at $250K. One spec-driven platform plus thirteen declarative
app definitions is a different trade entirely: one service to run, one auth path to certify, and a
new app costs a config file. **That distinction, not Devin's coding speed, decides this.** The
prototype in this repo is built to make that claim concrete.

**b. Governance is not Power Apps' moat — it's Entra's.** Most of what governance means here (SSO,
group-based access, access reviews, DLP boundaries) is inherited from Microsoft's identity stack,
not authored in Power Apps. You already have an IdP, a change-management process, and production
logging for the money-moving path. The governance work is wiring an internal platform into those,
which is a bounded integration, not a rebuild. What is genuinely non-trivial to reproduce: exam-grade
*evidence generation* — an access review export and an immutable trail an auditor accepts.

**c. Runtime/lifecycle is real, but it's one service's worth of on-call, not thirteen.** Price it
honestly: one FastAPI service, one Postgres, your existing deploy pipeline, and a named owner. The
part people forget is not uptime — it's spec-schema migrations and the fact that someone has to hold
the pager for a queue ops depends on at 2am.

**d. Data connectivity is a moat only if your data is in Microsoft's estate.** Power Apps' hundreds
of connectors are worth a lot to a SharePoint/Dataverse shop. If your KYC cases, refunds, and flags
live in Postgres, Stripe, and internal services, those connectors are mostly a tax: premium
connectors are separately licensed, and on-prem sources need a gateway you also run. Fronting your
own HTTP APIs is a smaller problem than it looks — see the feature-flag app below, which reads and
writes an existing service and copies nothing.

**e. One axis is missing: authorship, and it isn't the same as editability.** Editability is
"change a field's label." Authorship is "invent a new app without an engineer." Power Apps sells
authorship, and it is the one thing a spec platform has to answer directly rather than reframe. The
prototype now does: a five-step builder turns a name plus a pasted CSV — or a live read of a
registered connection — into a working, governed app, with no engineer and no deploy. What it
deliberately does *not* copy is the canvas: an author picks fields, types, filters, and a state
machine, and the platform renders the screens. That trade buys uniformity (every app is redacted,
audited, and promotable the same way) and costs pixel-level layout control. If your ops org's apps
need bespoke layout, keep a Power Apps footprint for those.

**f. Also missing: how the $250K scales.** Power Apps pricing follows *users × apps*, so the bill
grows with headcount and with those 10 new apps. Platform cost follows engineer time and is roughly
flat after the build. The savings case is therefore stronger in year 2-3 than in year 1 — but year 1
is not free, and the honest number includes a named platform owner, not just the build.

## 3. What the prototype demonstrates

`opsdeck/` implements the platform, not the apps. All three current apps — KYC review queue, refunds
dashboard, feature-flag admin — are JSON specs against one renderer and one API. Mapped to your axes:

| Axis | How it's addressed | Status |
| --- | --- | --- |
| Governance — RBAC | Grants are `(role, app, permission)` rows, including per-action permissions like `act:approve`; an access review is one table | Working |
| Governance — audit | Every action, denial, and PII read is a hash-chained event with actor, reason, and before/after diff; `/api/audit/verify` proves no rewrite | Working |
| Governance — env separation | Specs are versioned per environment; edits land in `dev`, prod requires an explicit audited promote, with rollback | Working |
| Governance — controls | Four-eyes enforcement, mandatory written reason, PII redaction by permission, state-machine transitions | Working |
| Runtime and lifecycle | One service, one DB, one deploy; adding app #14 deploys nothing | Working |
| Speed to first app | Three apps are ~150 lines of spec each; no per-app code | Working |
| Non-engineer editability | Form editor over the spec: labels, types, choices, sensitivity, columns, filters, and the action state machine — plus dev preview, promote, rollback, version history | Working |
| Authorship | Five-step builder: template, data (paste CSV/JSON or read a connection), inferred fields with PII flagged, grants, review. Creating an app is one audited row, gated by a `create_app` platform permission | Working |
| Data connectivity | Reusable connection registry (base URL + credential *name*), test-and-preview before you build, specs reference `connection_id` + resource; internal storage or live REST passthrough | Working (internal + REST) |

**Why authoring stayed cheap.** The builder adds no second way into the platform: it assembles a
spec and hands it to the same validate → version → publish path an engineer's edit takes. So a
non-engineer creating app #14 gets RBAC, redaction, the audit chain, four-eyes, and dev→prod
promotion on day one, and there is one code path to certify rather than two. It is the same reason
the form editor was an afternoon of UI rather than a rewrite: it edits the document the API already
validates.

**The honest caveats.** Three, in order of how likely they are to bite:

- **Layout is not authorable.** Fields render in a generic list/detail shell. Anything needing a
  bespoke screen is an engineering request — see §2e.
- **Connectors are REST only.** Dataverse, on-prem SQL, and OAuth-flow SaaS are not covered;
  credentials are environment-variable names, not a secret manager with rotation.
- **Inference is a guess.** Types and PII flags are inferred from sample rows and shown for
  correction. Defaults lean safe (a column that looks like a tax ID is sensitive until someone
  clears it), but an author can still ship a badly typed field to dev.

The higher-leverage answer to all three is unchanged: "add a field to the refunds app" becomes a
request to Devin that produces a reviewable spec diff, on the same contract.

## 4. What I'd recommend

0. **Pilot authorship, don't assume it.** Give two ops power users the builder and one real app each
   this month. Whether they finish without an engineer is the single finding that decides how much
   Power Apps footprint you keep — and it is now testable in an afternoon rather than theoretical.
1. **Don't sell this as $250K of savings.** Sell it as owning the governance surface you're already
   accountable for, with cost that stops scaling with headcount.
2. **Run the decision per app, on one question: who edits this weekly?** Engineer-edited apps (feature
   flags, anything touching internal APIs) move first. Ops-authored apps move last or never.
3. **Migrate in order of governance benefit, not difficulty.** The KYC queue is the one an examiner
   will ask about; it's also where four-eyes and PII redaction are worth the most.
4. **Fund a named platform owner before app #4.** The failure mode for this class of project is not
   the build — it's an unowned internal platform two quarters later.
5. **Keep a Power Apps footprint if ops genuinely authors apps.** Paying for one seat tier to keep
   real citizen-developer workflows is cheaper than pretending an engineering team will absorb them.

## 5. Effort, in Devin sessions

- Platform hardening for production (SSO/OIDC, Postgres, deploy, access-review export): ~2-3 sessions.
- Each app migration once the platform is up: well under a session each; the work is the spec plus a
  data-source adapter.
- Long poles are not code: IdP integration approvals, agreeing the audit-evidence format with
  whoever owns SOC 2, and picking the owner.
