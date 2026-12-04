# Full-season source audit

- This is the fixed read-only measurement of all 5,675 captured final event records. [Reviewed fixture identities](../../league/source_fixtures/fixture_identity_reviews2026/README.md) map four duplicate events to 5,671 final contexts. [Actual database application](FULL_SEASON_IMPORT.md) and the [independent cumulative comparison](CUMULATIVE_SEASON_AUDIT.md) record the completed import and its remaining differences separately.
- Observed December 4, 2026: **5,675 discovered final event contexts attempted, 4,737 fully validated, and 938 rejected.** All twenty configured conference/sport feeds completed.
- Calendars contain 6,088 valid scheduled contexts, 5,675 finals, and 5,664 finals with box-score URLs. Nine additional malformed calendar records remain quarantined; one exact duplicate is retained in provenance.
- Counts describe conference event contexts. The same physical game can appear in multiple conferences; these totals are not a deduplicated count of real-world games.
- Two offline processes used the same immutable, read-only SQLite catalog copy: 5,859 players, 193 season memberships, and 49 unresolved positions. Source dates, opponents, calendar scores, published totals, and selected-conference roster identities were checked before accepting a context.
- The catalog copy passed SQLite integrity checks and retained its SHA-256 after both processes finished. No catalog, schedule, game, or player-log rows were written by this audit.

## Measured checks

| Check | Contexts |
| --- | ---: |
| Attempted | 5,675 |
| Adapter returned a parsed payload | 5,086 |
| Calendar scores validated | 5,079 |
| Independent published totals validated | 5,079 |
| Complete roster identity preparation accepted | 4,737 |
| Rejected | 938 |
| Primary capture checksum and identity verified | 5,585 |
| Official recovery candidates selected | 379 |
| Recovered contexts fully accepted | 21 |

- Accepted contexts prepared 104,731 hitting/pitching player-log rows. Opponents outside the selected conference memberships remain explicit omitted player lines.
- Parsed payloads can still fail later score or identity checks. Selecting a recovery candidate does not establish that its date, opponents, scores, totals, and players pass validation.
- The calendars reference 5,660 distinct primary URLs. 5,581 distinct primary response captures were verified. Missing captures remain failures under offline mode.
- Both command processes exited 1 because reported game failures and calendar quarantines remain. Every discovered final context has an outcome; no feed failed and no unexpected exception class occurred.

## Per-feed results

| Conference | Sport | Scheduled | Finals | Final URLs | Parsed | Independent totals | Accepted | Rejected |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| cciw | baseball | 278 | 273 | 272 | 261 | 260 | 231 | 42 |
| centennial | baseball | 339 | 307 | 307 | 298 | 298 | 291 | 16 |
| empire8 | baseball | 273 | 239 | 236 | 216 | 216 | 184 | 55 |
| liberty | baseball | 344 | 295 | 294 | 290 | 290 | 290 | 5 |
| littleeast | baseball | 306 | 274 | 274 | 229 | 229 | 202 | 72 |
| nescac | baseball | 288 | 271 | 271 | 266 | 266 | 265 | 6 |
| newmac | baseball | 295 | 268 | 268 | 210 | 210 | 207 | 61 |
| njac | baseball | 315 | 314 | 314 | 265 | 265 | 249 | 65 |
| odac | baseball | 371 | 338 | 338 | 327 | 327 | 299 | 39 |
| wiac | baseball | 219 | 219 | 218 | 138 | 138 | 126 | 93 |
| cciw | softball | 290 | 284 | 279 | 279 | 278 | 230 | 54 |
| centennial | softball | 309 | 279 | 279 | 269 | 268 | 265 | 14 |
| empire8 | softball | 332 | 310 | 310 | 291 | 291 | 287 | 23 |
| liberty | softball | 268 | 237 | 237 | 228 | 225 | 222 | 15 |
| littleeast | softball | 313 | 269 | 269 | 218 | 218 | 182 | 87 |
| nescac | softball | 307 | 293 | 293 | 288 | 288 | 283 | 10 |
| newmac | softball | 333 | 305 | 305 | 251 | 251 | 251 | 54 |
| njac | softball | 305 | 305 | 305 | 258 | 258 | 243 | 62 |
| odac | softball | 338 | 330 | 330 | 319 | 319 | 269 | 61 |
| wiac | softball | 265 | 265 | 265 | 185 | 184 | 161 | 104 |

## Rejections

| Category | Contexts |
| --- | ---: |
| Box-score format or school table identity | 445 |
| Unmatched roster identity | 342 |
| Missing captured response | 87 |
| Source date mismatch | 53 |
| Calendar scores or source totals | 7 |
| Missing box-score URL | 3 |
| Conflicting school identity | 1 |

- A failed recovery is categorized by its original failure phase when available. The full outcome retains both the original and recovery errors.
- Exact school-display gaps are candidates for scoped source-host fixes. A correct school label alone does not resolve unavailable players, wrong opponents, or contradictory statistics.

| Recurring source error | Contexts | Captured example |
| --- | ---: | --- |
| Unmatched player identities | 342 | [centennial:baseball:92657](https://centennial.org/boxscore.aspx?id=7ltyipP022aUJKmSgYVs3wXi7up73ghniwD5ElWyd07J7BNseBaMQePf0fY%2F3yUPdNqbBHSpIiN7rWLJI3mRJOBXlddaD5Lizap0WtAJCC%2FCRvl93zU4mtxN%2F9fRFjFdMQzrS7lM1oQ%2B1VEDJv5uOXm8YYbGgO0J0LZ4px3AbMA%3D&path=baseball) |
| Cannot identify stat table team 'Mass.-Boston'; configure an exact school alias. | 91 | [empire8:baseball:76611](https://empire8.com/boxscore.aspx?id=7ltyipP022aUJKmSgYVs3wXi7up73ghniwD5ElWyd07J7BNseBaMQePf0fY%2F3yUPxSVPlhcF7lBb2QyBsuA8UCG6z%2F%2F6bYdBDHiCZJwvNgzwkwMVMYn9E9yDcvMtLBt5RCiK1%2Fq6uA%2FpU2sbboUwrq8rWUdh%2FNnyO7T3EdnCWip5n58bIM%2BKJvOPPSejTYWZ13WRCK2f%2Bq0mbX3DYcWrcw%3D%3D&path=baseball) |
| Cannot identify stat table team 'New Jersey City'; configure an exact school alias. | 74 | [njac:baseball:109181](https://njacsports.com/boxscore.aspx?id=7ltyipP022aUJKmSgYVs3wXi7up73ghniwD5ElWyd07J7BNseBaMQePf0fY%2F3yUPS6ldMUDiRA1l7aYcR%2FZ%2FutmztwmNnhixYm5WbGJFIDEcBnpvY4CtQlPAQRSAmJk3dlG3F%2BZsILRa6X7BkoJh2WI%2FNGCRpbrKTs%2FLw14KNp4%3D&path=baseball) |
| Cannot identify stat table team 'Wis.-Eau Claire'; configure an exact school alias. | 68 | [wiac:baseball:69802](https://wiacsports.com/boxscore.aspx?id=7Gx48kkB20iPlOppZhxXH%2FiBXm2FBHCj5DDmRj61ewHTZVxKGikU5o0Sm3n9EPBRtnB0z93q2m6bQtBaK6MmBoOx5lNbsgMSVaDJSBOOjC4zMjzrp%2FkkPwtckVdX1kZr%2F1vfUG%2BaFwNj%2FgPHb5zfrZ7cYH7rRDIwe4YZADHYJ0vJ2%2F85T3aqHZtZ%2FFbsD%2BlW&path=baseball) |
| Cannot identify stat table team 'Wis.-La Crosse'; configure an exact school alias. | 61 | [wiac:baseball:69876](https://wiacsports.com/boxscore.aspx?id=7ltyipP022aUJKmSgYVs3wXi7up73ghniwD5ElWyd07J7BNseBaMQePf0fY%2F3yUPt8RAIf9u%2FBV0QRDmcZZCYsNhcYYMcqK7T5dBOJsGty64gCgBhym%2BufLGwM2qmOm%2F%2FI%2Bc3JT4AgN9dqXdxkRP84LmvLvpKVhDR4DUgBvxIUK3E7wjHcyNrnlNQccvdmOX&path=baseball) |
| Box score date mismatch | 33 | [centennial:baseball:92773](https://centennial.org/boxscore.aspx?id=7ltyipP022aUJKmSgYVs3wXi7up73ghniwD5ElWyd07J7BNseBaMQePf0fY%2F3yUPeTp5wNKcYHrtF2Yu9NP5c69Q63UbFgtEOJvUvZcecISCfv9k8iPOx2MgdUD1mNDHkGFdKJyHF4AdUcLhPBTz8grr5tRw5uvvpmC79Vt0n28QdCFzWsJtilgGKY4aRWDobOgW5SNx4Q8Ix%2Be3%2BMikGw%3D%3D&path=baseball) |
| Box score title and labeled game dates disagree: [datetime.date(#, #, #), datetime.date(#, #, #)]. | 20 | [cciw:baseball:88419](https://cciw.org/boxscore.aspx?id=7ltyipP022aUJKmSgYVs3wXi7up73ghniwD5ElWyd07J7BNseBaMQePf0fY%2F3yUP30upluVas7iKo4WLKRMErY9zvqVpD3PebU4rTDcBbLixYP3yu90OcO7eoJfJaEZ35zIcpjW3kBMHMCx2eGNR5aJGb7ScRyL%2F5QXR29sl864%3D&path=baseball) |
| Cannot identify stat table team 'Western New Eng.'; configure an exact school alias. | 16 | [empire8:baseball:77123](https://empire8.com/boxscore.aspx?id=JcLFfL9RUu0H5ystoOMbjRno%2BQgeMfo1xYQ7lQotz5N24bmkWY1MbtDT2SxcHRfUGKKd5koR%2FunRgv9CNtMhq5yu2M708BMny3NLWDiG9g9fOO4rjIE6%2FVrhX4Vr2MTXv%2F%2BdU9XeSFekLBZAuwcZow%3D%3D&path=baseball) |

- Mass.-Boston, Wis.-Eau Claire, Wis.-La Crosse, Western New Eng., and similar labels require exact school identity review. The two known Hobart links to other opponents remain source conflicts; an alias must not make those games pass.
- New Jersey City table labels also fail in this snapshot. Its two unavailable roster sources remain separate barriers after any verified label fix.
- Contradictory title/labeled dates, wrong calendar dates, wrong opponents, and unequal published totals remain rejected. No missing statistic was replaced with zero.

## Calendar quarantines

| Conference | Sport | Event | Date | Failure |
| --- | --- | --- | --- | --- |
| cciw | softball | 88185 | 2026-03-25T13:00:00 | Final calendar event 88185 is missing its final scores. |
| cciw | softball | 88186 | 2026-03-25T15:00:00 | Final calendar event 88186 is missing its final scores. |
| littleeast | softball | 61615 | 2026-03-14T14:30:00 | Finished calendar event 61615 is missing its away participant identity. |
| newmac | softball | 75111 | 2026-03-16T10:00:00 | Finished calendar event 75111 is missing its home participant identity. |
| odac | softball | 161303 | 2026-03-02T14:00:00 | Finished calendar event 161303 is missing its home participant identity. |
| odac | softball | 161304 | 2026-03-02T16:00:00 | Finished calendar event 161304 is missing its home participant identity. |
| odac | softball | 161323 | 2026-03-06T13:30:00 | Finished calendar event 161323 is missing its home participant identity. |
| odac | softball | 164339 | 2026-05-28T11:00:00 | Finished calendar event 164339 is missing its away participant identity. |
| odac | softball | 164344 | 2026-05-29T13:30:00 | Finished calendar event 164344 is missing its away participant identity. |

## Public evidence and reproduction

- [Machine summary](full_season2026/summary.json) records code/catalog fingerprints, exact counts, and the compressed manifest digest.
- [Every-outcome manifest](full_season2026/game_source_audit.json.gz) contains all 5,675 outcomes, game contexts, original and recovery errors, published totals, and captured URL/SHA-256/retrieval provenance. It also retains all twenty discovery records and their quarantines. Absolute local paths are removed.
- Raw official responses, append-only ledgers, and the immutable catalog copy remain in ignored local storage. The public artifact contains source evidence and outcomes, not a database or a copy of every response body.

```powershell
$env:SECRET_KEY = 'local-only-source-audit-2026'
$env:DEBUG = 'True'
$env:FANTASY_SOURCE_OFFLINE = '1'
$taskAuditDb = (Resolve-Path .local/final-catalog.sqlite3).Path
$env:FANTASY_DATABASE_PATH = ([uri]$taskAuditDb).AbsoluteUri + '?mode=ro&immutable=1'
uv run python manage.py audit_game_sources --season 2026 --sport all --conference centennial --conference cciw --conference empire8 --conference liberty --conference littleeast --capture-dir .local/full-2026-final-captures --report .local/final-cohort-a.json
uv run python manage.py audit_game_sources --season 2026 --sport all --conference nescac --conference newmac --conference njac --conference odac --conference wiac --capture-dir .local/full-2026-final-captures --report .local/final-cohort-b.json
```

- The two cohorts may run concurrently against a frozen catalog and completed cache in offline mode. For live capture, keep at most two workers on disjoint conference hosts.
- Each command flushes an append-only JSONL ledger. Repeating it resumes contexts whose source-code/catalog fingerprint, game context, primary/recovery captures, and school schedule authorization hashes still match. Changed code or identities require fresh checks.
- `--retry-errors` rechecks failures; `--restart` rechecks all contexts; `--no-recovery` disables alternate official-school recovery. Missing offline captures remain explicit errors.

## Remaining limits

- This audit proves read-only source parsing and complete identity preparation for accepted contexts. It does not prove that those contexts were stored successfully or that imported season aggregates match independent cumulative publications.
- Actual database application and independent cumulative backtests are separate measurements. A successful parser outcome does not resolve the 938 rejected contexts, nine malformed calendar records, or unpublished source material.
- Published-total checks cover columns actually present in each source table. They do not independently establish every statistic derived from notes or play-by-play.
- The scope is the configured ten conferences and 2026 calendar year. It does not establish national Division III coverage or complete school-schedule coverage beyond those feeds.
