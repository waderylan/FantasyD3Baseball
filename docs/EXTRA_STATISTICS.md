# Optional game statistics

- Game imports retain published sacrifice flies/bunts, strikeouts looking, double-play groundouts, putouts, assists, errors and explicit plate appearances. Pitching imports retain batters faced, hit batters, intentional walks, wild pitches, balks, groundouts, flyouts, pitches and strikes where established by the source.
- These fields are nullable. Existing historical rows remain unknown until their official sources are replayed. Missing columns or absent optional notes never establish zero. Plate appearances are never inferred from incomplete batting components.
- Sidearm composite game tables are matched against the validated basic player lines. Their identities, shared counts and published optional totals must agree before new fields are accepted. Native Presto supports its scoped sacrifice and pitching notes, including pitches-strikes.
- Pitch tracking can be partial even when a numeric value is present. Placeholder or implausibly incomplete counts remain unknown. `extra_stat_warnings` in source reports retain the published values and reasons. Unknown optional data does not invalidate otherwise verified basic statistics; malformed published numbers and conflicting identities still fail the game.
- Use the normal `scrape_stats` command with the required sport, conferences and date window to refresh source-backed values. Capture and review the report. A verified source without an optional field preserves an existing known value. Trusted JSON exports retain nulls and ingestion validates the complete request before any writes.
- Optional fields do not change fantasy scoring weights or the shape required for existing league-local stat disputes. Shared raw facts remain separate from private corrections.

## Validation scope

- Offline parser checks cover the existing 2026 Sidearm and native Presto captures, including the bounded game corpus. Atomic JSON regressions verify optional-field round trips, unknowns, historical compatibility, and rollback after a malformed later game.
- Captured source agreement does not establish complete conference, season or pitch-tracking coverage. Preserve the existing cumulative and opposing-side audits when refreshing actual game logs.
