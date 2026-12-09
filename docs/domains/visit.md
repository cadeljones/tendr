# Reference workflow: submit a visit and follow up

## Submit a report

The provider signs in and selects an assigned patient. The server resolves office routing and enforces [access rules](../decisions/0001-access.md). Text and vitals reach triage even if a declared video is pending. A retry with the same key must not create another report, case, or submission event.

## Resume an upload

The browser keeps the selected video and entered fields in the open tab. On retry the API lists storage-confirmed parts and signs missing ones. Worker validation makes the completed object playable.

## Review and follow up

The triage app refetches on empty SSE invalidations without replacing unsaved notes. Report version and ready attachments together determine review freshness. A reviewer can flag or record outreach before media arrives. Closing requires a current review and disposition of missing media.

**Start in code:** [API routes](../../backend/tendr/main.py) → [reports](../../backend/tendr/reports.py), [access](../../backend/tendr/security.py), [media](../../backend/tendr/media.py), [events](../../backend/tendr/events.py); [provider UI](../../frontend/provider/src/provider.tsx) and [triage UI](../../frontend/triage/src/triage.tsx).

**Verify:** `just test` covers service boundaries; `just e2e` exercises the [two-role path](../../tests/visit.spec.ts); `just recovery` tests multipart resumption. See [workflow and delivery](../decisions/0002-workflow-and-delivery.md) for tradeoffs.
