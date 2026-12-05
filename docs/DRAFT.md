# Live draft

- Open **Draft** inside a league. The room updates picks, available players, queues, rosters, and the draft board automatically.
- **Stats** switches between the league season and the preceding season. Last-season rows require a verified career summary or an explicitly linked historical roster identity. Unknown statistics display a dash.
- Select a player's name or **Stats** to open research in the room. **Hitting / Pitching** changes the statistics shown. Select up to two players and choose **Compare** for a side-by-side view.
- Queues belong to the current manager in the selected league. Another manager and an inspecting administrator cannot read them.
- **Turn sound** is optional. A visible turn notice works independently of sound. Search text, filters, open settings, and keyboard focus survive updates.
- **Draft settings** contains the custom order, timer, undo, and optional commissioner autopick. Undo pauses the draft and requires a reason.
- Autopick consumes the manager's private queue, then uses recorded current-season points and verified previous-season points. Source statistics use the selected league's scoring weights. Missing scoring components stay unknown.

## Run locally

```text
uv run python manage.py migrate
uv run python manage.py serve_leagues
```

- Open `http://127.0.0.1:8000/`. The command supervises a development web server, a timed league processor, and a separate statistics-alert processor. It restarts successful worker batches and stops every child if one fails. Ctrl+C stops all three.
- Use `--port 8001` to choose another local port. `--interval` controls the processor interval; `--iterations` controls each bounded batch.
- Logs remain under `.local/league-server/`. Restart the command after editing Python code; the supervised server does not use Django's autoreloader.
- Draft timers must be enabled in **League controls** and configured in the room. The processor handles expired picks, due waiver rounds, and lineup reminders. Viewing a page never makes a pick.
- A plain `runserver` still serves the room and its live updates. Run `run_league_jobs` separately for timed actions and `process_stat_alerts` for personal source updates when using that setup.
- The launcher makes no source requests and does not deploy or connect to a hosted service.

## Validation

```text
uv run python manage.py test competition.test_live_draft competition.test_serve_leagues competition.test_draft_tools competition.test_draft_clock --settings=fantasy_baseball.test_settings
uv run python manage.py test competition.browser_tests.draft_room --settings=fantasy_baseball.test_settings
```

- The browser check uses installed Chrome and an isolated Django test database. It exercises two managers, picks, queues, pause/resume, disconnect recovery, research dialog focus, last-season statistics, and desktop/phone layouts in both themes.
- Browser screenshots are written under ignored `.local/draft-review/`.
