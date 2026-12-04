# Independent 2026 cumulative comparison

- Twenty official conference publications provide overall batting and pitching totals for all 193 annual memberships: 96 baseball and 97 softball programs.
- The comparison reads an immutable copy of the completed local import. It does not fetch game boxes, change the database, infer missing players, or replace disputed statistics.
- The immutable database contains **4,609 physical games, 90,199 batting rows, and 17,747 pitching rows**. Of 193 teams, **8 match every field and 185 have differences**. Across 4,053 compared fields, 3,471 differ: 3,424 imported values are below the publication and 47 are above it, across 17 team scopes. The database checksum stayed unchanged.

## Results

| Conference | Sport | Teams | Exact | Different | Field differences |
| --- | --- | ---: | ---: | ---: | ---: |
| cciw | baseball | 9 | 0 | 9 | 185 |
| cciw | softball | 9 | 0 | 9 | 175 |
| centennial | baseball | 10 | 0 | 10 | 166 |
| centennial | softball | 9 | 0 | 9 | 148 |
| empire8 | baseball | 9 | 0 | 9 | 185 |
| empire8 | softball | 12 | 1 | 11 | 185 |
| liberty | baseball | 11 | 1 | 10 | 161 |
| liberty | softball | 8 | 0 | 8 | 149 |
| littleeast | baseball | 9 | 1 | 8 | 158 |
| littleeast | softball | 9 | 0 | 9 | 168 |
| nescac | baseball | 10 | 2 | 8 | 145 |
| nescac | softball | 10 | 1 | 9 | 155 |
| newmac | baseball | 9 | 0 | 9 | 180 |
| newmac | softball | 11 | 0 | 11 | 212 |
| njac | baseball | 10 | 0 | 10 | 205 |
| njac | softball | 10 | 0 | 10 | 200 |
| odac | baseball | 11 | 1 | 10 | 198 |
| odac | softball | 11 | 0 | 11 | 210 |
| wiac | baseball | 8 | 1 | 7 | 124 |
| wiac | softball | 8 | 0 | 8 | 162 |

- A team passes only when every published raw batting/pitching field agrees, including its distinct imported game count and integer pitching outs. Missing games remain differences.
- Each of the twenty commands completed source parsing and membership resolution. A nonzero exit means published team totals differ; it is not a source-fetch exception.
- Baseball/softball and conference membership are season scoped. Identical school labels, including the two Wheaton campuses, resolve only within the requested annual membership set.

## Duplicate fixtures and incorrect source links

- Independent season totals exposed four duplicate calendar fixtures that received different doubleheader numbers. Exact school schedules and complete captured box rows identify each physical fixture; matching statistics alone does not authorize deletion.

| Sport | Date | Schools | Official school proof |
| --- | --- | --- | --- |
| Baseball | 2026-03-07 | Keene State–Cal Lutheran | [Keene schedule](https://www.keeneowls.com/sports/baseball/schedule/2026?grid=true), first game [13998](https://www.keeneowls.com/sports/baseball/stats/2026/cal-lutheran/boxscore/13998), distinct second game [13999](https://www.keeneowls.com/sports/baseball/stats/2026/cal-lutheran/boxscore/13999) |
| Baseball | 2026-04-16 | WPI–Roger Williams | [WPI schedule](https://athletics.wpi.edu/sports/baseball/schedule/2026?grid=true), single game [16695](https://athletics.wpi.edu/sports/baseball/stats/2026/roger-williams/boxscore/16695) |
| Softball | 2026-05-07 | Rhode Island College–Eastern Connecticut | [Eastern Connecticut schedule](https://gowarriorathletics.com/sports/softball/schedule/2026?grid=true), game [7826](https://gowarriorathletics.com/sports/softball/stats/2026/rhode-island-col-/boxscore/7826) |
| Softball | 2026-03-12 | Castleton–Gwynedd Mercy | [Castleton schedule](https://castletonsports.com/sports/softball/schedule/2026?grid=true), game [12777](https://castletonsports.com/sports/softball/stats/2026/gwynedd-mercy-university/boxscore/12777) |

- Emerson–Springfield on April 18 is a separate source-link failure. Both school schedules publish a 0–10 first game and a 2–3 second game. The conference's second slot repeats the first result and box payload. The school boxes [4295](https://emersonlions.com/sports/softball/stats/2026/springfield-college/boxscore/4295) and [4296](https://emersonlions.com/sports/softball/stats/2026/springfield-college/boxscore/4296) establish distinct games. The validated native second game replaces that game's statistics while preserving its game ID; three newly appearing player rows are added. The four duplicate removals, Keene ordinal correction, and Emerson replacement have six audit archives. [Reviewed fixture evidence](../../league/source_fixtures/fixture_identity_reviews2026/README.md) records the exact scope.
- Corrections preserve the evidence and audit the affected rows. A generic identical-payload diagnostic identifies candidates; it never treats identical statistics as proof that a legitimate doubleheader is duplicated.

## Conflicting published statistics

- Some imported values exceed a conference's season total while matching its complete captured game box. Those differences remain visible rather than being adjusted to make the backtest pass.
- Three inspected cases have the same imported/published game counts and batting at-bats. Their excesses localize to individual games:

| Team | Game | Field | Conference box/import | School season game row |
| --- | --- | --- | ---: | ---: |
| Swarthmore baseball | Muhlenberg, April 17 | Earned runs allowed | 11 | 10 |
| Elmira softball | Oberlin, March 6 | Hits allowed | 5 | 4 |
| UW–Platteville baseball | Beloit, February 28 | Stolen bases | 2 | 1 |
| Keuka softball | Edgewood, March 17 | Earned runs allowed | 9 | 5 |
| Keuka softball | Nazareth, April 11, 2–12 result | Earned runs allowed | 9 | 5 |
| Keuka softball | Nazareth, April 11, 6–23 result | Earned runs allowed | 16 | 6 |

- [Captured conflicting publications](../../league/source_fixtures/cumulative_discrepancies2026/manifest.json) retain all six conference boxes and four school season pages. Three regression tests independently verify the six school/conference differences and four pairs of conflicting conference boxes. The Swarthmore, Elmira, and Keuka boxes explicitly publish the imported pitcher totals; UW–Platteville's batting notes credit two named stolen bases.
- Some schools also publish a different season game count from the conference. [Bowdoin's school statistics](https://athletics.bowdoin.edu/sports/baseball/stats/2026) contain 37 games and 216 pitching strikeouts; its 36 imported games match those school game rows and omit a four-strikeout Southern Maine game. The conference publishes 36 games and 203 strikeouts. [Colby's school softball page](https://colbyathletics.com/sports/softball/stats/2026) contains 44 games and 199 strikeouts; the 43 imported games omit Augustana's three-strikeout row, while the conference publishes 43 games and 194 strikeouts. These facts do not establish which publication contains the final corrections.

## Cross-publisher hit conflicts

- A separate read-only check compared batting totals with opposing pitching totals for all 3,876 available opposing program pairs: 19,380 comparisons across runs, hits, walks, strikeouts, and home runs. Runs, walks, strikeouts, and home runs agree throughout. Five hit comparisons disagree across four games.

| Game | Separately imported opposing values |
| --- | --- |
| Southern Maine–Sage baseball, March 12 | Southern Maine batting H 17; Sage pitching H 15 |
| Hartwick–Union softball, April 8, game 2 | Hartwick batting H 3; Union pitching H 2 |
| UMass Boston–Rutgers-Newark softball, March 15 | UMass Boston batting H 8; Rutgers-Newark pitching H 7 |
| UMass Boston–Brockport baseball, March 7, game 2 | UMass Boston batting H 10; Brockport pitching H 9. Brockport batting H 6; UMass Boston pitching H 7. |

- Both official versions are captured for every case. Each source agrees internally; the conflicting totals arise when separate conference imports contribute different program sides to one physical game. No overlapping player rows were overwritten in these four merges.
- Opposing-side checks require both program sides to have stored logs. Games with only one imported program side cannot establish this agreement.
- The reusable read-only `audit_cross_side_stats` command reproduces all 3,876 pairs and five hit differences on the immutable import: four nonfatal game reviews, 2,671 games missing one program side, and no skipped invalid-identity games. It records exact game IDs and fields. Alternate calendar URLs require the same verified fixture signature as the primary URL. These links establish fixture associations; the retained primary URL can be the first publisher and does not establish per-player-row provenance.
- [Diagnostic summary](cumulative2026/cross_side_summary.json) records the scope, database checksum, and compressed report digest. The [complete diagnostic report](cumulative2026/cross_side_diagnostic.json.gz) preserves all four game reviews, eight verified calendar source links, and every missing program side. Thirteen focused cross-side and stored-signature tests pass, including all five fields, incomplete sides, annual membership, sample/mixed-sport isolation, invalid log identities, and ambiguous calendar evidence.
- [Every conflicting source pair](cumulative2026/cross_publisher_hits.json) records the eight URLs, body digests, internally published values, and stored conflicts. The [captured regression manifest](../../league/source_fixtures/cumulative_discrepancies2026/manifest.json) includes all eight complete bodies. These are unresolved source-version conflicts; a passing catalog audit does not prove cross-publisher totals agree.

## Evidence and reproduction

- [Machine summary](cumulative2026/summary.json) records the immutable database fingerprint, exact aggregate counts, per-feed results, and compressed artifact digest.
- [Every-team comparison](cumulative2026/season_comparison.json.gz) includes all 193 teams, published/imported values, every difference, source headings, response checksums, retrieval timestamps, and all twenty command exit statuses.
- [Official cumulative captures](../../league/source_fixtures/cumulative2026/manifest.json) contain the twenty independent raw publications. No database, credentials, or private fantasy competition records are included.

```powershell
$env:SECRET_KEY = 'local-only-cumulative-audit-2026'
$env:DEBUG = 'True'
$env:FANTASY_SOURCE_OFFLINE = '1'
$taskCumulativeDb = (Resolve-Path .local/final-season-proof.sqlite3).Path
$env:FANTASY_DATABASE_PATH = ([uri]$taskCumulativeDb).AbsoluteUri + '?mode=ro&immutable=1'
uv run python manage.py restore_source_cache --manifest league/source_fixtures/cumulative2026/manifest.json --cache-dir .local/cumulative-cache
uv run python manage.py backtest_season --season 2026 --sport baseball --conference all --capture-dir .local/cumulative-cache --report .local/cumulative-baseball.json
uv run python manage.py backtest_season --season 2026 --sport softball --conference all --capture-dir .local/cumulative-cache --report .local/cumulative-softball.json
uv run python manage.py audit_cross_side_stats --season 2026 --sport all --conference all --report .local/cross-side-review.json
uv run python manage.py test league.test_cumulative_audit league.test_cumulative_discrepancies --settings=fantasy_baseball.test_settings
uv run python manage.py test league.test_cross_side_audit --settings=fantasy_baseball.test_settings
```

- Use an immutable copy of the intended import database. The response fixtures reproduce the independent published values; an empty or different database will produce different import differences.
- Ten cumulative source/discrepancy tests passed locally. Every one of the twenty backtest commands returned 1 because team differences remain; all twenty sources parsed and resolved their expected annual membership sets.

## Remaining limits

- This compares team cumulative raw statistics, not a claim that all 2026 player totals or physical fixtures are complete.
- Calendar, box-format, identity, missing-capture, wrong-opponent/date, and persistence-proof failures still exclude games or selected program sides. A physical game stored for one conference can omit the other program's player logs.
- A conference context, stored physical game, imported program game, and player appearance are different counting units. The [full parser audit](FULL_SEASON_AUDIT.md), [actual import proof](FULL_SEASON_IMPORT.md), and this cumulative comparison measure separate stages.
- Conflicting official publications remain unresolved unless exact source evidence establishes a correction. No guessed totals or manual player-name merges are used to force agreement.
