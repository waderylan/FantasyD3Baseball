"""Private statistical discovery built on shared, source-scoped facts."""
import hashlib
import json
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, F, Max, Q
from django.urls import reverse
from django.utils import timezone

from fantasy_baseball import clock
from league.models import HittingGameLog, PitchingGameLog
from league.player_statistics import eligible_players
from . import research
from .catalog_scope import sample_program_ids
from .stat_feed_models import SavedStatSearch, StatFeedAlert, StatFollow


def _actor(actor):
    if actor is None or not actor.is_authenticated or not get_user_model().objects.filter(pk=actor.pk, is_active=True).exists():
        raise PermissionDenied('Sign in to manage your statistics feed.')


def canonical_filters(values):
    form = research.ResearchForm(values)
    if not form.is_valid():
        raise ValidationError([f'{form.fields[key].label or key}: {error}' for key, errors in form.errors.items() for error in errors])
    result = {}
    for name, value in form.cleaned_data.items():
        if value is None or value == '':
            continue
        if isinstance(value, (list, tuple)):
            result[name] = [str(item) for item in value]
            continue
        if name == 'conference':
            value = value.slug
        elif name == 'school':
            value = value.pk
        elif hasattr(value, 'isoformat'):
            value = value.isoformat()
        result[name] = str(value)
    return result, form


@transaction.atomic
def follow_player(player, *, actor, followed=True):
    _actor(actor)
    if type(followed) is not bool:
        raise ValidationError('Choose follow or unfollow.')
    if not followed:
        StatFollow.objects.filter(owner=actor, player=player).delete()
        return None
    if not eligible_players(player.season, player.real_team.sport).filter(pk=player.pk).exists():
        raise ValidationError('This player is outside the verified catalog.')
    existing = StatFollow.objects.filter(owner=actor, player=player).first()
    if existing:
        return existing
    baseline = set()
    for model in (HittingGameLog, PitchingGameLog):
        baseline.update(model.objects.filter(player=player, game__date__lte=clock.localdate()).values_list('game_id', flat=True))
    return StatFollow.objects.create(owner=actor, player=player, baseline_game_ids=sorted(baseline))


def save_search(values, *, actor, name, alerts_enabled=True):
    _actor(actor)
    name = name.strip() if isinstance(name, str) else ''
    if not 1 <= len(name) <= 80 or type(alerts_enabled) is not bool:
        raise ValidationError('Enter a search name of 1–80 characters and choose an alert setting.')
    filters, form = canonical_filters(values)
    fingerprint = hashlib.sha256(json.dumps(filters, sort_keys=True).encode()).hexdigest()
    # Rank outside SQLite's writer transaction; a draft pick must not wait for
    # an account's full-catalog statistical search.
    for attempt in range(3):
        existing = SavedStatSearch.objects.filter(owner=actor, fingerprint=fingerprint).first()
        scope = research.source_players(form.cleaned_data)
        state, rows = None, []
        if existing is None:
            state = _source_state(scope)
            rows, _, _ = research.ranked_rows(scope, form.cleaned_data)
        with transaction.atomic():
            _actor(actor)
            existing = SavedStatSearch.objects.filter(owner=actor, fingerprint=fingerprint).first()
            if existing:
                existing.name, existing.alerts_enabled = name, alerts_enabled
                existing.save(update_fields=['name', 'alerts_enabled'])
                return existing
            # The initial membership and source watermark must describe the
            # same committed snapshot, just like a later alert read plan.
            if state is None or _source_signature(scope) != state['signature']:
                continue
            return SavedStatSearch.objects.create(owner=actor, name=name, filters=filters, fingerprint=fingerprint,
                alerts_enabled=alerts_enabled, matched_player_ids=[row['player'].pk for row in rows], source_state=state)
    raise ValidationError('Statistics changed while saving. Try again.')


@transaction.atomic
def delete_search(search_id, *, actor):
    _actor(actor)
    search = SavedStatSearch.objects.filter(pk=search_id, owner=actor).first()
    if search is None:
        raise PermissionDenied('Saved search not found.')
    search.delete()


@transaction.atomic
def mark_alerts_read(*, actor, alert_id=None):
    _actor(actor)
    alerts = StatFeedAlert.objects.filter(owner=actor)
    if alert_id is not None:
        if type(alert_id) is not int or not alerts.filter(pk=alert_id).exists():
            raise PermissionDenied('Alert not found.')
        alerts = alerts.filter(pk=alert_id)
    return alerts.filter(read_at__isnull=True).update(read_at=clock.now())


def _new_games(player, *, known_game_ids=(), source_state=None, start_date=None, end_date=None):
    """Use committed source identities for newness and business dates for visibility."""
    samples = sample_program_ids(player.season, player.real_team.sport)
    participants = Q(game__home_team_id=player.real_team_id) | Q(game__away_team_id=player.real_team_id)
    excluded = Q(game__home_team_id__in=samples) | Q(game__away_team_id__in=samples) | Q(game__home_team_id=F('game__away_team_id'))
    games = {}
    for kind, model in (('hitting', HittingGameLog), ('pitching', PitchingGameLog)):
        rows = model.objects.filter(participants, player=player,
            game__date__year=player.season, game__date__lte=clock.localdate(),
            game__home_team__sport=player.real_team.sport, game__away_team__sport=player.real_team.sport).exclude(excluded)
        if known_game_ids:
            rows = rows.exclude(game_id__in=known_game_ids)
        if source_state is not None:
            lower = source_state.get('signature', {}).get(kind, [0, 0])[0] or 0
            pending = source_state.get('pending', {}).get(kind, [])
            rows = rows.filter(Q(pk__gt=lower) | Q(pk__in=pending))
        if start_date is not None:
            rows = rows.filter(game__date__gte=start_date)
        if end_date is not None:
            rows = rows.filter(game__date__lte=end_date)
        games.update(rows.values_list('game_id', 'game__date'))
    return games


def _source_signature(scope):
    signature = {}
    for kind, model in (('hitting', HittingGameLog), ('pitching', PitchingGameLog)):
        row = model.objects.filter(player__in=scope).aggregate(last_pk=Max('pk'), count=Count('pk'))
        signature[kind] = [row['last_pk'] or 0, row['count']]
    return signature


def _source_state(scope):
    signature = _source_signature(scope)
    pending = {kind: list(model.objects.filter(player__in=scope, pk__lte=signature[kind][0],
        game__date__year=F('player__season'), game__date__gt=clock.localdate()).values_list('pk', flat=True))
        for kind, model in (('hitting', HittingGameLog), ('pitching', PitchingGameLog))}
    return {'signature': signature, 'pending': pending}


def _process_follow(follow_id, cutoff):
    follow = StatFollow.objects.select_related('player__real_team', 'owner').filter(pk=follow_id).first()
    if follow is None or not follow.alerts_enabled or not follow.owner.is_active:
        return 0
    player = follow.player
    signature = _source_signature([player])
    games = {}
    if eligible_players(player.season, player.real_team.sport).filter(pk=player.pk).exists():
        games = _new_games(player, known_game_ids=follow.baseline_game_ids)
    keys = {f'follow:{follow.pk}:game:{pk}' for pk in games}
    existing = set(StatFeedAlert.objects.filter(owner=follow.owner, event_key__in=keys).values_list('event_key', flat=True))
    count = 0
    with transaction.atomic():
        current = StatFollow.objects.select_related('owner').filter(pk=follow.pk).first()
        if current is None or not current.alerts_enabled or not current.owner.is_active or current.source_since != follow.source_since:
            return 0
        if _source_signature([player]) != signature:
            return 0
        for game_id, date in games.items():
            if f'follow:{follow.pk}:game:{game_id}' in existing:
                continue
            _, created = StatFeedAlert.objects.get_or_create(owner=follow.owner,
                event_key=f'follow:{follow.pk}:game:{game_id}', defaults={'kind': 'player_game', 'follow': follow,
                    'player': player, 'game_id': game_id,
                    'title': f'{player.first_name} {player.last_name}: new game stats',
                    'body': f'{player.real_team.name} · {date.strftime("%b %d, %Y")}',
                    'target_path': reverse('competition:player_analysis', args=[player.pk])})
            count += int(created)
        current.baseline_game_ids = sorted(set(current.baseline_game_ids) | set(games))
        current.source_since = cutoff
        current.last_checked_at = cutoff
        current.save(update_fields=['baseline_game_ids', 'source_since', 'last_checked_at'])
    return count


def _process_search(search_id, cutoff):
    search = SavedStatSearch.objects.select_related('owner').filter(pk=search_id).first()
    if search is None or not search.alerts_enabled or not search.owner.is_active:
        return 0
    form = research.ResearchForm(search.filters)
    if not form.is_valid():
        # Annual membership may have changed after saving. Keep the search for
        # its owner to review instead of widening its scope or editing facts.
        search.last_checked_at = cutoff
        search.save(update_fields=['last_checked_at'])
        return 0
    scope = research.source_players(form.cleaned_data)
    state = _source_state(scope)
    if state == search.source_state and not any(state['pending'].values()):
        SavedStatSearch.objects.filter(pk=search.pk, source_state=search.source_state).update(last_checked_at=cutoff)
        return 0
    rows, first, last = research.ranked_rows(scope, form.cleaned_data)
    previous = set(search.matched_player_ids)
    plans = []
    for row in rows:
        player = row['player']
        if player.pk in previous:
            continue
        new_games = _new_games(player, source_state=search.source_state, start_date=first, end_date=last)
        if not new_games:
            continue
        game_id = max(new_games, key=lambda pk: (new_games[pk], pk))
        plans.append((player, game_id, row['value_display']))
    matched = {row['player'].pk for row in rows}
    count = 0
    with transaction.atomic():
        current = SavedStatSearch.objects.select_related('owner').filter(pk=search.pk).first()
        if (current is None or not current.alerts_enabled or not current.owner.is_active
                or current.source_state != search.source_state or current.fingerprint != search.fingerprint):
            return 0
        # The SQLite IMMEDIATE transaction now excludes source commits until
        # this short write completes. A late import observed here invalidates
        # the read plan, including imports stamped before its commit time.
        if _source_signature(scope) != state['signature']:
            return 0
        query = urlencode(search.filters, doseq=True)
        for player, game_id, value in plans:
            _, created = StatFeedAlert.objects.get_or_create(owner=search.owner,
                event_key=f'search:{search.pk}:player:{player.pk}:game:{game_id}', defaults={
                    'kind': 'search_match', 'search': current, 'player': player, 'game_id': game_id,
                    'title': f'{player.first_name} {player.last_name} matches {search.name}'[:180],
                    'body': f'{dict(form.fields["metric"].choices)[form.cleaned_data["metric"]]}: {value}',
                    'target_path': reverse('competition:statistics') + '?' + query})
            count += int(created)
        current.matched_player_ids = sorted(matched)
        current.source_state = state
        current.source_since = cutoff
        current.last_checked_at = cutoff
        current.save(update_fields=['matched_player_ids', 'source_state', 'source_since', 'last_checked_at'])
    return count


def process_stat_alerts(*, owner_id=None, limit=25):
    """Trusted local processor; repeated runs do not duplicate source events."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValidationError('Choose 1–1000 records per batch.')
    follows = StatFollow.objects.filter(owner__is_active=True, alerts_enabled=True)
    searches = SavedStatSearch.objects.filter(owner__is_active=True, alerts_enabled=True)
    if owner_id is not None:
        follows, searches = follows.filter(owner_id=owner_id), searches.filter(owner_id=owner_id)
    cutoff = timezone.now()
    counts = {'player_alerts': 0, 'search_alerts': 0}
    for pk in list(follows.order_by('last_checked_at', 'pk').values_list('pk', flat=True)[:limit]):
        counts['player_alerts'] += _process_follow(pk, cutoff)
    for pk in list(searches.order_by('last_checked_at', 'pk').values_list('pk', flat=True)[:limit]):
        counts['search_alerts'] += _process_search(pk, cutoff)
    return counts
