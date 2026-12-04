# Cross-conference game identity

Game imports keep one shared real game when two selected conferences publish the same fixture. A neutral-site calendar can present its own member as home while the other calendar reverses that presentation. Team names and dates alone cannot establish a match.

An alternate box-score URL may join an existing game only when both current calendar records have the same verified fixture key, UTC start, sport, date, game number, participants, and team-associated final scores. Quarantined, incomplete, or ambiguous calendar evidence is rejected. A differing or missing start time remains a source issue. A recovered primary box score without a matching calendar provenance record also remains unresolved.

The existing game keeps its primary key, original home/away presentation, primary source URL, and valid statistics. A second conference can add its previously omitted team's lines. Any overlapping team's batting or pitching lines must agree exactly. Conflicting alternate lines or winners are rejected atomically, including with `--force`. The primary source URL can still supply a validated correction through its normal import path. Reports include the resulting game ID and the verified mirror key when an alternate source is combined.

The captured regression [crossfeed_identity2026.json](../../league/source_fixtures/crossfeed_identity2026.json) contains the official Liberty and NESCAC calendar records, source URLs, body checksums, and validated player lines for Bates versus St. Lawrence on February 20, 2026. Both calendars identify a 17:00 UTC start and a 12-3 Bates win, with reversed home/away presentation. Importing both records produces one game with 33 batting lines and nine pitching lines; repeating both imports preserves the rows and skips matching statistics.

Run the persistence regressions locally:

```text
uv run python manage.py test league.test_crossfeed_game_identity --settings=fantasy_baseball.test_settings
```

These tests establish matching, rejection, and rollback behavior for the captured fixture and adversarial variants. A complete season import and catalog audit remain separate checks.
