"""Authorized, serialized mutations for one fantasy league.

All public mutations require actor=. Optional expected_pick guards stale draft forms.
Roster changes update the live lineup for future weeks. Started weeks are frozen
before changes, and ownership/slot intervals are retained for historical scoring.
"""
import datetime
from collections import defaultdict, deque
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, F, OuterRef, Q
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from league.models import Coach, Conference, ConferenceMembership, Player
from .models import (
    Activity, CoachLineup, CoachRosterEntry, Draft, DraftPick, Invitation, League,
    Lineup, Matchup, RosterEntry, SLOT_ELIGIBLE, SLOT_LIMITS, StatDispute,
    StatOverride, Team, Trade, TradeItem, Week, default_scoring, validate_scoring,
)


def _authenticated(actor):
    if actor is None or not actor.is_authenticated or not get_user_model().objects.filter(pk=actor.pk, is_active=True).exists():
        raise PermissionDenied('Sign in to continue.')


def _member(league, actor, *, writable=True):
    _authenticated(actor)
    if writable:
        from .operations import check_writable
        check_writable(league, actor)
    if not Team.objects.filter(league=league, owner=actor).exists() and not League.objects.filter(pk=league.pk, commissioner=actor).exists():
        raise PermissionDenied('You are not a member of this league.')


def _commissioner(league, actor):
    _authenticated(actor)
    from .operations import check_writable
    check_writable(league, actor)
    if league.commissioner_id != actor.pk:
        raise PermissionDenied('Only the commissioner can do this.')


def _team_actor(team, actor):
    _member(team.league, actor)
    if team.owner_id != actor.pk and team.league.commissioner_id != actor.pk:
        raise PermissionDenied('You cannot change this team.')


def _lock(league):
    # SELECT FOR UPDATE is a no-op on SQLite. A write first acquires its database
    # writer lock; PostgreSQL also serializes this update on the league row.
    League.objects.filter(pk=league.pk).update(revision=F('revision') + 1)
    return League.objects.select_for_update().get(pk=league.pk)


def _text(value, label, max_length=100):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > max_length:
        raise ValidationError(f'{label} must contain 1–{max_length} characters.')
    return value.strip()


def _conference_ids(conference_ids):
    try:
        selected = {int(pk) for pk in conference_ids}
    except (TypeError, ValueError):
        raise ValidationError('Select valid conferences.')
    if not selected or Conference.objects.filter(pk__in=selected, is_sample=False).count() != len(selected):
        raise ValidationError('Select at least one valid conference.')
    return selected


def _sample_program_scope(league):
    return (Q(real_team__conference__is_sample=False) | Q(real_team__conference__isnull=True)
            | Q(real_team__conference__in=league.conferences.filter(is_sample=True)))


def eligible_players(league):
    """Catalog players in this league's season and selected conferences."""
    memberships = ConferenceMembership.objects.filter(team_id=OuterRef('real_team_id'), season=league.season, sport=league.sport)
    return Player.objects.filter(season=league.season, real_team__sport=league.sport).exclude(position='UNK').annotate(
        _selected_membership=Exists(memberships.filter(conference__in=league.conferences.all())),
    ).filter(_selected_membership=True).filter(
        _sample_program_scope(league)).select_related('real_team')


def eligible_coaches(league):
    memberships = ConferenceMembership.objects.filter(team_id=OuterRef('real_team_id'), season=league.season, sport=league.sport)
    programs = Coach.objects.filter(real_team_id=OuterRef('real_team_id'), kind='program')
    return Coach.objects.filter(real_team__sport=league.sport).annotate(
        _has_program=Exists(programs),
        _selected_membership=Exists(memberships.filter(conference__in=league.conferences.all())),
    ).filter(_selected_membership=True).filter(
        Q(kind='program') | Q(kind='person', _has_program=False)).filter(
        _sample_program_scope(league)).select_related('real_team').order_by('real_team__name', 'pk')


def _activity(league, actor, kind, description, team=None):
    return Activity.objects.create(league=league, actor=actor, team=team, kind=kind, description=description)


def _discovery_values(visibility, max_teams):
    if visibility not in ('private', 'public'):
        raise ValidationError('Choose private or public visibility.')
    if type(max_teams) is not int or not 2 <= max_teams <= 32:
        raise ValidationError('The team limit must be a whole number from 2 to 32.')


@transaction.atomic
def create_league(*, actor, name, season, conference_ids, team_name, roster_size=18, sport='baseball', visibility='private', max_teams=12):
    _authenticated(actor)
    _discovery_values(visibility, max_teams)
    selected = _conference_ids(conference_ids)
    league = League(name=_text(name, 'League name'), season=season, commissioner=actor, roster_size=roster_size, sport=sport,
                    visibility=visibility, max_teams=max_teams)
    league.full_clean()
    league.save()
    league.conferences.set(selected)
    Team.objects.create(league=league, owner=actor, name=_text(team_name, 'Team name'))
    _activity(league, actor, 'league_created', f'{actor.get_username()} created {league.name}.')
    return league


def _joining_leagues():
    """One state predicate for discovery and both membership entry points."""
    return League.objects.filter(
        status='setup', commissioner__is_active=True, policy__archived_at__isnull=True, policy__suspended_at__isnull=True,
    ).filter(Q(policy__isnull=True) | Q(policy__is_demo=False)).exclude(conferences__is_sample=True).annotate(
        team_count=Count('teams', distinct=True),
        _has_draft=Exists(Draft.objects.filter(league_id=OuterRef('pk'))),
        _has_weeks=Exists(Week.objects.filter(league_id=OuterRef('pk'))),
    ).filter(_has_draft=False, _has_weeks=False)


def public_leagues():
    """Public, writable setup leagues with room, annotated team_count/open_spots.

    No membership, invitation, roster, or manager data is exposed by this query.
    Callers choose which public league fields to render.
    """
    return _joining_leagues().filter(visibility='public', team_count__lt=F('max_teams')).annotate(
        open_spots=F('max_teams') - F('team_count'),
    )


def _joining_state(league, actor, *, require_public=False):
    """Check fresh state while the caller holds the league write lock."""
    from .operations import check_writable
    check_writable(league, actor)
    query = _joining_leagues().filter(pk=league.pk)
    if require_public:
        query = query.filter(visibility='public')
    state = query.first()
    if state is None:
        raise ValidationError('This league is no longer accepting teams.')
    if state.team_count >= state.max_teams:
        raise ValidationError('This league is full.')
    return state


def _join_team(league, actor, team_name, *, require_public=False):
    if Team.objects.filter(league=league, owner=actor).exists():
        raise ValidationError('You already have a team in this league.')
    _joining_state(league, actor, require_public=require_public)
    name = _text(team_name, 'Team name')
    if Team.objects.filter(league=league, name=name).exists():
        raise ValidationError('That team name is already in use in this league.')
    team = Team.objects.create(league=league, owner=actor, name=name)
    _activity(league, actor, 'team_joined', f'{team.name} joined the league.', team)
    return team


@transaction.atomic
def public_join_league(league, *, actor, team_name):
    """Join a public setup league after rechecking visibility and capacity."""
    _authenticated(actor)
    league = _lock(league)
    _authenticated(actor)
    return _join_team(league, actor, team_name, require_public=True)


def configure_discovery(league, *, actor, visibility, max_teams, reason='Updated league visibility and team limit.'):
    from .operations import configure_discovery as configure
    return configure(league, actor=actor, visibility=visibility, max_teams=max_teams, reason=reason)


@transaction.atomic
def create_invitation(league, *, actor, max_uses=1, days=7):
    league = _lock(league)
    _commissioner(league, actor)
    _joining_state(league, actor)
    if (max_uses is not None and (type(max_uses) is not int or not 1 <= max_uses <= 100)) or type(days) is not int or not 1 <= days <= 30:
        raise ValidationError('Use a shared link or 1–100 uses, with an expiry of 1–30 days.')
    return Invitation.objects.create(league=league, created_by=actor, max_uses=max_uses, expires_at=domain_clock.now() + datetime.timedelta(days=days))


@transaction.atomic
def join_league(token, *, actor, team_name):
    _authenticated(actor)
    try:
        invitation = Invitation.objects.select_related('league').get(token=token)
    except Invitation.DoesNotExist:
        raise ValidationError('This invitation is invalid.')
    league = _lock(invitation.league)
    _authenticated(actor)
    from .operations import check_writable
    check_writable(league, actor)
    invitation.refresh_from_db()
    if not invitation.is_valid:
        raise ValidationError('This invitation has expired or is no longer available.')
    team = _join_team(league, actor, team_name)
    invitation.uses += 1
    invitation.save(update_fields=['uses'])
    return team


@transaction.atomic
def revoke_invitation(invitation, *, actor):
    league = _lock(invitation.league)
    _commissioner(league, actor)
    invitation.refresh_from_db()
    invitation.expires_at = domain_clock.now()
    invitation.save(update_fields=['expires_at'])


@transaction.atomic
def update_conferences(league, conference_ids, *, actor):
    league = _lock(league)
    _commissioner(league, actor)
    if league.status != 'setup' or league.roster_entries.filter(released_at__isnull=True).exists() or league.coach_roster_entries.filter(released_at__isnull=True).exists():
        raise ValidationError('Choose conferences before adding players or starting the draft.')
    league.conferences.set(_conference_ids(conference_ids))
    _activity(league, actor, 'conferences_updated', 'The commissioner updated the player conferences.')
    return league


@transaction.atomic
def update_scoring(league, scoring, *, actor):
    league = _lock(league)
    _commissioner(league, actor)
    validate_scoring(scoring)
    league.scoring = {key: str(Decimal(str(value))) for key, value in scoring.items()}
    league.save(update_fields=['scoring'])
    _activity(league, actor, 'scoring_updated', 'The commissioner updated the scoring rules.')
    return league


@transaction.atomic
def update_team_name(team, name, *, actor):
    league = _lock(team.league)
    team.refresh_from_db()
    team.league = league
    _team_actor(team, actor)
    name = _text(name, 'Team name')
    if league.teams.filter(name=name).exclude(pk=team.pk).exists():
        raise ValidationError('That team name is already in use in this league.')
    team.name = name
    team.save(update_fields=['name'])
    return team


def _slot(team, player, slot_type=None, slot_number=None, exclude_player=None):
    roster = team.roster.filter(released_at__isnull=True)
    if exclude_player:
        roster = roster.exclude(player=exclude_player)
    if roster.count() >= team.league.roster_size:
        raise ValidationError('This roster is full.')
    if slot_type is not None and slot_type not in SLOT_LIMITS:
        raise ValidationError('Select a valid roster slot.')
    types = [slot_type] if slot_type else [player.position, 'DH', 'BN']
    for kind in dict.fromkeys(types):
        if player.position not in SLOT_ELIGIBLE.get(kind, set()):
            continue
        occupied = set(roster.filter(slot_type=kind).values_list('slot_number', flat=True))
        choices = [slot_number] if slot_number is not None else range(1, SLOT_LIMITS[kind] + 1)
        for number in choices:
            if type(number) is int and 1 <= number <= SLOT_LIMITS[kind] and number not in occupied:
                return kind, number
    raise ValidationError('No eligible slot is available. Move or drop a player first.')


def _validate_player(league, player):
    if not eligible_players(league).filter(pk=player.pk).exists():
        raise ValidationError('This player is outside the league player pool.')


def _boundary(week):
    return timezone.make_aware(datetime.datetime.combine(week.start_date, datetime.time.min))


def _freeze(week):
    if week.locked_at is not None:
        return week
    now = domain_clock.now()
    cutoff = min(_boundary(week), now)
    # Interval history prevents a later pickup, drop, or slot change from changing
    # a completed week's lineup. Every team gets explicit empty slots too.
    entries = RosterEntry.objects.filter(league=week.league, acquired_at__lte=cutoff).filter(Q(released_at__isnull=True) | Q(released_at__gt=cutoff))
    entry_map = {(entry.team_id, entry.slot_type, entry.slot_number): entry.player_id for entry in entries}
    snapshots = []
    coaches = CoachRosterEntry.objects.filter(league=week.league, acquired_at__lte=cutoff).filter(Q(released_at__isnull=True) | Q(released_at__gt=cutoff))
    coach_map = {entry.team_id: entry.coach_id for entry in coaches}
    for team_id in week.league.teams.values_list('pk', flat=True):
        for kind, count in SLOT_LIMITS.items():
            for number in range(1, count + 1):
                snapshots.append(Lineup(team_id=team_id, week=week, slot_type=kind, slot_number=number, player_id=entry_map.get((team_id, kind, number)), frozen=True))
        CoachLineup.objects.update_or_create(team_id=team_id, week=week, defaults={'coach_id': coach_map.get(team_id)})
    Lineup.objects.filter(week=week).delete()
    Lineup.objects.bulk_create(snapshots)
    week.locked_at = now
    week.save(update_fields=['locked_at'])
    return week


def _freeze_started(league):
    for week in league.weeks.filter(start_date__lte=domain_clock.localdate(), locked_at__isnull=True):
        _freeze(week)


@transaction.atomic
def freeze_week(week, *, actor=None):
    league = _lock(week.league)
    if actor is not None:
        _commissioner(league, actor)
    week.refresh_from_db()
    if actor is None and week.start_date > domain_clock.localdate():
        raise ValidationError('This week has not started.')
    return _freeze(week)


def _acquire(team, player, slot_type=None, slot_number=None):
    _validate_player(team.league, player)
    if RosterEntry.objects.filter(league=team.league, player=player, released_at__isnull=True).exists():
        raise ValidationError('This player is already rostered in this league.')
    kind, number = _slot(team, player, slot_type, slot_number)
    return RosterEntry.objects.create(league=team.league, team=team, player=player, slot_type=kind, slot_number=number)


def _draft_can_finish(league, rounds, team_ids):
    """Max-flow over four positions and each team's remaining legal slots.

    A pick may fit its own roster while consuming the only remaining catcher
    another team needs. Checking total player count cannot detect that case.
    """
    roster = RosterEntry.objects.filter(league=league, released_at__isnull=True)
    counts = {(row['team_id'], row['slot_type']): row['count'] for row in roster.values('team_id', 'slot_type').annotate(count=Count('pk'))}
    available = eligible_players(league).exclude(pk__in=roster.values('player_id')).values('position').annotate(count=Count('pk'))
    capacities = defaultdict(dict)

    def edge(source, target, capacity):
        capacities[source][target] = capacity
        capacities[target].setdefault(source, 0)

    for row in available:
        edge('source', ('position', row['position']), row['count'])
    demand = 0
    for team_id in team_ids:
        owned = sum(count for (tid, kind), count in counts.items() if tid == team_id)
        needed = max(0, rounds - owned)
        demand += needed
        edge(('team', team_id), 'sink', needed)
        for kind, limit in SLOT_LIMITS.items():
            remaining = limit - counts.get((team_id, kind), 0)
            edge(('slot', team_id, kind), ('team', team_id), remaining)
            for position in SLOT_ELIGIBLE[kind]:
                edge(('position', position), ('slot', team_id, kind), remaining)
    flow = 0
    while flow < demand:
        parents = {'source': None}
        queue = deque(['source'])
        while queue and 'sink' not in parents:
            node = queue.popleft()
            for target, capacity in capacities[node].items():
                if capacity > 0 and target not in parents:
                    parents[target] = node
                    queue.append(target)
        if 'sink' not in parents:
            return False
        amount = demand - flow
        node = 'sink'
        while parents[node] is not None:
            previous = parents[node]
            amount = min(amount, capacities[previous][node])
            node = previous
        node = 'sink'
        while parents[node] is not None:
            previous = parents[node]
            capacities[previous][node] -= amount
            capacities[node][previous] += amount
            node = previous
        flow += amount
    return True


@transaction.atomic
def add_player(team, player, *, actor, slot_type=None):
    league = _lock(team.league)
    team.refresh_from_db()
    team.league = league
    _team_actor(team, actor)
    from .operations import check_writable
    check_writable(league, actor, roster=True)
    from .waivers import require_free_add
    require_free_add(league)
    if league.status == 'drafting':
        raise ValidationError('Use the draft room while the draft is in progress.')
    _freeze_started(league)
    entry = _acquire(team, player, slot_type)
    _activity(league, actor, 'add', f'{team.name} added {player.first_name} {player.last_name}.', team)
    return entry


@transaction.atomic
def drop_player(team, player, *, actor):
    league = _lock(team.league)
    team.refresh_from_db()
    team.league = league
    _team_actor(team, actor)
    from .operations import check_writable
    check_writable(league, actor, roster=True)
    if league.status == 'drafting':
        raise ValidationError('Roster changes are unavailable during the draft.')
    _freeze_started(league)
    try:
        entry = team.roster.get(player=player, released_at__isnull=True)
    except RosterEntry.DoesNotExist:
        raise ValidationError('This player is not on this roster.')
    entry.released_at = domain_clock.now()
    entry.save(update_fields=['released_at'])
    _activity(league, actor, 'drop', f'{team.name} dropped {player.first_name} {player.last_name}.', team)


@transaction.atomic
def move_player(team, player, slot_type, slot_number, *, actor):
    league = _lock(team.league)
    team.refresh_from_db()
    team.league = league
    _team_actor(team, actor)
    from .operations import check_writable
    check_writable(league, actor, roster=True)
    _freeze_started(league)
    try:
        entry = team.roster.get(player=player, released_at__isnull=True)
    except RosterEntry.DoesNotExist:
        raise ValidationError('This player is not on this roster.')
    if entry.slot_type == slot_type and entry.slot_number == slot_number:
        return entry
    if slot_type not in SLOT_LIMITS or type(slot_number) is not int or not 1 <= slot_number <= SLOT_LIMITS[slot_type]:
        raise ValidationError('Select a valid roster slot.')
    if player.position not in SLOT_ELIGIBLE[slot_type]:
        raise ValidationError('This player is not eligible for that slot.')
    occupant = team.roster.filter(slot_type=slot_type, slot_number=slot_number, released_at__isnull=True).select_related('player').first()
    if occupant and occupant.player.position not in SLOT_ELIGIBLE[entry.slot_type]:
        raise ValidationError('The player in that slot cannot move to the vacated slot.')
    moment = domain_clock.now()
    entry.released_at = moment
    entry.save(update_fields=['released_at'])
    if occupant:
        occupant.released_at = moment
        occupant.save(update_fields=['released_at'])
        RosterEntry.objects.create(league=league, team=team, player=occupant.player, slot_type=entry.slot_type, slot_number=entry.slot_number, acquired_at=moment)
    replacement = RosterEntry.objects.create(league=league, team=team, player=player, slot_type=slot_type, slot_number=slot_number, acquired_at=moment)
    draft = Draft.objects.filter(league=league, status__in=['live', 'paused']).first()
    if draft is not None and not _draft_can_finish(league, draft.rounds, draft.order):
        raise ValidationError('This lineup change would leave too few eligible players to finish the draft.')
    _activity(league, actor, 'lineup', f'{team.name} moved {player.first_name} {player.last_name} to {replacement.slot_label}.', team)
    return replacement


@transaction.atomic
def start_draft(league, *, actor, rounds=None, order=None):
    league = _lock(league)
    _commissioner(league, actor)
    if league.status != 'setup' or Draft.objects.filter(league=league).exists():
        raise ValidationError('This league already started its draft.')
    team_ids = list(league.teams.order_by('pk').values_list('pk', flat=True))
    if len(team_ids) < 2:
        raise ValidationError('At least two teams must join before drafting.')
    if league.roster_entries.filter(released_at__isnull=True).exists():
        raise ValidationError('Clear existing rosters before starting the draft.')
    rounds = league.roster_size if rounds is None else rounds
    if type(rounds) is not int or not 1 <= rounds <= league.roster_size:
        raise ValidationError('Draft rounds must fit the league roster size.')
    order = team_ids if order is None else order
    if not isinstance(order, list) or any(type(pk) is not int for pk in order) or len(order) != len(team_ids) or set(order) != set(team_ids):
        raise ValidationError('Draft order must contain each league team exactly once.')
    if eligible_players(league).count() < rounds * len(team_ids):
        raise ValidationError('There are not enough players in the selected conferences for this draft.')
    if not _draft_can_finish(league, rounds, team_ids):
        raise ValidationError('The player pool does not have enough players at each position to fill these rosters. Add conferences or reduce the draft rounds.')
    draft = Draft.objects.create(league=league, status='live', rounds=rounds, order=order, started_at=domain_clock.now())
    league.status = 'drafting'
    league.save(update_fields=['status'])
    from .draft_clock import sync_turn
    sync_turn(league, draft, action='start')
    _activity(league, actor, 'draft_started', f'The commissioner started a {rounds}-round snake draft.')
    return draft


@transaction.atomic
def make_pick(league, player, *, actor, slot_type=None, expected_pick=None):
    league = _lock(league)
    _member(league, actor)
    try:
        draft = league.draft
    except Draft.DoesNotExist:
        raise ValidationError('The draft has not started.')
    if league.status != 'drafting' or draft.status != 'live':
        raise ValidationError('The draft is not accepting picks.')
    if expected_pick is not None and (type(expected_pick) is not int or expected_pick != draft.current_pick):
        raise ValidationError('The draft has advanced. Refresh the draft room before picking.')
    team = league.teams.get(pk=draft.on_clock_team_id)
    if actor.pk not in (team.owner_id, league.commissioner_id):
        raise PermissionDenied('Another team is on the clock.')
    return _commit_pick(league, draft, player, actor=actor, slot_type=slot_type)


def _commit_pick(league, draft, player, *, actor, slot_type=None):
    """Trusted internal write; caller holds the league lock and authorizes the pick."""
    if league.status != 'drafting' or draft.status != 'live':
        raise ValidationError('The draft is not accepting picks.')
    team = league.teams.get(pk=draft.on_clock_team_id)
    if draft.picks.filter(player=player).exists():
        raise ValidationError('This player has already been drafted.')
    entry = _acquire(team, player, slot_type)
    if not _draft_can_finish(league, draft.rounds, draft.order):
        raise ValidationError('This pick would leave too few eligible players to finish the draft. Select another position.')
    pick = DraftPick.objects.create(draft=draft, number=draft.current_pick, round_number=draft.round_number, team=team, player=player)
    draft.current_pick += 1
    if draft.current_pick > draft.rounds * len(draft.order):
        draft.status = 'complete'
        league.status = 'active'
        league.save(update_fields=['status'])
    draft.save(update_fields=['current_pick', 'status'])
    from .draft_clock import sync_turn
    sync_turn(league, draft, action='pick')
    _activity(league, actor, 'draft_pick', f'Pick {pick.number}: {team.name} selected {player.first_name} {player.last_name}.', team)
    return pick


@transaction.atomic
def pause_draft(league, *, actor):
    return _set_draft_status(league, actor, 'live', 'paused')


@transaction.atomic
def resume_draft(league, *, actor):
    return _set_draft_status(league, actor, 'paused', 'live')


def _set_draft_status(league, actor, expected, target):
    league = _lock(league)
    _commissioner(league, actor)
    draft = Draft.objects.filter(league=league).first()
    if draft is None or draft.status != expected:
        raise ValidationError('The draft cannot make that change now.')
    draft.status = target
    draft.save(update_fields=['status'])
    from .draft_clock import sync_turn
    sync_turn(league, draft, action='pause' if target == 'paused' else 'resume')
    _activity(league, actor, 'draft_status', f'The draft is {target}.')
    return draft


@transaction.atomic
def generate_schedule(league, start_date, num_weeks, *, actor):
    league = _lock(league)
    _commissioner(league, actor)
    if not isinstance(start_date, datetime.date) or start_date.year != league.season or start_date.weekday() != 0:
        raise ValidationError('Choose a Monday in the league season.')
    if type(num_weeks) is not int or not 1 <= num_weeks <= 52:
        raise ValidationError('Choose 1–52 weeks.')
    if (start_date + datetime.timedelta(days=7 * num_weeks - 1)).year != league.season:
        raise ValidationError('The schedule must stay within the league season.')
    if league.weeks.exists():
        raise ValidationError('This league already has a schedule.')
    teams = list(league.teams.order_by('pk'))
    if len(teams) < 2:
        raise ValidationError('At least two teams are required for a schedule.')
    if len(teams) % 2:
        teams.append(None)
    for index in range(num_weeks):
        week_start = start_date + datetime.timedelta(days=7 * index)
        week = Week.objects.create(league=league, number=index + 1, start_date=week_start, end_date=week_start + datetime.timedelta(days=6))
        for pair in range(len(teams) // 2):
            home, away = teams[pair], teams[-1 - pair]
            if home is None:
                home, away = away, None
            elif away is not None and index % 2:
                home, away = away, home
            Matchup.objects.create(week=week, home=home, away=away)
        teams = [teams[0], teams[-1], *teams[1:-1]]
    _activity(league, actor, 'schedule_created', f'The commissioner created a {num_weeks}-week schedule.')
    return list(league.weeks.all())


@transaction.atomic
def update_excluded_dates(week, dates, *, actor):
    league = _lock(week.league)
    _commissioner(league, actor)
    week.refresh_from_db()
    try:
        normalized = sorted({datetime.date.fromisoformat(str(day)).isoformat() for day in dates})
    except (ValueError, TypeError):
        raise ValidationError('Provide valid dates.')
    if any(not week.start_date.isoformat() <= day <= week.end_date.isoformat() for day in normalized):
        raise ValidationError('Excluded dates must fall within this week.')
    week.excluded_dates = normalized
    week.save(update_fields=['excluded_dates'])
    _activity(week.league, actor, 'excluded_dates', f'The commissioner updated scoring days for Week {week.number}.')
    return week


@transaction.atomic
def add_coach(team, coach, *, actor):
    league = _lock(team.league)
    team.refresh_from_db()
    team.league = league
    _team_actor(team, actor)
    from .operations import check_writable
    check_writable(league, actor, feature='coaches', roster=True)
    _freeze_started(league)
    if not eligible_coaches(league).filter(pk=coach.pk).exists():
        raise ValidationError('This coach is outside the selected conferences.')
    if CoachRosterEntry.objects.filter(league=league, coach__real_team_id=coach.real_team_id, released_at__isnull=True).exists():
        raise ValidationError('A coach from this school is already rostered in this league.')
    if team.coach_roster.filter(released_at__isnull=True).exists():
        raise ValidationError('This team already has a coach.')
    entry = CoachRosterEntry.objects.create(league=league, team=team, coach=coach)
    _activity(league, actor, 'coach_add', f'{team.name} added {coach}.', team)
    return entry


@transaction.atomic
def drop_coach(team, coach, *, actor):
    league = _lock(team.league)
    team.refresh_from_db()
    team.league = league
    _team_actor(team, actor)
    from .operations import check_writable
    check_writable(league, actor, feature='coaches', roster=True)
    _freeze_started(league)
    entry = team.coach_roster.filter(coach=coach, released_at__isnull=True).first()
    if not entry:
        raise ValidationError('This coach is not on this team.')
    entry.released_at = domain_clock.now()
    entry.save(update_fields=['released_at'])
    _activity(league, actor, 'coach_drop', f'{team.name} dropped {coach}.', team)


@transaction.atomic
def propose_trade(sender, receiver, give_player_ids, receive_player_ids, *, actor):
    league = _lock(sender.league)
    sender.refresh_from_db()
    sender.league = league
    _team_actor(sender, actor)
    from .operations import check_writable
    check_writable(league, actor, feature='trades', roster=True)
    receiver.refresh_from_db()
    if receiver.league_id != league.pk or sender.pk == receiver.pk:
        raise ValidationError('Select another team in this league.')
    if league.status != 'active':
        raise ValidationError('Trades are available after the draft.')
    try:
        give, receive = list(map(int, give_player_ids)), list(map(int, receive_player_ids))
    except (TypeError, ValueError):
        raise ValidationError('Select valid players to trade.')
    if not give or not receive or len(set(give + receive)) != len(give + receive):
        raise ValidationError('Select different players from each team.')
    for team, ids in ((sender, give), (receiver, receive)):
        if team.roster.filter(released_at__isnull=True, player_id__in=ids).count() != len(ids):
            raise ValidationError('A selected player is no longer on the expected roster.')
    trade = Trade.objects.create(league=league, sender=sender, receiver=receiver)
    TradeItem.objects.bulk_create([TradeItem(trade=trade, player_id=pk, direction='give') for pk in give] + [TradeItem(trade=trade, player_id=pk, direction='receive') for pk in receive])
    _activity(league, actor, 'trade_proposed', f'{sender.name} proposed a trade with {receiver.name}.', sender)
    return trade


@transaction.atomic
def respond_trade(trade, action, *, actor):
    return _respond_trade(trade, action, actor=actor)


def _respond_trade(trade, action, *, actor, commissioner_override=False):
    league = _lock(trade.league)
    if action == 'accept':
        from .operations import check_writable
        check_writable(league, actor, feature='trades', roster=True)
    _member(league, actor)
    trade.refresh_from_db()
    if trade.status != 'pending':
        raise ValidationError('This trade is no longer pending.')
    expected_owner = trade.sender.owner_id if action == 'cancel' else trade.receiver.owner_id
    if actor.pk != expected_owner and not (commissioner_override and actor.pk == league.commissioner_id):
        raise PermissionDenied('Only the requested team can respond to this trade.')
    if action not in ('accept', 'deny', 'cancel'):
        raise ValidationError('Select a valid trade response.')
    if action == 'accept':
        if league.status != 'active':
            raise ValidationError('Trades are available after the draft.')
        _freeze_started(league)
        movements = []
        for item in trade.items.select_related('player'):
            old, new = (trade.sender, trade.receiver) if item.direction == 'give' else (trade.receiver, trade.sender)
            entry = old.roster.filter(player=item.player, released_at__isnull=True).first()
            if entry is None:
                raise ValidationError('A player is no longer on the expected roster. Cancel this trade.')
            movements.append((entry, new))
        moment = domain_clock.now()
        # Release the whole exchange before allocation so equal-sized trades
        # between full rosters remain possible and failure rolls back everything.
        for entry, new in movements:
            entry.released_at = moment
            entry.save(update_fields=['released_at'])
        for entry, new in movements:
            _acquire(new, entry.player)
        trade.status = 'accepted'
    else:
        trade.status = {'deny': 'denied', 'cancel': 'cancelled'}[action]
    trade.save(update_fields=['status'])
    _activity(league, actor, f'trade_{trade.status}', f'The trade between {trade.sender.name} and {trade.receiver.name} was {trade.status}.')
    return trade


HITTING_FIELDS = {'ab', 'runs', 'hits', 'doubles', 'triples', 'hr', 'rbi', 'bb', 'so', 'sb', 'cs', 'hbp'}
PITCHING_FIELDS = {'outs', 'hits', 'runs', 'er', 'bb', 'so', 'hr', 'win', 'loss', 'save_game'}


def validate_stat_data(stat_type, data):
    fields = HITTING_FIELDS if stat_type == 'hitting' else PITCHING_FIELDS if stat_type == 'pitching' else None
    if fields is None or not isinstance(data, dict) or set(data) != fields:
        raise ValidationError('Provide every statistic for the selected stat type.')
    booleans = {'win', 'loss', 'save_game'} if stat_type == 'pitching' else set()
    for key, value in data.items():
        if key in booleans:
            if type(value) is not bool:
                raise ValidationError(f'{key} must be true or false.')
        elif type(value) is not int or not 0 <= value <= 1000:
            raise ValidationError(f'{key} must be a whole number from 0 to 1000.')
    if stat_type == 'hitting' and (data['hits'] > data['ab'] or data['doubles'] + data['triples'] + data['hr'] > data['hits']):
        raise ValidationError('Hits and extra-base hits exceed their allowed totals.')
    if stat_type == 'pitching' and (data['er'] > data['runs'] or sum(data[key] for key in booleans) > 1):
        raise ValidationError('Check earned runs and pitcher decisions.')
    return data


@transaction.atomic
def submit_dispute(team, player, game, stat_type, proposed_data, *, actor, message=''):
    league = _lock(team.league)
    team.refresh_from_db()
    team.league = league
    _member(league, actor)
    if team.owner_id != actor.pk:
        raise PermissionDenied('Submit disputes for your own team.')
    _validate_player(league, player)
    if game.date.year != league.season or player.real_team_id not in (game.home_team_id, game.away_team_id):
        raise ValidationError('Select a game played by this player’s real team in this season.')
    validate_stat_data(stat_type, proposed_data)
    if StatDispute.objects.filter(league=league, team=team, player=player, game=game, stat_type=stat_type, status='pending').exists():
        raise ValidationError('A dispute for these statistics is already pending.')
    dispute = StatDispute.objects.create(league=league, team=team, player=player, game=game, stat_type=stat_type, proposed_data=proposed_data, message=message[:4000])
    _activity(league, actor, 'dispute_submitted', f'{team.name} submitted a statistics correction for {player.first_name} {player.last_name}.', team)
    return dispute


@transaction.atomic
def review_dispute(dispute, approve, *, actor, note=''):
    league = _lock(dispute.league)
    _commissioner(league, actor)
    dispute.refresh_from_db()
    if dispute.status != 'pending':
        raise ValidationError('This dispute has already been reviewed.')
    if approve:
        validate_stat_data(dispute.stat_type, dispute.proposed_data)
        StatOverride.objects.update_or_create(league=league, player=dispute.player, game=dispute.game, stat_type=dispute.stat_type, defaults={'data': dispute.proposed_data})
    dispute.status = 'approved' if approve else 'denied'
    dispute.commissioner_note = note[:4000]
    dispute.reviewed_by = actor
    dispute.reviewed_at = domain_clock.now()
    dispute.save(update_fields=['status', 'commissioner_note', 'reviewed_by', 'reviewed_at'])
    _activity(league, actor, f'dispute_{dispute.status}', f'The commissioner {dispute.status} a statistics correction for {dispute.player.first_name} {dispute.player.last_name}.', dispute.team)
    return dispute


@transaction.atomic
def cancel_dispute(dispute, *, actor):
    league = _lock(dispute.league)
    _member(league, actor)
    dispute.refresh_from_db()
    if dispute.team.owner_id != actor.pk:
        raise PermissionDenied('Only the submitting team can cancel this dispute.')
    if dispute.status != 'pending':
        raise ValidationError('This dispute is no longer pending.')
    dispute.status = 'cancelled'
    dispute.save(update_fields=['status'])
    return dispute
