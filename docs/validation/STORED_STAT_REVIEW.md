# Review identical stored game statistics

```text
uv run python manage.py audit_stat_signatures --season 2026 --sport all --report .local/stat-signatures.json
```

Use repeated `--conference` options to select annual memberships. The command
reads the database without HTTP requests or writes. It groups games by date,
sport and the unordered pair of programs, then compares every stored batting
and pitching statistic and the associated player IDs. Entry timestamps, row
IDs, game numbers and source URLs do not affect the statistics signature.

The report includes game numbers, source URLs, complete stored payloads,
programs without stored player logs and player source identities. Its hashes
describe records within this catalog; they are not portable physical-game IDs.

Equal statistics request review. They do not establish that two games are the
same event. Legitimate doubleheaders can have identical statistics. Findings
therefore leave both games intact, exit successfully and authorize no repair.
Compare official school schedules, distinct box-score identities and published
cumulative totals before changing anything. Preserve every original source and
archive any confirmed correction through the audited maintenance services.

Run `audit_catalog` for invalid fields, participant boundaries and duplicate
fixture keys. Run this diagnostic to find equal payloads across different game
numbers. Run `backtest_season` against published totals to assess season
coverage. These checks answer different questions; a clean structural audit
does not establish complete or correct season totals.

## Captured 2026 baseline

The frozen 4,610-game import baseline has five review groups:

| Sport | Date | Stored games | Programs |
| --- | --- | --- | --- |
| Baseball | March 7 | 996, 997 | Keene State / Cal Lutheran |
| Softball | March 12 | 3153, 3154 | Vermont State Castleton / Gwynedd Mercy |
| Baseball | April 16 | 1491, 1492 | WPI / Roger Williams |
| Softball | April 18 | 3760, 3764 | Emerson / Springfield |
| Softball | May 7 | 3347, 3348 | Rhode Island College / Eastern Connecticut |

The [read-only report](stat_signatures_baseline2026.json) retains the signatures
and complete stored records for review. Source investigation and cumulative
comparisons determine which source records need correction. No game is removed
by this diagnostic. The baseline remains immutable while repairs are evaluated
on a separate copy.
