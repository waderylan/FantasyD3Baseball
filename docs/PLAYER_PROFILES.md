# Player profiles and roster details

Signed-in users can open `/players/` to search the shared college roster catalog. Each player name and portrait links to `/players/<id>/`. The integer ID is the existing database identity for that school, sport, and season; refreshing a name, photo, or roster field does not replace it. Fantasy teams and league-specific scoring remain inside each league.

## Published roster fields

- `Player` holds the athlete's name, school, sport through the school, season, class, fantasy position, official source identity, and portrait URL.
- `PlayerProfile` adds optional height in inches, weight in pounds, hometown, high school, the school's detailed position, and a plain-text biography. Height and weight support two decimal places. Missing fields remain empty. Explicit high-school labels remain separate from previous-college fields.
- Each field retains its published raw value, requested season, official source URL, response SHA-256, and available retrieval timestamp. A captured response keeps its capture time when parsed again. Parsing unrecorded bytes does not establish an HTTP retrieval time.
- Imports match validated roster identities. Wrong-season biographies, conflicting identities, staff records, and unverified school hosts cannot supply profile details. Invalid individual measurements appear as warnings and remain empty; the import retains other valid fields.
- An omitted field preserves a previously imported value and its evidence. Applying a program's metadata is atomic. Player IDs, fantasy ownership, and historical lineups remain unchanged.
- Catalog fixtures export profiles after their players and resolve imports through player natural keys. Repeated imports preserve existing player and profile records. Reviewed identity repairs transfer a lone profile, archive exact duplicates, and stop on conflicting facts, timestamps, or source evidence.

Roster list pages supply most measurements and hometowns. Individual biographies require additional requests. Baseball and softball publish different fields; an absent softball weight is not zero. Biography text stays escaped on the profile page.

The reviewed La Verne softball 2026 roster PDF supplies 23 detailed positions and hometowns. That exception checks the exact document checksum, school, season, page, athlete, jersey, and published row. It cannot authorize other files on the same storage host or supply measurements from the redirected 2027 roster.

## Refresh a season

Use the [catalog maintenance skill](../skills/catalog-maintenance/SKILL.md). Import verified annual memberships and roster identities first. Only the meta commissioner or trusted local operator maintains shared source facts.

```text
uv run python manage.py backup_catalog --output .local/before-player-profiles.sqlite3
uv run python manage.py sync_player_profiles --season 2026 --sport all --conference liberty --capture-dir .local/profiles-2026 --report .local/profiles-preview.json
uv run python manage.py sync_player_profiles --season 2026 --sport all --conference liberty --capture-dir .local/profiles-2026 --report .local/profiles-apply.json --apply
uv run python manage.py audit_player_profiles --season 2026 --sport all --report .local/profile-audit.json
```

Review the preview and use the same scope for application. Repeat `--conference`, `--team`, or `--player` to narrow the work. `--limit` limits programs; `--player-limit` limits selected athletes per program. `--refresh` requests fresh HTTP instead of the saved captures. Reports include unsuccessful sources and per-field coverage; a successful subset does not establish full coverage.

Add `--include-bios` to fetch athlete biographies. `--bio-limit 2` limits biography requests to two athletes per program while retaining the full selected roster's list metadata. Reports count unrequested biographies. Omit that limit to request all selected biographies. Keep the same biography options when applying a reviewed preview.

The signed-in catalog filters names, season, sport, conference, school, position, class, hometown, high school, biography text, and numeric height/weight ranges. Height filters use inches; weight filters use pounds. The profile displays height in feet and inches. Biographies longer than 600 characters expand on request so game statistics remain near the roster details.

School links open the player's real team for the same season and sport. The team page contains its roster, schedule, and aggregate/per-player imported statistics. Opponent and box-score links connect these pages; game dates on player profiles open the imported game. Hometown and high-school links return matching players in the same season and sport. Conference links open the season's program directory and player pool.

## Imported game statistics

Profiles show shared hitting and pitching game logs and totals for the player's season, school, and sport through the application date. Pitching innings derive from integer outs; ERA uses nine innings for baseball and seven for softball. No league stat correction, ownership record, or fantasy score enters these totals. The page labels the statistics as imported coverage because the database may contain only part of the season.

## Simulator storage

New simulator instances obtain roster details during fresh official roster discovery and store them in their own database before drafts and daily game imports. Add `--include-roster-bios` when creating an instance, or select the biography option in Setup before discovery starts, to request biographies too. This option can add one request per roster athlete.

Completed simulator checkpoints keep their recorded discovery policy. Use a new instance to test changed discovery against live sources. Simulator retrieval evidence uses wall time; deadlines and displayed game statistics use the simulator's application date. See the [simulator guide](SIMULATOR.md).

The [2026 college browsing validation report](validation/COLLEGE_CONNECTIONS_2026.md) records loaded field counts, unavailable programs, source audits, browser checks, and a fresh simulator run on a played date.
