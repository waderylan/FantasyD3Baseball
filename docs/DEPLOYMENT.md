# Deployment

The application runs as a Django WSGI service. Source collection runs separately and can send validated catalog/game payloads to the hosted server. Deployment is a manual operator action.

## Configuration

Set these environment values on the host; keep `.env` out of Git:

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | A unique generated Django secret |
| `DEBUG` | `False` in production |
| `ALLOWED_HOSTS` | Comma-separated exact hostnames |
| `FANTASY_DATABASE_PATH` | Optional persistent SQLite path; defaults to repository `db.sqlite3` |
| `INGEST_SECRET` | Optional shared bearer secret; an unset value disables HTTP ingestion |
| `INGEST_URL` | Operator-side target for explicit export/send commands |

Serve HTTPS. Production session and CSRF cookies are secure. Configure any reverse proxy to preserve the public request scheme correctly. Django derives trusted HTTPS origins from configured hosts. Run `check --deploy` against the production environment and review host-specific proxy/TLS settings before enabling traffic. HTTPS redirection is delegated to the host by default (`security.W008`); enable the host redirect before public use. Do not trust forwarded scheme headers until the proxy is configured to replace client-supplied values.

## Prepare a release

```text
uv sync --frozen --no-dev
uv run python manage.py backup_catalog --output /private/backups/pre-release-unique.sqlite3
uv run python manage.py migrate --noinput
uv run python manage.py collectstatic --noinput
uv run python manage.py check --deploy
```

The static asset store uses WhiteNoise's compressed manifest backend. Keep the collected `staticfiles/` directory with the deployed release.

For a fresh installation, provision a meta commissioner, register the chosen season's verified sources, and create the demo leagues. Apply source updates through the maintenance scripts; do not run scrapers from a web request.

## WSGI

On a Linux host:

```text
uv run gunicorn fantasy_baseball.wsgi:application --bind 127.0.0.1:8000
```

On PythonAnywhere, use a manual Python web app, point its virtualenv at the checkout's `.venv`, add the checkout to `sys.path`, and set `DJANGO_SETTINGS_MODULE=fantasy_baseball.settings` in the WSGI file. Keep the database on persistent storage. Reload the web app only after migration and static collection succeed.

Browser-driven roster recovery can run on an operator machine. The web host only needs Django and the shared catalog. PythonAnywhere network/browser restrictions do not require changing the application data model.

## Trusted ingestion

The source APIs are `/api/ingest/` and `/api/ingest/schedule/`. They require `Authorization: Bearer <INGEST_SECRET>`, validate the full payload, and commit atomically. Manager or commissioner cookies grant no source import authority.

```text
uv run python manage.py export_stats --sport baseball --conference liberty --start-date 2026-03-01 --end-date 2026-03-31 --send --url https://your-host.example
```

Supply the secret through `INGEST_SECRET`. Use `--dry-run` to inspect a redacted preview. Export transport requires HTTPS outside loopback and refuses redirects so credentials are never forwarded to another origin. Provision the matching catalog before referencing new program/player identities.

Catalog-only fixtures use natural identities, so database primary keys may differ between machines:

```text
uv run python manage.py dump_scraper_fixture --season 2026 --output .local/catalog-2026.json
```

After backing up the destination, an authorized operator can import the trusted file with `loaddata`. Conferences match by slug, programs by sport and canonical abbreviation, memberships by program/season, and players by program/season/source ID. A unique unsourced historical player can acquire a verified source ID. Ambiguous unsourced identities abort instead of selecting a row. Existing private roster references retain their local primary keys. Run `setup_catalog` for the appropriate verified sources first so both machines use canonical program codes. Catalog files contain public source records; they contain no accounts or fantasy competitions.

## Automation

CI and deployment are deferred. Workflows are manual-only and are not part of current validation. Run schema checks, tests, and static collection locally. Capture workflows remain saved as operator references; do not dispatch them during this work. They do not send to PythonAnywhere or restart a hosted service.
