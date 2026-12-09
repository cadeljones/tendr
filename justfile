default:
    @just --list

dev:
    docker compose up --build --wait --wait-timeout 150
    @echo "Provider: http://localhost:${TENDR_HTTP_PORT:-8080}/provider/ — Triage: http://localhost:${TENDR_HTTP_PORT:-8080}/triage/"

doctor:
    docker compose version
    @docker info >/dev/null
    docker compose config --quiet
    @./scripts/check-ports

logs *services:
    docker compose logs --tail=100 -f {{services}}

down:
    docker compose down

reset-demo:
    #!/bin/sh
    printf '%s' "Erase this checkout's local demo database, broker, and storage volumes? [y/N] " >&2
    if IFS= read -r answer && [ "$answer" = y ]; then
        exec docker compose down --volumes
    fi
    printf '%s\n' 'Reset canceled.' >&2

demo-clip:
    docker compose --profile test build e2e
    docker run --rm --entrypoint cat tendr-e2e:local /tests/demo.mp4 > demo.mp4

check:
    ./scripts/verify check

test:
    ./scripts/verify test

e2e:
    ./scripts/verify smoke

recovery:
    ./scripts/verify recovery

m2:
    ./scripts/verify m2

openapi:
    ./scripts/openapi generate

migrate:
    docker compose run --rm migrate

migration message:
    ./scripts/migration {{quote(message)}}

migration-check:
    docker compose run --rm migrate uv run --no-sync alembic check

hooks:
    uvx --from pre-commit==4.6.0 pre-commit install
