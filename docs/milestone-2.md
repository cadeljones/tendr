# Milestone 2: complete workflow and staging rehearsal

Build on the runnable [M1 foundation](milestone-1.md). Prepare the workflow for a synthetic-data staging rehearsal; real-patient use is a separate decision.

| Slice | Acceptance |
|---|---|
| Report amendments | Correct observations or vitals while another triager has the original open. Keep immutable versions, one case, and prior follow-up. Show the new version without clearing notes. Reject a stale review or closure, including one sent after another triager reviews the newer version. |
| iPhone library media | Select multiple photos and clips independently. Accept HEIC/HEIF and JPEG photos and H.264/HEVC MOV/MP4 from the library. Resume each file from storage-confirmed parts. Validate actual bytes, keep private originals, and display oriented JPEG/H.264 derivatives. Verify synthetic format fixtures in CI and reserve real iPhone Safari capture/upload sign-off for a device trial. |
| Shared triage | Claim, release, or reassign a case without excluding colleagues. Filter by urgency and review state. Preserve action and follow-up history with the actual actor. |
| Office onboarding | Enroll named staff/providers with one-time passwords, create patients available to every provider in that office, and revoke access from the same office only. Prove API/RLS isolation and keep global office operations in the restricted CLI. |
| Staging rehearsal | Serve built apps with two API replicas, separate relay and worker, and private multipart storage. Demonstrate catch-up, retry after API interruption, worker recovery, and restore of Postgres plus its referenced media. Validate against the chosen HTTPS ingress and managed S3 separately once those services are selected. |

**Before a real-data pilot:** Team review of recording consent, retention for browser drafts and media, sign-in policy, audit access, backup recovery, and coverage for urgent and after-hours cases. No patient media is needed to validate the repo or local rehearsal.
