# League feature validation

## Admission and privacy

- Private leagues use expiring single-use or shared links. Public leagues appear on the home page and searchable directory while places remain.
- Public and invitation joins use the same serialized capacity check. SQLite races cover two public joins, two shared-link joins, and a mixed pair competing for one place.
- Public listings reveal the league name, sport, season, conferences, and team count. Rosters, owners, notifications, bids, and draft preparation remain behind their respective membership boundaries.
- Manager replacement cancels the former manager's pending claims and clears the private draft queue. New claims retain a distinct submitting manager and cannot reveal an earlier bid.

## Timed actions

- Draft timers share queue ordering and roster feasibility with commissioner autopick. Tests cover processor/processor and processor/manual-pick races, expected pick numbers, configuration, pause/resume, undo, and disabled flags.
- Waivers support ranked rolling-priority claims or integer bidding credits. Tests verify competing claims, tied bids, remaining budgets, optional drops, late roster failures, inactive/replaced managers, repeat processing, and transaction rollback.
- Notifications record actual draft turns, received/resolved trades, lineup deadlines, and commissioner announcements. They commit with their source operation; a failed operation leaves no notification. Preferences are personal and league specific.
- `run_league_jobs` processes due timers, due waiver rounds, and deduplicated in-app reminders. Runs are bounded and can target selected leagues. No-op jobs preserve demo data and league revisions. One league's actionable failure does not suppress another league's due work.
- Web GET requests do not process deadlines. Hosted scheduling, deployment, and CI remain deferred.

## Postseason and trades

- Playoffs support 2, 4, 6, and 8 teams. Six-team brackets give the top two seeds byes. Expected layouts, balanced head-to-head rules, explicit seeding ties, and championship advancement have independent tests.
- Completed playoff results retain Decimal points, scoring rules, player lineups, and coach identities. Later source/stat/weight changes do not rewrite recorded results. Live weeks and unresolved ties cannot advance silently.
- Regular-season standings exclude playoff weeks. Confirmed competition resets retain bracket details in the audit before removing protected references.
- Trade listings advertise currently owned players and team needs. Only the current manager can edit them. Accepted trades or released ownership retire listings; rollback restores them if the roster operation fails.

## Browser checks

- Chrome checks passed at desktop width 1440 and mobile width 390, with no document-level horizontal overflow.
- Public joining covered home-page discovery, signup with its return destination, shared invitation redemption, and disappearing from listings at capacity.
- Feature checks posted an announcement, read another manager's resulting notification, listed a player, opened a preselected trade, submitted a private credit bid, processed it through the local worker, and verified the remaining budget.
- Playoff checks configured a two-team bracket, explicitly resolved equal seeding records, processed a completed equal-score match, and recorded an audited champion decision.
- Draft checks configured a timer and processed an expired turn through the same local worker. Synthetic timing and deliberately empty historical lineups exercise state transitions; real-stat arithmetic is covered separately by service tests.
- Dedicated sample leagues include fictional managers, simulated draft results, sample inboxes, trade listings, cancelled waiver history, and planned playoff brackets. Public demo reads and rejected writes preserve database state.

## Local checks

```text
uv run python manage.py test competition --settings=fantasy_baseball.test_settings
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py check
uv run python manage.py collectstatic --noinput
uv pip check
```

Authorization, CSRF, exact source identities, scoring, and source persistence also have tests in `league`. See the full-season, schedule, and migration reports for their separate data-validation scopes.
