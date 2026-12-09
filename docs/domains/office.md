# Onboard an office and assign patients

A restricted operator CLI creates or deactivates an office and provisions its first triager. Thereafter, active triagers use **Office settings** in the triage app to provision or revoke named providers and other triagers, create patients, and manage provider assignments in their office.

- A new or reset account gets an eight-character, single-use temporary password made up of uppercase letters and digits, without easily confused characters like `0` and `O`. It expires after 24 hours and is shown once for staff-mediated handoff; first sign-in can only set a permanent password. Reset or revocation invalidates affected sessions. The browser workflow protects the last active triager from revocation; recovery of a locked-out office requires an authorized operator.
- Assignment is office-scoped. The server resolves the destination office when a provider submits. Later changes affect future visits and do not reroute historical cases or delete audit history.
- API role checks and scoped database operations both enforce access. Read or mutate another office's records only through an explicitly authorized operator workflow. Account and assignment writes record the actor and target without recording credentials.

**Start in code:** [office endpoints](../../backend/tendr/office.py), [database access rules](../../backend/migrations/versions/0004_office.py), [operator CLI](../../backend/tendr/cli.py), and [office UI](../../frontend/triage/src/office.tsx).

**Verify:** `just test`, including [the office integration tests](../../backend/tests/test_office.py). See the [access decision](../decisions/0001-access.md) for the tradeoffs and real-data prerequisites.
