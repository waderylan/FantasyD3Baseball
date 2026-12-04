# Implementation boundaries

The `league` app owns the shared source catalog: Conference, RealTeam, Player, RealGame, HittingGameLog, PitchingGameLog, ScheduledGame. RealTeam gains a nullable conference FK; Player gains a season integer (default 2026). A player's catalog identity is a person on a real team for one season. The ingestion owner maintains these models and their migrations.

The `competition` app owns private fantasy data. Its owner implements models, migrations, services, scoring, and regression tests. The coordinator implements HTTP views, URLs, forms, templates, and documentation. The security owner configures installed apps, standard auth middleware, root URLs, ingestion APIs, export commands, CI, and deployment configuration.

## Competition model contract

- League: name, season, commissioner FK to AUTH_USER_MODEL, conferences M2M league.Conference, roster_size default 18, status choices setup/drafting/active, scoring JSON with validated Decimal-compatible stat weights.
- Team: league FK related_name teams, owner FK AUTH_USER_MODEL, name; one team per user per league.
- Invitation: league FK, token random unique, expires_at, max_uses, uses, created_by; joining must lock and enforce limits.
- RosterEntry: league FK, team FK related_name roster, player FK league.Player, slot_type using C/IF/OF/DH/P/BN, slot_number, acquired_at, released_at nullable. Unique current player per league and unique occupied slot per team. Preserve released entries.
- Draft: league OneToOne related_name draft, status pending/live/paused/complete, rounds, current_pick 1-based, order JSON of team IDs. Snake order and no duplicate player per league. All mutations lock league row.
- DraftPick: draft FK related_name picks, number, round_number, team, player, created_at; unique number and player per draft.
- Week: league FK related_name weeks, number, start_date, end_date, locked_at nullable.
- Lineup: team, week, player, slot_type, slot_number, frozen boolean. Capture complete locked-week snapshots, including empty lineups, rather than falling back to live rosters.
- Matchup: week FK related_name matchups, home FK Team, away nullable FK Team (bye).
- Activity: league FK, team nullable FK, actor nullable user FK, kind, description, created_at.
- Trade and TradeItem plus StatDispute if practical; retain equivalent member capabilities through explicit tenant checks.

## Competition service contract

Services raise django.core.exceptions.ValidationError for user-correctable errors and PermissionDenied for authorization failures. Use transaction.atomic and league-row locking for roster/draft/invitation changes. Public functions accept actor keyword. Provide create_league, create_invitation, join_league, start_draft, make_pick, pause_draft, resume_draft, add_player, drop_player, move_player, generate_schedule, freeze_week, update_scoring, update_conferences. Expose default_scoring and eligible_players(league). Keep signatures documented in module docstrings; coordinator adapts to concrete signatures.

Scoring exports player_points(player, league, start_date=None, end_date=None), team_week_points(team, week), standings(league). Sum hitting and pitching logs; filter dates by league season; use league scoring without catalog-wide cached points.

## Integration

Root routes serve competition.urls; /api/ingest/ and /api/ingest/schedule/ remain server-secret-protected shared-source imports. No legacy team-session routes should remain publicly reachable. New templates extend competition/base.html. Root login route uses Django auth. Application public namespace is competition.
