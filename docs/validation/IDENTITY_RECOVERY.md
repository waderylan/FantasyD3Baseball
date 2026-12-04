# Official-school identity recovery

`scrape_stats` and `audit_game_sources` share the same preparation path. If the primary box fails parsing or strict roster identity resolution, the collector may try at most two distinct official-school boxes. It does not infer nicknames or create athletes.

Each alternative needs a captured school schedule row matching the requested sport, year, date, opponent, team-associated final scores, home/away context, and doubleheader ordinal. The school schedule and recovered box must stay within the verified institution's hosts. Every recovered box independently passes the existing date, opponent, final-score, batting/pitching, and roster checks. The source auditor also compares independently extracted published totals. A known school-host identity conflict stops recovery.

Reports retain the original URL, error, and failure phase, each attempted alternative, the selected source, and its school-schedule authorization. Failed alternatives do not trigger recursive discovery. `--no-recovery` on `audit_game_sources` preserves a primary-only audit. `--retry-report` on `scrape_stats` still refreshes the complete calendar snapshot before retrying only the selected failed events.

The [captured Plymouth fixture](../../league/source_fixtures/identity_recovery2026/manifest.json) demonstrates a March 17, 2026 softball game against Babson. The conference box prints Sam Durrenberger, which fails strict matching against the season roster. The matching official Plymouth box prints Samantha Durrenberger and links to school athlete ID `18321`; normal exact-name preparation then validates 12 imported-team lines. Dates, opponents, final scores, and roster data remain unchanged.

Run the captured regression and restore its three public responses for an offline replay:

```text
uv run python manage.py test league.test_identity_source_recovery --settings=fantasy_baseball.test_settings
uv run python manage.py restore_source_cache --manifest league/source_fixtures/identity_recovery2026/manifest.json --cache-dir .local/sources
```

An alternative with another date, opponent, score, unknown doubleheader order, foreign redirect, or unresolved roster identity remains rejected. Recovery availability does not establish complete season coverage or cumulative statistical agreement.

- Missing official host data cannot select between ambiguous campuses. Verified same-institution host migrations remain supported.

## Captured Carroll example

- CCIW softball event `88022` is Carroll 7–Washington (Md.) 11 on March 8, 2026. The conference box publishes `Kaylee Baker` and `Auli'i Chong`, which do not match the canonical roster names.
- Carroll's [official 2026 schedule](https://gopios.com/sports/softball/schedule/2026?grid=true) authorizes the exact [school box score](https://gopios.com/sports/softball/stats/2026/washington-college-md-/boxscore/16852) for that opponent, date, neutral-site role, and score.
- The school table links `Rutzen, Kaylee` to athlete `16959` and `Chong, Li'i` to `16993`; its play-by-play retains the published Baker/Chong variants. The school response passes independent team totals and prepares all 17 Carroll player-log lines with the existing roster IDs. No nickname aliases or new athletes are required.
- This establishes **source and identity preparation**, not successful storage. The actual retry reached persistence and was rejected: “Alternate box score calendars disagree or lack a unique verified fixture identity; game not combined.” No new game or player-log rows were written for this retry, and no forced merge was attempted.
- The [captured fixture](../../league/source_fixtures/carroll_identity2026/manifest.json) retains the primary box, authorizing schedule, school box, source checksums/retrieval dates, roster identities, and the unresolved persistence outcome.

```text
uv run python manage.py test league.test_carroll_identity_recovery league.test_recovery_institution_scope --settings=fantasy_baseball.test_settings
```

- Regression checks prove the real 17-line preparation, exact linked source IDs, no writes during preparation, and unchanged date/score/doubleheader rejection guards. Existing-fixture reconciliation remains a separate storage requirement.
