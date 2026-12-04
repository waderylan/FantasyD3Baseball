# School label validation

The [2026 replay report](school-label-replay2026.json) rechecks every failed parse or recovery context from the completed two-cohort source audit. Its 514 contexts cover both sports and all ten conferences. Source responses are captured official pages; the catalog opens with SQLite `mode=ro&immutable=1`, and offline mode blocks HTTP. The report records code/catalog fingerprints, source checksums, input-ledger checksums, and each outcome.

| Check | Contexts passing |
| --- | ---: |
| Box-score parsing | 392 |
| Calendar date, participants, and final scores | 381 |
| Independently extracted published totals | 381 |
| Complete imported-team roster identity | 229 |

All 514 contexts previously failed in parsing or recovery. The 229 completed validations are additional accepted contexts; they do not imply 229 distinct real games. The report is a targeted follow-up, separate from the frozen whole-season audit. It deliberately uses the same 5,859-athlete catalog snapshot to isolate label changes; subsequent roster corrections need their own replay.

Verified athletics-host aliases cover publisher abbreviations, school names, precise Statcrew spellings, and qualified school mascots. Generic cleanup removes sport, season, and ranking decorations and normalizes standard parenthetical state spellings. It does not use fuzzy names or choose a school by token overlap. Campus qualifiers and the known two opponents still constrain every label.

The [captured regression manifest](../../league/source_fixtures/school_labels2026/manifest.json) includes 53 official contexts: 45 complete parser/calendar/independent-total checks, four explicit downstream scoring or pitching rejections, and four wrong-opponent or campus rejections. Providence, RI, and Rhode Island labels share the verified Providence host; Charlotte labels remain separate. Centenary's New Jersey host recognizes NJ and New Jersey without accepting Louisiana. Correcting a label does not waive a different source inconsistency. NJCU roster retrieval remains unavailable; a recognized table label does not create athletes or grant draft eligibility.

The separate [accepted-context regression assessment](school-label-accepted-regressions2026.json) checks all 53 previously accepted contexts involving the nine hosts that gained qualified aliases. All 53 pass parsing, calendar checks, independent totals, and strict roster preparation with unchanged published totals. The captured sources and immutable catalog are unchanged; this assessment performs no HTTP or database writes.

Run the captured checks without network access:

```text
uv run python manage.py test league.test_captured_school_labels --settings=fantasy_baseball.test_settings
```

Use `audit_game_sources` with the explicit season, sports, conferences, and capture directory for a complete replay. Keep successful parser checks, complete roster identity, actual database imports, and cumulative season agreement as separate measurements.
