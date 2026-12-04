# Official conference source fixtures

These 48 public captures cover ODAC, WIAC, CCIW, Empire 8, NJAC, and Little East: twelve sport-specific standings pages, twelve calendar configuration pages, twelve full-year calendar API responses, and twelve sample school rosters. Metadata records source/request URL, retrieval time, and SHA-256.

```text
uv run python manage.py test league.test_catalog_expansion --settings=fantasy_baseball.test_settings
```

The test checks registered membership against official standings, calendar school hosts, and roster autodiscovery for each conference and sport. Baseball and softball memberships are independent.

| Conference | Baseball members | Softball members |
| --- | ---: | ---: |
| ODAC | 11 | 11 |
| WIAC | 8 | 8 |
| CCIW | 9 | 9 |
| Empire 8 | 9 | 12 |
| NJAC | 10 | 10 |
| Little East | 9 | 9 |
| Total | 56 | 59 |

The complete [roster audit](../roster_audit2026/README.md) provides all-school replay and exact unresolved positions. NJCU remains unavailable in both sports. The [game audit](../../../docs/validation/GAME_COVERAGE.md) records bounded box-score validation across all twenty conference/sport feeds. Membership or calendar replay alone does not establish complete season statistics.

Each sport's exact official standings and school URLs appear in `manifest.json`. ODAC softball includes Randolph and Sweet Briar; Empire 8 softball includes Geneseo, Hartwick, and Nazareth. Batten University's official name and aliases are sourced in the registry; baseball and softball remain distinct programs.
