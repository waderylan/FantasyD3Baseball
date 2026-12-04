# Full-season source audit

`audit_game_sources` checks every discovered final event in the requested season.
It captures public responses and validates source dates, opponents, both final
scores, independently read publisher totals, and roster identities. It does not
create or change catalog or statistics rows.

```powershell
uv run python manage.py audit_game_sources --season 2026 --sport all --conference all --capture-dir .local/full-cache --report .local/full-audit.json
```

- Use an isolated catalog database through `FANTASY_DATABASE_PATH`. Annual
  memberships and verified rosters must already be present.
- The command processes requests sequentially. Two simultaneous workers must
  use disjoint conference hosts and separate caches. Keep the combined worker
  count at two; do not run baseball and softball workers against the same hosts.
- Completed responses come from the persistent URL cache. One response can
  support multiple event contexts; each context retains its own outcome.
- The JSON report separates attempted contexts, parsed boxes, calendar-score
  checks, independent totals, and complete roster identity validation. Calendar
  errors and missing box scores remain visible. Exit status 1 means reported
  failures remain.
- Every outcome is appended and flushed to `REPORT.events.jsonl`. Repeating the
  command resumes matching checkpoints. `--retry-errors` rechecks failures;
  `--restart` rechecks all contexts. Code or roster changes invalidate earlier
  checkpoints automatically. Raw responses remain cached.
- `--refresh` requests fresh responses. `--no-recovery` disables alternate
  official school schedule recovery. Team name/domain conflicts always fail
  immediately.
- Set `FANTASY_SOURCE_OFFLINE=True` to replay captured responses without network
  access. Missing captures remain explicit failures.
- Preserve the JSON report, JSONL ledger, and capture directory together for a
  complete audit artifact. Keep large raw corpora under ignored `.local/`;
  commit representative source fixtures and reproducible regressions.
