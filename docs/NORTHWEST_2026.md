# Northwest Conference, 2026

The official [baseball standings](https://nwcsports.com/standings.aspx?path=baseball) identify nine programs. The separate [softball standings](https://nwcsports.com/standings.aspx?path=softball) identify eight; Whitman is absent from softball.

`league/catalog_northwest.py` contains the verified membership, school identities, source routes, aliases, and one position correction. `league/source_fixtures/northwest2026/manifest.json` indexes 45 captured official responses with source URLs, retrieval times, and checksums. No accounts, fantasy leagues, or databases are included.

| School | Baseball players | Softball players | Athletics host |
| --- | ---: | ---: | --- |
| George Fox | 47 | 27 | `athletics.georgefox.edu` |
| Lewis & Clark | 30 | 26 | `golcathletics.com` |
| Linfield | 41 | 24 | `golinfieldwildcats.com` |
| Pacific | 54 | 33 | `goboxers.com` |
| Pacific Lutheran | 37 | 30 | `golutes.com` |
| Puget Sound | 48 | 22 | `loggerathletics.com` |
| Whitman | 39 | — | `whitmanblues.com` |
| Whitworth | 44 | 27 | `whitworthpirates.com` |
| Willamette | 34 | 21 | `wubearcats.com` |
| **Total** | **374** | **210** | **584 players** |

- All 17 requested-season rosters parse with explicit positions and stable source identities. They supply 582 portrait URLs; Pacific baseball and Willamette baseball each have one player without a published portrait URL.
- Pacific Lutheran lists Aby Redwine, source ID `15145`, with an empty position. Her [official 2026 biography](https://golutes.com/sports/softball/roster/aby-redwine/15145) explicitly lists Utility. The registry correction maps that published position to the shared `IF` fantasy classification and retains the biography checksum.
- Willamette publishes the [baseball roster](https://wubearcats.com/sports/bsb/2025-26/roster) and [softball roster](https://wubearcats.com/sports/sball/2025-26/roster) under Presto academic-season routes. The requested season is checked against the actual page heading. Exact reviewed routes apply to 2026 only.
- The official Lewis & Clark and Whitman redirects are captured and limited to those schools. Carroll's `gopios.com` and Lewis-Clark State's `lcwarriors.com` remain separate institutions.

## Discovery and schedules

The captured [CMS baseball schedule](https://cmsathletics.org/sports/baseball/schedule/2026) links to Whitworth and George Fox. Its separate [softball schedule](https://cmsathletics.org/sports/softball/schedule/2026) links to Linfield, Willamette, and George Fox. Official Northwest standings establish conference membership independently of these opponent links.

All 17 school schedule pages identify 2026 and the requested sport. Their URLs and box-score link counts are retained in the manifest. Conference calendars use the shared Sidearm responsive adapter:

| Sport | Calendar fixtures | Final | Final with box-score URL | Cancelled | Postponed | Other published fixtures |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseball | 259 | 245 | 245 | 2 | 2 | 10 |
| Softball | 224 | 219 | 218 | 2 | 0 | 3 |

- The calendar window is January 1–December 31, 2026. Both snapshots parse without quarantines and preserve distinct doubleheader games: 79 second games in baseball and 96 in softball.
- Softball event `northwest:softball:57344`, Willamette at Trinity University (Texas) on March 1, has a final result without a conference box-score URL. It remains a coverage gap.
- Calendar replay verifies fixture parsing. These captures do not establish complete game-stat imports, box-score parser coverage, cumulative-stat agreement, or a completed season simulation.

## Verification

```text
uv run python manage.py test league.test_northwest_sources --settings=fantasy_baseball.test_settings --noinput
```

Seven captured-source regressions cover both membership lists, all 17 rosters, Willamette's thumbnail/name and mobile-label format, the Pacific Lutheran biography correction, both calendars, all school schedules, the CMS discovery links, and school redirect boundaries. Use the shared catalog maintenance workflow for previews, imports, and audits. This evidence collection makes no database changes.
