# Reference workflow: submit a visit and follow up

## Submit a report

The provider signs in and selects any patient in their office's directory. The server checks office membership and routes the report to that office; providers can read only their own reports. See [access rules](../decisions/0001-access.md). Text and vitals reach triage even while declared media are pending. A retry with the same key must not create another report, case, or submission event.

## Amend a report

A correction publishes a new immutable version of the observations, vitals, and selected attachment IDs. The case and claim stay in place; previous versions and outreach remain in history. Historical attachments display current availability, so a clip that finishes processing can be opened from the version that declared it. This does not change what was available at a recorded review. Retrying the same amendment is safe; a stale amendment cannot overwrite a newer version.

## Resume an upload

The browser keeps the selected files and entered fields in the open tab. Each attachment retries independently from storage-confirmed parts. The non-root worker delegates decoding to a networkless codec service without database or storage credentials. It verifies the bytes and creates private JPEG or H.264 MP4 previews. Each upload is limited to 64 MiB; a video is limited to two minutes. A report version can declare up to 20 attachments and 128 MiB. Providers are limited to 20 uploads in flight; the worker retires terminal uploads left unattached for seven days and preserves files in report history. Closing the tab discards unsent edits and selected files, so the app warns before leaving unfinished transfers.

## Report lists

`GET /api/reports` (own reports) returns newest first. `GET /api/triage` (office reports) prioritizes open high-risk cases before other open cases, with closed cases last. Within each group, order is by descending submission time and report ID. `offset` defaults to 0; `limit` defaults to 50 and accepts 1–100. The UI filters loaded cases and lets users load further pages. Each successful page read records one audit event with scope and returned count. Detail, version history, and playback retain their individual audit events.

`submittedAt` is the original submission time; `updatedAt` is the publication time of the returned revision, not the time of media or triage activity.

## Review and follow up

The triage app refetches on empty SSE invalidations without replacing the open case or its unsaved notes. A new version and newly ready media are separate reasons to review. Report version and ready attachments together determine freshness. A reviewer can flag or record outreach before media arrives. Closing requires the current version, a current review, and a saved reason for failed or abandoned media; pending media still blocks closure. An amendment reopens completed follow-up and retains its history.

Claiming assigns responsibility without excluding colleagues. Concurrent claim changes are rejected if the assignee changed since the tab last loaded. The action history records who acted, regardless of who held the claim.

Current triage lists and case details include the saved `dispositionReason` for an attachment, if any. Provider responses and version snapshots do not reveal disposition reasons.

**Start in code:** [API routes](../../backend/tendr/main.py) → [reports](../../backend/tendr/reports.py), [access](../../backend/tendr/security.py), [media](../../backend/tendr/media.py), [events](../../backend/tendr/events.py); [provider UI](../../frontend/provider/src/provider.tsx) and [triage UI](../../frontend/triage/src/triage.tsx).

**Verify:** `just test` covers service boundaries, including [report history, paging, and auditing](../../backend/tests/test_m2_reports.py); `just e2e` exercises the [two-role path](../../tests/visit.spec.ts); `just recovery` tests multipart resumption; `just m2` exercises [amendments and media previews](../../tests/m2.spec.ts). See [workflow and delivery](../decisions/0002-workflow-and-delivery.md) for tradeoffs.
