# Source coverage and validation

- Checked December 5, 2026, against captured official 2026 conference and school sources. Baseball and softball have separate season memberships, rosters, and statistics.

## Membership and player identities

- Fourteen configured conferences provide twenty-eight sport-specific schedule sources: Liberty, NESCAC, Centennial, NEWMAC, ODAC, WIAC, CCIW, Empire 8, NJAC, Little East, SCIAC, CNE, Northwest, and SUNYAC. Twenty-six sources use Sidearm; SUNYAC uses two Presto conference schedules.
- The catalog contains 265 verified annual memberships: 131 baseball and 134 softball programs.
- Published roster sources provide 8,059 identities across 263 available programs. Verified played-athlete statistics add 46 season identities: 43 from the ten-conference audit and three from SCIAC softball discovery. The combined source evidence covers 8,105 identities. The migrated local catalog also preserves one sourced historical Liberty player absent from the current roster, for 8,106 real player records.
- Fifty-two players retain `UNK` positions and remain ineligible for drafting. A season identity can support historical game matching without an invented position.
- NJCU baseball and softball roster sources remain unavailable and are blocked rather than replaced with another school. The ten-conference supplement audit parsed 189 of its 193 program sources; the two Sage and two NJCU statistics routes remain blocked. Its coverage does not include SCIAC supplement discovery.
- Ninety-three statistics rows across 21 programs lack verified biography links. Those rows are not proof of 93 distinct missing athletes and are not guessed into the catalog.
- [Roster source evidence](../league/source_fixtures/roster_audit2026/manifest.json) records official membership/roster URLs, capture digests, biography recovery, and unavailable sources. Athlete images use available source URLs with initials as a fallback.

## Schedule-based expansion

- CNE, Northwest, and SUNYAC add 55 annual programs and 1,723 primary roster identities: 1,087 baseball and 636 softball players. All 55 requested-season rosters were fetched, parsed, and replayed from captured official sources.
- Their complete conference calendars provide 1,704 schedule contexts: CNE 675, Northwest 483, and SUNYAC 546. Published cancellations, postponements, upcoming games, and in-progress games retain those statuses. These counts describe schedule records, not completed box-score imports.
- SUNYAC softball membership comes from an official 2026 Cortland program, independently checked against its conference-marked 2026 schedule. The conference's current softball standings page mixes future entrants and is rejected as membership evidence.
- [Schedule discovery and expansion](SCHEDULE_EXPANSION_2026.md) records the opponent crawl, per-sport membership counts, validated roster/source formats, local import checks, and remaining source gaps. [Northwest evidence](NORTHWEST_2026.md) lists its separate rosters, school schedules, redirects, and position correction.

## SCIAC source validation

- Official 2026 standings independently verify nine baseball and eight softball programs. Caltech is baseball-only; no future member is assigned 2026 membership.
- All seventeen primary roster sources import 520 players with known positions, 513 photo URLs, and seventeen program logo URLs. Three exact official season-stat identity links add omitted softball athletes, giving 523 sourced players: 346 baseball and 177 softball. Those three retain `UNK` positions. La Verne softball uses its pinned, school-hosted 2026 tournament roster PDF because the nominal 2026 page redirects to a future academic-year roster. [Roster and document evidence](validation/SCIAC_ROSTERS_2026.md) records the exact scopes and repeatable checks.
- Full calendar requests produce 538 validated schedule records: 281 baseball and 257 softball. Seven same-opponent records remain quarantined. These are schedule records, not 538 imported physical games.
- Twenty-four of twenty-five sampled box scores pass parsing, calendar-score checks, and independent published totals. One La Verne/CMS source remains rejected because an anonymous pitching change prevents safe home-run attribution. Both cumulative sources parse all seventeen programs; that does not establish a complete SCIAC season import.
- [Captured SCIAC source evidence](../league/source_fixtures/sciac2026/manifest.json) preserves both calendars, independent standings/statistics, sampled boxes and checksums. [Program onboarding checks](validation/PROGRAM_ONBOARDING.md) cover existing school IDs and audited cleanup of empty duplicate placeholders.
- Fresh local roster and schedule imports preserved every original record outside the reviewed empty school variants. Existing fantasy competitions and raw game statistics stayed unchanged. The separate SCIAC validation scope does not alter the ten-conference full-season measurements below.
- The [live simulator proof](validation/LIVE_SIMULATOR.md) covers 40 daily checkpoints with actual box-score imports. Its separate metadata-recovery run verifies omitted athletes before games and imports the two previously rejected Cal Lutheran softball boxes. Anonymous and abbreviated supplement rows remain explicit completeness limitations.

## Ten-conference full-season games and statistics

- All twenty captured calendars were audited across **5,675 final event records**. Reviewed school schedules and native box scores identify four duplicate event contexts, producing **5,671 reviewed final contexts**. Nine malformed final calendar records remain quarantined.
- Counts are per conference/sport event context. A physical game can appear in more than one conference. The [reviewed fixture evidence](../league/source_fixtures/fixture_identity_reviews2026/README.md) records four exact event aliases, Keene's corrected doubleheader ordinal, and Emerson's independently validated second-game replacement.

| Measured database and cumulative checks | Result |
| --- | ---: |
| Stored physical games | 4,609 |
| Stored batting rows | 90,199 |
| Stored pitching rows | 17,747 |
| Independent conference cumulative sources | 20 |
| Annual program totals compared | 193 |
| Programs matching every published field | 8 |
| Programs with remaining differences | 185 |
| Imported values below published totals | 3,424 |
| Imported values above published totals | 47 |

- [Full-season source audit](validation/FULL_SEASON_AUDIT.md) preserves every captured final-context outcome, per-feed counts, failure categories, source URLs, and reproduction commands. Its fixed read-only measurement includes the four event records covered by the reviewed duplicate aliases.
- [Actual import proof](validation/FULL_SEASON_IMPORT.md) measures database application. [Independent cumulative comparison](validation/CUMULATIVE_SEASON_AUDIT.md) checks the completed immutable database against twenty separate official overall batting/pitching publications.
- The cumulative comparison covers 4,053 fields. Its 3,471 differences include coverage gaps and conflicting publications. Forty-seven excess values affect 17 program/sport scopes; captured regressions preserve six specific school/conference publication differences.
- Separate opposing-side checks find five hit-total conflicts across four games whose conference publishers report different complete versions. Those source-version conflicts remain explicit; no unsupported value is selected to make the totals agree.
- Source-format, roster-identity, missing-capture, contradictory date/opponent, and persistence-proof failures remain excluded from the relevant imports. The importer does not guess players or coerce malformed statistics to zero.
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
