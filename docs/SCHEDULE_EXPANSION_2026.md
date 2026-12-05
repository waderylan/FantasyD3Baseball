# Schedule discovery and 2026 conference expansion

- Scope: official 2026 baseball and softball schedules, annual memberships, and primary rosters. Source evidence is separate for each sport.
- `discover_schedule_opponents` crawls configured school schedules with at most four HTTP workers, then reads configured conference schedules. It produces a source-by-source report and opponent candidates without changing the catalog. Captures retain URLs, retrieval times, and SHA-256 digests for offline replay.
- Candidate groups distinguish verified annual programs, existing external opponents, unverified candidates, and ambiguous identities. Displayed rankings and doubleheader annotations can be removed for matching; campus and geographic qualifiers remain. A tournament label naming several teams stays ambiguous even when its link points to one known school.

## Verified additions

| Conference | Baseball programs | Baseball players | Softball programs | Softball players | Schedule contexts |
| --- | ---: | ---: | ---: | ---: | ---: |
| Conference of New England | 10 | 423 | 11 | 225 | 675 |
| Northwest Conference | 9 | 374 | 8 | 210 | 483 |
| SUNYAC | 7 | 290 | 10 | 201 | 546 |
| **Total** | **26** | **1,087** | **29** | **636** | **1,704** |

- The complete registry contains 14 conferences and 265 annual programs. All 55 added primary roster sources identify 2026 and the requested sport; each roster supplies stable athlete source IDs. These additions provide 1,723 player profiles. Published optional fields retain their source evidence; missing details remain unpublished.
- CNE's softball list includes the University of New England; its baseball list does not. Johnson & Wales refers to Providence, with Charlotte kept separate. The [2026 baseball standings](https://cnesports.org/standings.aspx?path=baseball&standings=308) and [2026 softball standings](https://cnesports.org/standings.aspx?path=softball&standings=309) independently establish membership. Six existing Babson, Salve Regina, and WPI schedules provide 25 CNE opponent games corroborated against the conference calendar. The [CNE capture manifest](../league/source_fixtures/cne2026/manifest.json) includes complete rosters, both calendars, seed school schedules, and four validated box scores.
- Northwest has nine baseball and eight softball programs; Whitman is baseball-only. CMS schedules lead to Northwest opponents. All 17 school schedules and requested-season rosters are captured. [Northwest evidence](NORTHWEST_2026.md) records the 584 players, 582 portrait URLs, reviewed school redirects, and one biography-backed position correction.
- SUNYAC has seven baseball and ten softball programs. Its current conference softball standings page includes future entrants and is rejected. The [official April 2026 Cortland program](https://s3.us-east-2.amazonaws.com/sidearm.nextgen.sites/cortlandreddragons.com/documents/2026/4/16/2026_program_vs._Morrisville_4-18.pdf) lists all ten programs; Cortland's conference-marked [2026 softball schedule](https://www.cortlandreddragons.com/sports/softball/schedule/2026) independently identifies all nine opponents. The [SUNYAC capture manifest](../league/source_fixtures/sunyac2026/manifest.json) includes those sources, both conference calendars, all 17 rosters, and the rejected standings response.

## Crawled source coverage

- The initial full discovery scope contains 210 annual programs. Fresh requests and checked source replay produce 208 readable school schedules. NJCU baseball and softball remain unavailable because their school host redirects to Kean; the source host check rejects that substitution.
- Twelve abbreviated school identities needed verified full-name aliases: TCNJ and five Wisconsin programs, in both sports. [Captured schedule-name regressions](../league/source_fixtures/school_schedule_names2026/manifest.json) preserve all twelve sources and 534 opponent rows.
- The twenty-two existing conference feeds produce sixteen complete source reports and six partial reports retaining existing source quarantines. Candidate groups are discovery leads; their counts do not establish additional D3 schools or conference memberships.
- School schedule discovery supports Sidearm schedules, Presto tables, and Presto event cards. Conference ingestion preserves native fixture IDs, both doubleheader games, source dates, scores, and statuses. Calendar validation checks conflicting native IDs across the complete publication before selecting a daily date window.

## Import checks and limits

- Local imports use the verified SQLite backup with SHA-256 `bcd8920f5c8c9599244e3f2c0a743289b808f300c189a8238a42007f7443f696`, previewed identity reconciliation, complete roster previews, profile imports, schedule previews/imports, and catalog/profile audits.
- Only unreferenced external duplicate placeholders may be removed. Referenced program IDs and all historical game/ownership/lineup references are retained. Conflicting campuses, sport histories, and multiple referenced candidates stop onboarding.
- Each applied conference is checked against hashes of private fantasy tables and existing game statistics. Existing player, profile, and schedule rows are also compared before commit. A failed check rolls back that conference's import.
- Schedule counts describe publisher contexts, including nonfinal games. Roster and calendar verification does not establish a complete imported statistics season. Northwest's conference calendar omits a box-score link for the March 1 Willamette–Trinity (Texas) softball game; that gap remains explicit.

## Repeatable commands

```text
uv run python manage.py discover_schedule_opponents --season 2026 --sport all --workers 4 --capture-dir .local/catalog-run/schedules --report .local/catalog-run/opponents.json
uv run python manage.py discover_schedule_opponents --season 2026 --sport all --workers 4 --offline --capture-dir .local/catalog-run/schedules --report .local/catalog-run/opponents-replay.json
uv run python manage.py backup_catalog --output .local/catalog-run/before-expansion.sqlite3
uv run python manage.py reconcile_program_catalog --season 2026 --sport all --conference cne --conference northwest --conference sunyac --report .local/catalog-run/program-preview.json
uv run python manage.py setup_catalog --season 2026 --sport all --conference cne --conference northwest --conference sunyac
```

- Review each identity plan and source preview before applying through the normal catalog-maintenance commands. `reconcile_program_catalog --apply --actor USERNAME` records the meta commissioner's audited cleanup. `discover_catalog`, `sync_player_profiles`, and `scrape_schedule` retain their preview/apply reports. [Operator command reference](../skills/catalog-maintenance/references/commands.md) gives their arguments.
- Restore the committed Northwest or SUNYAC manifests with `restore_source_cache --manifest PATH --cache-dir DIRECTORY`. The restored captures retain their original retrieval dates and can run with `FANTASY_SOURCE_OFFLINE=1`.
