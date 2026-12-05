# Live season simulation engine

- Each simulation uses a new database under `.local/simulations/<name>/`. Creation writes an instance marker and migrates an empty database. It copies no project accounts, fantasy leagues, rosters, schedules, or game logs.
- `fantasy_baseball.simulation_settings` requires that marker and its exact database path before Django opens the database. The instance accepts loopback connections and loopback host names. Session and CSRF cookies include the simulation name.
- The first worker phase discovers official school rosters through fresh source requests. Daily work then discovers that date's schedules and imports statistics from the discovered box scores. Captures and request journals are evidence; they do not supply a cached season replay.
- Historical endpoints expose current revisions of past rosters and games. The simulator releases published final results at the end of their source game date. It cannot recover original publication delays, historical website revisions, or unrecorded roster changes.

## Business time

- `fantasy_baseball.clock.now()` and `localdate()` use an explicitly bound aware instant. Ordinary application requests fall back to Django's real clock.
- Simulation middleware loads the one committed run instant once per request. A request header, query parameter, or form cannot set it. Worker phases bind that same persisted instant through a context variable.
- Roster acquisitions/releases, invitations, fantasy activity, draft timers, waivers, lineup locks, reminders, and playoff decisions use business time. Authentication, session expiry, throttle windows, source retrieval journals, and worker leases use wall time.
- Callable model defaults changed without rewriting existing timestamps or historical migrations.

## Daily phases

1. At 00:00, freeze started weeks and run due league jobs.
2. At 09:00, run manager requests. Keeping these changes after midnight preserves ownership intervals at the lineup cutoff.
3. At 23:59:59, discover the day's live schedules and import their available box scores.
4. Run due league jobs, then the remaining manager requests.
5. Check application invariants and save the completed day checkpoint.

- The next phase is persisted after each success. A failed or partial source phase leaves the day unfinished. Resume continues from that phase and never rewinds time.
- Source coverage failures produce `partial`. Failed application stages or invariant checks produce `failed`. Explicit partial-source approval can permit independently validated source data; it cannot waive application failures.
- `ActionEvent` commits a manager's HTTP callback and stable retry key in the same transaction. Repeating a completed key returns its stored result; changed inputs fail. An exception rolls back the action and its event.
- A worker holds an exclusive operating-system file lock across its batch. Network requests run outside database transactions. Short database transactions persist phase transitions and action results.
- A pause finishes the current phase. Startup recovery clears a crashed worker's lease only after acquiring its operating-system lock; it preserves the date and unfinished phase.

## Local commands

```text
uv run python manage.py create_simulation --name season-2026 --season 2026
uv run python manage.py create_simulation --name liberty-check --conference liberty --sport baseball --teams-per-league 2 --roster-size 4 --start 2026-01-01 --end 2026-01-03
uv run python manage.py serve_simulation --name liberty-check --port 8775
```

- Run these commands from the project root. Open `http://127.0.0.1:8775/simulation/` after the launcher prints the address. The launcher starts the local server and its worker together; it does not queue source work by itself.
- Review Setup before starting. Setup locks when roster discovery is queued. Select **Discover rosters and prepare leagues**; after preparation completes, choose the next date or **Run dates**. **View as** opens the normal site as one of this instance's synthetic managers.
- **Pause** stops after the current phase. **Resume** continues the unfinished phase or remaining queued dates. A completed target waits for another date selection. A completed season remains complete.
- A source review stops in `partial`; inspect its day report and the source errors. Fix the source and resume, or explicitly choose **Continue with available sources** to retain the gaps. That approval cannot bypass a failed application check.
- A saved application failure keeps the control page available and waits for operator action. Inspect the error before resuming. After changing code, stop and restart the same launcher to load the fix, then resume from the page. Completed actions and days remain committed.
- Ctrl+C stops the server and worker. Restart `serve_simulation` with the same name and port to recover the existing workspace. A pending pause is acknowledged after confirming no old worker holds its process lock. Creating that name again is refused.
- The launcher and worker have bounded lifetimes: `serve_simulation --iterations 3600 --interval 1` is the default polling limit. If either child exits, the launcher stops the other. Restart the launcher when that limit ends. An invalid marker, inaccessible database, or other failure that could not be saved to the run still stops the worker.
- Inspect `.local/simulations/<name>/worker.log`, `server.log`, and `artifacts/run-<id>/engine.jsonl` for process errors and phase history. Individual day pages provide a JSON report; source summaries reference immutable command reports and request journals.
- Existing names are refused, including empty directories. Failed setup preserves its workspace and `creation.log` for inspection.
- Creation makes no source requests. The control page queues preparation separately; the local launcher starts the server and worker with `instance_environment(workspace)` and dedicated settings.
- Direct worker options are `--bootstrap`, `--until YYYY-MM-DD`, `--iterations`, `--interval`, and `--max-days`. Run them only in a child process with the marked environment returned by `instance_environment(workspace)`. The launcher scopes these environment settings to its children; ordinary management commands retain their configured database. Batches contain at most 31 days; worker polling is also bounded.
- The first fantasy week defaults to the first Monday after the simulation starts. Explicit first weeks must also be later Mondays; regular weeks must end within the season.
- `--allow-partial-sources` retains explicit coverage gaps. `--allow-unknown-positions` permits sourced `UNK` athletes, who remain ineligible for drafting and roster acquisition.

## Control API

- `queue_bootstrap(run_id)`, `queue_advance(run_id, until)`, `pause_run(run_id)`, and `resume_run(run_id)` perform short control updates without HTTP source work.
- Workers execute `bootstrap_run(run_id)` and `advance_batch(run_id, max_days=1)`.
- `simulation.isolation.current_run()` validates the instance before returning its unique run. Middleware exposes it as `request.simulation_run` and exposes its instant as `request.simulation_current_at`.
- Public configuration is validated by `simulation.workspaces.validate_config`. Preparation phases are stored separately under internal configuration keys. A prepared run's source scope cannot be silently replaced.
- Per-day summaries, stable manager events, source reports, response hashes, request journals, and `artifacts/run-<id>/engine.jsonl` retain the evidence for failures and retries. These files remain ignored local artifacts.
