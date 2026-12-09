# Reference workflow: submit a visit and follow up

## Submit a report

The provider signs in and selects any patient in their office's directory. The server checks office membership and routes the report to that office; providers can read only their own reports. See [access rules](../decisions/0001-access.md). Text and vitals reach triage even while declared media are pending. A retry with the same key must not create another report, case, or submission event.

## Amend a report

A correction publishes a new immutable version with the current observations, vitals, and selected attachments. The case and claim stay in place; previous versions and outreach remain in history. Retrying the same amendment is safe. The server rejects a conflicting change from a stale version, so providers must reload before deliberately applying their edits to a newer version.

## Resume an upload

The browser keeps the selected files and entered fields in the open tab. Each attachment retries independently from storage-confirmed parts. The worker checks actual bytes and generates private JPEG previews for HEIC/HEIF and JPEG photos, and H.264 MP4 previews for H.264/HEVC MOV and MP4 clips. Originals stay private. Each upload is limited to 64 MiB; a video is limited to two minutes. M2 allows up to 20 attachments and 128 MiB per report version. Closing the tab discards unsent edits and selected files.

## Review and follow up

The triage app refetches on empty SSE invalidations without replacing unsaved notes. A new version and newly ready media are separate reasons to review. Report version and ready attachments together determine freshness. A reviewer can flag or record outreach before media arrives. Closing requires the current version, a current review, and disposition of failed or abandoned media. An amendment reopens completed follow-up and retains its history.

Claiming assigns responsibility without excluding colleagues. Concurrent claim changes are rejected if the assignee changed since the tab last loaded. The action history records who acted, regardless of who held the claim.

**Start in code:** [API routes](../../backend/tendr/main.py) → [reports](../../backend/tendr/reports.py), [access](../../backend/tendr/security.py), [media](../../backend/tendr/media.py), [events](../../backend/tendr/events.py); [provider UI](../../frontend/provider/src/provider.tsx) and [triage UI](../../frontend/triage/src/triage.tsx).

**Verify:** `just test` covers service boundaries; `just e2e` exercises the [two-role path](../../tests/visit.spec.ts); `just recovery` tests multipart resumption; `just m2` exercises [amendments and media previews](../../tests/m2.spec.ts). See [workflow and delivery](../decisions/0002-workflow-and-delivery.md) for tradeoffs.
