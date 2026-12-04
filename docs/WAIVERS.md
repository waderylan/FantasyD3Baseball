# Waivers

Enable **Waivers** in league controls after the league starts. The commissioner
opens a deadline from Waivers, choosing rolling priority or FAAB, an integer
season budget and an IANA timezone. Deadlines are stored in UTC and shown in
the chosen timezone and UTC. Ambiguous or skipped local clock times require an
explicit UTC offset.

Managers select **Claim** in Players, enter a bid when using FAAB, and optionally
choose a player to drop if the claim succeeds. They can edit, reorder or cancel
their own claims before the deadline. Claims and pending bids are private,
including from the commissioner. A change of team owner invalidates claims
submitted by the previous owner.

- Rolling priority starts in team creation order. Each successful claim moves
  its team to the back. Each team uses its claim order when its turn arrives.
- FAAB processes higher bids first. Equal bids use rolling priority, then the
  owner's claim order and submission time. Successful bids deduct integer
  credits. Zero-credit bids are allowed. Remaining credits carry into later
  deadlines; the method and starting budget cannot change after claims exist.
- The processor rechecks availability, season, sport, conference eligibility,
  current ownership, budget and roster slots. The optional drop and acquisition
  commit together. Failed claims keep the player's ownership, budget and
  priority and retain a private failure reason.
- Free-agent adds are blocked while a deadline is awaiting processing, including
  after its closing time. After processing or cancellation, ordinary adds resume.
  Disabling waivers cancels queued claims through the league controls service.
- Processing requires the active commissioner and respects demo, archived,
  suspended and feature controls. Repeating an already processed deadline does
  not award players or spend credits again. Commissioner actions are audited.

Use **Process due claims** after the deadline or run the same processor locally:

```text
uv run python manage.py process_waivers --league 1 --actor rwade
```

This command requires the commissioner's active account. It does not schedule
hosted jobs. A league mutation lock serializes claim submissions, awards and
ordinary roster transactions.

The system processor can run due deadlines locally without impersonating a
commissioner:

```text
uv run python manage.py process_waivers --due-all --limit 100
```

It rechecks the deadline, feature flag and active commissioner under the league
lock. Demo, archived, suspended and roster-locked leagues remain paused. System
awards and audit entries have no user actor. The internal scheduler entry point
is `process_due_round(round_id, now=None)`; repeated or not-yet-due invocations
make no roster or budget changes. Hosted scheduling remains deferred.
