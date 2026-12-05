# SCIAC 2026 sources

These 33 public source responses were captured from the official SCIAC site. SHA-256 metadata accompanies each compressed response. `manifest.json` records exact URLs, requested season, full-feed counts, errors, and sampled games.

- Baseball membership: nine programs, verified against the official 2026 baseball standings.
- Softball membership: eight programs, verified separately against the official 2026 softball standings. Caltech and Azusa Pacific are absent.
- Baseball calendar: 286 source rows, 281 parsed events, five identical-opponent events rejected; 269 finals, 262 with box-score URLs.
- Softball calendar: 259 source rows, 257 parsed events, two identical-opponent events rejected; 241 finals, 240 with box-score URLs.
- Both 2026 cumulative pages parse hitting and pitching totals for every verified program. These published pages differ from some standings totals; they are separate source observations.
- Twenty-five sampled boxes cover all 17 SCIAC programs and dates across the season. Twenty-four match calendar final scores and the independent published-total reader. La Verne at CMS event `60184` remains rejected because a home run follows an unidentified pitching change.
- Full-feed regressions preserve local dates when UTC falls on the next day, neutral orientation, sport namespaces, and doubleheader numbers. All tests replay offline.

The source audit validates full calendar discovery and sampled box-score formats. It does not establish complete season statistics or resolve missing roster identities.

Run `python manage.py test league.test_sciac_sources --settings=fantasy_baseball.test_settings` for the offline regressions. Restore these captures with `restore_source_cache --manifest league/source_fixtures/sciac2026/manifest.json --cache-dir PATH` for command replay.
