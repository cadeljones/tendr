-- Docker Compose only. Deployments provision roles and secrets outside the app.
CREATE ROLE tendr_migrate LOGIN PASSWORD 'tendr-local-migrate';
CREATE ROLE tendr_api LOGIN PASSWORD 'tendr-local-api';
CREATE ROLE tendr_worker LOGIN PASSWORD 'tendr-local-worker';
CREATE ROLE tendr_relay LOGIN PASSWORD 'tendr-local-relay';
ALTER DATABASE tendr OWNER TO tendr_migrate;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
