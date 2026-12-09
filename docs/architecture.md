# Tendr architecture

```text
Browser → Caddy → provider SPA (/provider/), triage SPA (/triage/), FastAPI (/api/)
Browser ↔ private blob storage via authorized, short-lived URLs
FastAPI → Postgres (sessions, reports, cases, job intent, audit, outbox)
Outbox relay → Redis (live invalidations and worker jobs)
Redis → API replicas → SSE → triage refetches through the authorized API
Media worker ↔ private blob storage; worker commits results and outbox to Postgres
Media worker ↔ private Unix socket ↔ non-root, networkless codec service
```

Compose runs the full path. Caddy handles same-origin cookies, both Vite HMR paths, and unbuffered SSE. Browser uploads use a separately reachable signed storage endpoint with explicit CORS. See [access](decisions/0001-access.md) and [workflow and delivery](decisions/0002-workflow-and-delivery.md).

## Repository conventions

- **Backend:** Python, FastAPI, `uv`, Ruff, `ty`, SQLAlchemy 2 and Alembic. A modular monolith with thin routes, named workflows owning transactions, and persistence/adapters behind them. Use Import Linter for dependency direction; extract reuse when rules demonstrably coincide, avoiding generic CRUD layers. SQLAlchemy/Alembic preserves the API-first stack; Django's integrated ORM/admin was the strongest alternative. Review autogeneration from a DB at the committed head; write grants and RLS explicitly. CI verifies one head, a fresh upgrade and `alembic check`. Startup only applies committed revisions.
- **Frontend:** Two React/TypeScript Vite SPAs in one npm workspace and lockfile. Use Tailwind and shared shadcn/ui primitives, TanStack Query, and a generated shared OpenAPI client. Keep feature code in its app; share proven primitives through package exports and prohibit cross-app imports. Use Just as a thin command menu; add Nx/Turborepo only if workspace complexity warrants it.
- **Checks:** Pin and reuse commands. Optional check-only pre-commit hooks cover staged lint/format, merge markers, large files, and secrets; run secret scanning in CI too. Host `uv` and Node are optional for editors and hooks. Use pytest and Vitest/React Testing Library for rules and components, pytest/HTTPX against real Postgres for permissions and transactions, real services for failure guarantees, and Playwright for the thin smoke. Isolate test DB, Redis, and storage from demo state. Test outcomes and invariants.
- **Docs and ownership:** README is the runbook; M1 is the acceptance contract; decisions explain why. As workflows land, add short glossary and domain pages with behavior, failure modes, and code/test links. Use targeted `Docs:` pointers and update behavior, docs, and tests together. Start with link validation and required CI checks; enable required human approval once a second maintainer exists. Add coverage manifests, context skills, and hooks when there are implemented boundaries to check. Humans review changes to canonical intent.
