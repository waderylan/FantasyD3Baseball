# Structured roster names

Roster imports use explicit Sidearm `data-sort="Family name, Given name"`
boundaries when the reconstructed full name agrees with the visible athlete
name or its `View Full Bio` label. Linked player IDs remain the identity key.
The parser removes identified jersey, position and accessibility decoration
nodes. Unexplained numeric names and conflicting structured labels are errors.
It does not strip arbitrary trailing digits or guess which words form a family
name.

This preserves given names such as **John Philip** and **Sheldon Jay**, compound
family names, and generational suffixes such as **III** and **Jr.** Box scores
that divide an otherwise identical full spelling differently can match one
unique complete name in the already selected team and season. Multiple matches
remain errors; nickname similarity cannot establish a match.

## 2026 captured-source verification

- Replayed all 193 configured annual programs from captured official sources:
  191 roster sources parsed, while the two NJCU sources remained blocked.
- Corrected 62 names in ten programs: 54 UW-La Crosse roster labels contained
  literal numeric decorations, and eight names had explicit compound given-name
  boundaries. The [source-ID change report](roster_name_corrections2026.json)
  records every affected identity and its official roster URL.
- The corrected catalog retains all 5,859 player IDs, including its 49 unknown
  positions. Every player field other than `first_name` and `last_name` matches
  the frozen input catalog. No player was added, removed or merged.
- Actual UW-La Crosse baseball and softball, Illinois Wesleyan baseball and
  Ithaca baseball captures are regression fixtures. Tests cover unexplained
  digits, conflicting labels, suffixes, ambiguous complete names and preservation
  of an existing fantasy ownership record during the source-ID update.
- The corrected catalog has no duplicate normalized complete names within a
  program and season. Original and corrected isolated snapshots remain separate.

Apply the normal `sync_rosters` command to update source names. Do not replace
player records or edit fantasy ownership to perform a name correction.
