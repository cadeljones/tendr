# Tendr backend

The FastAPI service serves `/api` directly (`/api/health`, `/api/openapi.json`). Use the root Compose workflow for the runnable demo. Inside the backend image, `/app` is the working directory:

```sh
uv run alembic upgrade head
uv run python -m tendr.cli seed
uv run uvicorn tendr.main:app --host 0.0.0.0 --port 8000
uv run python -m tendr.relay
uv run python -m tendr.worker
```

## Access

- Use distinct credentials: `DATABASE_URL` → `tendr_api`, `MIGRATION_DATABASE_URL` → `tendr_migrate`, `WORKER_DATABASE_URL` → `tendr_worker`, `RELAY_DATABASE_URL` → `tendr_relay`. Bootstrap the non-bypass roles before applying migrations, make `tendr_migrate` the database/schema owner, and do not grant service roles membership in it.
- Demo seeds and demo sign-in require `DEMO_MODE=true` **on both seed and API** together with a local `APP_ENV` (`local`, `test`, `dev`, or `development`). The default is production: demo credentials are rejected, and session cookies are secure. The backend does not use the migration credential at API runtime.
- From an owner-only environment, `uv run python -m tendr.cli issue-temporary NAME --role triager --office demo-office` provisions a new account and prints its single-use credential once. `issue-temporary NAME` resets an existing account and revokes its sessions. `revoke NAME` and `deactivate-office OFFICE` revoke access without deleting history. See the [access decision](../docs/decisions/0001-access.md).

## Media And Delivery

- `S3_ENDPOINT` is internal; `S3_PUBLIC_ENDPOINT` must be reachable by browsers and preserve the signed host, path, and query. Provision a private `S3_BUCKET`, set `S3_ACCESS_KEY` and `S3_SECRET_KEY`, and configure CORS at storage. The worker also needs to list multipart sessions (`tendr-media/` prefix), complete them and abort them. Playback URLs and part URLs expire after five minutes; already-issued URLs are not individually revoked.
- The demo accepts HEIC/HEIF or JPEG photos and H.264/HEVC MOV or MP4 clips, up to 64 MiB per attachment, in 5 MiB parts. Completion freezes the storage-confirmed list into durable PostgreSQL job intent. The worker verifies the bytes and creates JPEG or H.264 MP4 derivatives; clips are limited to 120 seconds. Originals remain private. An unfinished upload expires after one hour; failed or abandoned media requires an explicit disposition before closure. Use synthetic fixtures only.
- `REDIS_URL` connects the API, relay and worker. The relay retries unsent outbox rows; the worker reconciles due jobs from Postgres even if Redis loses the queue. An interrupted worker leaves a five-minute claim lease. Live subscribers get data-free invalidations on subscription and recovery, `paused` on Redis failure, and `revoked` on expired or revoked access. See the [workflow decision](../docs/decisions/0002-workflow-and-delivery.md).
- Start the separate `codec` service alongside the worker. The non-root worker sends bounded decode requests over a private Unix socket; the codec container has no network or app credentials. A processing job that exhausts its attempts fails even after a worker crash. Terminal unattached files are retired after seven days without deleting attachments in report history.

## Checks

In `backend/`: `uv run ruff check`, `uv run ruff format --check`, `uv run ty check`, `uv run lint-imports`, and `uv run pytest`. Integration tests require isolated, migrated Postgres (`DATABASE_URL` and `MIGRATION_DATABASE_URL`, with `APP_ENV=test` or `local`); the storage, relay and SSE tests also use the worker/relay URLs, Redis and S3 settings. They write synthetic data and test real role grants, so never point them at a deployment database. `uv run alembic check` uses the migration connection.
