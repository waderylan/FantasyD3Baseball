# Reviewed official fixture identities

The fixture bundle contains 33 captured official responses and 11 conference contexts for the 2026 season. SHA-256 metadata validates every response. The manifest identifies exact calendar events, scores, start times, school hosts, URLs, and independent native school evidence.

| Sport | Conference | Official fixture | Reviewed calendar action |
| --- | --- | --- | --- |
| Baseball | Little East | Keene State at Cal Lutheran, March 7 | Alias event 62275 to 61092; native Keene boxes 13998/13999 and Game 1/Game 2 schedule links establish two games. The 5 pm fixture receives ordinal 2. |
| Baseball | NEWMAC | WPI at Roger Williams, April 16 | Alias event 76719 to 74708; WPI schedule and native box 16695 establish one 18-12 fixture. |
| Softball | Little East | Gwynedd Mercy vs Castleton, March 12 | Alias event 62320 to 61998; Castleton schedule and native box 12777 establish one 12-8 fixture. The later opponent is Immaculata. |
| Softball | Little East | Rhode Island College at Eastern Connecticut, May 7 | Alias event 62325 to 62287; both school schedules and native Eastern Connecticut box 7826 establish one 5-3 fixture. |
| Softball | NEWMAC | Springfield at Emerson, April 18 | Preserve both games. Event 75020 repeats the first game's box and score. Both school schedules identify a distinct second game, Springfield 3-2 in eight innings. Use native Emerson box 4296 only after complete strict validation. |

Calendar aliases apply only while all reviewed fixture facts match. They retain duplicate event IDs and source URLs before doubleheader numbering. A changed record remains visible for renewed review. The Emerson replacement also requires its exact captured body hash, official school host, date, opponents, final score, independent batting/pitching totals, and complete roster identities.

Complete schedule refreshes retire an exact reviewed alias even when an unrelated source error pauses general stale-event removals. The incoming canonical fields and school hosts, duplicate-event provenance, and stored legacy fixture fields and verified display key must all match the captured review. The schedule row keeps its ID and source facts, receives `REMOVED` status, and retains the review hashes and reason. Changed or quarantined identities remain untouched by this exception. Preview reports list these narrow retirements separately.

`reconcile_game_catalog` previews these repairs from captures. Applying requires an active meta commissioner. Each repair archives the complete original game, raw statistics, tenant references, calendar context, source hashes, and resulting row actions in `SiteAudit`. Canonical game and surviving statistic IDs remain stable. Newly appearing athletes receive validated raw rows. Unknown references or conflicting tenant overrides block the transaction.

The 2026 local proof begins with 4,613 games, including three validated Centenary softball fixtures. Six audited repairs remove four proven duplicate fixtures, renumber Keene's second game, and correct Emerson's second-game statistics. The resulting separate proof has 4,609 games, 90,199 batting rows, 17,747 pitching rows, 5,859 players, and 193 season memberships. `audit_catalog` reports zero errors; SQLite integrity and foreign-key checks pass. Repeating all four repair scopes produces zero changes and zero conflicts. Six unrelated incomplete calendar/opponent identities remain pending in reconciliation reports; they do not authorize additional repairs.

The immutable proof SHA-256 is `db054bd31c735e79ef8c218a9cf945a935cc6b1d07183d115402e3d57d38cb7e`. The initial immutable source remains `7941975b9deab5d4bd88d6e95315709a8d2237718b58c9b93085a7b8208eff4b`. Database files and private row archives stay outside Git.

An offline replay of all 20 captured conference calendars changes only the four reviewed duplicate events, Keene's second-game ordinal, and Emerson's reviewed second-game source/score. It produces 5,671 final contexts from the 5,675-context captured audit, with no added events. `calendar_impact.json` records the exact scope.

Run the captured regressions locally:

```text
uv run python manage.py test league.test_reviewed_fixture_aliases league.test_crossfeed_game_identity league.test_game_reconciliation --settings=fantasy_baseball.test_settings
```

Identical statistics never authorize fixture deletion. An unreviewed pair with conflicting ordinals at the exact same verified start, participants, and final score is rejected for source review. Legitimate doubleheaders with identical player lines and distinct verified starts remain separate.
