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
