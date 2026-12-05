# Fantasy D3 Baseball/Softball

Player statistics and fantasy leagues for NCAA Division III baseball and softball. Research imported game statistics, follow player trends, and compare players. Managers can also create leagues, draft players, and play weekly head-to-head matchups.

## Run locally

```text
uv sync --frozen
```

Copy `.env.example` to `.env`, generate `SECRET_KEY`, and keep `DEBUG=True` for local development:

```text
uv run python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
uv run python manage.py migrate
uv run python manage.py setup_catalog --season 2026 --sport all
uv run python manage.py seed_demo
uv run python manage.py serve_leagues
```

Open http://127.0.0.1:8000/. The public demo works without downloading college statistics. Real leagues use the shared catalog populated by the source commands below.

`serve_leagues` runs the local web server, timed league actions, and private stat alerts together. Ctrl+C stops all processes. Use `--port 8001` for another port. A plain `runserver` also works; run `run_league_jobs` and `process_stat_alerts` separately for timed actions and alerts. Source collection remains separate. See the [live draft guide](docs/DRAFT.md).

For site administration:

```text
uv run python manage.py createsuperuser --username rwade
```

Sign in at `/login/`, then open `/site-admin/`. `/admin/` provides source catalog and account administration. Only active superusers can enter either administrator interface.

After signing in, open Explore to search players, teams, or conferences by sport and season. `/players/` retains player filters for conference, school, position, class, name, hometown, high school, biography, height, and weight. Player names and portraits open profiles; school links open real-world rosters, schedules, and team/player statistics. Imported game links open box scores connected to their players and opponents. See [player profiles](docs/PLAYER_PROFILES.md) for source imports and filtering. Fantasy ownership and scoring stay inside each league.

Back up an existing database before migrations or source corrections:

```text
uv run python manage.py backup_catalog --output .local/before-update.sqlite3
```

The backup command uses SQLite's backup API, checks integrity, and refuses to overwrite an existing file. Schema normalization migrations are irreversible; restore a complete backup to roll back.

## Season simulator

Use the [local simulator guide](docs/SIMULATOR.md) to create an isolated 2026 run, discover live rosters, advance daily schedule and box-score imports, and inspect generated managers through the control page.

## League features

- Separate baseball and softball universes, with season-specific conference membership.
- One user account across multiple private or public leagues; single-use and reusable invitation links.
- Public league listings on the home page and a searchable directory, with commissioner-set team limits.
- Live snake drafts with synchronized picks, rosters, private queues, and a round-by-team board; custom order, pause/resume, commissioner picks, undo, and optional autopick.
- Current- and previous-season draft statistics, in-room player research, comparisons, and optional turn sound. Previous-season data requires a verified career source or historical identity link.
- Configurable draft clocks with queue-based timeout picks and a local processor.
- Private watchlists and ordered draft queues.
- Up to 18 players: C, four IF, three OF, DH, five P, and four bench slots. An optional coaching staff slot scores school wins. Setup supplies one slot for every verified baseball and softball program.
- Weekly lineup locks, historical snapshots, adds/drops, compatible slot swaps, and trades.
- League-specific scoring and stat correction overlays; shared source statistics stay separate.
- Private ranked waiver claims with rolling priority or season bidding budgets.
- Two-, four-, six-, and eight-team playoffs with frozen seeding, byes, and audited tie resolution.
- Personal in-app notifications, commissioner announcements, and member-visible trade blocks.
- Commissioner roster tools, lineup corrections, scoring exclusions, manager replacement, role transfer, archive/reset, and data export.
- Meta commissioner inspection, suspension, commissioner recovery, and protected audit records.
- Public coverage pages, player portraits, school logos, and dedicated read-only demo leagues.

Feature switches are under **Commissioner / League controls**. Watchlists, queues, trades, coaches, notifications, trade blocks, and playoffs are enabled by default. Waivers, draft clocks, and commissioner autopick require opt-in. Disabling coaches preserves locked weeks and removes coaches from future lineups. Disabling waivers cancels pending claims.

Weekly lineups lock at Monday midnight in `America/New_York`. Roster changes after that boundary affect future scoring weeks. Commissioner corrections explicitly replace a week's recorded lineup and require an audit reason.

## Player statistics

- **Stats** (`/stats/`) provides sortable hitting and pitching tables, selectable columns, sport/season/conference/school filters, minimum AB/IP, custom dates, statistic thresholds, and CSV export. A signed-in account can research players without joining a fantasy league.
- **Hot / cold** compares qualified players with the preceding period. **Weekly report** (`/stats/weekly/`) shows best/worst performances, improvement, and standout games for a selected week.
- Player profiles and `/players/<id>/analysis/` show weighted rolling trends, advanced rates, monthly and opponent splits, additional fielding/pitching statistics, and per-field coverage. Listed home/away splits use published fixture orientation.
- **Compare** (`/stats/compare/`) shows up to four players, percentiles within the selected peer filters, and similar statistical profiles.
- **My feed** (`/stats/feed/`) keeps private player follows, saved filters, and in-app alerts for new games or search matches. Select one of your leagues to see its ownership, scoring, and available roster actions. See [feed and alert processing](docs/STAT_FEED.md).
- Verified career tables connect completed annual summaries and explicitly linked season identities. Annual source totals stay separate from dated game logs; they never create appearances for trend charts or historical fantasy scoring. See [career collection](docs/PLAYER_CAREERS.md).
- SLG, ISO, WHIP and K/BB use existing raw fields. OBP/OPS, percentage rates, and other statistics appear when their required source fields are known. Missing optional fields stay unknown; partial pitch tracking does not become zero. See [additional source statistics](docs/EXTRA_STATISTICS.md).
- Shared research uses real source facts. Fantasy scoring, ownership, queues, and corrections remain inside the selected league. Coverage is limited to imported games and verified sources, rather than a claim of complete national coverage.

## Conference catalog

The verified 2026 registry includes **14 conferences, 131 baseball programs, and 134 softball programs**:

| Conference | Slug | Baseball | Softball |
| --- | --- | ---: | ---: |
| Liberty League | `liberty` | 11 | 8 |
| NESCAC | `nescac` | 10 | 10 |
| Centennial | `centennial` | 10 | 9 |
| NEWMAC | `newmac` | 9 | 11 |
| ODAC | `odac` | 11 | 11 |
| WIAC | `wiac` | 8 | 8 |
| CCIW | `cciw` | 9 | 9 |
| Empire 8 | `empire8` | 9 | 12 |
| NJAC | `njac` | 10 | 10 |
| Little East | `littleeast` | 9 | 9 |
| Southern California Intercollegiate Athletic Conference (SCIAC) | `sciac` | 9 | 8 |
| Conference of New England | `cne` | 10 | 11 |
| Northwest Conference | `northwest` | 9 | 8 |
| State University of New York Athletic Conference (SUNYAC) | `sunyac` | 7 | 10 |
| **Total** | | **131** | **134** |

Official standings establish membership separately for each sport. Directory discovery does not establish eligibility. The public coverage page reports what is actually imported, including pending positions; it does not claim every source is complete.

SCIAC's 2026 baseball membership includes Caltech; its softball membership does not. Future members are not assigned 2026 membership.

Explore lists verified annual programs and connects conferences, school rosters, player profiles, schedules, and imported box scores. League overview and standings show each fantasy team's credited regular-season batting, pitching, coaching, and fantasy-point totals.

Use `discover_schedule_opponents` to crawl existing programs' official schedules and report potential additions. Candidates require separate division, membership, and roster verification before import. [Schedule discovery and expansion](docs/SCHEDULE_EXPANSION_2026.md) records the source evidence and repeatable commands for CNE, Northwest, and SUNYAC.

## Catalog maintenance

Real-world teams, players, images, rosters, games, and statistics are maintained by the meta commissioner through scripts and the [catalog maintenance skill](skills/catalog-maintenance/SKILL.md). League commissioners manage fantasy data and select their conferences.

```text
uv run python manage.py audit_roster_sources --season 2026 --sport all --capture-dir .local/sources --report .local/roster-audit.json
uv run python manage.py sync_rosters --season 2026 --sport baseball --conference liberty --capture-dir .local/sources --report .local/rosters.json
uv run python manage.py scrape_schedule --season 2026 --sport baseball --conference liberty --capture-dir .local/sources --report .local/schedule.json
uv run python manage.py scrape_stats --season 2026 --sport baseball --conference liberty --start-date 2026-03-01 --end-date 2026-03-31 --capture-dir .local/sources --report .local/stats.json
```

The schedule scraper runs independently of box-score collection. Select multiple conferences by repeating `--conference`, or collect every configured source:

```text
uv run python manage.py scrape_schedule --season 2026 --sport baseball --conference all --refresh --capture-dir .local/sources --report .local/all-baseball-schedules.json
uv run python manage.py scrape_schedule --season 2026 --sport softball --conference all --refresh --capture-dir .local/sources --report .local/all-softball-schedules.json
```

Schedule refreshes preserve source IDs, local dates, UTC start times, neutral-site orientation, and status history. Missing events become removed only within a complete validated conference/sport/date window. Quarantined records block removals. See [schedule scraping and validation](docs/validation/SCHEDULE_SCRAPER.md).

Use `--sport softball` for a separate run. Repeat `--conference` to select multiple sources. Browser rendering is a fallback for official roster pages that require JavaScript; install a browser on the machine running those commands:

```text
uv sync --group dev
uv run playwright install chromium
```

Missing positions remain explicit. `--allow-unknown-positions` retains verified athlete identities with `UNK`; those players cannot be drafted until a sourced position is available. Missing, contradictory, or unpublished source pages produce failed coverage records and a nonzero command exit.

Combine local captures before an offline replay:

```text
uv run python manage.py merge_source_caches --source .local/roster-cache --source .local/game-cache --destination .local/combined-cache --report .local/cache-merge.json
```

The merger checks body checksums, filenames, requested URL hashes, and recorded redirect identities. It selects the newest verified capture per requested URL across every input and the existing destination, preserves retrieval dates and provenance, and writes compressed bodies with separate URL metadata. It retains existing files and reports skipped indexes, including legacy redirects without provable URL identity. Inspect the report before replaying incomplete sources. The command uses no HTTP or database writes.

For a published new season, configure sources without copying membership, then discover and validate the requested year:

```text
uv run python manage.py setup_catalog --season 2027 --sport all --sources-only
uv run python manage.py discover_catalog --season 2027 --sport baseball --conference liberty --capture-dir .local/sources --output .local/2027-preview.json
uv run python manage.py discover_catalog --season 2027 --sport baseball --conference liberty --capture-dir .local/sources --output .local/2027-applied.json --apply
```

An unpublished season must fail validation. Membership removals require explicit `--allow-removals` after reviewing official evidence. No previous-season roster is relabeled as the requested year.

## Validate

```text
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py test --settings=fantasy_baseball.test_settings
uv run python manage.py backtest_sources --report .local/source-replay.json
uv run python manage.py audit_catalog --season 2026 --sport all --report .local/catalog-integrity.json
uv run python manage.py audit_cross_side_stats --season 2026 --sport all --report .local/opposing-stat-review.json
```

The test suite includes captured official rosters for all ten conferences, independent source parsing checks, authorization, demo isolation, concurrent SQLite draft/roster/invitation writes, migrations, historical scoring, and bounded-query standings.

A cumulative season audit compares imported game logs with separately published conference totals:

```text
uv run python manage.py backtest_season --season 2026 --sport baseball --conference liberty --capture-dir .local/sources --report .local/season-audit.json
```

A partial import or source disagreement must fail this audit. Capture and replay evidence does not substitute for full-season statistical agreement.

`audit_cross_side_stats` separately compares opposing stored runs, hits, walks, strikeouts, and home runs. It requires both programs to have batting and pitching rows for the requested season/sport. Missing sides and invalid identity scopes remain visible. Publication differences produce nonfatal `review_count` findings with game IDs, exact values, retained primary URLs, and verified calendar-linked URLs; they never authorize automatic corrections. Repeat `--conference` to select annual memberships, or add a positive `--limit` for an explicitly truncated sample. A retained game URL does not establish which publisher supplied each player row.

## Documentation

- [Architecture and data rules](docs/ARCHITECTURE.md)
- [Interface theme and navigation](docs/UI.md)
- [Live draft and local processors](docs/DRAFT.md)
- [Verified careers and previous-season statistics](docs/PLAYER_CAREERS.md)
- [Additional published game statistics](docs/EXTRA_STATISTICS.md)
- [Private statistics feed and alerts](docs/STAT_FEED.md)
- [Roles and operating procedures](docs/OPERATIONS.md)
- [Waiver claims and bidding budgets](docs/WAIVERS.md)
- [Playoff seeding and results](docs/PLAYOFFS.md)
- [League feature validation](docs/validation/LEAGUE_FEATURES.md)
- [Source coverage and validation](docs/SOURCE_COVERAGE.md)
- [Deployment](docs/DEPLOYMENT.md)
- [Migration preservation evidence](docs/validation/MIGRATION_REVIEW.md)
- [Product research and feature decisions](docs/PRODUCT_RESEARCH.md)
