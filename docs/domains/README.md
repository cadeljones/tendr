# Tendr domain documentation

Start here when changing a workflow, permission, or data invariant. Domain pages describe **what the application does today**, in terms that a developer or coding agent can check against code and tests.

- [Submit a visit and follow up](visit.md): report submission, media recovery, live triage, and review.
- [Onboard an office and manage its patient directory](office.md): scoped provisioning, revocation, and shared access to office patients.

Use the [glossary](../glossary.md) for shared terms, the [architecture map](../architecture.md) for service and code boundaries, and the decision records for rationale ([access](../decisions/0001-access.md), [workflow and delivery](../decisions/0002-workflow-and-delivery.md)). Use the [M1 checklist](../milestone-1.md) for the starter and the [M2 checklist](../milestone-2.md) for the expanded scope.

## Maintain a domain page

1. **Read it before changing the code.** Follow its links to the related decision, implementation, and checks. If it disagrees with the code or tests, resolve the discrepancy explicitly before treating the drift as a new rule.
2. **Document the behavior in the same change.** Keep the page short: purpose and actors, the normal workflow, invariants and failure cases, then links to the code and the tests or commands that verify them. State what happens on retry, concurrent change, or denied access where it matters. Put planned behavior in the milestone or decision record until it exists.
3. **Keep one source for each rule.** Update the existing page rather than copying it. Add or split a page only when there's a distinct workflow to navigate; update this index and remove stale references. Update the glossary if terminology changes. Record changes to approved intent in a decision record, with the reason and tradeoff.
4. **Point back from consequential code.** Use a short `Docs:` comment when code depends on a non-obvious rule, for example `Docs: docs/domains/visit.md#review-and-follow-up`. Link the decision instead when the rationale is what matters. Run the relevant behavior tests and `python3 scripts/check-doc-links.py` (or the container-based `just check`). Link the updated page and test in the PR or handoff.
