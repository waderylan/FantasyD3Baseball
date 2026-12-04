# 2026 bounded game-source coverage

- Observed December 4, 2026: **100 finished games checked, 94 box scores parsed, 77 games validated, and 23 rejected.** Baseball validated 36/50; softball validated 41/50.
- Scope: ten official conference feeds for each sport, January 1 through December 31, 2026. The sample selects the earliest five final events per feed, ordered by date and source event ID.
- Valid calendars contain 6,091 scheduled events, 5,677 finals, and 5,666 finals with a box-score URL. Seven additional finished events have missing opponent identities and remain separate reported errors. Counts are per feed; the same physical game can appear in multiple conferences.
- The isolated database contains 193 program memberships, 191 verified roster sources, and 5,816 players. Six players retain unresolved `UNK` positions and remain ineligible for drafting. NJCU baseball and softball rosters remain unavailable.
- The 77 validated games prepared 1,324 hitting/pitching player-log rows for teams in the selected conference memberships. External opponent teams remain explicit omissions from imported player lines.
- Recovery found one alternate URL for WIAC baseball `70121`. Both primary and recovered boxes contain the same contradictory Trinity pitching totals; validated recoveries remain zero.

| Conference | Sport | Scheduled | Final | Final URL | Checked | Parsed | Validated | Rejected | Calendar errors |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| centennial | baseball | 339 | 307 | 307 | 5 | 5 | 4 | 1 | 0 |
| cciw | baseball | 278 | 273 | 272 | 5 | 4 | 2 | 3 | 0 |
| empire8 | baseball | 273 | 240 | 237 | 5 | 5 | 3 | 2 | 0 |
| liberty | baseball | 345 | 296 | 295 | 5 | 5 | 5 | 0 | 0 |
| littleeast | baseball | 306 | 274 | 274 | 5 | 5 | 2 | 3 | 0 |
| nescac | baseball | 288 | 271 | 271 | 5 | 5 | 5 | 0 | 0 |
| newmac | baseball | 295 | 268 | 268 | 5 | 5 | 3 | 2 | 0 |
| njac | baseball | 315 | 314 | 314 | 5 | 5 | 4 | 1 | 0 |
| odac | baseball | 371 | 338 | 338 | 5 | 5 | 4 | 1 | 0 |
| wiac | baseball | 219 | 219 | 218 | 5 | 4 | 4 | 1 | 0 |
| centennial | softball | 309 | 279 | 279 | 5 | 3 | 2 | 3 | 0 |
| cciw | softball | 292 | 284 | 279 | 5 | 5 | 3 | 2 | 0 |
| empire8 | softball | 332 | 310 | 310 | 5 | 5 | 5 | 0 | 0 |
| liberty | softball | 268 | 237 | 237 | 5 | 4 | 3 | 2 | 0 |
| littleeast | softball | 313 | 269 | 269 | 5 | 5 | 5 | 0 | 1 |
| nescac | softball | 307 | 293 | 293 | 5 | 5 | 5 | 0 | 0 |
| newmac | softball | 333 | 305 | 305 | 5 | 4 | 4 | 1 | 1 |
| njac | softball | 305 | 305 | 305 | 5 | 5 | 5 | 0 | 0 |
| odac | softball | 338 | 330 | 330 | 5 | 5 | 5 | 0 | 5 |
| wiac | softball | 265 | 265 | 265 | 5 | 5 | 4 | 1 | 0 |
| **Total** | **Both** | **6091** | **5677** | **5666** | **100** | **94** | **77** | **23** | **7** |

## Evidence and validation

- The [sample manifest](../../league/source_fixtures/game_coverage2026/manifest.json) records event IDs, dates, final scores, team aliases, source and recovery URLs, parser outcomes, and complete roster-preparation outcomes.
- The fixture directory retains 166 public official responses, including every sampled box score, recovery inputs, all 20 calendar pages, and all 20 full-year calendar API payloads. Capture metadata records source URL, retrieval time, content type, and SHA-256. Bodies use deterministic gzip compression.
- `league.test_game_coverage` passed **eight tests in 41.672 seconds**, process exit 0. The tests replay all 100 parser outcomes, compare player aggregates against independently read publisher totals for all 94 accepted boxes, verify both calendar scores, preserve date/opponent rejection guards, and pin all seven malformed calendar events. They require no network or database setup.
- The independent totals reader extracts published HTML totals directly and parses integer statistics and pitching outs without the adapter's totals or number-parsing helpers.
- Six sampled boxes fail source parsing or cross-checks; seventeen more fail complete roster identity preparation. All 23 remain rejected. Recognized school aliases and player abbreviations do not authorize guessing missing players or contradictory statistics.

## Reproduce locally

- Use a fresh ignored SQLite database and the checked-in source captures. The following commands run source checks with network access disabled.

```powershell
$env:SECRET_KEY = 'local-only-tests-game-coverage-2026'
$env:DEBUG = 'True'
$env:FANTASY_DATABASE_PATH = (Join-Path (Get-Location) '.local/coverage.sqlite3')
New-Item -ItemType Directory -Path .local -Force | Out-Null
uv sync --frozen
uv run python manage.py migrate --noinput
uv run python manage.py setup_catalog --season 2026 --sport all
uv run python manage.py restore_source_cache --manifest league/source_fixtures/roster_audit2026/manifest.json --cache-dir .local/captures
uv run python manage.py restore_source_cache --manifest league/source_fixtures/game_coverage2026/manifest.json --cache-dir .local/captures
$env:FANTASY_SOURCE_OFFLINE = 'True'
uv run python manage.py sync_rosters --season 2026 --sport baseball --conference all --capture-dir .local/captures --allow-unknown-positions --report .local/roster-baseball.json
uv run python manage.py sync_rosters --season 2026 --sport softball --conference all --capture-dir .local/captures --allow-unknown-positions --report .local/roster-softball.json
uv run python manage.py scrape_stats --conference all --season 2026 --sport baseball --start-date 2026-01-01 --end-date 2026-12-31 --limit 5 --capture-dir .local/captures --dry-run --report .local/game-baseball.json
uv run python manage.py scrape_stats --conference all --season 2026 --sport softball --start-date 2026-01-01 --end-date 2026-12-31 --limit 5 --capture-dir .local/captures --dry-run --report .local/game-softball.json
uv run python manage.py test league.test_game_coverage --settings=fantasy_baseball.test_settings --verbosity 1
```

- Setup, migration, cache restoration, and regression tests exit 0. Each roster sync exits 1 for its unresolved NJCU source. Baseball exits 1 for 14 sampled game failures. Softball exits 1 for nine sampled game failures plus seven calendar errors. Nonzero exits must remain visible when automating these commands.
- The game commands use `--dry-run`: the reported 77 games pass source, score, roster, and payload validation without importing those game rows. Reports and databases remain under ignored `.local/`.

## Rejected sampled games

- Liberty softball `68669` lists RPI/Allegheny in the calendar but links a John Jay box score. It remains a wrong-opponent rejection.
- NEWMAC softball `76201` identifies the Johnson & Wales campus, but its batting runs disagree with Clark pitching totals. WIAC baseball `70121` has contradictory Trinity pitching runs in both available box scores.

| Event | Rejection |
| --- | --- |
| `centennial:baseball:92421` | Unmatched players; game not imported: DICK J. Cantalupo; DICK J. Cantalupo |
| `cciw:baseball:88586` | Unmatched players; game not imported: CCINPU L. Lee; CCINPU L. Lee |
| `cciw:baseball:88304` | Unmatched players; game not imported: CCIAUGIE Zach Quimby; CCIAUGIE Ryan Sigale; CCIAUGIE Ryan Sigale |
| `cciw:baseball:88334` | Box score date 1926-02-15 differs from calendar date 2026-02-14. |
| `empire8:baseball:77278` | Unmatched players; game not imported: EMPBRK Brenden Pajak; EMPBRK Brenden Pajak |
| `empire8:baseball:77279` | Unmatched players; game not imported: EMPBRK Jase Rutkowski; EMPBRK John Pierson; EMPBRK Jase Rutkowski; EMPBRK John Pierson |
| `littleeast:baseball:61036` | Unmatched players; game not imported: LITCASTLET Jr Raby |
| `littleeast:baseball:61068` | Unmatched players; game not imported: LITCASTLET Jr Raby |
| `littleeast:baseball:61268` | Unmatched players; game not imported: LITUMASSDA M. Maselli |
| `newmac:baseball:74611` | Unmatched players; game not imported: SALVE L. Ortiz; SALVE L. Ortiz |
| `newmac:baseball:74537` | Unmatched players; game not imported: BAB Robert Christensen |
| `njac:baseball:109461` | Unmatched players; game not imported: NJAWPU G. DeNardo; NJAWPU G. DeNardo |
| `odac:baseball:161757` | Unmatched players; game not imported: ODAEMU Hady Bruno |
| `wiac:baseball:70121` | Trinity (TX) pitching runs: parsed 3, source total 4. |
| `centennial:softball:92984` | Box score date 2026-02-21 differs from calendar date 2026-02-22. |
| `centennial:softball:92993` | Box score date 2026-02-21 differs from calendar date 2026-02-22. |
| `centennial:softball:92978` | Unmatched players; game not imported: MCD Kaylah Morosko |
| `cciw:softball:88101` | Unmatched players; game not imported: CCIIWU  Wissmiller |
| `cciw:softball:88013` | Unmatched players; game not imported: CCICARROLL Abigail Curtis; CCICARROLL Jennavieve Andler; CCICARROLL Valerie Osthoff; CCICARROLL Kaylee Baker; CCICARROLL Alice Sondergaard |
| `liberty:softball:68208` | Unmatched players; game not imported: CU S. Corchado |
| `liberty:softball:68669` | Cannot identify stat table team 'John Jay 0'; configure an exact school alias. |
| `newmac:softball:76201` | Johnson & Wales (N.C.) batting runs differ from Clark University pitching totals. |
| `wiac:softball:69646` | Unmatched players; game not imported: WIARF E. Woida |

## Rejected calendar events

- All seven records are finished softball fixtures outside the five-game samples. They remain explicit source errors while valid fixtures continue through discovery. Strict parsing rejects malformed calendars when the caller does not provide an error collector.

| Conference | Event | Date | Rejection |
| --- | --- | --- | --- |
| littleeast | 61615 | 2026-03-14 | Finished calendar event 61615 is missing its away participant identity. |
| newmac | 75111 | 2026-03-16 | Finished calendar event 75111 is missing its away participant identity. |
| odac | 161303 | 2026-03-02 | Finished calendar event 161303 is missing its home participant identity. |
| odac | 161304 | 2026-03-02 | Finished calendar event 161304 is missing its home participant identity. |
| odac | 161323 | 2026-03-06 | Finished calendar event 161323 is missing its away participant identity. |
| odac | 164339 | 2026-05-28 | Finished calendar event 164339 is missing its away participant identity. |
| odac | 164344 | 2026-05-29 | Finished calendar event 164344 is missing its away participant identity. |

## Remaining limits

- Five checked games per feed establish sampled behavior. They do not establish full-season import completeness, complete school-schedule coverage, or agreement with independently published cumulative statistics.
- Calendar totals measure the configured conference feeds. Finals without a box-score URL and the seven malformed fixtures remain unresolved; calendar discovery alone does not prove complete game coverage.
- Independent totals comparisons cover columns actually published in each table. They do not independently establish every statistic derived from batting notes or play-by-play.
- Seventeen sampled games still contain unresolved roster identities. The two NJCU rosters and six unresolved player positions also remain coverage gaps.
- These checks do not establish successful application of all sampled games to an existing populated database. The 23 rejected games require verified source or identity evidence before import.
