# January 31 SCIAC source conflict

- Event `sciac:baseball:60024` is Caltech–Bethesda game two on January 31, 2026. The calendar and official school schedule agree on Caltech's 13–4 win and the doubleheader slot.
- Bethesda's batting table publishes 25 at-bats and six hits. Its individual batting rows sum to those same totals.
- Caltech's pitching table publishes 28 opposing at-bats and eight hits allowed. The individual pitchers report seven and one hits allowed.
- The actual SCIAC proxy and official Caltech box `6083` publish this same contradiction. HTTP and HTTPS school requests return identical school content. These delivery routes cannot establish which total is correct.
- The independent published-total reader reproduces six batting hits versus eight pitching hits before ingestion. The normal parser correctly rejects the game. No total is substituted, zeroed, or inferred from play-by-play.
- The live attempt's explicit error is preserved in `manifest.json`; primary and bounded official-school recovery both failed the same guard. These fixtures require offline rejection until an authoritative correction resolves the contradiction.

`manifest.json` records five exact requested URLs, final destinations, capture hashes, date/teams/scores, and verified school-schedule recovery provenance. No database or simulation checkpoint was changed during the review.
