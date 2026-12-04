# 2026 bounded game-source coverage

- Audit date: December 4, 2026. Current source revision: `9114380`; baseline: `77caba0`.
- Follow-up `14332cd` quarantines invalid calendar events; the follow-up results below retain the same original 100-game sample.
- Scope: ten official conference feeds, baseball and softball, January 1 through December 31, 2026. The sample selects the earliest five final events per feed, ordered by date and source event ID.
- Current result: **100 finished games checked; 94 parsed complete batting and pitching tables; 77 passed calendar scores and roster identity preparation; 23 rejected.** Baseball: 36 validated / 14 rejected. Softball: 41 validated / 9 rejected. The original baseline validated 60 games; the tables below retain that baseline and the corrected results separately.
- Five games per feed test the sampled inputs. These results do not establish full-season completeness or cumulative statistical agreement.
- Current valid calendar counts are 6,091 scheduled / 5,677 final / 5,666 final with a box-score URL, plus seven explicitly rejected final events with missing opponent identities. Baseline discovery included those invalid records and returned 6,098 / 5,684 / 5,673. Counts are per feed; the same physical game can appear in multiple conferences.
- Seeded a fresh isolated SQLite database with 193 program memberships, 191 successful roster sources, and 5,816 players. Six sourced players retain unresolved `UNK` positions and remain ineligible for drafting. NJCU baseball and softball remain unavailable; no substitute players were created. An initial copied-cache redirect conflict affected Vassar baseball and Smith softball; restoring the checked-in authoritative roster cache and rerunning those sources resolved this harness issue before the final sample.
- Baseline recovery found fourteen alternate official-school box URLs; all fourteen still failed a later validation. The current run records one alternate URL for WIAC baseball `70121`; both primary and recovered box scores contain the same contradictory Trinity pitching totals, so validated recoveries remain zero.

Baseline results at `77caba0`:

| Conference | Sport | Scheduled | Final | Final URL | Checked | Tables parsed | Validated | Rejected | Alternate URL |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| centennial | baseball | 339 | 307 | 307 | 5 | 5 | 3 | 2 | 0 |
| cciw | baseball | 278 | 273 | 272 | 5 | 3 | 2 | 3 | 1 |
| empire8 | baseball | 273 | 240 | 237 | 5 | 5 | 3 | 2 | 0 |
| liberty | baseball | 345 | 296 | 295 | 5 | 5 | 5 | 0 | 0 |
| littleeast | baseball | 306 | 274 | 274 | 5 | 1 | 0 | 5 | 2 |
| nescac | baseball | 288 | 271 | 271 | 5 | 3 | 3 | 2 | 2 |
| newmac | baseball | 295 | 268 | 268 | 5 | 5 | 3 | 2 | 0 |
| njac | baseball | 315 | 314 | 314 | 5 | 5 | 4 | 1 | 0 |
| odac | baseball | 371 | 338 | 338 | 5 | 3 | 3 | 2 | 2 |
| wiac | baseball | 219 | 219 | 218 | 5 | 2 | 2 | 3 | 1 |
| centennial | softball | 309 | 279 | 279 | 5 | 2 | 2 | 3 | 1 |
| cciw | softball | 292 | 284 | 279 | 5 | 2 | 2 | 3 | 3 |
| empire8 | softball | 332 | 310 | 310 | 5 | 5 | 5 | 0 | 0 |
| liberty | softball | 268 | 237 | 237 | 5 | 4 | 3 | 2 | 0 |
| littleeast | softball | 314 | 270 | 270 | 5 | 5 | 4 | 1 | 0 |
| nescac | softball | 307 | 293 | 293 | 5 | 5 | 5 | 0 | 0 |
| newmac | softball | 334 | 306 | 306 | 5 | 4 | 1 | 4 | 0 |
| njac | softball | 305 | 305 | 305 | 5 | 5 | 5 | 0 | 0 |
| odac | softball | 343 | 335 | 335 | 5 | 5 | 5 | 0 | 0 |
| wiac | softball | 265 | 265 | 265 | 5 | 0 | 0 | 5 | 2 |

## Evidence and independent checks

- [Sample manifest](../../league/source_fixtures/game_coverage2026/manifest.json) records every sampled event, date, final scores, exact team aliases, requested and recovered URLs, parser outcome, import-preparation outcome, and recovery evidence.
- The fixture directory retains 166 public official responses, including all 100 sampled box scores, recovery schedules and originals, all 20 calendar pages, and all 20 full-year calendar API payloads. Capture metadata retains source URL, retrieval time, content type, and SHA-256. Responses are compressed with deterministic gzip.
- `league.test_game_coverage` checks exactly five captures from every feed, all observed parser outcomes, both opponent/date guards, and both calendar final scores. Its separate totals reader extracts publisher totals directly from the HTML, parses integer statistics and innings into outs independently, and compares them with player aggregates. It does not use the adapter's returned totals or number-parsing helpers.
- The independent totals comparison covers columns actually published in each table. It does not independently establish every statistic derived from batting notes or play-by-play, or compare season totals against a separately published cumulative source.
- Validation: `uv run python manage.py test league.test_game_coverage --settings=fantasy_baseball.test_settings --verbosity 1` passed 6 tests in 38.223 seconds. These tests require no network or database setup.
- A second empty database and an empty HTTP cache restored only from the two checked-in manifests reproduced all 191 successful rosters, 5,816 players, and the same 28/22 baseball and 32/18 softball validation counts with network access disabled. The first restoration omitted older calendar cache indexes; explicit page/API captures and a regression check now cover every feed.
- Successful dry-run games preserve explicit omitted opponent teams. Opponents outside the selected conference's season membership are excluded from imported player lines, even when another conference in this audit has a roster for them.

## Reproduce locally

Use a fresh ignored database; do not read a production environment or reuse an existing catalog. No backup was needed because this audit created its own database. All source reads use public official sites or checked-in captures. No PythonAnywhere connection or deployment occurred.

```powershell
$env:SECRET_KEY = 'local-only-tests-game-coverage-2026'
$env:DEBUG = 'True'
$env:FANTASY_DATABASE_PATH = (Join-Path (Get-Location) '.local/coverage.sqlite3')
uv sync --frozen
uv run python manage.py migrate --noinput
uv run python manage.py setup_catalog --season 2026 --sport all
uv run python manage.py restore_source_cache --manifest league/source_fixtures/roster_audit2026/manifest.json --cache-dir .local/captures
uv run python manage.py restore_source_cache --manifest league/source_fixtures/game_coverage2026/manifest.json --cache-dir .local/captures
$env:FANTASY_SOURCE_OFFLINE = 'True'
uv run python manage.py sync_rosters --season 2026 --sport baseball --conference all --capture-dir .local/captures --allow-unknown-positions --report .local/roster-baseball.json
uv run python manage.py sync_rosters --season 2026 --sport softball --conference all --capture-dir .local/captures --allow-unknown-positions --report .local/roster-softball.json
uv run python manage.py scrape_stats --conference all --season 2026 --sport baseball --start-date 2026-01-01 --end-date 2026-12-31 --limit 5 --capture-dir .local/captures --dry-run --report .local/game-baseball-final.json
uv run python manage.py scrape_stats --conference all --season 2026 --sport softball --start-date 2026-01-01 --end-date 2026-12-31 --limit 5 --capture-dir .local/captures --dry-run --report .local/game-softball-final.json
uv run python manage.py test league.test_game_coverage --settings=fantasy_baseball.test_settings --verbosity 2
```

- Setup, migration, and cache restore exited 0. Each roster sync exits 1 for its unresolved NJCU source. Baseball and softball dry-run game checks each exit 1 for the rejected games reported above. Parser regression tests exit 0.
- Production apply checks were also attempted in the isolated database. Baseball exited 1, including whole-feed schedule failures from ambiguous `Pittsburgh-Bradford` and `Wheaton` identities after earlier feeds inserted external opponents. Softball aborted while storing the ODAC calendar with `IntegrityError: NOT NULL constraint failed: league_scheduledgame.home_team_name`. Final sample counts above use dry-run commands so schedule-write failures do not hide box-score coverage.
- The apply attempts changed local schedule and game rows before later failures. Their reports are retained under ignored `.local/`; no database or private report is committed. The curated manifest preserves the public validation evidence.

## Baseline rejected sampled games (`77caba0`)

These were the original source or identity failures. The current remaining failures appear in the follow-up table below.

| Event | Rejection |
| --- | --- |
| `centennial:baseball:92421` | Unmatched players; game not imported: DICK J. Cantalupo; DICK J. Cantalupo |
| `centennial:baseball:92611` | Unmatched players; game not imported: JHU Mike Baturin |
| `cciw:baseball:88586` | Cannot identify stat table team 'N.C. Wesleyan 1'; configure an exact school alias. |
| `cciw:baseball:88304` | Unmatched players; game not imported: CCIAUGIE Zach Quimby; CCIAUGIE Christian Cl; CCIAUGIE Ryan Sigale; CCIAUGIE Ryan Sigale |
| `cciw:baseball:88334` | Box score date 1926-02-15 differs from calendar date 2026-02-14. |
| `empire8:baseball:77278` | Unmatched players; game not imported: EMPBRK Brenden Pajak; EMPBRK Brenden Pajak |
| `empire8:baseball:77279` | Unmatched players; game not imported: EMPBRK Jase Rutkowski; EMPBRK John Pierson; EMPBRK Jase Rutkowski; EMPBRK John Pierson |
| `littleeast:baseball:61036` | Unmatched players; game not imported: LITCASTLET Jr Raby |
| `littleeast:baseball:61267` | Cannot identify stat table team 'Mass.-Dartmouth 4'; configure an exact school alias. |
| `littleeast:baseball:61068` | Cannot identify stat table team 'CCNY 12'; configure an exact school alias. |
| `littleeast:baseball:61268` | Cannot identify stat table team 'Mass.-Dartmouth 6'; configure an exact school alias. |
| `littleeast:baseball:61269` | Cannot identify stat table team 'Mass.-Dartmouth 3'; configure an exact school alias. |
| `nescac:baseball:120397` | Cannot identify stat table team "Saint Joseph's (Me.) 4"; configure an exact school alias. |
| `nescac:baseball:120398` | Cannot identify stat table team "Saint Joseph's (Me.) 10"; configure an exact school alias. |
| `newmac:baseball:74611` | Unmatched players; game not imported: SALVE L. Ortiz; SALVE L. Ortiz |
| `newmac:baseball:74537` | Unmatched players; game not imported: BAB Robert Christensen |
| `njac:baseball:109461` | Unmatched players; game not imported: NJAWPU G. DeNardo; NJAWPU G. DeNardo |
| `odac:baseball:161757` | Cannot identify stat table team 'Chris. Newport 9'; configure an exact school alias. |
| `odac:baseball:161761` | Cannot identify stat table team 'East. Mennonite 2'; configure an exact school alias. |
| `wiac:baseball:70121` | Trinity (TX) pitching runs: parsed 3, source total 4. |
| `wiac:baseball:70070` | Cannot identify stat table team 'Wis.-Stout 1'; configure an exact school alias. |
| `wiac:baseball:70071` | Cannot identify stat table team 'Wis.-Stout 0'; configure an exact school alias. |
| `centennial:softball:92984` | Box score date 2026-02-21 differs from calendar date 2026-02-22. |
| `centennial:softball:92993` | Box score date 2026-02-21 differs from calendar date 2026-02-22. |
| `centennial:softball:92978` | Cannot attribute a pitching change for 'Stephanie Cs' to one pitching staff. |
| `cciw:softball:88101` | Cannot identify stat table team 'Ill. Wesleyan 3'; configure an exact school alias. |
| `cciw:softball:88102` | Cannot identify stat table team 'Ill. Wesleyan 0'; configure an exact school alias. |
| `cciw:softball:88013` | Cannot identify stat table team 'UW-Stevens Point 2'; configure an exact school alias. |
| `liberty:softball:68208` | Unmatched players; game not imported: CU S. Corchado |
| `liberty:softball:68669` | Cannot identify stat table team 'John Jay 0'; configure an exact school alias. |
| `littleeast:softball:61803` | Unmatched players; game not imported: LITRIC Ashleigh von der Lin; LITRIC Ashleigh von der Lin |
| `newmac:softball:76200` | Unmatched players; game not imported: CLARK Gr. Castro; CLARK Gw. Castro |
| `newmac:softball:76201` | Cannot identify stat table team 'Johnson & Wales Charlotte 1'; configure an exact school alias. |
| `newmac:softball:76203` | Unmatched players; game not imported: CLARK Gw. Castro; CLARK Gr. Castro |
| `newmac:softball:76204` | Unmatched players; game not imported: CLARK Gr. Castro |
| `wiac:softball:69707` | Cannot identify stat table team 'Wis.-Stout 1'; configure an exact school alias. |
| `wiac:softball:69708` | Cannot identify stat table team 'Wis.-Stout 8'; configure an exact school alias. |
| `wiac:softball:69646` | Cannot identify stat table team 'Gust. Adolphus 3'; configure an exact school alias. |
| `wiac:softball:69652` | Cannot identify stat table team 'Wis.-River Falls 0'; configure an exact school alias. |
| `wiac:softball:69585` | Cannot identify stat table team 'Wis.-Platteville 4'; configure an exact school alias. |

## Full-calendar defects outside the five-game sample

- ODAC softball `161303` and `161304` on March 2: Bridgewater has no home opponent identity; final scores are 1–2 and 0–4.
- ODAC softball `161323` on March 6: Eastern Mennonite has no away opponent identity; final score is 11–1.
- ODAC softball `164339` on May 28 and `164344` on May 29: Batten has no away opponent identity; both final scores are 3–2.
- These five records are retained in the full-year API capture. They must fail explicitly before database writes, or be recovered through independently verified official fixture identities. Dropping the records or guessing opponents would overstate coverage.

## Calendar quarantine follow-up

- Tested source change `14332cd` against the same captured feeds with network access disabled. All 100 sampled box scores retain the baseline result: 60 validated and 40 rejected.
- Calendar validation now reports seven malformed finished events explicitly: the five ODAC records above, Little East softball `61615` on March 14, and NEWMAC softball `75111` on March 16. The latter two also have missing away opponent identities. The returned valid calendars contain 6,091 scheduled / 5,677 final / 5,666 final-with-URL events; the seven rejected final records remain separate reported errors.
- Baseball exits 1 for 22 sampled game failures. Softball exits 1 for 18 sampled game failures plus seven calendar source errors. This keeps both game-level and calendar-level incompleteness visible.
- Repeated the ODAC softball **apply** command with its full-year calendar and `--limit 5`. It stored all five sampled games, reported five quarantined calendar errors, and exited 1 without the former database constraint crash. Valid ODAC counts are 338 scheduled / 330 final / 330 final with URL.
- Before that apply, backed up the isolated replay database to ignored `.local/before-quarantine-apply.sqlite3`; SHA-256: `1e93ff6385c60eb3a7621b0bab97ec29809dd73823373c8ca8372d67d49dad54`.
- The independent captured-calendar regression checks all 20 feeds, pins all seven rejected event IDs, verifies the corresponding count reductions, and confirms strict parsing still rejects malformed finals when the caller does not supply an error collector.
- Follow-up validation: all seven `league.test_game_coverage` tests passed in 35.594 seconds; process exit 0.

## Official identity and name parsing follow-up (`9114380`)

- Reran all 20 feeds against the same original 100-game sample, with network requests disabled and the existing verified 191-roster database. The source revisions are `288162d`, `1aee478`, `f722d42`, and their geographic qualifier guard follow-ups through `9114380`.
- Results: **77 validated / 23 rejected**; 94 box scores passed table parsing. Baseball validated 36/50 and softball validated 41/50. All seven calendar source errors remain reported separately.
- Six sampled boxes fail source parsing or cross-checks; another seventeen fail complete roster identity preparation. Every sampled rejection remains explicit.
- Validated games prepared 1,324 hitting/pitching player-log rows across the selected conference teams. The current run recorded one alternate box URL and zero validated recoveries.
- Fresh calendar parsing supplies the official host-scoped school aliases. The updated sample manifest records the current aliases and outcomes; each case retains its original outcome under `baseline`. Counts are comparable because the selected event IDs did not change.
- The fixes resolve configured school hosts before ambiguous display aliases, preserve campus qualifiers, support observed fixed-width player names, distinguish explicit multi-letter initials, and apply one sourced Michael/Mike Baturin identity alias. Unresolved roster identities remain rejected.
- The Liberty softball `68669` calendar identifies RPI/Allegheny but links a John Jay box score. It remains a wrong-opponent rejection, with a dedicated captured-source regression. NEWMAC softball `76201` now identifies the correct Johnson & Wales campus but its batting runs disagree with Clark pitching totals; recognizing the school does not authorize importing conflicting statistics.
- Both commands exit 1: baseball reports 14 sampled game failures; softball reports 9 sampled game failures plus seven calendar source errors. No sample recovery URL is counted as a successful validation unless every subsequent check passes.
- Final validation: all eight `league.test_game_coverage` tests passed in 41.672 seconds; process exit 0. This includes replay of all 100 current parser outcomes, independent published totals for all 94 accepted boxes, all seven calendar omissions, and the preserved wrong-opponent rejection.

| Conference | Sport | Baseline validated | Current tables parsed | Current validated | Current rejected | Calendar errors |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| centennial | baseball | 3 | 5 | 4 | 1 | 0 |
| cciw | baseball | 2 | 4 | 2 | 3 | 0 |
| empire8 | baseball | 3 | 5 | 3 | 2 | 0 |
| liberty | baseball | 5 | 5 | 5 | 0 | 0 |
| littleeast | baseball | 0 | 5 | 2 | 3 | 0 |
| nescac | baseball | 3 | 5 | 5 | 0 | 0 |
| newmac | baseball | 3 | 5 | 3 | 2 | 0 |
| njac | baseball | 4 | 5 | 4 | 1 | 0 |
| odac | baseball | 3 | 5 | 4 | 1 | 0 |
| wiac | baseball | 2 | 4 | 4 | 1 | 0 |
| centennial | softball | 2 | 3 | 2 | 3 | 0 |
| cciw | softball | 2 | 5 | 3 | 2 | 0 |
| empire8 | softball | 5 | 5 | 5 | 0 | 0 |
| liberty | softball | 3 | 4 | 3 | 2 | 0 |
| littleeast | softball | 4 | 5 | 5 | 0 | 1 |
| nescac | softball | 5 | 5 | 5 | 0 | 0 |
| newmac | softball | 1 | 4 | 4 | 1 | 1 |
| njac | softball | 5 | 5 | 5 | 0 | 0 |
| odac | softball | 5 | 5 | 5 | 0 | 5 |
| wiac | softball | 0 | 5 | 4 | 1 | 0 |

Current remaining sampled failures:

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
