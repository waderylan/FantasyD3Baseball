# 2026 player profile validation

## Scope and loaded data

The local catalog contains 8,106 real players for 2026 across 14 configured conferences. Coverage includes baseball and softball in Liberty, NESCAC, Centennial, NEWMAC, ODAC, WIAC, CCIW, Empire 8, NJAC, Little East, SCIAC, CNE, Northwest, and SUNYAC. [Measured coverage](schedule_expansion2026.json) records the source and profile audits.

| Field | Baseball | Softball | Total |
| --- | ---: | ---: | ---: |
| Players | 5,256 | 2,850 | 8,106 |
| Profiles | 5,227 | 2,828 | 8,055 |
| Height | 5,079 | 2,450 | 7,529 |
| Weight | 3,670 | 0 | 3,670 |
| Hometown | 5,224 | 2,826 | 8,050 |
| High school | 4,857 | 2,674 | 7,531 |
| Detailed position | 5,226 | 2,827 | 8,053 |
| Biography | 142 | 136 | 278 |

Profiles were imported for 263 programs. NJCU baseball and softball remain unavailable because their 2026 roster identities have not been imported. Fifty-one preserved player records have no usable profile fields from the checked sources. Missing fields remain empty; missing weights are not zero.

Published, season-verified biographies are retained for 278 players. Biography requests are sampled and bounded separately from complete roster-list metadata. Wrong-year redirects and unavailable biographies remain warnings. These counts establish sampled biography coverage.

The reviewed La Verne softball PDF supplied 23 hometowns and detailed positions, checked against the exact 2026 document, page, team, athlete, jersey, and row. Measurements and biographies were not inferred from the redirected 2027 roster. Official 2026 Russell Sage baseball and softball sources use separate Presto routes.

## Commands and local evidence

Current audit and preservation reports are under ignored `.local/schedule-expansion-2026/`. Conference-specific preview/application reports are in its `main-cne`, `main-northwest`, and `main-sunyac` directories. Biography request evidence remains in `.local/player-profiles-2026/`.

| Check | Report | Exit |
| --- | --- | ---: |
| Conference profile previews | `main-*/profiles-preview.json` | 0 |
| Conference profile applications | `main-*/profiles-apply.json` | 0 |
| Source catalog audit | `catalog-final.json` | 0 |
| Profile evidence and coverage audit | `profiles-final.json` | 0 |
| Existing source/fantasy data preservation | `main-final-proof.json` | 0 |

Preview and application use `sync_player_profiles --season 2026` with explicit sport/conference selection and the same captured sources. Add `--include-bios --bio-limit 2` for a bounded biography sample. Each program's writes are atomic; unavailable programs do not discard other validated programs. Reports retain omitted fields and source failures.

Both audits passed with zero errors. The source catalog contains 265 annual memberships, 8,106 players, 305 games, 6,007 hitting logs, and 1,530 pitching logs. All 38 protected fantasy/game/statistics tables match the verified backup. Existing player, profile, schedule, conference, membership, coach, and audit rows also match. Authentication throttle records change during browser sign-in and are excluded from that comparison.

The verified full SQLite backup is `.local/schedule-expansion-2026/before-expansion.sqlite3`, SHA-256 `bcd8920f5c8c9599244e3f2c0a743289b808f300c189a8238a42007f7443f696`. It includes private accounts and competitions and stays local.

## Fresh simulator proof

The isolated `player-profiles-2026-live-games` instance used SCIAC softball and February 9, 2026. It began with an empty catalog, performed live roster discovery with biographies, created two fantasy leagues, drafted 32 picks, and then ran the normal daily schedule and game-stat commands.

| Result | Count |
| --- | ---: |
| Programs | 8 |
| Players | 177 |
| Profiles | 174 |
| Biographies | 101 |
| Real games | 2 |
| Hitting game logs | 24 |
| Pitching game logs | 3 |
| Fresh HTTP attempts | 185 |
| Cache reads | 0 |

Bootstrap had zero scheduled games, real games, or player game logs before daily ingestion. Source catalog and profile audits passed. The day completed with no invariant failures. Three season-statistics identities lack usable profile details. Fifty metadata warnings remain, including biographies that identify another season. Six roster-completeness warnings remain for anonymous or abbreviated season-statistics names at La Verne and CMS; partial source coverage and unknown positions were explicitly enabled for this local proof.

Evidence is in `simulation-proof.json`, `sim-catalog-audit.json`, `sim-profile-audit.json`, and the instance's `artifacts/run-1/sources/` request journals. The completed database snapshot is `.local/simulations/player-profiles-2026-live-games/completed-proof.sqlite3`, SHA-256 `2bf90b6da1b65b9cc4ab555c63b8ceb6994ce3780d7112e7daafbb56bab5aa5b`.

This proof covers one played date. Full-season statistical agreement remains untested by this run. Historical pages can contain later revisions and season summaries; fresh HTTP does not recreate their original publication dates.

## Interface and code checks

- The shared interface passed 86 browser screen states; 18 additional college/player/game screens verified connected records. Checks cover light/dark themes and 1440px, 390px, and 320px widths, with no document overflow or JavaScript errors. Separate flows exercise Explore sport changes, dependent filters, conference membership, invalid-search recovery, high-school filtering, school/game/player links, and keyboard menus.
- RPI's conference-hosted logo returns HTTP 403. A normal `sync_rosters --season 2026 --sport baseball --conference liberty --team RPI` refresh selects the primary logo displayed by the official 2026 school roster. Chrome loads that official Sidearm CDN asset; loaded images hide fallback initials. All 34 existing RPI player records remained identical after the refresh.
- A generated simulator manager opened a real profile with imported game statistics. Simulator and main-site catalogs and account sessions remain separate.
- The full suite passed 1,090 tests in 600.879 seconds. Six additional Oswego identity regressions passed after their source-evidence corpus was added. They verify the exact official 2026 athlete ID and both imported doubleheader records while rejecting other teams, sports, seasons, and missing IDs.
- Django system checks, migration drift checks, local documentation links, and commit formatting passed. Deployment and hosted CI remain deferred.
