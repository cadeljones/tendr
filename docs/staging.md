# Synthetic staging rehearsal

This Compose topology serves the **built** provider and triage apps, round-robins API requests across two replicas, and runs the relay and media worker separately. It still uses loopback HTTP, demo credentials, and local S3-compatible SeaweedFS. Use only synthetic data. Validate deployment-specific HTTPS, managed S3 and workload identity separately before a real pilot.

```sh
./scripts/staging up
./scripts/staging smoke
./scripts/staging status
./scripts/staging down
```

Requires Docker Compose 2.24.4 or newer. Defaults are `http://localhost:18880` and storage port `18883`; set `TENDR_STAGE_PROJECT`, `TENDR_HTTP_PORT` and `TENDR_STORAGE_PORT` to isolate another rehearsal. The staging-only `X-Tendr-Replica` response header helps verify load balancing. Both replicas share Postgres, Redis and storage; no sticky sessions are assumed.

Staging uses a different session cookie from the development demo. For an HTTPS preview, set the exact browser origin in `TENDR_BROWSER_ORIGINS` and the browser-reachable signed endpoint in `TENDR_S3_PUBLIC_ENDPOINT`; the API then marks staging cookies `Secure`.

For Tailscale Serve, use the private Unix sockets in the project’s `tailscale-ingress` volume, not the published TCP ports. Set `mountpoint` from `docker volume inspect --format '{{.Mountpoint}}' "${TENDR_STAGE_PROJECT:-tendr-stage}_tailscale-ingress"`. Point Serve’s HTTPS app and storage handlers at `unix:${mountpoint}/http.sock` and `unix:${mountpoint}/storage.sock` respectively; set the HTTPS URLs as above. Serve must be able to access the sockets (mode `0600`); do not broaden their permissions or mount the volume into untrusted containers. Serve supplies the tailnet peer IP there. Caddy ignores incoming forwarding headers on TCP, where NAT or another proxy may collapse clients to one address.

Run `python3 tests/staging-rehearsal.py` to automate the cross-replica upload, worker restart, and paired restore on two disposable projects. This operational check needs host Python 3. It removes only the projects it creates.

## Rehearse a restore

Run a synthetic visit with playable media first. Back up to a **new private directory** on the Docker host. Backup stops ingress, APIs, relay, worker and storage before capturing Postgres and the storage volume; run `up` again to resume writes. Restore verifies both files and refuses to overwrite an existing Compose project or volume.

```sh
./scripts/staging backup "$HOME/tendr-stage-backup"
export TENDR_STAGE_PROJECT=tendr-stage-restore TENDR_HTTP_PORT=18890 TENDR_STORAGE_PORT=18893
./scripts/staging restore "$HOME/tendr-stage-backup"
./scripts/staging up
```

Check from the restored triage app that the report, review state and media are available, with new authorized playback URLs. A database-only restore is insufficient. The copy is a local SeaweedFS rehearsal; a hosted restore needs the selected database and S3 backup mechanisms and an independently tested recovery procedure.

Restore discards every session (including setup sessions), temporary password, and permanent password. Only active canonical demo accounts regain the documented synthetic defaults. Restored non-demo accounts remain disabled, even if the snapshot shows them as active: independently reconcile current office, role, and revocation status before provisioning new identities and issuing fresh temporary passwords. Never enable those restored rows from snapshot data alone.
