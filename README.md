# Ministry of Truth

A small FastAPI service that builds one static HTML "newspaper" edition per day (weather,
agenda, releases, homelab status, news) and serves it, with an admin UI to manage feeds,
calendars, sections and settings.

## Environment variables

| Variable | Notes |
| --- | --- |
| `FERNET_KEY` | required, valid Fernet key; encrypts stored calendar URLs |
| `SESSION_SECRET` | required, at least 32 characters |
| `DATA_DIR` | default `/data` |
| `TZ` | default `America/Sao_Paulo` |
| `SONARR_URL` / `SONARR_KEY` | a service with an empty key is treated as not configured |
| `RADARR_URL` / `RADARR_KEY` | same |
| `PROMETHEUS_URL` | in-cluster default |
| `ADMIN_SEED_PASSWORD` | read only on the first start, when the database is seeded |

Startup fails with a clear error if `FERNET_KEY` or `SESSION_SECRET` is invalid.

## Data layout (`/data`)

- `app.db`: SQLite (settings, feeds, encrypted calendars, runs)
- `editions/YYYY-MM-DD/index.html`: published editions (30 days kept)
- `editions/latest`: symlink to the newest day

## Deployment contract

- Single replica only: SQLite and the in-process scheduler do not support more.
- Listens on port 8000 as uid 10001; health check at `/healthz`.
- The admin only works over HTTPS (the session cookie is `Secure`).
- Back up `FERNET_KEY`: losing it makes the stored calendar URLs undecryptable.
- The default admin password is `toor`. Change it after the first login.
- Never set `FORWARDED_ALLOW_IPS=*`.
- Only sanitised error text is published on the public page; full errors are on the admin
  Runs page.

## Tests

```
uv run pytest -q
```
