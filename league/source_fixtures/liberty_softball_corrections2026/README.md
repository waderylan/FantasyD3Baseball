# Reviewed Liberty softball opponents, 2026

- Seven Liberty calendar events name the wrong opponent. Their primary box scores and the school's native schedule and box scores agree on the corrected opponent, date, and final score.
- `manifest.json` pins each original event, participants, scores, date, start time, calendar URL, school hosts, and primary box URL. Only that exact 2026 softball context receives the correction. Changed facts require another review.
- Each correction retains the original opponent metadata and reviewed facts in `source_details.reviewed_fixture_correction`. Schedule refreshes update the existing event row and preserve its primary key.
- Primary box responses are checksum pinned and must pass independent published totals before import. The fixture manifest also captures native schedules and independently validated native boxes. Four St. Lawrence events have a second school's schedule corroboration.
- The two March 25 St. Lawrence opponents and the two March 26 opponents were swapped in the conference feed. Scores, times, and box URLs identify the actual games; the school schedules independently establish their opponents. This review does not authorize changing unrelated event facts or treating two different schools as aliases.
- Event `liberty:softball:68281` has a separate label review. Ithaca's and Wisconsin-Platteville's official schedules and native boxes establish the same March 19 game and 6–0 score. Only this exact reviewed event receives the published `Pioneer` alias; the school has no new global mascot alias.

Replay with:

```powershell
uv run python manage.py test league.test_liberty_softball_corrections --settings=fantasy_baseball.test_settings
```
