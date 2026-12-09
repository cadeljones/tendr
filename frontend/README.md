# Tendr frontend

This directory is the npm workspace root. Build `frontend/Dockerfile` with `frontend/`
as the build context; its working directory is `/app`. Compose starts `npm run dev:provider`
on port 5173 and `npm run dev:triage` on port 5174.

Proxy `/provider/*` and `/triage/*` to the respective Vite servers **without stripping
the prefix**. Forward WebSocket upgrades at `/provider/hmr` and `/triage/hmr`; the
browser uses the proxy's host, port, and scheme. For non-localhost public hostnames,
set `__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS` to the exact hostname in both Vite
services rather than disabling Vite's host check. Forward `/api/*` on the same
origin and stream `/api/events` without buffering. Direct Vite URLs do not proxy
the API.

From this directory run `npm ci`, `npm run check`, `npm test`, and `npm run build`.
The image and `.node-version` use Node 26.14.0, which is available while 26.15.0 is
not. Update the Docker base tag and digest together once 26.15.0 is published.

After an API contract change, run `docker compose build api` and `just openapi`
from the repo root. This exports the FastAPI schema and regenerates
`shared/src/schema.generated.ts`, which supplies the request and response types
used by `shared/src/api.ts`. Commit the generated diff with the API change.
`just check` verifies that the generated types match the backend schema.

## Integration assumptions

- An upload creation ID is also the declared attachment ID used in `attachmentIds`.
  The API finds accepted parts in storage; the frontend does not send ETags to
  `/complete`. Completion should be retry-safe if the first response is lost.
- Triage sends the version and visible ready attachment IDs at the moment of explicit
  review. The server remains authoritative for rejecting stale reviews and for
  requiring disposition before closure when media is unavailable.
- Drafts and video files are kept in memory only. Sign out or close the tab to
  discard them; open-tab transfer failures can be retried without reselecting the file.

Docs: [M1 checklist](../docs/milestone-1.md),
[workflow and delivery](../docs/decisions/0002-workflow-and-delivery.md).
