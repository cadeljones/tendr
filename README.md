# Tendr

Home care providers submit visit observations, vitals, and short clips. A primary care office triage team reviews reports, flags high-risk cases, and records follow-up.

**Tendr's local demo uses synthetic data.** Start with the M1 reference visit below, then see [M2](docs/milestone-2.md) for amendments, multi-file phone media, queue ownership, office onboarding, and the [staging rehearsal](docs/staging.md).

## Run the M1 demo

1. On macOS or Linux, clone the repo with Git and install Docker with Compose. Just is optional; running the demo needs no host Python, Node, or cloud credentials.
2. Run `just dev` or `docker compose up --build --wait`. Startup applies migrations and seeds synthetic data. Open [Provider](http://localhost:8080/provider/) and [Triage](http://localhost:8080/triage/) in separate browser contexts (e.g., one normal and one private window).
3. Sign in as `provider` / `provider-demo-2026!` and `triager` / `triager-demo-2026!`. Enter observations, pulse, and blood pressure for the seeded patient. Run `just demo-clip` to generate a synthetic MP4 and submit while the video is uploading. Watch it arrive in the triage queue, play it when ready, review it, flag it, and record follow-up. Without Just, build the fixture with `docker compose --profile test build e2e` and save it with `docker run --rm --entrypoint cat tendr-e2e:local /tests/demo.mp4 > demo.mp4`.
4. Run `just check`, `just test`, `just e2e`, and optionally `just recovery`. Without Just, run `./scripts/verify check`, `test`, `smoke`, and `recovery` respectively. Verification uses separate Compose projects and volumes. To see the full path automatically, run the browser smoke.

### Install Just (optional)

- **macOS:** `brew install just`
- **Debian or Ubuntu:** `sudo apt update && sudo apt install just`

You can also download a prebuilt binary from the [Just releases page](https://github.com/casey/just/releases). Confirm with `just --version`, then run `just --list` from the repository root to see the available commands.

### Daily development

- Both web apps hot-reload. Run `just dev` again after changing lockfiles, container configuration or backend code. Local images pin Python 3.15.3 and Node 26.14.0 (the Node 26.15.0 image was unavailable at setup). The package lockfiles and CI keep upgrades explicit.
- Use `just doctor` for setup, `just logs migrate` for startup, `just logs worker relay storage` for stuck clips, and `just logs api relay redis gateway` for paused updates. `just down` preserves data; `just reset-demo` asks before clearing the current checkout's demo volumes.
- To use a second checkout, choose a distinct Compose project and both port values (`COMPOSE_PROJECT_NAME`, `TENDR_HTTP_PORT`, `TENDR_STORAGE_PORT`). Defaults bind to localhost on ports 8080 and 8333. Keep the browser on `localhost` so the cookie, storage signatures, and CORS use the configured origin.
- To try first sign-in, run `docker compose run --rm seed uv run --no-sync python -m tendr.cli issue-temporary demo-new --role provider --office demo-office`. Sign in with the returned one-time password and set a permanent password. The account can then select any patient in the demo office.
- Optional editor tools and hooks: install the pinned Node line and `uv`, run `npm ci` in `frontend`, then `just hooks`. The required checks are container-based.
- For database changes, update the models, run `just migration "describe the change"` against a clean local database at the committed head, and review the generated revision. Apply it with `just migrate`. For API changes, regenerate the frontend contract with `just openapi` after rebuilding the API image.

See the [M1 checklist](docs/milestone-1.md), [architecture map](docs/architecture.md), [domain docs](docs/domains/README.md), [verification guide](docs/verification.md), and [agent guide](AGENTS.md).
