# Staged 2026 roster identity evidence

- The fresh official Cal Lutheran softball roster omits Nadia Collins.
- The official 2026 school statistics page names `Collins, Nadia`, records played appearances, and links source ID `8448` through the matching roster biography URL and `data-player-id`.
- A fresh request for that exact biography returned HTTP 404. Its response body and status are recorded under `failed_responses`, separate from successful `captures`; it must not be restored as a successful biography.
- The executable evidence proves Nadia's requested-season identity, but supplies no fresh position or portrait. Explicit unknown-position opt-in yields `UNK` with no image; the strict path reports a position-verification failure. Indexed biography content is not used.
- The staged helper adds identity/position metadata before catalog application. Appearance counts remain provenance only; no cumulative game statistics or fantasy points are imported.

Regressions also verify primary identity preservation, exact blank-ID enrichment, wrong-person/year/sport rejection, requested-season staff conflicts, and coverage warnings that retain valid Presto and document rosters when supplemental identities cannot be resolved.
