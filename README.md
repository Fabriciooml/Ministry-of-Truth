# Ministry of Truth

A small FastAPI service that builds one static HTML "newspaper" edition per day (weather,
agenda, releases, homelab status, news, daily games) and serves it, with an admin UI to manage
feeds, calendars, sections, games and settings.

The "Approved Deviations" box links to daily games (Termo, Conexo, crosswords, Wordle…).
Each build checks every link (HEAD, GET on 405, redirects not followed); an unreachable
game or a 404/410 stays listed and gets a line in Corrections. Manage the list at
`/admin/games`.

## Environment variables

| Variable | Notes |
| --- | --- |
| `DATABASE_URL` | required; `postgresql://user:pass@host:5432/db` (or `postgresql+asyncpg://`) |
| `FERNET_KEY` | required, valid Fernet key; encrypts stored calendar URLs |
| `SESSION_SECRET` | required, at least 32 characters |
| `DATA_DIR` | default `/data` |
| `TZ` | default `America/Sao_Paulo` |
| `SONARR_URL` / `SONARR_KEY` | a service with an empty key is treated as not configured |
| `RADARR_URL` / `RADARR_KEY` | same |
| `PROMETHEUS_URL` | in-cluster default |
| `ADMIN_SEED_PASSWORD` | read only on the first start, when the database is seeded |

Startup fails with a clear error if `FERNET_KEY` or `SESSION_SECRET` is invalid.

## Data layout

- Postgres (`DATABASE_URL`): settings, feeds, encrypted calendars, runs, and the news memory
  (`seen_news`, 30 days). Schema is managed by Alembic; the container runs
  `python -m ministry_of_truth.migrate` before starting the server.
- `/data/editions/YYYY-MM-DD/index.html`: published editions (30 days kept)
- `/data/editions/latest`: symlink to the newest day

## News

A story shown in an earlier edition (same link or same title, any group, last 30 days) is not
shown again; the next unseen story takes its place.

## Deployment contract

- Single replica only: the in-process scheduler does not support more.
- Listens on port 8000 as uid 10001; health check at `/healthz`.
- The admin only works over HTTPS (the session cookie is `Secure`).
- Back up the Postgres database as well as `FERNET_KEY`.
- Startup fails if the database is unreachable.
- Back up `FERNET_KEY`: losing it makes the stored calendar URLs undecryptable.
- The default admin password is `toor`. Change it after the first login.
- Never set `FORWARDED_ALLOW_IPS=*`.
- Only sanitised error text is published on the public page; full errors are on the admin
  Runs page.

## Importing an existing SQLite database

Run once, with the application stopped, using the new image and `DATABASE_URL` set:

    python -m ministry_of_truth.import_sqlite /data/app.db

It applies the migrations, copies settings, feeds, calendars, sections and run history (ids and
encrypted calendar URLs are kept, so `FERNET_KEY` must not change) and leaves `app.db` untouched.
It refuses to run if Postgres already holds data; add `--replace` to overwrite it. The first
edition afterwards may repeat the previous day's news, because the old database has no news
history.

## Tests

Tests start a Postgres container with testcontainers, so Docker must be running:

```
uv run pytest -q
```
