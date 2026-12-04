# Official source captures

`2026/manifest.json` defines offline checks for four conferences in baseball and softball:

- Eight official roster pages, with player and headshot counts.
- Eight complete 2026 calendar API responses, with fixture, result, box-score, and doubleheader counts.
- Sixteen HTML box scores, with batting and pitching totals checked against their source table footers.
- Eight published conference season statistics pages, retained as independent cumulative totals.

Every compressed response has a `.source.json` record containing the original URL, retrieval timestamp, and SHA-256 of the uncompressed response. Replay validates the digest before parsing.

```text
uv run python manage.py backtest_sources
uv run python manage.py backtest_season --season 2026 --sport baseball --conference liberty --capture-dir .local/sources --report .local/season-audit.json
```

The offline cases verify the captured formats. Full calendar discovery does not establish that every box score imports successfully. `scrape_stats` reports every omitted game and exits with an error when any source fails; `backtest_season` compares imported games and statistics with separately published season totals.

Fresh source captures belong under `.local/`. Repeated commands reuse verified captures; `--refresh` updates them. Capture requests pause between downloads and use timeouts and size limits.

Use `discover_catalog --season YEAR --sport baseball|softball --conference SLUG --capture-dir .local/sources --output .local/catalog.json` for annual membership and roster discovery. The command follows the official standings year selector and verifies each roster's season. `--apply` imports only a fully resolved conference. Review membership removals before adding `--allow-removals`.
