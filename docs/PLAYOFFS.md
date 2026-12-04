# League playoffs

- The commissioner configures 2, 4, 6, or 8 qualifying teams, the last regular-season week, the first playoff date, and ordered seeding tiebreakers.
- Configuration can precede league play. Generating, processing, and resolving the bracket require an active league. Every regular-season week must schedule each team in a matchup or bye before seeds can be frozen.
- Winning percentage ranks teams first; a tie contributes half a win. Available tiebreakers are points scored, head-to-head percentage, wins, and fewest points allowed. Head-to-head applies only when every pair in the tied group played the same positive number of games.
- Remaining seeding ties require explicit qualifying seed choices and an audit reason. Manual choices can reorder statistically tied teams only. Team names and database order never decide real-league ties.
- Six-team brackets give the top two seeds byes. Other sizes use standard seeded elimination brackets. Playoff weeks and matches remain separate from regular-season matchups.
- Generation retains all regular-season records, qualifying seeds, and scoring weights. An existing bracket is returned unchanged; its configuration and recorded results cannot be regenerated.
- Processing scores completed weeks from frozen player and coach lineups, actual shared game logs, league corrections, and excluded dates. It records Decimal points and the player/coach lineup identities once. Later raw-stat, coaching catalog, or scoring changes do not rewrite those playoff results.
- A current scoring week remains pending. A completed equal-point match remains tied until the commissioner selects a participating team and records a reason. Only recorded winners advance.
- Members can read the bracket. Commissioner mutations require authentication, CSRF protection, the enabled `playoffs` feature, and a writable league. Demo leagues remain read-only.

## Manual processing

```text
uv run python manage.py process_playoffs --league 42 --actor 7 --reason "Reviewed completed playoff scoring."
```

- `--actor` must identify the current active commissioner. Repeating the command preserves recorded scores, winners, and audit entries when nothing changes.
- Review source-stat coverage before finalizing points. The command freezes the available scored results; it does not establish that every real-world source game has been published or imported.
- No hosted workflow, scheduler, deployment, or network request runs this command automatically.

## Reset and sample-data integration

- `clear_playoffs_for_reset(league)` is an internal hook for the existing authorized, confirmed competition reset transaction. Keep its returned bracket/result snapshot in the reset audit. It removes protected configuration, tournaments, and postseason-only weeks before the regular schedule is cleared. It is not a member endpoint.
- `seed_sample_playoffs(league)` installs an idempotent planned four-team sample bracket using the sample league's completed regular-season scoring. It rejects non-demo leagues, real conference catalogs, and real roster players. Call it only from trusted sample-data setup; public browsing performs no writes.

## Validation

```text
uv run python manage.py test competition.test_playoffs --settings=fantasy_baseball.test_settings
```

- Tests use independent expected seed layouts and actual hitting logs. They cover byes, balanced and unbalanced head-to-head rules, frozen points, live weeks, completed ties, advancement, repeat processing, commissioner changes, foreign league inputs, CSRF, sample isolation, and protected reset cleanup.
