# Local season simulator

- Start from the repository root with the local environment configured as described in [README](../README.md#run-locally).
- Each named run gets an empty database under `.local/simulations/<name>/`. It has its own accounts, leagues, clock, source reports, and captures. Creation copies no root data and makes no source requests.
- The simulator uses live official websites. Captures record evidence and debugging output; they are not a cached season replay. Deployment and hosted CI remain deferred.

## Create and serve

- For the full configured 2026 scope—14 conferences, both sports, January 1 through December 31—omit `--conference`:

```text
uv run python manage.py create_simulation --name season-2026 --season 2026 --sport all --seed 2026 --first-week-date 2026-02-02 --regular-weeks 16
uv run python manage.py serve_simulation --name season-2026 --port 8775
```

- For a smaller SCIAC run through the first February scoring week:

```text
uv run python manage.py create_simulation --name sciac-smoke-2026 --season 2026 --conference sciac --sport all --start 2026-01-01 --end 2026-02-08 --teams-per-league 2 --roster-size 8 --seed 2026 --first-week-date 2026-02-02 --regular-weeks 16
uv run python manage.py serve_simulation --name sciac-smoke-2026 --port 8775
```

- Open [http://127.0.0.1:8775/simulation/](http://127.0.0.1:8775/simulation/). Choose another port if one is occupied.
- `serve_simulation` runs the loopback server and worker together. Ctrl+C stops both. Run the same serve command to reopen the existing instance; completed checkpoints are preserved. Creation requires a new, unused name.
- Repeat `--conference SLUG` to select several conferences. Use `--sport baseball` or `--sport softball` for one sport. The default is both sports and every configured conference.
- Roster discovery stores published height, weight, hometown, and detailed position alongside stable player IDs. Add `--include-roster-bios`, or select **Read player biographies** during Setup, to fetch individual official profiles as well. This requires additional requests; unpublished fields remain empty. Profile warnings and field counts remain in each discovery report.

## Operate the run

1. Review **Setup** before starting. Dates, conferences, sports, seed, managers per league, roster size, and scoring weeks lock once discovery begins. The first scoring date must be a Monday after the draft/start date.
2. Select **Discover rosters and prepare leagues**. Fresh official standings establish annual membership; verified school sources supply rosters. Game/stat tables stay empty during this step. Accounts, private/public leagues, and drafts are prepared afterward.
3. Watch the current source stage and completed retrieval count. Strict discovery stages all selected sources before applying rosters, so the player count may remain zero while discovery runs.
4. Select **Run Jan 1** (the button shows the next date), or choose a last date and select **Run dates**. The worker advances one day at a time, records manager actions, runs league jobs, imports that day's sources, and checks the result.
5. Select **Pause** to stop between engine phases. An in-flight source phase finishes first. **Resume** continues the stored phase; completed source stages are reused, and failed source stages retry through fresh HTTP.
6. Open a date under **Daily results** to inspect source outcomes, manager actions, and checks. **Download report** saves the day summary. **View as** opens the normal site as a generated manager; actions there change this isolated run.

## Handle incomplete sources

- Default behavior pauses for source review. Inspect the source report before choosing **Continue with available sources**. That explicit approval continues with independently validated source data and retains every missing-program or rejected-game warning.
- To approve partial coverage at creation, add `--allow-partial-sources`. It does not permit application errors or broken invariants to pass.
- For officially published players with unlisted positions, choose **Keep players with unlisted positions** during Setup, or create with `--allow-unknown-positions`. Those players remain unavailable for drafting. Wrong-year and wrong-school sources still fail validation.
- Fresh discovery also checks official requested-season played-athlete links for people omitted from a primary roster. An unavailable biography can yield `UNK` only with that explicit option. Known primary positions stay unchanged. Unsupported supplemental publishers and anonymous rows keep verified primary rosters with a source-coverage warning; they do not establish complete metadata coverage.
- Failed application or invariant checks stop the run. Read the error and worker log, correct the issue, then use **Resume**. A zero-usable-roster bootstrap cannot continue.

## Sources, clock, and reports

- For each date and selected conference/sport, the worker runs the normal `scrape_schedule` command, then `scrape_stats`, with refresh enabled and identical start/end dates. Statistics come only from the actual discovered game box scores. There is no complete-season log preload, synthetic-stat generation, or cumulative-stat backfill.
- Roster supplementation imports identity/position metadata before games, using verified season links and available profiles. It does not import cumulative game points. Use a new instance name to exercise discovery changes against a fresh catalog; completed instances retain their recorded discovery policy and checkpoints.
- Each stored profile field retains the requested season, source URL, response checksum, and published raw value. Missing fields on a later refresh preserve earlier verified values. Profile retrieval uses real wall time; it does not claim those details were available on the simulated date. Completed roster checkpoints retain their original metadata coverage.
- The simulated clock controls fantasy deadlines and actions. Source retrieval timestamps remain real wall time. Future game/stat rows are rejected; public historical pages may still contain later revisions or navigation content in their raw captures.
- Logs: `.local/simulations/<name>/creation.log`, `server.log`, and `worker.log`.
- Evidence: `.local/simulations/<name>/artifacts/run-<id>/`. `engine.jsonl` records phases; `sources/` contains immutable source attempts, request journals, report hashes, and captures. `sources/progress.json` is display-only telemetry.
- Historical sites now expose revised rosters, final results, and incomplete or contradictory records. Fresh HTTP cannot reconstruct original publication delays or every historical roster change. Partial source coverage stays visible in daily reports.
- The [live source proof](validation/LIVE_SOURCE_PIPELINE.md) covers SCIAC baseball on one nonempty date: 11 imported games. It does not establish a completed full-season manager simulation or full-season statistical agreement.
- The [integrated simulator proof](validation/LIVE_SIMULATOR.md) covers 40 daily checkpoints, four fantasy leagues, and both sports. It retains its source gaps and stops on February 9; the rest of the season has not been validated by that run.
