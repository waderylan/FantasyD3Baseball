# Season roster supplements

Official season statistics can identify athletes absent from a published roster.
The supplement command requires a complete name, a positive appearance count,
and a same-school biography link with a consistent player ID.

```powershell
uv run python manage.py sync_roster_supplements --season 2026 --sport all --conference all --capture-dir .local/source-cache --report .local/roster-supplements.json --dry-run
```

- Select a smaller scope with repeated `--team` or `--conference` options.
  Annual conference membership determines the available programs.
- Source discovery checks official school statistics endpoints and verifies the
  requested year and sport in the page heading. A different season cannot
  supply identities. Unsupported layouts and unavailable sources remain errors.
- The exact linked biography supplies position and photo evidence. When that
  evidence is unavailable, `--allow-unknown-positions` permits an explicit `UNK`
  record with no inferred photo. These players remain ineligible for drafting.
- Existing named identities, positions, photos, and history are preserved.
  Verified biographies can fill pending positions. Staff biographies never
  become unknown-position players.
- Source-ID-linked display variants appear under `alias_candidates` for review.
  The command does not rename established athletes or infer nickname matches.
- Reports retain source URLs, response hashes, unresolved rows, player IDs, and
  biography outcomes. Verified additions can succeed while other source rows
  remain unresolved; an incomplete report exits with status 1.
- Remove `--dry-run` to apply verified additions. Changes for one team commit
  atomically. Repeating the command preserves the same player identities.
- Set `FANTASY_SOURCE_OFFLINE=True` to use captured sources without network
  access. Missing biography captures remain unverified position evidence.

## 2026 replay

The [public source report](roster_supplements2026.json) records the isolated
catalog import across all 193 annual baseball and softball memberships.

| Check | Result |
| --- | ---: |
| Complete official rosters imported | 191 |
| Roster sources blocked | 2 NJCU programs |
| Players from complete rosters | 5,816 |
| Official season-statistics programs parsed | 189 |
| Statistics sources blocked | 4: Sage and NJCU, both sports |
| New played-athlete identities imported | 43 |
| Existing identities retained through explicit season-ID mappings | 57 |
| Final catalog players | 5,859 |
| Players with unverified positions | 49 |
| Stored headshot URLs | 5,723 |
| Statistics rows without a unique verified biography identity | 93 across 21 programs |

All 43 additions use `UNK`: their played appearances and source identities are
verified, while their requested-season positions remain unavailable. They join
six players with unresolved positions from the complete rosters. The 57
position-bearing biographies belong to existing 2026 athletes; they are not new
players or position enrichments. Eastern Mennonite accounts for 28 baseball and
13 softball mappings; Randolph-Macon accounts for 16 softball mappings.

Those school statistics pages link current biography IDs. The same biography's
structured season selectors explicitly map the requested year and sport to the
existing historical player ID. Imports require a unique selector whose visible
year and JSON year agree. The report retains both IDs, the original link and
the biography response hash. Name similarity cannot establish this mapping.

The final catalog contains 3,822 baseball and 2,037 softball players. Every row
has a source ID and source URL. The North Park source identity `7071` remains
one athlete, **LeBaron Lee Jr.**, after the authoritative roster replay.
Missing roster members and failed statistics sources remain explicit report
gaps; this replay does not establish complete season-statistics coverage.
