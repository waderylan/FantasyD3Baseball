# College browsing and 2026 source checks

## Connected pages

- `/players/<id>/` shows the player's school button, roster details, biography, and imported game statistics. Hometown, high-school, and conference buttons open matching player filters in the same season and sport. Game dates open imported box scores.
- `/schools/<id>/?season=YEAR` shows that real program's roster, published schedule, aggregate statistics, and per-player statistics. Player and opponent buttons connect their source pages. Fantasy-team roster destinations remain league specific.
- `/college-games/<id>/` shows the actual imported hitting and pitching rows, grouped by school, with player, school, and publisher buttons. Row totals do not establish a final score when a complete published score is unavailable.
- These pages require sign-in and verified annual source membership. Demo sessions stay in the fictional player pool. Sample programs, mismatched sports/seasons, future imported game rows, and private league corrections do not enter shared statistics.

Navigation, record links, pagination, disclosures, and secondary actions share outlined button controls in both themes. Primary actions use the shared blue fill. The player-catalog draft tagline is removed. Loaded transparent images hide their initials fallback; failed images restore it. RPI retains its official image URL.

## Statistics and schedules

School game counts use distinct games across hitting and pitching coverage. Batting average is total hits divided by at-bats. Pitching innings use integer outs; ERA uses nine innings for baseball and seven for softball. Undefined rates remain empty. School totals include the whole roster; player tables follow the selected roster page.

Published schedules require conference attribution or an explicit source URL. Unattributed records do not establish a published schedule. Imported games without a matching published fixture remain available separately. The schedule keeps published future fixtures, cancellations, postponements, and doubleheader ordinals.

Display duplicates combine only with reviewed fixture-key evidence or an identical canonical box-score URL plus matching sport, date, ordinal, participants, status, and scores. Richer calendar metadata wins; conflicting records and different doubleheader games remain separate. No source rows are deleted by this display rule.

The checked RPI baseball page contains 34 roster players, 49 attributed fixtures, 46 games with imported player statistics, and 12 imported games without a matching displayed fixture. Imported batting totals are 455 hits in 1,553 at-bats; pitching totals contain 1,204 outs. These counts describe imported coverage.

## High-school data

The 2026 check covered both sports across all 11 configured conferences. It retained:

| Field | Records |
| --- | ---: |
| Real players | 6,383 |
| Profiles containing sourced details | 6,332 |
| High school | 5,969 |
| Hometown | 6,327 |
| Height | 5,812 |
| Weight | 2,930 |
| Detailed position | 6,330 |
| Biography | 278 |

High schools require explicit roster or biography labels. Combined columns preserve empty slots and distinguish high school from previous college. No school is inferred from narrative prose. Missing fields preserve verified facts; proven delimiter artifacts require identical URL, checksum, raw-value, and season evidence before correction. Four profiles containing only a `/` placeholder were removed; their player records remain intact.

The source catalog and profile-evidence audits passed with zero errors. All 45 checked preexisting source/fantasy tables match the original backup. Only profile facts changed; player IDs, ownership, source schedules, and game statistics remain unchanged. NJCU baseball and softball still lack imported 2026 roster identities.

Operator evidence remains local under `.local/high-school-2026/`: `verified-preview.json`, sport application reports, cleanup preview/application reports, `audit-profiles.json`, `catalog-audit-after.json`, and the catalog fixture export. The full SQLite backup before the high-school migration is `before.sqlite3`, SHA-256 `6f3fe7991f2f1bd60fa980c6b8fa6cbe5cbf7749aee4a7e8db8156df3dd01dd7`. Application reports exit nonzero for the unavailable NJCU scope while retaining validated programs. Cleanup and audits exit zero.

## Fresh simulator proof

`college-connections-2026-sciac` began with an empty database and discovered SCIAC softball rosters through fresh HTTP before preparing leagues and importing February 9, 2026 schedules and box scores.

| Result | Count |
| --- | ---: |
| Programs | 8 |
| Players | 177 |
| Sourced profiles | 174 |
| High schools | 151 |
| Biographies | 101 |
| Games | 2 |
| Hitting logs | 24 |
| Pitching logs | 3 |
| Fresh HTTP attempts | 185 |
| Cache reads | 0 |

The day completed with no invariant failures. Source and profile audits passed. Roster-completeness and biography warnings remain recorded; partial sources and unknown positions were explicitly enabled for this isolated check. This proves one played date. Full-season statistical agreement remains untested by this run, and current historical pages cannot recreate original publication delays.

The completed snapshot is `.local/simulations/college-connections-2026-sciac/completed-proof.sqlite3`, SHA-256 `b3d61ccadf26a1d0d0904123f3426d4c7839bf898a5df3fa93686ac71e8674d7`. Simulator manager browsing retained its separate session and 177-player catalog while the main account retained 6,383 real players.

## Code and browser verification

- Full suite: 988 tests passed in 517.267 seconds.
- Final parser, storage, roster, statistics, game, and profile integration cohort: 98 tests passed in 5.777 seconds; schedule matching/attribution refinements passed additional focused checks.
- Browser checks covered 58 shared-page states and 18 player/school/game states at 1440px, 390px, and 320px in light and dark themes. No document overflow or JavaScript errors remained. Walker Abdallah's school button opened RPI, and game/player/opponent and high-school filtering paths worked.
- Cached, asynchronous, failed, and replaced identity-image cases retained the correct image or initials. The actual RPI logo hid its fallback text after loading.
- Django checks, migration drift checks, documentation links, and commit formatting passed. Deployment and hosted CI remain deferred.
