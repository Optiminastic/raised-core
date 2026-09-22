# raised-core

The API behind [Raise](https://github.com/Optiminastic/Raised), Optiminastic's internal
ticketing system for Avora, Tensor, Circle, Signalor and ProjectO2.

The web app lives in a separate repository. This one owns the API, the database,
the migrations and the hourly auto-close job.

## Stack

FastAPI, SQLAlchemy 2, Alembic, psycopg 3. Attachments go to an S3-compatible
bucket, notifications over SMTP. Deployed on Render from `render.yaml`.

## Running it locally

```bash
docker compose up -d                       # Postgres, MinIO, Mailpit, Adminer
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
cp .env.example .env                       # then fill it in
.venv/Scripts/python -m alembic upgrade head
.venv/Scripts/python -m uvicorn app.main:create_app --factory --port 8010 --reload
```

The API serves on `http://localhost:8010`, health at `/api/health`.

| Service | Where |
|---|---|
| Postgres | `localhost:5545`, user/db `raise` |
| Adminer | http://localhost:8082 |
| MinIO console | http://localhost:9001 |
| Mailpit inbox | http://localhost:8025 |

## Checks

```bash
.venv/Scripts/python -m ruff format --check .
.venv/Scripts/python -m ruff check .
.venv/Scripts/python -m pytest -q
```

Tests need PostgreSQL. They run against `TEST_DATABASE_URL`, or the `docker compose`
database when that is unset.

## Sign-in

Two paths, chosen by `AUTH_MODE`:

| `AUTH_MODE` | Accepts |
|---|---|
| `legacy` (default) | Google Identity Services only, as originally built |
| `both` | Google **and** Optiminastic ID |
| `oidc` | Optiminastic ID only |

The default is `legacy` so that nothing changes until it is switched on, and rolling
back is one environment variable rather than a revert.

**Optiminastic ID** is the shared Keycloak identity service at
`id.optiminastic.com`. Signing in through it gives a user an `identity_id`, taken
from the token's `employee_id` claim rather than its `sub` - `sub` is a
Keycloak-local id, whereas `employee_id` is owned by the identity registry and
survives replacing the identity provider.

`POST /api/internal/identity/deactivate` is how offboarding actually revokes
access. Disabling somebody in the identity provider only stops them starting a
*new* session; the cookie this API already issued lives 24 hours regardless. The
endpoint answers to a shared secret in `X-Internal-Secret`, and returns 503
rather than an open door when that secret is unset.

## Cross-repo note

`scripts/e2e_fixture.py` is invoked by the **web app's** Playwright global setup.
Running that end-to-end suite needs both repositories checked out side by side.
