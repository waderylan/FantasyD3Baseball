# Official 2026 roster audit

- All 193 baseball/softball memberships in the ten-conference registry match the 20 official sport-specific standings pages.
- All 191 available complete school rosters replay offline, covering 5,816 athlete identities. Of these rosters, 187 have complete position metadata; four contain six athletes with unpublished positions.
- Wheaton (Illinois) softball: all 19 blank roster positions resolve from the same school's explicit 2026 biography fields.
- Geneseo softball: the 2026 historical biography identifies Kaitlyn Magerle as Student Assistant. Her 2025 pitching position is never substituted for that staff role. The resulting roster contains 21 athletes.
- Russell Sage: official Presto routes identify the 2026 baseball and softball rosters, with 39 and 22 athletes. Browser recovery can render a JavaScript challenge in a fresh public browser context; cookies and storage are discarded.
- Pending position IDs: Millikin baseball 12068; Carthage baseball 17479; Carroll softball 17004; Carthage softball 17401, 17403, 17410. Each linked school biography was checked. `--allow-unknown-positions` preserves these exact identities as `UNK`; strict runs reject the incomplete position metadata. No position is guessed.
- NJCU baseball and softball: all captured school roster routes redirect to `https://keanathletics.com/` and return Gameday. These two rosters remain blocked. Public NJCU game-program PDFs were inspected but do not establish a complete current roster: the softball program contains apparent prior-season class data and an additional athlete absent from the indexed roster. They are not imported as verified rosters.
- `manifest.json` preserves each requested URL, redirect destination, retrieval timestamp, response digest, official membership labels, per-school counts, exact pending athlete identities, biography evidence, and unresolved source errors. Compressed response bodies support offline replay. An audit run never writes model records.

Run the audit for another season using the same source checks:

```text
uv run python manage.py audit_roster_sources --season 2026 --capture-dir .local/roster-audit --report .local/roster-audit.json --allow-unknown-positions --fixture-dir league/source_fixtures/roster_audit2026
uv run python manage.py test league.test_roster_recovery --settings=fantasy_baseball.test_settings
```

The audit exits with an error when a roster is blocked or contains pending positions. Review the JSON report before any separate import. Omit `--allow-unknown-positions` to require every athlete's position. Public browser rendering requires the optional development dependencies (`uv sync --group dev`) and an installed Playwright Chromium, Edge, or Chrome browser.
