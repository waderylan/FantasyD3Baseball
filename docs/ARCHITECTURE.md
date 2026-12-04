# Architecture

Django 5.2 LTS serves HTML templates and local CSS/JavaScript. SQLite stores accounts, shared college statistics, private fantasy competitions, and source configuration. Source collection runs as management commands; web requests do not launch scrapers or background shell commands.

## Boundaries

| App | Owns | Write authority |
| --- | --- | --- |
| `league` | Conferences, season memberships, real programs, season roster identities, games, raw statistics, source URLs and images | Meta commissioner and trusted ingestion scripts |
| `competition` | League membership, teams, invitations, drafts, roster intervals, weekly lineups, matchups, trades, local corrections, feature policy and audit | Authorized league members/commissioners; explicit meta operations |

A user may own one team in each league and participate in many leagues. A real player may be owned by one current fantasy team per league. Ownership is never stored on the shared player record.

Real programs are distinct by sport. `ConferenceMembership` binds a program to a conference for one season. A player record identifies an athlete on a real program's roster for one season. Exact source IDs take precedence over names; ambiguous identities fail rather than selecting the first match.

## Fantasy mutations

All authorized mutations pass through `competition.services`, `competition.operations`, or `competition.draft_tools`. They lock the league before checking mutable roles and state. SQLite uses immediate transactions because `SELECT FOR UPDATE` alone does not serialize SQLite writers. Partial unique constraints protect current ownership, roster slots, draft picks, and invitations.

Commissioner actions affect their league. Corrections use `StatOverride`; approving a dispute never rewrites another league's source statistics. Site administration uses active superuser checks. Raw fantasy administration is read-only, and privileged operations retain actor, reason, and before/after values.

## Joining and discovery

Leagues default to private. Commissioners can advertise registration through public listings, set a team limit, and issue expiring single-use or shared invitation links. Public listings expose only the league's name, sport, season, conference pool, and team count. Rosters, activity, team owners, and preparation data still require the appropriate membership.

Public joining and invitation redemption lock the same league row before checking current visibility, capacity, account state, existing membership, and league state. This serializes simultaneous claims for the last place on SQLite. Starting a draft, generating scoring weeks, or starting play closes admission. Demo, sample, suspended, and archived leagues cannot accept public joins.

## Drafts

Snake order reverses each round. Picks include the expected pick number so a stale browser submission cannot consume a second turn. A position-capacity check rejects a draft or pick that would prevent the remaining rosters from being filled. Commissioner undo returns the draft to a paused state and is blocked once a scoring week has started.

Watchlists and queues are private. Autopick consumes the on-clock team's available queue, then ranks feasible choices by actual league season points. It supplies no projections or invented ADP. Autopick is a commissioner action with a required reason and audit entry.

## Scoring and history

Points use `Decimal`. Pitching innings are stored as integer outs. Hitting and pitching both count for a two-way player. Sport, season, dates, exclusions, and league-local corrections bound every scoring query.

Roster intervals record acquisition, release, and slot changes. Weekly snapshots record starters, bench, empty slots, and coaches. A frozen empty lineup stays empty. Scoring a past week never substitutes the current roster.

Completed-week standings batch source reads across the season. A ten-team, twelve-week fixture requires nine reads after snapshots are frozen; the regression suite verifies independent expected arithmetic, ties, byes, corrections, and ownership changes.

## Sources

`league.sources` parses captured responses without database state. Ingestion resolves complete identities and validates complete game lines before committing. Official team totals constrain batting/pitching rows; play-by-play can supply pitching home runs allowed when the pitching table omits that column.

Conference feeds may point to an incorrect box score. Recovery checks an official school's season schedule against date, opponent, scores, and doubleheader number. Conflicting identities remain failed sources. Source URLs retain meaningful game IDs and percent-encoded path data.

Captures retain retrieval provenance and SHA-256 digests. URL-specific metadata distinguishes identical response bodies fetched from different URLs. Runtime captures and databases belong under `.local/`; reviewed public source fixtures are versioned for offline tests.

## Demo data

Public demos are dedicated `LeaguePolicy.is_demo` leagues with fictional fantasy teams, simulated draft picks, and sample college records. Their owners have unusable passwords and inactive accounts. Demo sessions select a viewing team without authenticating that account. HTTP middleware and mutation services reject demo writes; switching and exiting alter only the visitor's session.

Sample conferences are excluded from public real-data coverage and ordinary league creation. Reset requires explicit demo league IDs and never selects a real league by name alone.
