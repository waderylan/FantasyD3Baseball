# Operator commands

- Run commands from the repository root with the existing environment configured as described in `README.md`. These examples use the bundled verified 2026 Liberty baseball sources. Repeat a `--conference` flag for each selected conference. Use `--sport softball` for a separate softball run.
- In PowerShell, create a private run directory and keep one report per preview, apply, or audit:

```powershell
New-Item -ItemType Directory -Force .local/catalog-run/captures
uv run python manage.py backup_catalog --output .local/catalog-run/before-import.sqlite3
uv run python manage.py backtest_sources --report .local/catalog-run/source-replay.json
```

- Discover national candidates without creating memberships:

```powershell
uv run python manage.py discover_programs --sport baseball --output .local/catalog-run/discovery-baseball.json --capture-dir .local/catalog-run/captures
```

- Discover additional opponents through existing annual programs. Reports retain unsupported or unavailable school schedules and quarantined conference records. Candidates require official division/membership/roster checks before catalog setup:

```powershell
uv run python manage.py discover_schedule_opponents --season 2026 --sport all --workers 4 --capture-dir .local/catalog-run/schedules --report .local/catalog-run/opponents.json
uv run python manage.py discover_schedule_opponents --season 2026 --sport all --workers 4 --offline --capture-dir .local/catalog-run/schedules --report .local/catalog-run/opponents-replay.json
```

- For a published future season, discover official conference membership and validate each roster source before applying. The following 2027 example must fail without writes when official 2027 sources are still unpublished. Read the preview report's member statuses, roster URLs, player/photo counts, failures, and `removed_team_ids` before applying:

```powershell
uv run python manage.py setup_catalog --season 2027 --sport baseball --conference liberty --sources-only
uv run python manage.py discover_catalog --season 2027 --sport baseball --conference liberty --capture-dir .local/catalog-run/captures --output .local/catalog-run/membership-2027-preview.json
uv run python manage.py discover_catalog --season 2027 --sport baseball --conference liberty --capture-dir .local/catalog-run/captures --output .local/catalog-run/membership-2027-applied.json --apply
```

- Discovery fetches current official sources by default. `--use-cache` reuses captured responses for reproducible investigation. If a verified membership change removes a program, inspect the official requested-season evidence before adding `--allow-removals` to the apply command. Keep prior season memberships intact. After a successful new season setup, use that year consistently in the roster, schedule, game, and cumulative audit commands below.

- When onboarding a conference, setup adopts a unique exact verified external-opponent identity while preserving its primary key and references. If verified name variants identify multiple rows, use [program onboarding](../../../docs/validation/PROGRAM_ONBOARDING.md) to preview and audit cleanup of unreferenced external duplicates. Multiple referenced variants require separate source/reference reconciliation; no setup command guesses which historical program to discard.

- Install the bundled verified membership registry, preview rosters, inspect `rosters-preview.json`, and apply the validated roster scope:

```powershell
uv run python manage.py setup_catalog --season 2026 --sport baseball --conference liberty
uv run python manage.py sync_rosters --season 2026 --sport baseball --conference liberty --dry-run --capture-dir .local/catalog-run/captures --report .local/catalog-run/rosters-preview.json
uv run python manage.py sync_rosters --season 2026 --sport baseball --conference liberty --capture-dir .local/catalog-run/captures --report .local/catalog-run/rosters-applied.json
```

- Preview schedules and complete game logs. These dates request the full 2026 season; use the actual requested window for routine updates:

```powershell
uv run python manage.py scrape_schedule --season 2026 --sport baseball --conference liberty --start-date 2026-01-01 --end-date 2026-12-31 --dry-run --capture-dir .local/catalog-run/captures --report .local/catalog-run/schedule-preview.json
uv run python manage.py scrape_stats --season 2026 --sport baseball --conference liberty --start-date 2026-01-01 --end-date 2026-12-31 --dry-run --capture-dir .local/catalog-run/captures --report .local/catalog-run/stats-preview.json
```

- Inspect both previews before applying. The commands reuse verified captures unless `--refresh` is supplied; inspect the applied reports too. Each validated source or complete game can be committed separately, so a nonzero exit does not imply the whole run rolled back:

```powershell
uv run python manage.py scrape_schedule --season 2026 --sport baseball --conference liberty --start-date 2026-01-01 --end-date 2026-12-31 --capture-dir .local/catalog-run/captures --report .local/catalog-run/schedule-applied.json
uv run python manage.py scrape_stats --season 2026 --sport baseball --conference liberty --start-date 2026-01-01 --end-date 2026-12-31 --capture-dir .local/catalog-run/captures --report .local/catalog-run/stats-applied.json
uv run python manage.py backtest_season --season 2026 --sport baseball --conference liberty --capture-dir .local/catalog-run/captures --report .local/catalog-run/season-audit.json
```

- `scrape_stats --force` replaces existing logs after validation; use it only for the requested source correction scope. `--url` selects a box score already discovered in the selected calendar window. `--limit` is useful for a smoke check and does not prove full coverage. Full season cumulative audits require the full season to be imported; a date-window update alone cannot satisfy that audit on an empty database.
- Statistics imports share the annual player pool of all explicitly selected conferences. A single-conference run keeps that conference's scope by default. Add `--include-known-opponents` to include opponent rows from every verified non-sample annual program in the selected sport and season, even when only one feed is selected. This option does not discover programs or create annual memberships; inspect `player_scope` and `omitted_teams` in the report.

- Program coaching-staff slots are created automatically during verified catalog setup and discovery. To fill missing slots in an existing verified scope, rerun the idempotent local command. It preserves named historical coaches and performs no HTTP requests:

```powershell
uv run python manage.py sync_program_coaches --season 2026 --sport all --conference all
```

- To stage primary rosters and played-athlete metadata together before applying, add the discovery opt-in. This example explicitly permits unlisted positions; omit that flag when every position must be verified. Inspect `played_identity_discovery` and `completeness_limitations`; unsupported publishers and anonymous statistics rows do not prove full supplemental coverage:

```powershell
uv run python manage.py discover_catalog --season 2026 --sport softball --conference sciac --include-played-identities --allow-unknown-positions --capture-dir .local/catalog-run/captures --output .local/catalog-run/complete-rosters-preview.json
uv run python manage.py discover_catalog --season 2026 --sport softball --conference sciac --include-played-identities --allow-unknown-positions --capture-dir .local/catalog-run/captures --output .local/catalog-run/complete-rosters-applied.json --apply
```

- For an already imported primary roster, preview supplements, inspect source IDs and biography-season mappings, then apply. Unresolved rows remain explicit; unknown positions stay ineligible for drafting:

```powershell
uv run python manage.py sync_roster_supplements --season 2026 --sport all --conference all --capture-dir .local/catalog-run/captures --allow-unknown-positions --dry-run --report .local/catalog-run/supplements-preview.json
uv run python manage.py sync_roster_supplements --season 2026 --sport all --conference all --capture-dir .local/catalog-run/captures --allow-unknown-positions --report .local/catalog-run/supplements-applied.json
```

- Run complete captured-source and schedule comparisons in an isolated catalog. For an offline replay set `FANTASY_SOURCE_OFFLINE=True`; missing captures remain failures:

```powershell
uv run python manage.py audit_game_sources --season 2026 --sport all --conference all --capture-dir .local/catalog-run/captures --report .local/catalog-run/full-game-audit.json
uv run python manage.py audit_schedules --season 2026 --sport all --conference all --capture-dir .local/catalog-run/captures --report .local/catalog-run/schedule-audit.json
```

- Recheck a corrected parser against the failed events from a previous matching scope. The full calendar still establishes event identity and removals; the retry report records its input checksum:

```powershell
uv run python manage.py scrape_stats --season 2026 --sport baseball --conference liberty --start-date 2026-01-01 --end-date 2026-12-31 --capture-dir .local/catalog-run/captures --retry-report .local/catalog-run/stats-applied.json --report .local/catalog-run/stats-retry.json
```
- Run authorization and backup regressions after editing operator code, and source regressions after adapter changes:

```powershell
uv run python manage.py test league.test_catalog_permissions league.test_catalog_backup league.test_sources --settings=fantasy_baseball.test_settings
```

- Do not run remote send/export flags as part of this local workflow. Read each command's `--help` when working on a newer checkout to confirm its current arguments.

- Repair the reviewed legacy 2026 Liberty baseball identities before retrying a roster import blocked by duplicate names. The reconciliation CLI previews by default and requires an explicit season, sport, and conference. Inspect the full plan, back up the configured database, then apply with an existing active staff superuser username:

```powershell
uv run python manage.py reconcile_catalog --season 2026 --sport baseball --conference liberty --report .local/catalog-run/identity-preview.json
uv run python manage.py backup_catalog --output .local/catalog-run/before-identity-reconciliation.sqlite3
uv run python manage.py reconcile_catalog --season 2026 --sport baseball --conference liberty --apply --actor rwade --report .local/catalog-run/identity-applied.json
uv run python manage.py reconcile_catalog --season 2026 --sport baseball --conference liberty --dry-run --report .local/catalog-run/identity-after.json
uv run python manage.py test league.test_catalog_reconciliation --settings=fantasy_baseball.test_settings
```

- Reconciliation applies only the reviewed evidence rules in `league/catalog_reconciliation.py`. It merges the legacy Sergio split, attaches Bard's official identities, and reconciles Union's Ben/Benjamin nickname. New ambiguous names, conflicting official IDs, overlapping ownership, incompatible live slots, conflicting statistics, and historical lineup/draft collisions stop the entire transaction. A normal league commissioner cannot apply a plan. Original merged player rows, identical redundant statistics, source hashes, and every reference mapping remain in protected `SiteAudit` records.
- A current roster omission alone never authorizes deleting a player. The report preserves St. Lawrence's Lukas Sharrock because an official 2026 preview names him among returning sophomores; it does not infer a biography ID or departure date. His current-roster comparison remains a separate unresolved coverage item. An empty reconciliation change list proves the reviewed identity corrections are complete, not that all roster or season statistics audits pass.

- Check stored source consistency before and after an import. This command never fetches sources or repairs records. A nonzero exit means the report contains errors requiring evidence-backed correction:

```powershell
uv run python manage.py audit_catalog --season 2026 --sport all --report .local/catalog-run/catalog-integrity.json
```

- Review identical complete stored payloads separately from structural errors. This diagnostic includes source URLs and game numbers, ignores entry timestamps, and leaves legitimate identical doubleheaders intact. Its findings never authorize automatic deletion:

```powershell
uv run python manage.py audit_stat_signatures --season 2026 --sport all --report .local/catalog-run/stat-signature-review.json
```

- Review opposing stored raw statistics separately. Findings are nonfatal and never select a corrected publisher version. Missing program sides are reported without substituting zero. Calendar-linked URLs require the primary URL's verified fixture signature; they do not establish per-player-row provenance:

```powershell
uv run python manage.py audit_cross_side_stats --season 2026 --sport all --report .local/catalog-run/opposing-stat-review.json
```

- For broad parser validation, run full date windows without `--limit`; a sample cannot establish full-season behavior. Use an isolated `FANTASY_DATABASE_PATH`, captured responses, and `--dry-run` for checks that must not alter catalog records. Keep per-source outcomes, source hashes, and independent cumulative comparisons separate from parser-only success.
- Preview existing fixture corrections against a complete local source cache. This command never downloads missing evidence. Back up the configured database before applying:

```powershell
uv run python manage.py reconcile_game_catalog --season 2026 --sport baseball --conference liberty --capture-dir .local/catalog-run/captures --report .local/catalog-run/game-identity-preview.json
uv run python manage.py backup_catalog --output .local/catalog-run/before-game-reconciliation.sqlite3
uv run python manage.py reconcile_game_catalog --season 2026 --sport baseball --conference liberty --capture-dir .local/catalog-run/captures --apply --actor rwade --report .local/catalog-run/game-identity-applied.json
uv run python manage.py reconcile_game_catalog --season 2026 --sport baseball --conference liberty --capture-dir .local/catalog-run/captures --report .local/catalog-run/game-identity-after.json
uv run python manage.py audit_catalog --season 2026 --sport all --report .local/catalog-run/catalog-integrity-after.json
```

- Fixture reconciliation preserves canonical game primary keys, transfers disputes and league-local overrides, and records every replaced or removed source row in protected `SiteAudit` entries. Canonical URL aliases and independently validated equivalent box scores may identify duplicate fixtures. Different league-local corrections block the transaction; source ambiguities remain in `pending_sources` while independently verified repairs may apply. A nonzero exit can therefore follow successful audited repairs; inspect `applied`, pending sources, and the follow-up preview.
- Two reviewed 2026 Bard/Skidmore mirror pairs use an explicit current-calendar source authority policy. Both response hashes, date, opponents, final scores, and complete player identity sets must match the review. The preview exposes all published scoring differences; apply archives them with the exact policy reason. This does not prove agreement with independent season totals. Every other differing mirror remains unresolved.

- Reviewed native-school evidence also covers four specific duplicate conference events, Keene State's second-game ordinal, and Emerson's distinct second game. Read `league/source_fixtures/fixture_identity_reviews2026/README.md` and inspect the command's complete plan before applying. Equal statistics alone are not this proof. The native Emerson 4296 response must pass its pinned hash, school host, date, opponents, 3-2 score, independent totals and roster identities; no other contradictory box can bypass ordinary checks.
- For these reviewed records, restore their exact captured evidence into a separate historical replay cache. Keep it separate from current-season captures:

```powershell
uv run python manage.py restore_source_cache --manifest league/source_fixtures/fixture_identity_reviews2026/manifest.json --cache-dir .local/catalog-run/review-captures
uv run python manage.py reconcile_game_catalog --season 2026 --sport softball --conference littleeast --capture-dir .local/catalog-run/review-captures --report .local/catalog-run/native-fixture-preview.json
```

- The reviewed repair scopes are Little East and NEWMAC, each sport separately. Use the existing backup/preview/apply procedure with an active meta commissioner's `--actor`. A nonzero result can retain unrelated `pending_sources` after valid audited repairs; it does not authorize fixing those identities by guesswork.
- Refresh each repaired schedule scope with `scrape_schedule` for the explicit full-season window and inspect `reviewed_aliases_removed`. Reviewed aliases retain their schedule PKs, original facts and proof metadata while becoming `REMOVED`; unrelated quarantines continue to block unproven general retirements. This refresh never deletes raw games or statistics.
- Keep the original 5,675-context 2026 source audit separate from the reviewed 5,671-context calendar result. Preserve both immutable snapshots, correction archives, latest outcome manifests, signature reviews, cross-side findings and cumulative comparisons. Do not call a season reconciled while source gaps or publisher conflicts remain.
