# Tendr verification guide

Choose checks based on the behavior and boundaries a change can affect. Use the same repo entry points as CI; the fallback commands work without Just. Run from the repository root.

| Change | Run | What it proves |
|---|---|---|
| Types, imports, API contract, or docs | `just check` / `./scripts/verify check` | Lint, formatting, typing, import boundaries, both frontend builds, OpenAPI drift, and local docs links. |
| Auth, RLS, migrations, case state, worker jobs, or Redis/SSE recovery | `just test` / `./scripts/verify test` | Fresh migrations, real service and access tests, and frontend component tests. |
| Provider-to-triage behavior, browser routing, or playback | `just e2e` / `./scripts/verify smoke` | The reference visit runs in two browser contexts through the real Compose stack. |
| Multipart upload or open-tab upload recovery | `just recovery` / `./scripts/verify recovery` | Storage-confirmed parts are not resent after a dropout. Redis subscriber recovery is covered by `just test`. |
| Amendments and iPhone-format media | `just m2` / `./scripts/verify m2` | An already-open triage tab receives a newer report, keeps notes, renders synthetic HEIC/HEVC previews, and rejects stale closure. |
| Setup, runtime pins, or Compose startup | `just doctor`, then `just dev` or `docker compose up --build --wait` from a fresh clone | The documented prerequisites, startup, both app routes, and `/api/health` work without local agent settings or credentials. |

Use the [staging rehearsal](staging.md) to verify the built apps behind the two-replica gateway and to rehearse recovery from a paired database and media backup.

For docs-only changes, `python3 scripts/check-doc-links.py` is the targeted check when host Python is available. Use the [domain index](domains/README.md) to find tests for a specific behavior.

## Patterns

- Use the smallest check that can catch the regression. Test pure rules and UI states in isolation; use real services for RLS, transactions, Redis delivery and signed storage. Use a browser when the guarantee spans apps or depends on browser behavior.
- Assert outcomes and invariants: who can see the record, whether a retry duplicated it, or whether the tab caught up. Wait for observable events rather than adding sleeps. Use synthetic data and isolated test services; `scripts/verify` provisions its own Compose project and volumes.
- In the handoff, name the commands run and what passed, failed, or could not be run. Flag skips, stale artifacts, or unresolved failures where they weaken the claim. Link a regression test to the domain rule it proves.
