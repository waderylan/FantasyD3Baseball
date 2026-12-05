# Live season simulator validation

## Completed run

- The isolated `2026-live-sciac` instance completed January 1 through February 9, 2026: 40 consecutive daily checkpoints. Its configured window extends through December 31; the remaining dates have not been run in this validation.
- Both sports used fresh official source discovery before schedule or game imports. The run created four fantasy leagues, two managers, eight teams, and 32 draft picks. Each team used four player slots for this smoke test; the normal simulator default is 18.
- Request journals record 393 actual HTTP retrievals and zero cache reads. Retrievals occurred December 5, 2026 UTC. Historical pages supplied their current revisions, not their original publication times.
- The completed run contains 520 sourced players, 48 schedule records, 26 imported games, 444 batting lines, and 99 pitching lines. Baseball accounts for 394 batting and 93 pitching lines; softball accounts for 50 batting and six pitching lines.
- All game statistics came through the ordinary daily `scrape_schedule` and `scrape_stats` commands. No season log preload, cumulative-stat backfill, or generated game statistics supplied fantasy points.

## Application behavior

- All 40 day checks passed. They independently expanded raw stat categories using Decimal weights and integer pitching outs, reconstructed completed regular-season records, and checked fantasy ownership, source season/sport boundaries, frozen lineups, private notifications, claims, trades, and absence of future games.
- A separate reviewer re-parsed all 26 captured official boxes offline and matched every field of all 543 stored stat rows. Independent SQL reconstructed all four leagues' points and records on every completed date; all matched. This capture check validates the live run's output and does not supply its ingestion data.
- The run recorded 469 completed manager events, including 36 expected authorization or CSRF denials, 48 waiver claims, and 24 trades. Completed action keys were retained across worker restarts and source retries.
- Across completed regular-season weeks, the first baseball league's totals were 40.0 versus 33.0 points. The second baseball league independently retained its configured scoring totals of 34.25 versus 28.50.
- Browser checks passed at widths 1440 and 390 without document overflow. They covered next-day and date-range controls, pause/resume, source-review approval, report download, manager view, the simulation-date banner, standings, and return to controls. Unassigned privacy-probe accounts are excluded from manager choices.
- The live run and independent review verified fixes for SQLite reminder cursors across rollback, late pause acknowledgement, worker failure recovery, and exhausted waiver-bid budgets. Saved application failures require explicit resume; source approval cannot waive them.

## Source gaps

- Seven conference entries list identical opponents. They remain quarantined, rather than becoming fantasy games.
- One January 31 Bethesda/Caltech game remains rejected because both official renderings publish six Bethesda batting hits against eight Caltech pitching hits allowed. Actual captured responses and independent raw-column regressions preserve the contradiction in `league/source_fixtures/sciac_hit_conflict2026/`.
- Two February 9 Cal Lutheran softball games were rejected because the primary roster omitted Nadia Collins. Official 2026 school statistics identify source ID `8448`, but the linked profile returns 404. The original run retains that source gap; an unavailable position cannot be guessed from an indexed page.
- Partial-source continuation was explicitly selected after review on January 24. The affected days completed their application checks with incomplete source coverage retained in their reports. This run does not establish complete statistical coverage or a full-season reconciliation.

## Roster omission recovery

- A fresh, separate SCIAC softball instance completed February 8-9 with the staged played-identity discovery policy. The primary rosters supplied 174 athletes; exact school statistics links supplied three omitted identities before any game import. All eight program rosters remained ready.
- The roster-ready snapshot contains 177 players and zero games, batting lines, pitching lines, draft picks, or fantasy roster entries. Nadia Collins (`8448`) already exists as `UNK`, with no guessed photo or position. Her official statistics identity was fetched before catalog application; the linked profile's HTTP 404 remains in the evidence.
- Explicit approval retained six anonymous/abbreviated-row completeness observations across La Verne and CMS. They do not establish six missing athletes. Known primary roster names, IDs, and positions were preserved.
- Daily live commands then imported both previously rejected February 9 boxes: two games, 24 batting lines, and three pitching lines. Both days passed their application checks and game-source checks. The run made 38 HTTP attempts and zero cache reads.
- The managers completed 16 normal draft picks across two fantasy leagues. Nadia has two batting-game rows and zero draft, roster-history, or lineup references. The same eligibility exclusion holds in both leagues.
- Independent review matched all 27 imported rows against both captured boxes and separate published totals. It verified the metadata-before-games sequence, retained source limitations, zero future games/stat overrides, and unchanged snapshot hashes.
- [Sanitized recovery evidence](live-softball-roster-recovery.json) records the exact scope and provenance. The roster-ready database SHA-256 is `2413b12c0ec268775bb0bdc2f350d6b3a8e00e1e8b8c3dcf5647a8d6a3594650`; the completed database SHA-256 is `89de337bcf7cc1f96984def258e27e09c721f62e277e4e21297be560709d7020`.

## Shared catalog application

- Fresh official discovery prepared the same three omitted SCIAC softball identities in the normal catalog: Avia Tuguldur, Violet Burnham, and Nadia Collins. The preview had eight ready programs, no membership removals, and the same six explicit completeness observations. Reviewed metadata application added three `UNK` records without importing any season or game statistics.
- The normal catalog contains 6,383 real players and 52 unverified positions. Existing identities for all 6,540 previously stored real and demo players retained their primary keys, school, season, names, positions, and source IDs. All 54 protected tables retained identical ordered rows, including accounts, fantasy state, and raw statistics; one privileged audit records the change.
- Before and after catalog audits passed with zero errors and exit 0. The discovery preview returned exit 1 solely for its six completeness observations; reviewed metadata application returned exit 0. Real-source counts remain 305 games, 6,007 batting lines, and 1,530 pitching lines. The private backup is `.local/catalog-played-2026/before.sqlite3`, SHA-256 `5ff321a51f2c51ae922aa6b188d3cd60f0770e39bc2e652245ba1f80370852de`.

## Preserved evidence

- [Sanitized checkpoint summary](live-simulator-2026-sciac.json) contains daily checks, source report hashes, counts, game-date bounds, retained gaps, and a request-ledger digest. It contains no account credentials, session cookies, or instance secret.
- An immutable local proof database has SHA-256 `742aa55b3ffff6d1cc3240eeab75ab82aceeaeeeea98040412f170ff7cdbf2f1`. SQLite integrity and foreign-key checks passed. Raw captures and request journals remain in the ignored instance workspace.
- Applying the simulator schema to the normal database preserved every original row in 53 existing tables. Metadata tables gained the expected migration, content-type, and permission records. The normal instance has zero simulation runs; its accounts, fantasy history, and source games were not copied into the simulator.
- [Operator commands and controls](../SIMULATOR.md) describe creating another run or continuing the existing instance.
