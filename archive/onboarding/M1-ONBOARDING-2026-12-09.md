# Tendr M1 blind onboarding assessment — 2026-12-09

> Historical assessment for commit `2782141`. The README and `docs/` are the current project guidance.

**Result: 10/10.** A fresh GPT-6.2 Sol agent in Codex followed the README from a no-local clone of commit 2782141. It received ten questions but no prior chat, project .env, existing Codex configuration, or troubleshooting help. The operator checked its answers against the command trace. The assessment used synthetic data and dedicated Compose projects on the Linux VM with Just 1.21.0.

| Question | Result and evidence |
|---|---|
| 1. Prerequisites and README path | Identified Git, Docker Compose, and optional Just; reached startup without app credentials or host language runtimes. |
| 2. Healthy startup | `just dev` passed; migration and seed jobs succeeded; provider, triage, and `/api/health` each returned HTTP 200. |
| 3. Reference visit | Playwright verified live pending-media arrival, outreach, playback, re-review with notes preserved, risk flag, and follow-up completion. |
| 4. Interrupted upload | The test observed one PUT for the accepted first part and two attempts for the interrupted second part; observations stayed intact. |
| 5. Verification selection | `just check`, `just test`, `just e2e`, and `just recovery` passed: 11 backend tests, 3 frontend tests, and both browser scenarios. |
| 6. Access and credential setup | Identified server-derived office routing and RLS. Direct probes verified single-use temporary credentials, setup-only restrictions, CSRF, session rotation, and revocation. |
| 7. Redis/SSE recovery | Submitted during a deliberate Redis outage, observed an unsent Postgres outbox row, and saw an open triage tab catch up with one SSE connection and one navigation total. |
| 8. Late media and stale review | Located the version and ready-set guards and cited regression coverage for stale closure. |
| 9. Docs and code navigation | Discovered both skills and traced the late-media rule to its domain page, decision, backend, frontend, and tests. |
| 10. Cleanup and boundaries | Stopped its own Compose stack, left the checkout clean, and identified deferred and unverified behavior. |

**Friction:** README links use port 8080. The isolated run chose different ports, and the agent correctly followed the URLs printed by `just dev`.

**Limits:** Fresh checkout and agent session, not a fresh machine or cold image cache. The trial did not independently run the no-Just startup path, macOS, edit-driven hot reload, other harness onboarding, the CI secret scan, or hosted CI. No source files were changed during the assessment.
