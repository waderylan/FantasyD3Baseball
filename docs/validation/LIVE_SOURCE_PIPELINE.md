# Live source pipeline proof

- A fresh marked SQLite instance began with zero programs, players, schedules, games, or stat lines. No root database, completed-season data, restored captures, or synthetic game statistics were used.
- Live roster discovery ran first: the official 2026 SCIAC baseball standings and nine school rosters produced nine annual program memberships, 346 players, 342 photo URLs, and no unknown positions. Ten fresh source retrievals completed before the first calendar request. Game and stat tables remained empty.
- The controller date was then set to February 7, 2026 for this source-only smoke test. Normal `scrape_schedule` and `scrape_stats` commands requested that exact date with refresh enabled. Statistics came from the discovered game box scores.
- The final database contains 12 schedule records, 11 games, 202 batting lines, and 43 pitching lines. Every stored game is on February 7; future schedule/game/stat counts are zero.
- The final statistics retry read all 11 boxes live, imported two games, and skipped nine unchanged games. It completed 13 fresh retrievals with zero source errors. `audit_catalog` found zero errors; identical-payload and opposing-total diagnostics found no review items. SQLite integrity and foreign-key checks passed.

The proof preserved two failures before the successful retry. The first calendar request exposed a Windows path-length failure before any game writes. Capture/report storage now supports extended paths, with a regression using a 64-character run name and metadata paths longer than 260 characters. The next attempt imported nine games but rejected two Centenary captions using `La.` where the official calendar used `Louisiana`. A geographic-qualifier correction, four actual box captures, and New Jersey campus negatives resolved those two games without changing statistics.

Across bootstrap and all preserved attempts, the request journals contain 45 fresh source retrievals. Captures were written as evidence; no retrieval read a capture cache. The [sanitized report](live_source_pipeline2026.json) includes stage order, revisions, outcomes, URLs, wall times, response digests, counts, and the final database SHA-256.

Local evidence remains under `.local/simulations/source-live-sciac/` in the source-pipeline worktree. Each attempt has immutable command output and request journals. The isolated database SHA-256 is `93f414d746bf9c266b50b880c399eef584a8e6b4003c5a0f919f036688fde4c4`.

This verifies one conference, one sport, and one nonempty game date. It does not establish complete SCIAC season coverage or a complete manager simulation. Live historical endpoints expose revised rosters and final results; they cannot reconstruct original publication delays or historical roster changes.
