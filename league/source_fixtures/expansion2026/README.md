# Additional official 2026 conference sources

- Scope: six NCAA Division III conference organizations, with baseball and softball membership verified separately from official 2026 standings.
- Captures: 12 standings pages, 12 calendar configuration pages, 12 complete calendar API responses, and 12 sample school rosters. Each response has its source URL, request URL, retrieval timestamp, and SHA-256 digest.
- Offline verification: `uv run python manage.py test league.test_catalog_expansion` replays all 48 captures, checks registry membership against standings, checks calendar school hosts, and runs roster autodiscovery for each conference and sport.
- Live roster checks: the manifest records all 115 memberships checked with parser revision `dfe3bb4`. Of those, 105 complete school rosters parsed successfully. The committed roster captures cover one successful school per conference and sport; they do not replay all 105 live checks.
- Full calendar replay covers 3,613 fixtures across January 1–December 31, 2026. Box-score and cumulative-statistics coverage have not been established for these additional conferences.

| Conference | Baseball members | Softball members | Baseball rosters parsed | Softball rosters parsed |
| --- | ---: | ---: | ---: | ---: |
| [ODAC](https://odaconline.com/standings.aspx?path=baseball) | 11 | 11 | 11 | 11 |
| [WIAC](https://wiacsports.com/standings.aspx?path=baseball) | 8 | 8 | 8 | 8 |
| [CCIW](https://cciw.org/standings.aspx?path=baseball) | 9 | 9 | 7 | 6 |
| [Empire 8](https://empire8.com/standings.aspx?path=baseball) | 9 | 12 | 8 | 10 |
| [NJAC](https://njacsports.com/standings.aspx?path=baseball) | 10 | 10 | 9 | 9 |
| [Little East](https://littleeast.com/standings.aspx?path=baseball) | 9 | 9 | 9 | 9 |
| Total | 56 | 59 | 52 | 53 |

- Each sport's exact standings URL and school source URL appear in `manifest.json`; softball membership is never inferred from baseball.
- ODAC softball excludes Hampden-Sydney and Washington and Lee; it includes Randolph and Sweet Briar. Empire 8 softball includes Geneseo, Hartwick, and Nazareth in addition to its baseball schools. WIAC includes UW-River Falls in both 2026 sports.
- Batten University is the current official source name for Virginia Wesleyan. Its historical names remain aliases. The [NCAA directory](https://web3.ncaa.org/directory/orgDetail?id=745) identifies Batten as active Division III; the [official 2025–26 ODAC manual](https://s3.amazonaws.com/odaconline.com/documents/2026/4/9/ODAC_Manual_2025_26.pdf) lists Virginia Wesleyan among its members.

Unresolved live roster sources at capture time:

- Millikin baseball and Carthage baseball/softball: athlete records contain blank positions. Wheaton (Illinois) softball omits positions throughout its roster.
- Carroll softball: the source uses `IN` for an infield position; the captured parser revision rejected it. A subsequent parser change may resolve this source; rerun the source before updating its recorded status.
- Geneseo softball: a roster record uses `Asst.`. Its role needs school evidence before exclusion or a position correction.
- Russell Sage baseball/softball: the conference's school host requires Presto routes; tested route variants returned HTTP errors or a JavaScript challenge.
- NJCU baseball/softball: tested school roster URLs returned a Gameday page without the requested roster heading.

These errors remain in the manifest. Registry membership and parsed calendars do not certify a complete roster or statistics import. No database was changed while collecting this evidence.
