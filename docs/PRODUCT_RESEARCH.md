# Product research: D3 fantasy baseball and softball

- Reviewed 2026-12-04. The table connects reference behaviors with this application's supported features.
- Private preparation, commissioner autopick, timed drafting, waivers, playoffs, notifications, and trade listings have local implementations and validation. Hosted processors and external notification delivery remain unconfigured.
- Preserve the existing navy navigation, compact tables, server-rendered forms, league boundaries, Decimal scoring, and historical roster records.

## Reference behaviors

| Official source | Observed behavior | Product decision |
| --- | --- | --- |
| [ESPN league manager powers](https://support.espn.com/hc/en-us/articles/360000092612-League-Manager-Powers) | Private leagues support configurable scoring, rosters, schedules, draft settings, and league manager succession. Rule changes are recorded on the league homepage. | Put common operations in a commissioner workspace and publish an activity entry for changes. |
| [ESPN draft administration](https://support.espn.com/hc/en-us/articles/360000140711-League-Manager-In-Draft-Abilities-Website) | Commissioners can pause, resume, make picks for another manager, and undo picks. Undoing an earlier pick reverses later picks as well. | Require an expected pick number for mutations; support explicit one-pick autopick, latest-pick undo, and a separately enabled timer. |
| [Sleeper watchlist and queue](https://support.sleeper.com/en/articles/3989685-watch-list-vs-draft-queue) | Watchlists track players throughout the year; a separate reorderable draft queue drives autopick. Sleeper's watchlist is account-wide. Drafted players leave queues. | Keep both private and league-specific here because sport, season, conferences, and availability vary per league. |
| [Sleeper autopick](https://support.sleeper.com/en/articles/4038850-where-does-the-cpu-auto-pick-from) | Autopick consumes the owner's queue, then considers roster needs and available rankings. Commissioners can force a CPU pick. | Use queue order first, legal roster slots second, and a deterministic catalog fallback. Label the fallback accurately. |
| [Sleeper commissioner scope](https://support.sleeper.com/en/articles/3971182-what-can-a-commissioner-do) | Commissioners configure scoring and roster positions, appoint other commissioners, reset rosters, and delete leagues. | Separate league commissioner rights from platform staff rights; preserve records when archiving a league. |
| [Yahoo waiver types](https://baseball.fantasysports.yahoo.com/b1/details/waiver_type) | The indexed official description says a successful claim moves its manager to the end of a rolling priority list. Direct page retrieval failed during research. | Treat waivers as a transaction processor with explicit ordering and deadlines, not a renamed add-player button. |
| [Fantrax feature matrix](https://www.fantrax.com/premium-league-features) | The indexed official matrix lists waiver/free-agent claims and custom scoring periods. The live page requires JavaScript. | Keep flexible settings discoverable, but avoid adding configuration without supported behavior. |
| [Sleeper notifications](https://support.sleeper.com/en/articles/1876026-how-do-notifications-work-on-sleeper) | Notifications support multiple scopes and user-controlled categories. | Start with an optional in-app inbox sourced from actual league events. |

## Feature defaults and acceptance criteria

| Feature / default | Exact acceptance criteria | Main risk |
| --- | --- | --- |
| P0 private watchlist; `watchlist=true` | A member can add/remove an eligible player and view only their league's saved players. Repeated add/remove is safe. Owned players remain watchable. Other members and commissioners cannot read private lists. POST requires authentication and CSRF. Disabled flag blocks direct requests. | Cross-league leaks through guessed IDs or shared catalog queries. |
| P0 private queue; `draft_queue=true` | Each team/player pair appears once. Owners add/remove/reorder through POST; keyboard controls work without drag-and-drop. Order changes serialize on the league lock. Another manager cannot read or mutate the queue. Drafted or ineligible players are excluded from selection. | Lost ordering updates and commissioner visibility into private strategy. |
| P1 explicit autopick; `autopick=false` | Only the commissioner can manually autopick for the current team. Require a reason and expected pick number. Try available queued players in order, then recorded season points and names. Reuse roster legality and remaining-pool feasibility. A stale request changes nothing. Record actor, team, player, pick number, selection method, and reason. | A locally legal pick can make later teams impossible to fill. |
| P1 commissioner operations | Provide member/team management, invite revocation, commissioner transfer, draft pause/resume/undo, roster corrections, lineup locks, scoring/schedule settings, and dispute review. Validate every target against the selected league. Require a reason for overrides and preserve historical lineup/ownership rows. | Commissioner changes accidentally changing the shared real-stat catalog. |
| P1 platform administration | Restrict catalog editing, ingestion status, league search, user suspension, and platform settings to explicit staff permissions. Record actor and before/after values. Provide read-only overview counts before edit forms. | Confusing staff authority with league membership. |
| In-app inbox; `notifications=true` | Produce actual draft turns, trade events, lineup reminders, and commissioner announcements. Write in the event transaction so failures roll back together; deduplicate by event and recipient. Only the recipient can read or mark personal notifications. No email, SMS, or push dependency. | Duplicate alerts and disclosure of private league events. |
| Scheduled waivers; `waivers=false` | Provide idempotent processing, UTC deadlines with timezone display, private ordered claims, atomic add/drop, rolling priority or season bidding credits, cancellation, failure reasons, and concurrent-claim tests. | Unprocessed claims or double ownership. |
| Draft timer; `draft_clock=false` | Recheck the observed pick and deadline under the league lock. Preserve pause time and reset deadlines on undo or configuration. Use feasible queue/fallback picks and system audit records. | A delayed or duplicate worker making an unintended pick. |
| Playoffs; `playoffs=true` | Support 2/4/6/8 qualifiers, byes, explicit tied-seed decisions, separate postseason weeks, and frozen results. Unfinished weeks and unresolved match ties block advancement. | Later source corrections changing completed results. |
| Trade listings; `trade_block=true` | Let current managers advertise owned players and position needs. Prefill proposals, then recheck both rosters. Release or trade retires a listing in the same transaction. | Stale ownership or another manager editing a listing. |

## Images and identity

- Official season-specific sources exist for [Union baseball](https://unionathletics.com/roster.aspx?path=baseball&season=2026), [Union softball](https://unionathletics.com/roster.aspx?path=softball&season=2026), and [Liberty softball standings](https://libertyleagueathletics.com/standings.aspx?path=softball). Prefer explicit season URLs over a moving current-roster URL. Match sport, school, season, and official player identity before assigning images.
- Example official player identity: [Caleb Miller, Union baseball, 2026](https://unionathletics.com/sports/baseball/roster/caleb-miller/18733). Do not use search-engine image matches by name alone; similarly named schools and athletes create false matches.
- `Player.photo_url`, `Player.source_url`, and `RealTeam.logo_url` supply portraits and school badges. The interface uses fixed dimensions, lazy loading, and initials/school abbreviations when images are missing or fail.
- Keep image source, retrieval date, and permission/provenance status available to catalog administrators. Use approved institutional assets when provided. NCAA's own guidance assigns school/conference logo permissions to those organizations; an official public roster does not itself document reuse permission. [NCAA brand and licensing](https://www.ncaa.org/championships/brand-licensing/).
- Keep asset fetching out of page requests. Permit known source hosts, reject private-network redirects, bound response size/time, and validate media content before caching. Broken external images must leave the name and controls usable.

## Deferred scope

- Do not display professional-platform ADP, projections, injury labels, live scores, or ownership percentages without a defined D3 data source and refresh process.
- Keep payments, chat, and commissioner impersonation outside this iteration. Use explicit, audited operations on behalf of teams.
- Test authorization, disabled flags, cross-league targets, draft races/stale forms, feasibility exhaustion, image failures, and historical scoring preservation before enabling each feature.
