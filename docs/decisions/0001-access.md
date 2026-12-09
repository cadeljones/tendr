# 0001: Access and office administration

**Status:** Accepted. M1 used seeded identities and a restricted CLI; M2 adds [office-facing administration and a shared patient directory](../domains/office.md).

## V1 decision

| Action | Who can do it | How |
| --- | --- | --- |
| Provision, reset, or revoke a provider account | Active office staff in that provider's office | Office-facing application |
| Provision, reset, or revoke another office staff member | Active office staff in the same office | Office-facing application |
| Create or deactivate an office and bootstrap its first staff account | System administrator | Restricted administrative script |

In v1, both account-management capabilities come with the office-staff role. There is no public signup, cross-office administration by office staff, or super-admin web interface. Authentication remains first-party and runnable locally without an external identity provider or MFA.

## Access and revocation

- **No email invites or shared default password.** Issue a unique, expiring, single-use temporary password, reveal it once for staff-mediated handoff, and store its Argon2id hash. The credential is bound to its account, role, and office. Consuming it grants only a short-lived setup session that can set a permanent password. Reset through the same audited flow and revoke existing sessions. Demo credentials require explicit local/test mode; fail closed elsewhere.
- **Providers and triagers are the browser roles.** All providers can look up and submit visits for patients in their own office. They can read their own reports only, with no access to the office queue or internal notes. Triagers act on cases routed to their office. The server verifies the patient belongs to the provider's office and persists the office at submission. A shared directory removes the need to maintain assignments for each provider and patient.
- **API authorization plus RLS.** Apply role, membership and scope checks to reports, upload and playback, and SSE. Run the API as a non-owner without `BYPASSRLS`, set identity per transaction, and use separate migration and service roles. Use opaque Postgres sessions, `HttpOnly` cookies (`Secure` in production), CSRF protection and sign-in throttling. Revalidate SSE on events and periodically while idle. Revocation or office deactivation removes affected access, including sessions and live subscriptions, without deleting records or audit history.
- **Audit access and state changes.** Record actor, target, office, time and outcome for provisioning, resets, activation, revocation, office changes, report/media access, and workflow changes. Restrict audit access; keep clinical contents, credentials, and signed URLs out of operational logs, traces, and job payloads.

Sign-in attempts reserve capacity in shared Postgres before verification: 30 per IP and 15 per case-normalized username per five minutes. Bounded shards recycle expired entries and fail closed when full. Only the isolated Docker gateway hop supplies the client IP; staging can accept Tailscale Serve over its private socket. Setup sessions can set a password once without the consumed temporary credential. An established session needs the current password to change it, and a change revokes all prior sessions. See [access tests](../../backend/tests/test_access.py).

[Synthetic staging restores](../staging.md#rehearse-a-restore) discard sessions and credentials inside the restore transaction. Non-demo accounts stay disabled; reconcile authorization against a trusted source before provisioning fresh identities. A snapshot cannot establish who still has access.

## Tradeoff and revisit

Temporary passwords avoid a mail dependency but make staff responsible for secure handoff and recovery. M1 uses a username as the account identifier, so sign-in does not require collecting an email address. Review password-only access before using real patient data.

The broad office-staff role keeps v1 administration simple, but it grants more authority than some staff will need and lets one staff member revoke another. Script-only office lifecycle management keeps global privileges out of the web application, but it makes onboarding, offboarding, and recovery dependent on a system administrator. Before rollout, define how an office recovers if its last active staff member loses access.

Revisit before onboarding beyond the initial offices, or sooner if an office needs to delegate account administration. Plan to make **manage providers** and **manage office staff** independent permissions, separate from normal triage access. Add a restricted, audited **super-admin interface** for office creation, initial staff provisioning, and deactivation when script-based administration no longer meets the team's needs. Decide privilege levels, delegation rules, and stronger sign-in requirements for that interface before building it.
