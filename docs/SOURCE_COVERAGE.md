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
