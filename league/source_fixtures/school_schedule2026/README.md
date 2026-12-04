# Official school schedule audit captures

- This bundle preserves 122 public school schedule responses from the 2026 conference box-score recovery caches. SHA-256 checksums, requested URLs, redirect destinations, and original retrieval dates remain in the manifest and metadata files.
- The audit compares 120 school/sport schedules across all 20 conference/sport feeds. It matches 4,647 source/school links using exact official hosts and numeric school box IDs. Another 73 member-school schedules remain unverified.
- Two NJCU schedule requests redirect to Kean. They remain captured evidence and are rejected as NJCU school coverage.
- Date and score disagreements remain source issues. A disagreement can expose a crosswired box ID, a rescheduled game, or a stale publisher result; the audit does not choose a replacement value. One source event can disagree with both schools, so comparison counts and unique source-event counts are reported separately.

Run the full offline audit from the repository root:

```powershell
uv run python manage.py audit_schedules --season 2026 --sport all --report .local/school-schedule-audit.json
```

The command uses this bundle by default. Calendar inputs come from `../game_coverage2026/manifest.json`. A nonzero exit preserves the JSON report and identifies unresolved source records; it does not change catalog data.

Use current recovery caches by repeating `--capture-dir`. Explicit directories replace the bundled school-cache selection; calendar captures still come from the selected manifest:

```powershell
uv run python manage.py audit_schedules --season 2026 --sport all --capture-dir .local/schedule-cache-a --capture-dir .local/schedule-cache-b --report .local/current-school-schedule-audit.json
```

- Cache directories may contain ordinary `url-*.index.json` entries or a checked-in `manifest.json` capture mapping. Only recorded school schedule URLs for the selected season and sport are considered. The newest capture for each registered school/sport is checked once.
- School headings must identify the requested year, sport, and school. Cross-school redirects, invalid cache identities, and failed checksums cannot establish coverage. Explicitly captured school-domain migrations are allowed; generic redirects remain rejected.
- Missing captures, unsupported layouts, rejected pages, and per-feed comparison quantities are reported separately. Clock-label differences remain observations because school pages may use another time zone or a later start time.
- The audit performs no network requests or database reads/writes. It does not collect browser cookies or storage. For another year, provide a manifest with verified calendar captures for that season through `--manifest` and pass its school cache directories.

```powershell
uv run python manage.py test league.test_school_schedule_cache --settings=fantasy_baseball.test_settings
```
