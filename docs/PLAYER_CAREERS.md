# Career and previous-season statistics

- Career summaries are published annual totals from verified official athlete biographies. They do not create historical players, assign earlier conference membership, or manufacture game logs. Current-season statistics and trend charts continue to use dated imported games.
- Only completed years before the current roster season are imported. Readers also enforce the business clock: a simulated 2025 date cannot reveal a complete 2025 or 2026 annual summary.
- Sidearm biography controls explicitly associate an athlete with annual roster IDs. Their advertised career endpoint supplies annual batting, pitching and fielding totals. If unavailable, the collector can validate the biography's advertised annual player game tables against their independently published footers.
- Native Presto biographies publish labeled academic-year career tables and historical player links. Dashes remain unknown unless published career totals, total bases, or complete plate-appearance accounting establish an exact value. Unknown scoring components never become invented fantasy points.
- Source checksums, biography checksums, original retrieval times, annual identity controls, and raw published data stay with each snapshot. Existing snapshots remain intact after source or validation failures. Conflicting linked annual summaries remain pending source review rather than choosing one silently.
- An exact historical roster ID published on the same verified biography can link an existing same-program season record. Transfers need an explicit reviewed official-source assertion. Names and class years never establish identity. Links preserve source IDs and fantasy history, reject sample/sport/season conflicts, and record protected site audit entries.

## Preview and import

```text
uv run python manage.py sync_player_careers --season 2026 --sport baseball --conference liberty --year 2025 --player-limit 5 --capture-dir .local/careers --report .local/careers-preview.json
uv run python manage.py sync_player_careers --season 2026 --sport baseball --conference liberty --year 2025 --player-limit 5 --capture-dir .local/careers --report .local/careers-applied.json --apply
```

- Repeat `--year` to select several historical years, or omit it for every advertised completed year. `--player` selects existing roster IDs; `--team` selects exact current program abbreviations. `--limit` bounds programs and `--player-limit` bounds athletes per program. `--refresh` retrieves official sources again. Reports retain unavailable-source fallbacks and failures.
- Back up the configured database before applying source maintenance. Only the trusted meta commissioner CLI or an active staff superuser may write shared source facts. Add `--actor USERNAME` to attach that meta commissioner to the audit.
- Every selected annual record for an athlete validates before that athlete's transaction commits. Successful athletes may be retained before a later source fails; inspect the command's nonzero result and report before claiming complete coverage.

```text
uv run python manage.py link_player_careers --player CURRENT_ID --other-player PRIOR_ID --capture .local/careers/OFFICIAL_SOURCE.source.json --reason "Explicit published evidence connecting both roster identities."
```

- Review the official capture and the preview, then repeat with `--apply` to record a verified transfer link. The command requires an existing checksum-verified capture and records the explanation. It does not discover identity by name.

## Captured validation

- `league/source_fixtures/career2026/manifest.json` pins seven official responses retrieved December 5, 2026, for four 2026 biographies and their 2025 data.
- Union baseball Caleb Miller's 2025 annual source supplies 40 games, 149 AB, 43 hits, 7 HR, 23 SB, and 182 PA with explicit catcher-interference accounting. Anthony Izzo's 2025 pitching source supplies six appearances, 16 outs, three strikeouts and three earned runs.
- Union softball Riley Jahnle's advertised annual game-table fallback supplies nine pitching outs and ten earned runs; seven-inning ERA is 23.33. Its partial pitch tracking remains unknown. Endicott baseball Anthony Lucibello's native Presto career tables supply 2025 PA 2, AB 1, H 1 and 3B 1. Published career/PA/TB totals independently establish relevant dashed zero counts.
- These four source cases prove the supported source formats and read path, not full conference or national historical coverage. Offline tests exercise preview/apply, checksums, preserved retrieval dates, atomic rollback, wrong athlete/sport rejection, sample isolation, conflict handling and bounded draft reads.

```text
uv run python manage.py test league.test_career_sources league.test_careers --settings=fantasy_baseball.test_settings
```
