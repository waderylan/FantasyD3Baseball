# Original competition migration review

- Reviewed `competition.0006_import_single_league` and `league.0031_normalized_source_catalog` on 2026-12-04.
- Verdict: the reviewed migrations preserve the original competition and shared source facts on the actual pre-import database, with the roster compatibility fix and irreversible cleanup guard included.
- Run a verified full SQLite backup before applying these migrations. Roll back by restoring that backup; migration reversal is intentionally refused.

## Actual database verification

- Opened `.local/catalog-pre-source-import.sqlite3` read-only and copied it with SQLite's backup API into an isolated review worktree. Applied the complete migration graph with test settings and no deployment credentials.
- Compared every retained column of every surviving shared catalog row, ordered by primary key. These records remained identical:
  - 571 players and 19 coaches.
  - 142 real games, including primary keys, source URLs, dates, and results.
  - 2,305 hitting logs and 678 pitching logs, including primary keys and all raw statistics.
  - 243 scheduled games, 49 real teams, six conferences, and 48 season memberships.
- Preserved known malformed source statistics unchanged. A schema migration does not establish corrected source facts.
- Compared all preexisting authentication users and competition records by primary key and complete row contents. All eight existing users and every existing competition record remained identical.
- Verified four imported account password hashes against their original values. Imported accounts receive neither staff nor superuser privileges, and username collisions create separate accounts.
- Verified all 28 original player owners and both original coach owners against the legacy ownership links and imported team mapping.
- Verified all 12 original weeks, 37 saved player lineup slots, and 24 scheduled fantasy matchups against their original team/week mappings. Elapsed weeks without saved lineups remain frozen and empty; no historical roster is inferred.
- Verified all 20 scoring settings numerically against the original point settings.
- Checked archive coverage for the original nonempty source tables, including unsupported transactions and trades. Password fields and all authentication password hashes are absent from the archive JSON.
- Requested the imported league's export as its imported commissioner. The response returned HTTP 200, contained exactly that league's teams, and excluded archive records and passwords.
- SQLite integrity and foreign-key checks passed after migration.

## Corrected findings

- The initial converter retained only 27 of 28 original player owners. Player 204 had an observed IF4 slot while its catalog position was OF; moving that player displaced Player 384 from a full roster.
- The converter now retains structurally valid explicit source slots and records position mismatches in the import audit. All 28 owners survive. Player 204 requires commissioner review before its lineup eligibility can be resolved; future roster actions retain the normal eligibility checks.
- The initial cleanup could recreate empty legacy tables before the executor reached the irreversible import migration. The cleanup now refuses reversal before changing the schema.

## Regression checks

- Passed all 10 migration and backup tests with:

  ```text
  uv run python manage.py test competition.test_catalog_migration league.test_catalog_backup --settings=fantasy_baseball.test_settings
  ```

- Covered an empty installation, credential isolation, unrelated league preservation, unchanged malformed raw facts, full 28-player ownership preservation, historical snapshots, and scoring conversion.
- Injected a failure while writing the final import report. Account, league, and archive writes rolled back; original tables remained readable; a subsequent migration attempt succeeded.
- Verified a downgrade raises `IrreversibleError` while preserving the complete current table set and imported accounts.
- Verified the backup helper includes committed WAL records, preserves the source, refuses an existing destination, and leaves no backup behind for missing or invalid source databases.

## Operational limits

- Unsupported requests, trades, transactions, and old caches are retained in private migration archives rather than converted into new operational records.
- Original coach ownership was never saved per week. The migration preserves current coach ownership and does not invent historical coach lineups.
- This review used a local database copy. It performed no hosted migration or deployment.
