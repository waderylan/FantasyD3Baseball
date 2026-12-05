# SUNYAC 2026 source evidence

- Baseball: seven programs, verified against the official 2026 standings rows.
- Softball: ten programs, verified against the April 18, 2026 Cortland game program standings and all nine opponents explicitly marked SUNYAC on Cortland's 2026 schedule.
- The conference softball standings response is a rejected fixture: its 2026 title accompanies twelve zero-record programs, including future entrants.
- Seventeen official roster captures parse 491 players: 290 baseball and 201 softball.
- Complete conference schedules contain 228 baseball fixtures and 318 softball fixtures. Published statuses include postponed, cancelled, upcoming, and one softball fixture still marked in progress. Those records do not establish missing final results.
- `manifest.json` identifies each original URL, checksum-backed capture, and expected roster count. Captures contain public athletics pages only.
- Replay with `python manage.py test league.test_sunyac_sources --settings=fantasy_baseball.test_settings`.
- Schedule parsing and roster replay do not establish complete imported statistics or agreement with published season totals.
