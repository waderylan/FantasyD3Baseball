# Interface

## Shared theme

- Every application screen uses the same navy header, blue actions, system sans-serif typography, and neutral surfaces. Player photographs and school logos provide the imagery. Other sections use spacing and dividers rather than decorative cards.
- `competition/static/competition/theme.css` owns palette, type scale, spacing, control dimensions, corner radii, focus colors, and shared form/table/button styles. Dark mode changes those same tokens.
- `app.css` owns the common header, account and league disclosures, footer, and league context. `landing.css`, `catalog.css`, `league.css`, and `simulation/simulator.css` add page layout without declaring another palette or control system. `media.css` reserves portrait/logo space and styles image fallbacks.
- `theme.js` respects the device preference until a user chooses a theme. The account or Display menu switches theme and stores the choice in that browser. Native source administration shares the preference and token values through `admin-theme.css`.

## Navigation and content

- `competition/base.html` renders the shared shell. `public_base.html` inherits it and leaves room for full-width public sections with their own `.wrap` containers. Signed-in source browsing uses this same header and control set.
- Main navigation keeps My leagues, Players, and Public leagues visible after sign-in. The account disclosure contains display preferences, password/logout actions, coverage, and role-appropriate administration links.
- League pages show their league, sport, and season above the local navigation. Overview, roster, players, draft, standings, and fantasy schedule remain prominent. Secondary tools stay reachable from More; commissioner controls retain their role checks. Personal queues and inboxes are not offered to an inspecting administrator without a team.
- Player search keeps name, sport, season, and Search in the first toolbar. Conference, school, position, class, hometown, biography text, and height/weight ranges live under Filters, which opens when those filters are active or invalid. Height filters use inches; weight filters use pounds. Biography searches match published text and combine with the other filters. Counts and results remain close to the controls.
- Player names and portraits open a signed-in college profile at `/players/<id>/`. The existing player record ID stays stable through source refreshes; each record belongs to one school and season. Profiles show published roster details, the school biography, and imported game statistics. Biographies longer than 600 characters use a native disclosure, initially closed, to keep statistics near the roster details. Missing facts remain marked as unpublished. Game totals name their imported coverage and do not claim a complete season. Pitching innings use integer outs, with nine-inning baseball ERA and seven-inning softball ERA.
- League player pages retain fantasy ownership, scoring, and commissioner corrections. Their college-profile link opens the shared source facts; shared profiles never read private league corrections or ownership. Demo sessions remain in their fictional player catalog.
- School names and logos beside real players open `/schools/<id>/?season=<year>` after sign-in. School pages show that sport's verified annual conference, roster details and published schedule. Source-school links carry the player's season; a shared request cache checks membership without a query for every row. Fantasy team links keep their league roster destinations. Sample schools and invalid season/sport memberships have no source-school links.
- School schedules identify participants by canonical program names or unique exact aliases. Removed, quarantined, ambiguous and self-opponent fixtures stay out of the display. Published scores remain separate from imported box-score coverage; current verified mirror identities combine duplicate publishers while preserving distinct doubleheader game numbers. Imported games absent from the current schedule have their own labeled section. Schedule coverage remains explicit.
- Rosters, statistics, and standings remain comparison tables. Captions and scoped headings identify their data. On narrow screens, overflowing table regions are named and keyboard-focusable instead of widening the document.
- Draft pages lead with the active pick and available players. Commissioner tools and history are secondary. Numeric team references appear only where the existing custom-order form requires them.
- Account, invitation, and empty states use direct next actions. Simulation diagnostics and raw source records live in explicit reports; source-coverage gaps stay visible outside those reports.

## Accessibility and privacy

- Shared controls are at least 40px tall on desktop and 44px on phones. Text contrast targets WCAG AA in both themes; input boundaries use a stronger token than decorative borders. Focus on the dark header uses a light outline.
- Native disclosure navigation stays outside the Tab order when closed. Escape closes the active menu and returns focus to its summary. Outside click and leaving the menu close it. Simulator polling pauses while navigation menus or reports are open.
- Current navigation links carry `aria-current`. Portraits reserve their dimensions, retain readable names on image failure, and avoid duplicate screen-reader names. Reduced-motion settings disable decorative transitions.
- Theme changes do not write application data. Player search remains authenticated, and school/conference filters use verified annual membership. Fantasy ownership, bidding, notifications, and draft preparation retain their existing league boundaries. Demo teams and statistics remain fictional and read-only.

## Research references

- The capstone UI notes inform the top navigation, shared tokens, plain status language, restrained object framing, and desktop-to-phone layout. D3 retains its requested real portraits/logos and comparison tables.
- [NN/g data-table research](https://www.nngroup.com/articles/data-tables/) supports readable record identifiers, adjacent comparison values, discoverable filters, and clear filtered state. [Progressive disclosure](https://www.nngroup.com/articles/progressive-disclosure/) informs secondary filters and less frequent settings.
- [WAI disclosure navigation](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/examples/disclosure-navigation/) informs native navigation semantics and Escape/focus behavior. [WAI tables](https://www.w3.org/WAI/tutorials/tables/) informs captions and header relationships.
- [WCAG reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html) informs page-width checks while retaining two-dimensional table scrolling. [Non-text contrast](https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html) informs control boundaries.
- [ESPN lineup-lock documentation](https://support.espn.com/hc/en-us/articles/360000088011-Lineup-and-Roster-Lock-Times) demonstrates the need to explain lineup timing. D3 keeps its own Monday-midnight weekly rule. [Sleeper's queue/watchlist guidance](https://support.sleeper.com/en/articles/3989685-watch-list-vs-draft-queue) informs keeping those distinct concepts clear.
- Product documentation shows conventions. The chosen palette is a design decision; these sources do not establish a universal preference for it.
