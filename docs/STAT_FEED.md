# Personal statistics feed

- **Follow** on a player analysis page saves that source player to **My feed**. A fantasy team is not required. Follows and saved searches belong only to the signed-in account.
- **Save search** on Statistics preserves its validated filters and columns. The confirmation form names the search and controls new-match alerts.
- Select a league in My feed to see that league's ownership, scoring, and available queue/add/waiver actions. Every mutation rechecks membership, player eligibility, ownership, feature settings, and league state.
- Following a player does not change the private watchlists or queues inside any fantasy league. Shared statistics never include private league corrections.
- Updates appear after newly imported player games or new saved-search matches. Existing matches form the initial search baseline. Repeating a processor batch does not duplicate alerts.
- Viewing a feed, search, or profile never processes source data, sends an alert, or marks an update read.

## Local processing

```text
uv run python manage.py serve_leagues
```

- The launcher supervises the local web server, timed league processor, and a separate statistics-alert processor. Catalog-wide search calculations do not run in the draft worker.
- Search ranking runs outside the short write transaction which commits alert events and compares its saved cursor. A changed or deleted search invalidates the prepared plan.
- Source newness uses committed game identities. A final source watermark check rejects a plan when an import commits while it is being calculated; imports with an earlier retrieval timestamp remain eligible on the next batch. Future games remain pending until the application date reaches them. Verified sport/season/program boundaries still apply.
- Alerts cover newly imported games. Correcting an existing game's statistics updates research totals without producing another new-game alert. Missing or malformed source data does not become a fabricated zero or an alert.
- Source imports still run through the existing catalog-maintenance commands. This processor uses only stored source facts and has no email, SMS, push, deployment, or hosted scheduling dependency.
- Run a single alert batch independently with `uv run python manage.py process_stat_alerts`. Optional arguments are `--owner ID`, `--limit 25`, `--iterations 1`, and `--interval 30`.

## Checks

```text
uv run python manage.py test competition.test_stat_feed competition.test_serve_leagues --settings=fantasy_baseball.test_settings
```

- Tests cover accounts without fantasy teams, private follows/searches, CSRF and POST requirements, source-event deduplication, threshold entries, business-time visibility, and explicit league boundaries.
