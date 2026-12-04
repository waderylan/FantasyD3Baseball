# Retry failed statistics imports

`scrape_stats --retry-report PATH` selects only game events marked `error` in a
previous `scrape_stats` JSON report. Use it after a source or parser correction:

```text
uv run python manage.py scrape_stats --conference liberty --season 2026 --sport baseball --start-date 2026-01-01 --end-date 2026-12-31 --capture-dir .local/source-cache --retry-report .local/liberty-before.json --report .local/liberty-retry.json
```

- Season, sport, event namespace and selected conference scope must agree.
  `--url` and `--limit` cannot be combined with `--retry-report`.
- The command still discovers and validates the complete selected calendar
  window before updating schedule snapshots. Failed-event selection applies
  afterward, so a partial game retry cannot retire unrelated schedules.
- Previously successful boxes are not fetched or reimported. Every selected
  event uses the current official calendar and normal statistics, identity and
  atomic-write checks. `--dry-run` preserves normal preview behavior.
- The new report records the previous report's SHA-256 and selected event IDs.
  A missing or no-longer-final event remains an explicit failure. Preserve both
  reports; use the latest outcome for each event when summarizing coverage.
- A failed calendar with no game outcomes needs a normal full-scope rerun.
  A retry report cannot establish coverage for events that were never listed.
- Set `FANTASY_SOURCE_OFFLINE=True` for captured-source replay. Commands continue
  to report remaining source and calendar errors and exit with status 1 while
  the requested scope has unresolved failures.
