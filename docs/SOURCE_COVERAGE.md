# Source coverage and validation

Checked December 4, 2026, against official 2026 school and conference pages. Baseball and softball use separate memberships, rosters, and statistics.

## Membership and rosters

- Ten conference organizations: Liberty League, NESCAC, Centennial, NEWMAC, ODAC, WIAC, CCIW, Empire 8, NJAC, and Little East.
- All 193 registered memberships match 20 official sport-specific standings: 96 baseball and 97 softball programs.
- 191 available complete rosters provide 5,816 athlete identities. Of these, 187 rosters have complete positions; four contain six athletes whose positions remain unpublished.
- NJCU baseball and softball roster URLs redirect to a different school's Gameday page. Both remain blocked; no roster is substituted.
- Six players retain `UNK` with explicit opt-in. They appear as pending and cannot be drafted. School biography recovery checks exact athlete identity, sport, and season before supplying a position.
- A database may retain additional athletes with historical records who are absent from a currently published roster. Imports report these identities and preserve their history for review.

The [roster manifest](../league/source_fixtures/roster_audit2026/manifest.json) records every membership, roster source, response digest, photo count, biography recovery, pending position, and blocked school. All 191 available rosters replay offline. Captured images are source URLs; the UI retains names and initials when remote images fail.

The [NCSA baseball directory](https://www.ncsasports.org/baseball/division-3-colleges), [NCSA softball directory](https://www.ncsasports.org/softball/division-3-colleges), and [D3baseball conference directory](https://www.d3baseball.com/conferences) are discovery references. Their school/conference labels do not establish season membership. Add conferences through official standings and the rerunnable discovery workflow.

## Games and statistics

The twenty full-year calendar feeds contain 6,091 valid scheduled entries, including 5,677 finals and 5,666 finals with a box-score URL. Seven invalid final events lack a usable opponent identity and are reported separately. Counts are per feed; a physical game can appear in multiple conferences.

An independent bounded audit checks the earliest five final games from each conference/sport feed:

| Check | Result |
| --- | ---: |
| Sampled games | 100 |
| Complete batting and pitching tables parsed | 94 |
| Calendar scores and selected-conference roster identities validated | 77 |
| Rejected with explicit reasons | 23 |
| Baseball validated / rejected | 36 / 14 |
| Softball validated / rejected | 41 / 9 |

Rejections include conflicting dates/opponents, contradictory published totals, unsupported or incomplete player identities, and broken links. The importer does not guess a matching player or coerce malformed fields to zero. See the [game coverage report](validation/GAME_COVERAGE.md) for exact events, expected outcomes, and reproduction.

The captured parser suite independently checks table totals and selected player statistics. `backtest_season` separately compares imported game aggregates against published cumulative statistics. **A fully reconciled 2026 season has not been established across all ten conferences.** A sample pass, calendar count, or parsed roster does not establish complete season scoring. Review ingestion and cumulative reports before starting a real scoring season.

## Reproduce source checks

```text
uv run python manage.py backtest_sources --report .local/source-replay.json
uv run python manage.py test league.test_roster_recovery league.test_catalog_expansion league.test_game_coverage --settings=fantasy_baseball.test_settings
uv run python manage.py restore_source_cache --manifest league/source_fixtures/roster_audit2026/manifest.json --cache-dir .local/captures
uv run python manage.py restore_source_cache --manifest league/source_fixtures/game_coverage2026/manifest.json --cache-dir .local/captures
```

Set `FANTASY_SOURCE_OFFLINE=1` to forbid HTTP and browser fallback requests. Use a separate `FANTASY_DATABASE_PATH` for import/backtest experiments. Captures verify SHA-256 and requested/final URL provenance before replay.

For a new season, follow the [catalog maintenance skill](../skills/catalog-maintenance/SKILL.md). Configure source templates with `setup_catalog --sources-only`, discover the explicit year, inspect the report, then apply verified memberships and rosters. Membership removals need an explicit reviewed flag. Source-wide edits belong to the meta commissioner; league commissioners can submit data issues without changing shared records.
