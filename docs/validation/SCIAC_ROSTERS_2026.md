# SCIAC 2026 rosters

- Official 2026 conference standings identify nine baseball programs and eight softball programs. Caltech has no 2026 softball membership. The captured standings and all 17 school roster responses are in `league/source_fixtures/sciac_rosters2026/`.
- Validated primary roster imports contain 520 players, 513 player photo URLs, and 17 primary school logo URLs. Every primary-roster player has an explicit source position; none uses `UNK`. These counts describe published image URLs, not downloaded image files.
- `sync_rosters` applied both sports to a separate SQLite database. The regression suite repeats both full imports and checks every player field and primary key remains identical. Shared source data and fantasy history in the project database were not used for this proof.

| School | Baseball primary players | Softball primary players |
| --- | ---: | ---: |
| Claremont-Mudd-Scripps | 44 | 23 |
| Pomona-Pitzer | 38 | 17 |
| Redlands | 33 | 22 |
| Chapman | 30 | 26 |
| La Verne | 41 | 23 |
| Cal Lutheran | 40 | 26 |
| Whittier | 60 | 20 |
| Occidental | 40 | 17 |
| Caltech | 20 | — |

- Metadata-only discovery from exact official 2026 statistics links adds Avia Tuguldur (Claremont-Mudd-Scripps, `22507`), Violet Burnham (Pomona-Pitzer, `10151`), and Nadia Collins (Cal Lutheran, `8448`). The sourced SCIAC catalog therefore contains 523 identities: 346 baseball and 177 softball. These three have no verified 2026 position and remain `UNK` and unavailable for drafting. No cumulative game statistics were imported for them.
- All eight softball primary rosters remain available when supplemental rows are anonymous or abbreviated. The report retains six completeness observations across La Verne and CMS rather than guessing identities. The [live recovery proof](LIVE_SIMULATOR.md#roster-omission-recovery) verifies the staged metadata, fresh game imports, and unchanged fantasy eligibility.

## La Verne softball document recovery

- The school's `/sports/softball/roster/2026` route redirects to its current roster, headed `2026-27 Softball Roster`. That page contains 20 players and cannot establish the spring 2026 roster. Academic ranges use their ending year: `2025-26` means spring 2026; `2026-27` means spring 2027.
- The school-owned Sidearm document `SB_Tournament_History_26.pdf` supplies the missing complete roster. Its cover visibly reads `2026 SOFTBALL SCIAC TOURNAMENT`; page 5 identifies `No. 3 La Verne LEOPARDS` and lists 23 players with jersey numbers, class years, and positions. The cover artwork is retained beside the original PDF capture. The parser checks the exact reviewed SHA-256 `9f80d0bbefba1fe5058aed4983412882a02ccfb2a85237d9531badb0906aca3f`, creation metadata, requested sport/year, section heading, table columns, and row count before accepting any records.
- The requested 2026 school statistics page supplies 21 biography IDs. Each ID requires an exact full-name match and the same jersey number as the PDF. Natalie Serrano and Ava Chacon have complete names and positions in the PDF but no usable named biography link in the statistics page; their IDs remain blank and their source URL points to the PDF.
- Twenty exact name-and-ID matches on the school's current cards supply athlete photos. Positions and class years always come from the dated PDF. The current card's season does not authorize roster membership or a historical position. Three PDF athletes lack a matched current photo; four other baseball athletes also lack a published photo URL.
- A changed PDF body, unsupported season, mismatched team, incomplete position, duplicate identity, or contradictory jersey fails validation. A later season needs its own published roster or a separately reviewed document; the 2026 exception cannot authorize 2027.

## Repeatable checks

```text
uv run python manage.py setup_catalog --season 2026 --sport all --conference sciac
uv run python manage.py sync_rosters --season 2026 --sport baseball --conference sciac --capture-dir .local/sciac-rosters --report .local/sciac-baseball-rosters.json
uv run python manage.py sync_rosters --season 2026 --sport softball --conference sciac --capture-dir .local/sciac-rosters --report .local/sciac-softball-rosters.json
uv run python manage.py test league.test_sciac_rosters league.test_roster_season_ranges --settings=fantasy_baseball.test_settings
```

- Discovery returns the school roster route even when document recovery is needed, so future imports retain the verified institution boundary. PDF, statistics, and image evidence URLs and hashes remain in the recovery report.
- All 191 previously captured 2026 roster headings still pass the stricter spring-season check. This check establishes heading identity only; existing complete roster and position tests remain separate.
