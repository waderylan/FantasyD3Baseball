# Source coverage and validation

- Checked December 4, 2026, against captured official 2026 conference and school sources. Baseball and softball have separate season memberships, rosters, and statistics.

## Membership and player identities

- Ten configured conferences provide twenty sport-specific feeds: Liberty, NESCAC, Centennial, NEWMAC, ODAC, WIAC, CCIW, Empire 8, NJAC, and Little East.
- The catalog contains 193 verified annual memberships: 96 baseball and 97 softball programs.
- Published roster sources provide 5,816 identities across 191 available programs. Verified played-athlete statistics add 43 season identities, for a frozen audit catalog of 5,859 players: 3,822 baseball and 2,037 softball.
- Forty-nine players retain `UNK` positions and remain ineligible for drafting. A season identity can support historical game matching without an invented position.
- NJCU baseball and softball roster sources remain unavailable and are blocked rather than replaced with another school. Statistics supplements parsed 189 of 193 program sources; the two Sage and two NJCU statistics routes remain blocked.
- Ninety-three statistics rows across 21 programs lack verified biography links. Those rows are not proof of 93 distinct missing athletes and are not guessed into the catalog.
- [Roster source evidence](../league/source_fixtures/roster_audit2026/manifest.json) records official membership/roster URLs, capture digests, biography recovery, and unavailable sources. Athlete images use available source URLs with initials as a fallback.

## Games and statistics

- Full-year calendars contain **6,088 valid scheduled contexts, 5,675 finals, and 5,664 finals with box-score URLs**. Nine malformed final records remain quarantined; one exact duplicate is retained in provenance.
- Counts are per conference/sport event context. A physical game can appear in more than one conference.

| Full offline source audit | Result |
| --- | ---: |
| Final contexts attempted | 5,675 |
| Adapter payloads parsed | 5,086 |
| Calendar scores and independent totals validated | 5,079 |
| Complete roster identity preparation accepted | 4,737 |
| Rejected with recorded reasons | 938 |
| Accepted player-log rows prepared | 104,731 |
| Accepted official-school recoveries | 21 |

- All twenty feeds completed with no unexpected exceptions. Rejections include unresolved player identities, unrecognized school displays, unavailable captures, contradictory dates/opponents, and published score conflicts. The importer does not guess players or coerce malformed statistics to zero.
- [Full-season audit](validation/FULL_SEASON_AUDIT.md) provides per-feed counts, failure categories, concrete source URLs, reproduction commands, and a sanitized compressed manifest containing every outcome.
- The [bounded fixture report](validation/GAME_COVERAGE.md) documents the separate earliest-five-per-feed regression corpus. It is not the full-season import result.
- Read-only source validation, actual database application, and independent cumulative reconciliation are separate checks. A fully reconciled 2026 season across all ten conferences has not been established.

## Reproduce source checks

```text
uv run python manage.py backtest_sources --report .local/source-replay.json
uv run python manage.py test league.test_roster_recovery league.test_catalog_expansion league.test_game_coverage --settings=fantasy_baseball.test_settings
uv run python manage.py restore_source_cache --manifest league/source_fixtures/roster_audit2026/manifest.json --cache-dir .local/captures
uv run python manage.py restore_source_cache --manifest league/source_fixtures/game_coverage2026/manifest.json --cache-dir .local/captures
```

- Set `FANTASY_SOURCE_OFFLINE=1` to forbid HTTP and browser fallback. Use a separate `FANTASY_DATABASE_PATH` for experiments. Cache replay verifies response checksums and requested/final URL identities.
- Source maintenance belongs to the meta commissioner. Follow the [catalog maintenance workflow](../skills/catalog-maintenance/SKILL.md) for new seasons, official discovery, captured proof, validation, and application. Discovery directories alone do not establish annual conference membership.
