# Architecture

Django 5.2 LTS serves HTML templates and local CSS/JavaScript. SQLite stores accounts, shared college statistics, private fantasy competitions, and source configuration. Source collection runs as management commands; web requests do not launch scrapers or background shell commands.

## Boundaries

| App | Owns | Write authority |
| --- | --- | --- |
| `league` | Conferences, season memberships, real programs, season roster identities, games, raw statistics, source URLs and images | Meta commissioner and trusted ingestion scripts |
| `competition` | League membership, teams, invitations, drafts, roster intervals, weekly lineups, matchups, trades, local corrections, feature policy and audit | Authorized league members/commissioners; explicit meta operations |

A user may own one team in each league and participate in many leagues. A real player may be owned by one current fantasy team per league. Ownership is never stored on the shared player record.

Real programs are distinct by sport. `ConferenceMembership` binds a program to a conference for one season. A player record identifies an athlete on a real program's roster for one season. Exact source IDs take precedence over names; ambiguous identities fail rather than selecting the first match.

Coaching staff is a program scoring asset: each school win earns the league's configured coach points. `Coach.kind` distinguishes an unnamed program slot from a stored named person. A conditional unique constraint permits one program slot per real team. Named coach rows and their ownership/lineup IDs remain intact; the available pool prefers the program slot, while owned named coaches remain visible and droppable. Multiple staff names cannot create multiple ownership claims on the same school's wins within one league.

Migration backfill, `setup_catalog`, verified `discover_catalog` application, and `sync_program_coaches` create program slots from annual non-sample memberships whose sport matches the real team. A program slot does not assert future conference membership or a person's employment. Unknown opponents and sample programs receive no real catalog slots. Player and coach pools exclude a sample-current program from a real league even when inconsistent annual metadata points to that league; isolated demos may use their explicitly selected sample conference.

Annual `ConferenceMembership` is the sole eligibility authority for both player and coaching pools. The current conference label on `RealTeam` never supplies membership. Missing or removed annual records exclude that program from the season's pools without deleting its source identities, ownership, or historical lineups. Historical exports retain the recorded coach ID with its explicit kind and display name.

## Fantasy mutations

Authorized mutations pass through the competition service modules, including `services`, `operations`, `draft_tools`, `waivers`, `playoffs`, and `trade_block`. They lock the league before checking mutable roles and state. SQLite uses immediate transactions because `SELECT FOR UPDATE` alone does not serialize SQLite writers. Partial unique constraints protect current ownership, roster slots, draft picks, and invitations.

Commissioner actions affect their league. Corrections use `StatOverride`; approving a dispute never rewrites another league's source statistics. Site administration uses active superuser checks. Raw fantasy administration is read-only, and privileged operations retain actor, reason, and before/after values.

## Joining and discovery

Leagues default to private. Commissioners can advertise registration through public listings, set a team limit, and issue expiring single-use or shared invitation links. Public listings expose only the league's name, sport, season, conference pool, and team count. Rosters, activity, team owners, and preparation data still require the appropriate membership.

Public joining and invitation redemption lock the same league row before checking current visibility, capacity, account state, existing membership, and league state. This serializes simultaneous claims for the last place on SQLite. Starting a draft, generating scoring weeks, or starting play closes admission. Demo, sample, suspended, and archived leagues cannot accept public joins.

## Drafts

Snake order reverses each round. Picks include the expected pick number so a stale browser submission cannot consume a second turn. A position-capacity check rejects a draft or pick that would prevent the remaining rosters from being filled. Commissioner undo returns the draft to a paused state and is blocked once a scoring week has started.

Watchlists and queues are private. Autopick consumes the on-clock team's available queue, then ranks feasible choices by actual league season points. It supplies no projections or invented ADP. Manual autopick requires commissioner permission and an audit reason. A configured draft timer authorizes a system pick after the observed deadline; the processor rechecks the pick number and deadline under the league lock. Pause, resume, undo, and configuration changes update the stored deadline explicitly.

## Waivers and trades

Waiver rounds record their method; the season method and starting budget cannot change after claims have been submitted. Claims belong to the current manager, remain private, and can name an atomic roster drop. Processing rechecks player eligibility, current ownership, roster capacity, and the claim's manager. Failed claims consume neither credits nor priority. Replacing a manager cancels that account's pending claims and clears its private draft queue.

Trade-block listings require current ownership and disappear after a release or trade. A prefilled proposal still passes the normal trade authorization and roster checks. Listings, roster changes, claims, and notifications roll back together when their operation fails.

## Notifications and local processors

Notifications and preferences are personal within a league. Event notifications are written in the event transaction and deduplicated by event identity. Commissioner announcements have a separate member-visible board. Reading a page does not mark notifications read or process a draft turn.

`run_league_jobs` polls draft clocks, due waiver rounds, and lineup reminders for a bounded number of iterations. Each operation checks the current league and member state. No-op processing does not advance the league revision. Notifications stay in the application; no external delivery service is configured.

## Scoring and history

Points use `Decimal`. Pitching innings are stored as integer outs. Hitting and pitching both count for a two-way player. Sport, season, dates, exclusions, and league-local corrections bound every scoring query.

Roster intervals record acquisition, release, and slot changes. Weekly snapshots record starters, bench, empty slots, and coaches. A frozen empty lineup stays empty. Scoring a past week never substitutes the current roster.

Completed-week standings batch source reads across the season. A ten-team, twelve-week fixture requires nine reads after snapshots are frozen; the regression suite verifies independent expected arithmetic, ties, byes, corrections, and ownership changes.

Playoff matches are separate from regular-season matchups. Seeding records the qualifying standings, configured tie breakers, and any explicit commissioner resolution. Six-team brackets give the top two seeds byes. Finalizing a round freezes its scores and player/coach snapshots; later source corrections do not silently rewrite completed brackets. Unfinished weeks and unresolved ties block advancement.

## Sources

`league.sources` parses captured responses without database state. Ingestion resolves complete identities and validates complete game lines before committing. Official team totals constrain batting/pitching rows; play-by-play can supply pitching home runs allowed when the pitching table omits that column.

Conference feeds may point to an incorrect box score. Recovery checks an official school's season schedule against date, opponent, scores, and doubleheader number. Conflicting identities remain failed sources. Source URLs retain meaningful game IDs and percent-encoded path data.

Captures retain retrieval provenance and SHA-256 digests. URL-specific metadata distinguishes identical response bodies fetched from different URLs. Runtime captures and databases belong under `.local/`; reviewed public source fixtures are versioned for offline tests.

Equivalent calendar evidence may establish one physical game across conference publishers. Existing overlapping player rows must agree before another publisher adds an omitted program side. Official publishers can still disagree with each other: structural catalog checks, opposing-side checks, complete import outcomes, and independent cumulative totals measure different properties. Unresolved source conflicts remain in validation reports.

Exact reviewed calendar corrections record their original facts and independent school evidence. Fixture reconciliation preserves canonical IDs and archives replaced rows and tenant references in protected site audit records. Matching statistics alone never authorize deleting a game.

## Demo data

Public demos are dedicated `LeaguePolicy.is_demo` leagues with fictional fantasy teams, simulated draft picks, and sample college records. Their owners have unusable passwords and inactive accounts. Demo sessions select a viewing team without authenticating that account. HTTP middleware and mutation services reject demo writes; switching and exiting alter only the visitor's session.

Sample conferences are excluded from public real-data coverage and ordinary league creation. Reset requires explicit demo league IDs and never selects a real league by name alone.
