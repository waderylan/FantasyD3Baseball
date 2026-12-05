# 2026 player profile validation

## Scope and loaded data

The local catalog contains 6,383 real players for 2026 across 11 configured conferences. This check covered baseball and softball in Liberty, NESCAC, Centennial, NEWMAC, ODAC, WIAC, CCIW, Empire 8, NJAC, Little East, and SCIAC.

| Field | Baseball | Softball | Total |
| --- | ---: | ---: | ---: |
| Players | 4,169 | 2,214 | 6,383 |
| Profiles | 4,141 | 2,195 | 6,336 |
| Height | 3,993 | 1,819 | 5,812 |
| Weight | 2,930 | 0 | 2,930 |
| Hometown | 4,141 | 2,195 | 6,336 |
| Detailed position | 4,139 | 2,191 | 6,330 |
| Biography | 142 | 136 | 278 |

Profiles were imported for 208 programs. NJCU baseball and softball remain unavailable because their 2026 roster identities have not been imported. The other 47 existing players have no profile fields from the checked sources. Missing fields remain empty; missing weights are not zero.

The biography check requested two athlete pages per eligible program: 414 requests, with 5,967 biographies left unrequested. Published, season-verified text was retained for 278 players. Wrong-year redirects and unavailable biographies remain warnings. These counts establish sampled biography coverage.

The reviewed La Verne softball PDF supplied 23 hometowns and detailed positions, checked against the exact 2026 document, page, team, athlete, jersey, and row. Measurements and biographies were not inferred from the redirected 2027 roster. Official 2026 Russell Sage baseball and softball sources use separate Presto routes.

## Commands and local evidence

All operator reports and downloads are under ignored `.local/player-profiles-2026/`.

| Check | Report | Exit |
| --- | --- | ---: |
| Full scope preview with two biographies per program | `final-preview.json` | 1: NJCU baseball/softball unavailable |
| Baseball application | `apply-baseball.json` | 1: NJCU unavailable; 4,141 profiles written |
| Softball application | `apply-softball.json` | 1: NJCU unavailable; 2,195 profiles written |
| Source catalog audit | `audit-after.json` | 0 |
| Profile evidence and coverage audit | `audit-profiles.json` | 0 |
| Existing source/fantasy data preservation | `preservation.json` | 0 |
| Catalog fixture export including profiles | `catalog-fixture.json` | 0 |

Preview and application used `sync_player_profiles --season 2026 --include-bios --bio-limit 2`, the same capture directory, and explicit sport selection for application. Each program's writes are atomic; unavailable programs do not discard other validated programs. Reports retain omitted fields and source failures.

Both audits passed with zero errors. The source catalog remains at 210 annual memberships, 6,383 players, 305 games, 6,007 hitting logs, and 1,530 pitching logs. Row hashes for all 45 checked preexisting source/fantasy tables match the backup. Authentication throttle records change during browser sign-in and are excluded from that comparison. The new profile table is checked separately.

The verified full SQLite backup is `.local/player-profiles-2026/before.sqlite3`, SHA-256 `a887e61ab7d3a72d711843160dc1c7e2062479e4b393ee2784816e2e77c62776`. It includes private accounts and competitions and stays local.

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

- Eighteen browser screens covered both sports, light/dark themes, and 1440px, 390px, and 320px widths. No document overflow or JavaScript error occurred. Tests exercised combined name/hometown/height filters, clickable identities, sign-in redirects, and keyboard operation of long biographies.
- A generated simulator manager opened a real profile with imported game statistics. The simulator catalog stayed at 177 players and the main catalog at 6,383; signing into the simulator preserved the main site's separate account session.
- The full suite passed 935 tests in 576.225 seconds. After the final fixture-transfer and identity-repair additions, 52 integration tests passed in 25.658 seconds across those paths, profile storage/documents, exports, and source administration permissions.
- Django system checks, migration drift checks, local documentation links, and commit formatting passed. Deployment and hosted CI remain deferred.
