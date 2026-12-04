# Implementation reference

- [Architecture](docs/ARCHITECTURE.md): application boundaries, data rules, transactions, drafting, and historical scoring.
- [Operations](docs/OPERATIONS.md): member, commissioner, and meta commissioner workflows.
- [Source coverage](docs/SOURCE_COVERAGE.md): verified conference membership, roster coverage, validation scope, and unresolved sources.
- [Deployment](docs/DEPLOYMENT.md): configuration, backups, migrations, static files, and trusted ingestion.
- [Catalog maintenance skill](skills/catalog-maintenance/SKILL.md): repeatable discovery, capture, review, and import commands.

Run schema checks, the full isolated test suite, captured source replay, and browser journeys before releasing. Keep source failures explicit; parser success alone does not establish season completeness.
