# Actual 2026 season imports

The local proof processed every final context in all ten configured conferences,
for baseball and softball. The captured source audit contains **5,675 contexts**.
Four evidence-reviewed duplicate events leave **5,671 canonical contexts**:
**4,824 accepted and 847 rejected**. Accepted contexts can share one physical game.

The corrected isolated database contains **4,609 games, 90,199 batting rows,
17,747 pitching rows, 5,859 players and 193 annual memberships**. Forty-nine
players have unverified positions and remain unavailable for fantasy drafting.
These counts describe validated imports and reviewed corrections; they do not
establish complete season totals or agreement between every publisher.

- [Canonical outcome manifest](full_season_import2026.json.gz): all 5,671 contexts,
  current calendar metadata, outcomes, errors, source URLs and capture hashes.
- [Readable summary](full_season_import2026_summary.json): counts, conference
  results, failure categories and exact reviewed calendar changes.
- [Original import baseline](full_season_import_baseline2026.json.gz): the
  immutable 5,675-context ledger before the four reviewed aliases and subsequent
  exact corrections. Historical attempted events remain preserved.
- [Independent cumulative comparison](CUMULATIVE_SEASON_AUDIT.md): all twenty
  publications and 193 programs, including unresolved differences.

The full imports used actual database writes against isolated SQLite copies.
Cached public responses supplied the games; no PythonAnywhere connection,
deployment or hosted CI run was involved. The current canonical metadata was
replayed across all twenty calendars. That replay and the targeted corrections
are **not a new full 5,671-box parser audit**.

## Canonical context outcomes

| Conference | Sport | Contexts | Accepted | Rejected |
| --- | --- | ---: | ---: | ---: |
| cciw | baseball | 273 | 233 | 40 |
| centennial | baseball | 307 | 291 | 16 |
| empire8 | baseball | 239 | 196 | 43 |
| liberty | baseball | 295 | 279 | 16 |
| littleeast | baseball | 273 | 238 | 35 |
| nescac | baseball | 271 | 245 | 26 |
| newmac | baseball | 267 | 212 | 55 |
| njac | baseball | 314 | 221 | 93 |
| odac | baseball | 338 | 299 | 39 |
| wiac | baseball | 219 | 189 | 30 |
| cciw | softball | 284 | 232 | 52 |
| centennial | softball | 279 | 265 | 14 |
| empire8 | softball | 310 | 291 | 19 |
| liberty | softball | 237 | 207 | 30 |
| littleeast | softball | 267 | 224 | 43 |
| nescac | softball | 293 | 270 | 23 |
| newmac | softball | 305 | 241 | 64 |
| njac | softball | 305 | 231 | 74 |
| odac | softball | 330 | 268 | 62 |
| wiac | softball | 265 | 192 | 73 |

An accepted context passed its import or reviewed correction checks. It does not
mean its entire program's season reconciles. A rejected context may describe an
existing physical game whose other program side was imported separately.
Opponents outside the configured player universe remain explicit omissions.

## Evidence-backed corrections

| Source context | Reviewed action |
| --- | --- |
| Little East baseball 62275 | Alias to 61092; remove duplicate game 997, preserve 996. |
| NEWMAC baseball 76719 | Alias to 74708; remove duplicate 1491, preserve 1492. |
| Little East softball 62320 | Alias to 61998; remove duplicate 3154, preserve 3153. |
| Little East softball 62325 | Alias to 62287; remove duplicate 3348, preserve 3347. |
| Little East baseball 61093 | Correct game 1000 from ordinal 3 to 2. |
| NEWMAC softball 75020 | Preserve game 3764; validate native Emerson box 4296 and the actual second-game 3-2 result. |

[Reviewed native evidence](../../league/source_fixtures/fixture_identity_reviews2026/README.md)
contains the exact source URLs, hashes, schedule facts and independent game
checks. Reconciliation archives original raw rows and references in six audit
records. The native Emerson replacement adds three validated player rows while
preserving its game ID. Identical statistics alone never authorize deletion.

Three Centenary softball contexts passed exact rechecks and added forty raw
batting/pitching lines to the repair candidate. The matching baseball recheck
was unchanged. Rhode Island labels were separately checked against Providence's
official athletics host; Charlotte remained a different institution. Carroll
88022 demonstrates a remaining boundary: its school box passes strict identity
preparation, but persistence still rejects insufficient shared-fixture proof.
No force import was used to bypass that rejection.

| Immutable input | Games | Batting rows | Pitching rows | SHA-256 |
| --- | ---: | ---: | ---: | --- |
| Original import baseline | 4,610 | 90,239 | 17,756 | `7941975b9deab5d4bd88d6e95315709a8d2237718b58c9b93085a7b8208eff4b` |
| Reviewed statistical proof | 4,609 | 90,199 | 17,747 | `db054bd31c735e79ef8c218a9cf945a935cc6b1d07183d115402e3d57d38cb7e` |

Schedule snapshots have their own lifecycle. Reviewed duplicate events become
`REMOVED` under exact stored-fact and incoming-source guards, retaining their
schedule IDs and proof metadata. Unrelated quarantines still block unproven
ordinary retirements. Keene's ordinal and Emerson's native source/result update
through the same reviewed calendar facts. A schedule refresh does not change raw
game/statistic rows or fantasy competition records.

## Checks and remaining gaps

The corrected statistical proof passes the structural catalog audit, SQLite
integrity and foreign-key checks. The identical-payload diagnostic no longer
finds the five reviewed groups. Those checks do not establish season agreement.

The independent cumulative comparison covers all 193 programs: **8 match every
published field; 185 differ**. Across 4,053 comparisons, **3,471 fields differ**:
3,424 imported values are below the publication and 47 are above it, in 17
program scopes. Missing games, blocked identities and inconsistent publications
remain visible. No values were adjusted merely to match a season total.

The [cross-side diagnostic](cumulative2026/cross_side_summary.json) checks 3,876
opposing program pairs across runs, hits, walks, strikeouts and home runs.
Runs, walks, strikeouts and home runs agree. Five hit comparisons disagree in
four games. Disjoint program-side imports can originate from different
publishers while the game retains its first identity URL. That URL does not
prove the provenance of every later player row. These source disagreements
remain nonfatal review findings; no publisher is chosen by guesswork.

| Remaining rejection category | Contexts | Interpretation |
| --- | ---: | --- |
| Unresolved player identity | 413 | Includes 74 contexts with unavailable NJCU roster identities; other names need exact official evidence. |
| Fixture/publisher identity proof | 220 | Prepared data cannot safely be combined with the existing fixture; conflicting overlap also remains blocked. |
| Missing primary capture | 78 | Offline replay has no verified primary response for the requested URL. |
| Contradictory date or score | 71 | For example, a March 14 book linked from a March 15 event; no date rewriting. |
| Unrecognized team label | 43 | Includes known wrong-opponent Hobart links; these are not 43 safe alias additions. |
| Name or play-by-play attribution | 10 | Includes blank names, incomplete Winchester names and shortened pitching-change names requiring evidence. |
| Other source validation | 7 | Includes disagreement between batting home-run notes and play-by-play attribution. |
| Missing primary box link | 4 | No box link is supplied and no validated alternative succeeds. |
| School identity conflict | 1 | Wheaton (Mass.) is paired with Wesleyan's athletics host. |

The nine malformed raw calendar records remain separate quarantines. Failure
categories describe observed rejection reasons, not proven parser bugs. Verify
source identities before adding aliases or weakening name matching. The most
useful adapter follow-up is the ten name/play-by-play cases; no broad safe
correction is established by their error messages alone.

## Repeat the checks locally

Use an isolated, populated catalog and the matching captured sources. Keep all
reports and snapshots under ignored `.local/`; database files and private audit
archives are not checked into Git. Follow the catalog maintenance skill for
backups, future-season discovery, roster imports and reviewed corrections.

```powershell
$env:FANTASY_DATABASE_PATH = '.local/source-proof.sqlite3'
$env:FANTASY_SOURCE_OFFLINE = 'True'
uv run python manage.py audit_catalog --season 2026 --sport all --report .local/catalog-audit.json
uv run python manage.py audit_stat_signatures --season 2026 --sport all --report .local/stat-review.json
uv run python manage.py audit_cross_side_stats --season 2026 --sport all --report .local/cross-side-review.json
uv run python manage.py backtest_season --season 2026 --sport baseball --conference all --capture-dir .local/source-cache --report .local/baseball-cumulative.json
uv run python manage.py backtest_season --season 2026 --sport softball --conference all --capture-dir .local/source-cache --report .local/softball-cumulative.json
```

`audit_catalog` checks structural errors. The two stored-stat review commands
report evidence needing review without automatic corrections. Nonzero cumulative
comparisons remain expected while the documented source gaps persist.
