---
name: catalog-maintenance
description: Discover, verify, import, and audit official D3 baseball or softball conferences, season memberships, rosters, schedules, and game statistics in Fantasy D3 Baseball/Softball. Use for meta commissioner source maintenance and season rollover; fantasy league configuration and roster transactions use competition services.
---

# Catalog maintenance

- Read repository `AGENTS.md` and the source command section of `README.md`. Work from the repository root. Use the existing Django commands and source adapters; repair an adapter or add a validated registry when needed. Rylan Wade should not need to enter real programs, players, or statistics by hand.
- Global source data lives in `league`. Only the meta commissioner, an active Django staff superuser, may use its admin screens. Local CLI processes and the source ingest secret are trusted meta commissioner automation. Keep database access and source credentials with that operator. A fantasy commissioner can select conferences and manage their own fantasy competition; that role grants no real roster editing rights.
- Keep the requested season, sport, and conferences explicit. `ConferenceMembership` determines season membership. A fantasy league or the current `RealTeam.conference` field cannot establish it. Preserve prior seasons, player source identities, historical fantasy ownership, and lineups.

## Source discovery and season setup

- Use `discover_programs` for national candidates. Its NCSA conference labels are discovery hints. Verify the requested season and sport against official conference standings or membership pages and school athletics sources before creating memberships.
- Check roster URL templates against the requested season. Capture the official membership, roster, calendar, box score, and cumulative statistics responses used as evidence. Do not assume that changing a year in a URL proves the page contains that year's data.
- For the bundled 2026 sources, `setup_catalog --season 2026` installs verified memberships for all ten configured conferences. It supports `--sport baseball`, `softball`, or `all`, and repeatable `--conference` filters. Use `discover_catalog` for published official membership and roster sources in another season: preview first, inspect every member and removal, then use `--apply` on the same scope. It rejects source failures and requires `--allow-removals` for removed members; use that flag only when the official requested-season evidence confirms those changes. An unpublished future season remains unavailable until its sources exist. Additional adapters or conferences need code and captured regression evidence before application. Never copy an old membership list into a new season merely to bypass validation.
- Keep corrections explicit in code or validated input, with the official URL that supports each correction. An ambiguous identity, missing position, unsupported page, or missing final box score needs a source or adapter fix. A guessed zero, fabricated player, or invented total cannot resolve it.

## Preview, apply, and audit

- Use a private directory under ignored `.local/` for captures, reports, and backups. Back up the configured database with `backup_catalog`; it copies the full SQLite database, including committed WAL records, verifies integrity, and refuses to replace an existing backup. The backup includes accounts and private competitions; keep it local and out of Git.
- See [references/commands.md](references/commands.md) for exact command examples. Start with captured-source replay. Preview rosters, then apply validated rosters so box score identity matching can work. Preview schedules and game logs for the same explicit date window before applying either. Inspect each report, including omitted opponent teams and discovery coverage.
- A command can retain successful sources or complete games before reporting a later failure. Preserve the report, fix the reported coverage, and rerun the affected scope. Do not describe a season or conference as complete while a requested source, roster, finished fixture, or audit remains unresolved. A small `--limit` or one `--url` proves only that sample.
- Run `audit_catalog --season YEAR --sport all --report PATH` before and after source corrections. It checks raw statistics, participant/season boundaries, game results, duplicate fixtures/source URLs, and membership consistency without network or writes. Preserve its reports alongside the source evidence.
- Preview `sync_roster_supplements` after the roster refresh. It can recover played-athlete identities from exact official season-statistics biography links. Review unresolved rows, source IDs, historical season selectors, and pending positions. Apply only verified identities; use `--allow-unknown-positions` explicitly when a sourced athlete has no published position. Keep name aliases separate from identity creation and prove them with source IDs or equivalent official evidence.
- Use `audit_game_sources` for every discovered final context and `audit_schedules` for independent school/conference schedule comparisons. Keep their manifests distinct from actual database imports and cumulative-season agreement. After a parser correction, `scrape_stats --retry-report` can recheck a previous report's failed events while validating the complete calendar snapshot; it must not retire healthy events from a filtered retry list.
- Replay captured source fixtures after parser changes. Use independent published cumulative totals with `backtest_season` to check full season imports. Passing fixture replay proves parser behavior for those captures; cumulative comparison checks database coverage and imported totals. Record both results separately.
- Use integer outs for pitching. Keep decimal points in league scoring. Statistics imports must validate complete source payloads before their atomic write; do not patch malformed values to zero or calculate fantasy points into the shared source catalog.
- Apply authorized local maintenance without adding confirmation steps. Stop on unresolved source validation or identity errors and report the affected scope. A local source request does not authorize remote export, deployment, or a PythonAnywhere connection/restart. Honor the repository's development restriction on PythonAnywhere.

## Completion evidence

- Report season, sport, selected conferences, date window, command exit statuses, report paths, and the backup path/checksum when a database was changed.
- State roster counts, scheduled/final/imported game counts, audit results, omitted external teams, and unresolved errors from the reports. Separate supported conferences from national candidates and distinguish sampled checks from full coverage.
- Commit code, validated registries, tests, and intentional small source fixtures. Exclude credentials, databases, backups, private reports, downloaded browser state, and temporary source captures.
