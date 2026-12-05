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

## Annual pools and coaching staff

- Player and coaching pools require an explicit membership for the league's selected conference, sport, and season. Removing the final membership cannot revive eligibility through a program's current conference label. Sample programs stay outside real leagues even when conflicting annual metadata points to a real conference.
- Verified setup creates 210 program coaching slots: 105 baseball and 105 softball. Repeated setup and synchronization retain their IDs. The unverified 2027 season admits none of those slots until its memberships exist.
- A program slot represents school wins, without inventing a coach's name or employment. Migration regressions preserve named coach primary keys, current ownership, historical lineup references, and scoring through forward, reverse, and repeated application.
- Commissioner controls can assign or drop a school's staff for a selected team. Managers cannot target another team. Owned named staff remain visible and droppable after a canonical program slot is created or membership is removed.
- Owned players remain droppable after a source position becomes unknown or season membership is removed. Acquisitions still require current eligibility; moves retain roster and position checks. Frozen historical lineup IDs and points remain unchanged.
- Staff points use one aggregate game query across the table. Independent expected arithmetic covers Decimal weights, shared named/program identities, season/sport boundaries, ties, excluded dates, and increasing program counts.

## Browser checks

- Chrome checks passed at desktop width 1440 and mobile width 390, with no document-level horizontal overflow.
- Public joining covered home-page discovery, signup with its return destination, shared invitation redemption, and disappearing from listings at capacity.
- Feature checks posted an announcement, read another manager's resulting notification, listed a player, opened a preselected trade, submitted a private credit bid, processed it through the local worker, and verified the remaining budget.
- Playoff checks configured a two-team bracket, explicitly resolved equal seeding records, processed a completed equal-score match, and recorded an audited champion decision.
- Draft checks configured a timer and processed an expired turn through the same local worker. Synthetic timing and deliberately empty historical lineups exercise state transitions; real-stat arithmetic is covered separately by service tests.
- Coaching checks listed the available softball programs, assigned a staff slot to another team through the commissioner form, and dropped that team's actual owned slot. Desktop width 1440 and mobile width 390 passed document overflow checks. Temporary review leagues and accounts were removed; their append-only audit records remain.
- Dedicated sample leagues include fictional managers, simulated draft results, sample inboxes, trade listings, cancelled waiver history, and planned playoff brackets. Public demo reads and rejected writes preserve database state.
- The shared interface passed an independent 84-case browser matrix at widths 1440, 390, and 320 in light and dark themes. Checked pages include the public site, authenticated player search, league screens, native source administration, coverage, and simulator controls. No page overflow or visible text-contrast failures remained in those checks.
- Keyboard checks cover opening disclosures, Tab order, Escape with focus restoration, visible skip links, and named scrolling table regions. Theme choice persists between application and native administration pages. Player results begin at 555px on both phone widths with the common filters visible.
- Search, advanced-filter preservation, pagination, and anonymous player-catalog redirection passed on the populated 6,383-player catalog. All 44 checked source/fantasy tables retained identical ordered rows through the interface work; integrity and foreign-key checks passed.

## Local checks

The isolated full suite passed **871 tests in 433.555 seconds** on December 4, 2026, with process exit 0. Final catalog, authentication, demo, and HTTP-security checks passed 57 tests. Independent shared-interface checks passed 104 tests; source reviewers also verified every stored stat row in both live simulator proofs. Django checks and migration-drift checks reported no issues; dependency checks and static collection passed. All 34 checked documentation files had valid local link targets.

The [live simulator validation](LIVE_SIMULATOR.md) records a 40-day run with four fantasy leagues, a separate two-day roster-recovery run, and retained source gaps. Those live checks are distinct from unit tests and full-season cumulative reconciliation.

```text
uv run python manage.py test competition --settings=fantasy_baseball.test_settings
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py check
uv run python manage.py collectstatic --noinput
uv pip check
```

Authorization, CSRF, exact source identities, scoring, and source persistence also have tests in `league`. See the full-season, schedule, and migration reports for their separate data-validation scopes.
