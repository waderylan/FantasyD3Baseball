"""Private preparation tools and explicit, audited commissioner autopicks."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Max
from fantasy_baseball import clock

from . import operations, scoring, services
from .models import Activity, Draft, RosterEntry, SiteAudit, Team
from .preparation import DraftQueueItem, WatchedPlayer


def feature_enabled(league, key):
    return operations.feature_enabled(league, key) is True


def _feature(league, key):
    if not feature_enabled(league, key):
        raise PermissionDenied('This feature is disabled for this league.')


def _owner(team, actor):
    services._authenticated(actor)
    if not actor.is_active:
        raise PermissionDenied('This account is inactive.')
    # Reload the boundary and ownership instead of trusting a caller's cached instance.
    actual = Team.objects.select_related('league').filter(pk=team.pk, league_id=team.league_id).first()
    if actual is None or actual.owner_id != actor.pk:
        raise PermissionDenied('Only the team owner can access this private draft queue.')
    return actual


def watched_players(league, *, actor):
    services._member(league, actor, writable=False)
    _feature(league, 'watchlist')
    return WatchedPlayer.objects.filter(league=league, owner=actor).select_related('player', 'player__real_team')


@transaction.atomic
def watch_player(league, player, *, actor, watched=True):
    services._member(league, actor)
    league = services._lock(league)
    services._member(league, actor)
    operations.check_writable(league, actor)
    _feature(league, 'watchlist')
    if type(watched) is not bool:
        raise ValidationError('Choose whether to watch this player.')
    if not watched:
        WatchedPlayer.objects.filter(league=league, owner=actor, player=player).delete()
        return None
    services._validate_player(league, player)
    return WatchedPlayer.objects.get_or_create(league=league, owner=actor, player=player)[0]


def _available(league):
    occupied = RosterEntry.objects.filter(league=league, released_at__isnull=True).values('player_id')
    return services.eligible_players(league).exclude(pk__in=occupied)


def queued_players(team, *, actor):
    team = _owner(team, actor)
    _feature(team.league, 'draft_queue')
    return DraftQueueItem.objects.filter(team=team, team__league=team.league, player__in=_available(team.league)).select_related('player', 'player__real_team')


def _editable(team, actor):
    team = _owner(team, actor)
    league = services._lock(team.league)
    team = _owner(team, actor)
    operations.check_writable(league, actor)
    _feature(league, 'draft_queue')
    if league.status not in {'setup', 'drafting'}:
        raise ValidationError('The draft has finished; the draft queue is closed.')
    DraftQueueItem.objects.filter(team=team, team__league=league).exclude(player__in=_available(league)).delete()
    return team


@transaction.atomic
def queue_player(team, player, *, actor):
    team = _editable(team, actor)
    services._validate_player(team.league, player)
    if not _available(team.league).filter(pk=player.pk).exists():
        raise ValidationError('This player is already rostered in this league.')
    existing = DraftQueueItem.objects.filter(team=team, player=player).first()
    if existing:
        return existing
    last = DraftQueueItem.objects.filter(team=team).aggregate(last=Max('rank'))['last'] or 0
    return DraftQueueItem.objects.create(team=team, player=player, rank=last + 1)


@transaction.atomic
def remove_queued_player(team, player, *, actor):
    team = _editable(team, actor)
    DraftQueueItem.objects.filter(team=team, team__league=team.league, player=player).delete()


@transaction.atomic
def move_queued_player(team, player, direction, *, actor):
    team = _editable(team, actor)
    if direction not in {'up', 'down'}:
        raise ValidationError('Choose up or down.')
    items = list(DraftQueueItem.objects.filter(team=team, team__league=team.league))
    index = next((i for i, item in enumerate(items) if item.player_id == player.pk), None)
    if index is None:
        raise ValidationError('This player is not in your available draft queue.')
    target = index + (-1 if direction == 'up' else 1)
    if target < 0 or target >= len(items):
        return
    items[index], items[target] = items[target], items[index]
    # Vacate the destination ranks first; SQLite checks uniqueness per row.
    offset = max(item.rank for item in items) + len(items) + 1
    DraftQueueItem.objects.filter(team=team).update(rank=F('rank') + offset)
    for rank, item in enumerate(items, 1):
        item.rank = rank
    DraftQueueItem.objects.bulk_update(items, ['rank'])


@transaction.atomic
def autopick(league, *, actor, expected_pick, reason):
    services._commissioner(league, actor)
    league = services._lock(league)
    operations._admin(league, actor)
    operations.check_writable(league, actor)
    _feature(league, 'autopick')
    reason = services._text(reason, 'Reason', max_length=500)
    draft = Draft.objects.filter(league=league).first()
    if draft is None or draft.status != 'live' or league.status != 'drafting':
        raise ValidationError('The draft is not accepting picks.')
    if type(expected_pick) is not int or expected_pick != draft.current_pick:
        raise ValidationError('The draft has advanced. Refresh the draft room before picking.')
    team = league.teams.get(pk=draft.on_clock_team_id)
    for player, method in autopick_candidates(league, team):
        try:
            # make_pick opens a savepoint: a rejected candidate leaves no roster,
            # pick, revision, or activity changes behind before the next candidate.
            pick = services.make_pick(league, player, actor=actor, expected_pick=expected_pick)
        except ValidationError:
            continue
        Activity.objects.create(league=league, team=team, actor=actor, kind='draft_autopick',
                                description=f'Commissioner autopick {pick.number}: {team.name} selected {player.first_name} {player.last_name}; method: {method}; reason: {reason}')
        SiteAudit.objects.create(league=league, actor=actor, action='draft_autopick', reason=reason,
                                 before={'current_pick': expected_pick},
                                 after={'pick': pick.number, 'team_id': team.pk, 'player_id': player.pk, 'method': method})
        return pick
    raise ValidationError('No available player can be drafted without preventing the draft from finishing.')


def autopick_candidates(league, team):
    """Trusted draft operations share queue order and deterministic ranking."""
    available = list(_available(league))
    candidates = {player.pk: player for player in available}
    queue_ids = []
    if feature_enabled(league, 'draft_queue'):
        queue_ids = list(DraftQueueItem.objects.filter(team=team, team__league=league, player_id__in=candidates).values_list('player_id', flat=True))
    totals = scoring.player_point_totals(available, league, end_date=clock.localdate())
    from league.careers import previous_season_statistics
    from .draft_statistics import points_for_stats
    previous = previous_season_statistics(available)
    historical = {player.pk: points_for_stats(previous.get(player.pk, {}), league) for player in available}
    fallback = sorted(available, key=lambda player: (-totals[player.pk],
        historical[player.pk] is None, -(historical[player.pk] or 0),
        player.last_name.casefold(), player.first_name.casefold(), player.pk))
    ordered = [(candidates[pk], 'private queue') for pk in queue_ids]
    queued_ids = set(queue_ids)
    ordered.extend((player, 'recorded season points, verified prior-season points, then name') for player in fallback if player.pk not in queued_ids)
    return ordered
