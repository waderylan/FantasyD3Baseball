# Operating procedures

## Roles

| Role | Scope |
| --- | --- |
| Manager | Their own team and private preparation data in joined leagues |
| League commissioner | Their league's rules, invitations, fantasy teams/rosters, draft, schedule, corrections, and audited recovery controls |
| Meta commissioner | All-league inspection and recovery; real-world source configuration, rosters, statistics, and account administration |

Public signup creates ordinary accounts. Creating a league grants commissioner authority only in that league. It never grants staff or superuser status. Provision the meta commissioner with `createsuperuser`; shared source edit permissions cannot be delegated by assigning ordinary staff model permissions.

## Commissioner tools

Use **Commissioner** for invitations, scoring, conference selection, schedule generation, and lineup locks. Choose conferences before drafting or assigning players. Finish inviting teams before creating a schedule; a generated schedule closes joining so no member is left unscheduled.

Under **Joining**, choose private or public and set the team limit (2-32). Private is the default. Public leagues appear on the home page and `/public-leagues/` while they have open places. Only the league name, sport, season, conferences, and team count are advertised; league content requires membership.

Under **Invite friends**, leave **People who can use this link** blank for a reusable link, set it to 1 for an individual link, or enter another limit. Copy the generated link and send it to friends. Each friend signs in or creates an account and chooses a team name. Links expire after the selected number of days and can be revoked. Public joins and invitation joins share the same team limit; neither can overfill the league. Draft creation, a generated schedule, archive, suspension, or starting play closes joining.

Use **Manage teams** for roster access, team names, manager replacement, and weekly lineup corrections. Reassign a manager to preserve a team's existing results. Team deletion is limited to setup before a draft or schedule exists.

Use **League controls** for feature switches, roster locks, naming, commissioner transfer, archive, and reset. Archive preserves viewing while blocking changes. A reset requires the exact league name and an audit reason; it preserves members, source facts, and the audit trail.

**Export league data** includes public league configuration, draft picks, scoring corrections, coach snapshots, playoff results, announcements, trade listings, and waiver priorities. It includes only the requesting commissioner's own claims and balance. Other managers' bids, personal notifications, and draft preparation are excluded. Use a complete private database backup for a restorable site snapshot.

For a league without a draft, use the team selector on **Players** to assign available players, then choose **Start without a draft** in league controls. Starting play requires at least two teams and a reason. An existing draft must be completed through its draft controls.

Use **Data issues** to report a missing athlete, source link, position, photo, or logo. Reports are visible within the submitting league and in the meta review queue. Resolution records a source reference and explanation; submitting or resolving a report never silently edits shared facts.

Draft tools support commissioner picks, pause/resume, a reasoned undo, and optional autopick. Commissioners can approve or veto pending trades with an audit reason. Local stat disputes cover incorrect or missing player lines for an imported real game; source-wide corrections belong to meta maintenance.

### Draft pick timer

Enable **Draft clock** in **League controls**, then use **Pick timer settings** in the draft room. Set 15-3600 seconds per pick, or 0 to turn the timer off. Saving a new duration resets the current turn to that duration. Pausing preserves the remaining time; resuming restores it. Undo pauses the draft and gives the restored turn a full timer. A new manual or automatic pick starts the next timer.

The draft room shows the deadline and a countdown. Viewing or refreshing a page never makes a pick. An expired turn waits for the operator's processor, so a delayed processor does not imply that a player has already been selected. Run one processing pass locally with:

```text
uv run python manage.py tick_drafts
uv run python manage.py tick_drafts --league 5 --iterations 60 --interval 1
```

The second command polls one league for a bounded number of iterations. Run the processor only while timers should advance; no hosted worker is configured. Each observed turn can produce at most one pick, even if processors overlap or a manager submits a pick at the same time. Timeout picks use the on-clock team's private queue, then recorded season points and names, while preserving enough eligible players to finish the draft. A disabled queue is ignored. Commissioner autopick permission is separate from the configured timer. Demo, archived, suspended, and disabled-clock leagues cannot receive timeout picks. Automatic picks have a system audit record without attributing the action to a user.

Open **Coaching staff** to roster one school after league play starts. Each school win earns the configured coach points. The available slot represents the program; no individual employee identity is guessed. Existing named coach assignments retain their names, IDs and recorded ownership until released. Commissioners can select a fantasy team when assigning staff and can drop another team's assignment within their league.

`setup_catalog` and verified `discover_catalog` application supply school coaching slots automatically. The 2026 catalog provides 96 baseball and 97 softball slots. Repair a catalog missing slots from its established annual memberships with:

```text
uv run python manage.py sync_program_coaches --season 2026 --sport all
uv run python manage.py sync_program_coaches --season 2026 --sport softball --conference liberty
```

The command uses local catalog facts without HTTP, does not change named coaches or fantasy ownership, and preserves existing slot IDs when repeated. It excludes sample programs, unknown opponents, and mismatched membership sports. Another season needs its own verified annual memberships before its coaching pool becomes available.

Disabling the coaching staff feature freezes started weeks, then releases current coach roster entries. Historical coach snapshots retain their points. Future lineups have no coaching staff until the feature is enabled and a school is acquired again.

## Notifications and trade block

Open **Inbox** for personal draft-turn and trade notifications. **Notification settings** can mute each category within that league. Commissioners can post announcements from the inbox; all current members can read the announcement board even if they mute announcement alerts. Reading another manager's inbox is not part of commissioner or site inspection.

Lineup reminders are created by an explicit local processor, without external messages:

```text
uv run python manage.py send_lineup_reminders --hours 24
```

Repeated runs deduplicate each team's reminder for a week's actual midnight lock. Notifications created during a failed draft, trade, or announcement transaction roll back with the source operation.

One command can process draft clocks, due waivers, and reminders together:

```text
uv run python manage.py run_league_jobs
uv run python manage.py run_league_jobs --iterations 3600 --interval 1
```

Use repeated `--league ID` to limit a run. Every iteration rechecks league state and the observed deadline under a write lock. A run is bounded; no background service starts from a page request. Configure a persistent host process when deployment resumes. Playoff finalization remains a separate commissioner decision after reviewing source completeness.

Open **Trade block** to advertise current roster players and positions wanted. Only a team's current manager can edit its listings. Listings disappear when a player leaves that team. **Propose trade** opens the trade form with that player and manager selected; completing the trade still validates both current rosters.

## Meta commissioner

Open `/site-admin/` to search and inspect leagues. Inspection does not grant manager access to another person's private draft queue. Site actions can suspend/restore changes, archive/reopen a league, or recover commissioner ownership to an active member. Every action requires a reason.

`/admin/` permits meta-only account and shared catalog maintenance. Fantasy model views are read-only; use league operations for changes so authorization, history, and audit rules are enforced.

## Catalog automation

Use [catalog-maintenance](../skills/catalog-maintenance/SKILL.md). Start with a verified backup and a read-only audit. Review failed sources, identity ambiguity, pending positions, membership changes, and roster differences before applying updates. Successful sources may be retained even when another source fails; use the report to establish coverage.

All member identity and season checks are reproducible code. Recovery uses official school biographies or fresh browser-rendered public pages. Unavailable positions can be retained explicitly as pending with the opt-in flag; unverified positions are not draft eligibility.

## Demo maintenance

```text
uv run python manage.py seed_demo
uv run python manage.py seed_demo --reset --league-id ID --seed 2026
```

Repeat `--league-id` to reset both sample leagues. The seed controls reproducible simulated drafting. Reset refuses non-demo IDs and preserves public demo league URLs.

## Backup and restore

```text
uv run python manage.py backup_catalog --output .local/backup-unique-name.sqlite3
```

Keep backups private: they contain accounts and private league data. Stop all application/ingestion writers before restoring a complete verified backup to the configured database path. Restore the matching application revision and run integrity checks. Do not reverse irreversible normalization migrations.

For isolated source backtests, set `FANTASY_DATABASE_PATH` to a separate database before migrating/seeding/importing. An empty database needs source configuration and rosters before game imports. Do not point validation runs at the hosted database.

## Tests

Use `--settings=fantasy_baseball.test_settings`; it supplies non-production keys, an isolated test database, fast password hashing, and logging that does not pollute runtime files. Captured source replay needs no live network. Browser recovery needs the optional development dependency group and an installed Chromium/Chrome/Edge browser.
