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
