# Schedule source maintenance

The schedule scraper runs independently from box-score imports.

```powershell
uv run python manage.py scrape_schedule --conference all --season 2026 --sport all --start-date 2026-01-01 --end-date 2026-12-31 --refresh --capture-dir .local/schedule-cache --report .local/schedule-report.json
```

- A successful source response replaces the schedule view only within its
  explicit conference, sport, season, and date window. Missing events become
  `REMOVED`. Real games and statistics remain intact.
- Quarantined source records block removals for that feed. Valid events still
  update. A completely empty response cannot retire existing schedules unless
  the operator passes `--allow-empty-snapshot`.
- Exact reviewed duplicate aliases can be retired despite an unrelated
  quarantine. Both current canonical facts and the stored legacy fixture must
  match the reviewed evidence. Their original rows and source metadata remain
  available with status `REMOVED`; general omission-based removals stay blocked.
- `--dry-run` previews omitted events without changing schedules. `--refresh`
  requests current source responses; cached responses remain available for
  offline reproduction.
- Existing source IDs cannot move between conferences, sports, or seasons.
  Rescheduled dates within the same season update the existing event. Reappearing
  removed events recover their published status.
- Source cancellation, postponement, suspension, and in-progress information
  determines status. An initialized 0–0 scoreboard does not establish a final.
- Neutral fixtures use the publisher's explicit home designation when present.
  Unknown neutral assignments retain their raw designation for review.
- Dates follow the published local calendar. UTC timestamps and source timezone
  labels are stored separately; an overnight UTC date does not move the local
  game date.
- `export_schedule` includes removal statuses and source metadata. Authenticated
  schedule ingestion applies those explicit rows atomically. An empty or
  partial API payload does not retire omitted events.

`league.test_schedule_commands` exercises both sports through two actual
conference adapters, refresh routing, namespaced event IDs, initialized scores,
and export/import lifecycle behavior. The independent schedule review replays
all twenty full-year captures and compares available official school schedule
rows. Publisher disagreements remain reported source facts.

The frozen twenty-feed reports preserve the original 6,088 parsed rows and
5,675 final contexts. The reviewed replay has 6,084 rows and 5,671 final contexts
after four evidence-backed aliases. The original nine quarantines and all
school comparison findings are unchanged. Current regression snapshots are
[the calendar replay](../../league/source_fixtures/schedule_review2026.reviewed.json)
and [the school comparison](../../league/source_fixtures/school_schedule2026/report.reviewed.json).
Their original reports remain alongside them. The
[reviewed fixture evidence](../../league/source_fixtures/fixture_identity_reviews2026/README.md)
also records Keene's ordinal correction and Emerson's corrected source link.
