# Verified program onboarding

- Catalog setup adopts an existing external-opponent row when its own exact name is a verified canonical name or school alias, its sport matches, and any stored athletics host agrees. Its primary key, players, games, named coaches, ownership, and historical lineups remain intact.
- Canonical names and abbreviations become the catalog identity; previous labels remain aliases. An abbreviation or stored alias alone cannot rename an unrelated institution. Known school-host migrations use the existing verified host groups.
- Conflicting campuses, hosts, configured conferences, annual memberships, and ambiguous program rows stop the transaction. Future discovery rechecks the selected program ID and official roster host before applying annual membership.

## Empty external duplicates

- `reconcile_program_catalog` previews exact registry-proven duplicate groups. Applying requires an active staff superuser. Append-only `SiteAudit` records archive the original rows, reference counts, retained identity, verified labels/host, standings URL, and registry digest.
- Every installed reverse relationship is checked, including hidden through-table relationships. Only unconfigured rows with no references may be deleted. A unique referenced row is always retained. Two referenced variants remain blocked; this command never transfers games, players, ownership, or historical references.
- When all candidates are unused, an exact canonical-name row is retained; remaining ties use the oldest primary key. Every candidate must already match the verified school labels. Choosing among unused rows does not select between competing historical identities.
- Setup does not silently consolidate duplicates. Run the reviewed cleanup, then repeat normal setup. Both operations are idempotent.

```text
uv run python manage.py backup_catalog --output .local/before-sciac-onboarding.sqlite3
uv run python manage.py reconcile_program_catalog --season 2026 --sport all --conference sciac --report .local/sciac-program-preview.json
uv run python manage.py reconcile_program_catalog --season 2026 --sport all --conference sciac --apply --actor rwade --report .local/sciac-program-applied.json
uv run python manage.py setup_catalog --season 2026 --sport all --conference sciac
uv run python manage.py audit_catalog --season 2026 --sport all --report .local/catalog-after-sciac.json
```

## SCIAC membership and measured checks

- The official [2026 baseball standings](https://thesciac.org/standings.aspx?path=baseball) identify nine programs. The separate [2026 softball standings](https://thesciac.org/standings.aspx?path=softball) identify eight: Redlands, Chapman, La Verne, Whittier, Claremont-Mudd-Scripps, Pomona-Pitzer, California Lutheran, and Occidental. Caltech has baseball membership and no 2026 softball membership. [Captured source evidence](../../league/source_fixtures/sciac2026/manifest.json) preserves both publications.
- An isolated backup of the application's 749-program catalog identified two unused duplicate groups: baseball Claremont-Mudd-Scripps and softball Occidental. Cleanup retained the canonical-name rows, archived and removed two unused variants, then setup created 17 annual memberships and 17 coaching-staff slots: nine baseball and eight softball.
- Repeating setup preserved program IDs; repeating cleanup proposed no changes. Hashes of all 51 tables outside the five intentional source/audit tables remained unchanged, including games, player statistics, fantasy ownership, and lineups. The application database was only read to create the isolated backup.
- The separate full-season import proof contains multiple game-bearing variants. Those groups remain blocked for native source/reference reconciliation; this workflow does not merge game-bearing rows by name or statistical similarity.
- Regression checks cover reference preservation, campus/host and sport separation, polluted aliases, annual conflicts, audited empty cleanup, unique referenced keepers, multiple referenced blockers, role checks, rollback on audit failure, and discovery adoption. These checks do not establish complete SCIAC season statistics.
