"""Read-only draft snapshots and authenticated commands for the live room."""
import datetime as dt
import hashlib
import json
import time

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from fantasy_baseball import clock
from . import draft_tools, forms, operations, scoring, services
from .draft_clock_models import DraftClock
from .draft_statistics import has_statistics, points_for_stats, season_statistics
from .draft_clock_views import clock_context
from .models import Draft, RosterEntry
from .views import available, context, filtered_players, member, posted_id


SORTS = {'points', 'name', 'games', 'average', 'slugging', 'ops', 'hr', 'rbi', 'outs', 'so', 'era', 'whip'}
HITTING_SORTS = {'average', 'slugging', 'ops', 'hr', 'rbi'}
PITCHING_SORTS = {'outs', 'era', 'whip'}


def _writable(request, league):
    if getattr(request, 'demo_mode', False) or getattr(request, 'inspection_mode', False):
        return False
    try:
        operations.check_writable(league, request.user)
    except (PermissionDenied, ValidationError):
        return False
    return True


def _selection(request, league):
    raw = request.GET.get('stats', 'previous')
    return 'current' if raw == 'current' else 'previous'


def _version(request, league, draft, pick_clock):
    query = [(key, values) for key, values in sorted(request.GET.lists()) if key != 'version']
    # A source import need not change the fantasy league revision. Refresh stats
    # at least every 30 real seconds while lightweight turn polling continues.
    policy = operations.policy_for(league)
    values = [league.revision, draft.current_pick if draft else None,
              draft.status if draft else None, draft.order if draft else None,
              pick_clock.deadline.isoformat() if pick_clock and pick_clock.deadline else None,
              request.team.pk if request.team else None, _writable(request, league),
              operations.default_features() | (policy.features if policy else {}),
              query, int(time.time() // 30)]
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:24]


def room_context(request, league):
    draft = Draft.objects.filter(league=league).first()
    teams = list(league.teams.order_by('pk'))
    team_map = {team.pk: team for team in teams}
    on_clock = team_map.get(draft.on_clock_team_id) if draft else None
    writable = _writable(request, league)
    can_pick = bool(writable and draft and draft.status == 'live' and on_clock and (
        league.commissioner_id == request.user.pk or (request.team and request.team.pk == on_clock.pk)))
    queue_enabled = bool(writable and request.team and operations.feature_enabled(league, 'draft_queue'))
    queued = list(draft_tools.queued_players(request.team, actor=request.user)) if queue_enabled else []
    queued_ids = {item.player_id for item in queued}
    candidates = list(filtered_players(request, available(league)))
    stats_mode = _selection(request, league)
    stat_view = request.GET.get('view', 'pitching' if request.GET.get('position') == 'P' else 'hitting')
    stat_view = stat_view if stat_view in {'hitting', 'pitching'} else 'hitting'
    stats = season_statistics(candidates, league, previous=stats_mode == 'previous')
    rows = []
    current_points = scoring.player_point_totals(candidates, league, end_date=clock.localdate()) if stats_mode == 'current' else {}
    for player in candidates:
        line = stats.get(player.pk, {})
        hitting, pitching = line.get('hitting', {}), line.get('pitching', {})
        games = (pitching if stat_view == 'pitching' else hitting).get('games')
        has_hitting, has_pitching = has_statistics(hitting, 'hitting'), has_statistics(pitching, 'pitching')
        has_stats = has_hitting or has_pitching
        rows.append({'player': player, 'historical_player': line.get('player'), 'hitting': hitting,
                     'pitching': pitching, 'games': games, 'has_stats': has_stats,
                     'has_hitting': has_hitting, 'has_pitching': has_pitching,
                     'points': current_points.get(player.pk, points_for_stats(line, league)) if has_stats else None,
                     'queued': player.pk in queued_ids})
    sort = request.GET.get('sort', 'points')
    sort = sort if sort in SORTS else 'points'
    incompatible_sort = sort in (PITCHING_SORTS if stat_view == 'hitting' else HITTING_SORTS)
    if incompatible_sort:
        sort = 'points'
    ascending = not incompatible_sort and request.GET.get('direction') == 'asc'
    if 'direction' not in request.GET and sort in {'name', 'era', 'whip'}:
        ascending = True

    def value(row):
        if sort == 'name':
            return (row['player'].last_name.casefold(), row['player'].first_name.casefold())
        if not row['has_stats']:
            return None
        if sort in {'points', 'games'}:
            return row[sort]
        return row[stat_view].get(sort) if sort == 'so' else row['pitching'].get(sort) if sort in {'outs', 'era', 'whip'} else row['hitting'].get(sort)

    populated = [row for row in rows if value(row) is not None]
    missing = [row for row in rows if value(row) is None]
    populated.sort(key=lambda row: (row['player'].last_name.casefold(), row['player'].first_name.casefold(), row['player'].pk))
    populated.sort(key=value, reverse=not ascending)
    missing.sort(key=lambda row: (row['player'].last_name.casefold(), row['player'].first_name.casefold(), row['player'].pk))
    page = Paginator(populated + missing, 40).get_page(request.GET.get('page'))
    picks = list(draft.picks.select_related('player__real_team', 'team').order_by('number')) if draft else []
    picks_by_number = {pick.number: pick for pick in picks}
    board = []
    order = [team_map[pk] for pk in draft.order if pk in team_map] if draft else teams
    if draft:
        for round_index in range(draft.rounds):
            round_order = draft.order if round_index % 2 == 0 else list(reversed(draft.order))
            number_by_team = {pk: round_index * len(draft.order) + index + 1 for index, pk in enumerate(round_order)}
            board.append({'number': round_index + 1, 'cells': [
                {'number': number_by_team[team.pk], 'pick': picks_by_number.get(number_by_team[team.pk]),
                 'on_clock': draft.status == 'live' and number_by_team[team.pk] == draft.current_pick}
                for team in order]})
    query = request.GET.copy()
    query.pop('page', None)
    query.pop('version', None)
    hitting_query, pitching_query = query.copy(), query.copy()
    hitting_query['view'], pitching_query['view'] = 'hitting', 'pitching'
    for view_query, incompatible in ((hitting_query, PITCHING_SORTS), (pitching_query, HITTING_SORTS)):
        if view_query.get('sort') in incompatible:
            view_query['sort'], view_query['direction'] = 'points', 'desc'
    own_roster = list(RosterEntry.objects.filter(league=league, team=request.team,
        released_at__isnull=True).select_related('player__real_team')) if request.team else []
    own_roster.sort(key=lambda entry: (list(services.SLOT_LIMITS).index(entry.slot_type), entry.slot_number))
    clock_values = clock_context(league)
    pick_clock = clock_values['pick_clock']
    values = dict(draft=draft, page=page, rows=page.object_list, query=query.urlencode(),
        teams=teams, board_teams=order, board=board, on_clock=on_clock, picks=list(reversed(picks)),
        writable=writable, can_pick=can_pick, queued=queued, queue_enabled=queue_enabled,
        queue_editable=queue_enabled and league.status in {'setup', 'drafting'}, own_roster=own_roster,
        stats_mode=stats_mode, stats_year=league.season - int(stats_mode == 'previous'),
        stat_view=stat_view, hitting_view_query=hitting_query.urlencode(), pitching_view_query=pitching_query.urlencode(),
        sort=sort, direction='asc' if ascending else 'desc',
        schools=services.eligible_players(league).values('real_team_id', 'real_team__name').distinct().order_by('real_team__name'),
        start_form=forms.DraftStartForm(initial={'rounds': league.roster_size}),
        timer_expired=bool(pick_clock and pick_clock.deadline and pick_clock.deadline <= clock.now()), **clock_values)
    return values


def _payload(request, league, *, force=False):
    league.refresh_from_db()
    draft = Draft.objects.filter(league=league).first()
    pick_clock = DraftClock.objects.filter(league=league).first()
    now = clock.now()
    version = _version(request, league, draft, pick_clock)
    payload = {'version': version, 'server_now': now.isoformat(),
               'current_pick': draft.current_pick if draft else None,
               'status': draft.status if draft else 'pending',
               'your_turn': bool(draft and draft.status == 'live' and request.team and draft.on_clock_team_id == request.team.pk),
               'deadline': pick_clock.deadline.isoformat() if pick_clock and pick_clock.deadline and operations.feature_enabled(league, 'draft_clock') else None}
    if not force and request.GET.get('version') == version:
        payload['unchanged'] = True
        return payload
    values = context(request, **room_context(request, league))
    payload['sections'] = {name: render_to_string(f'competition/draft/{name}.html', values, request=request)
                           for name in ('status', 'players', 'sidebar', 'board')}
    return payload


@member
@require_GET
def draft_state(request, league):
    response = JsonResponse(_payload(request, league))
    response['Cache-Control'] = 'private, no-store'
    return response


@member
@require_POST
def draft_command(request, league):
    action = request.POST.get('action', '')
    try:
        if action == 'start':
            form = forms.DraftStartForm(request.POST)
            if not form.is_valid():
                raise ValidationError([str(error) for errors in form.errors.values() for error in errors])
            services.start_draft(league, actor=request.user, **form.cleaned_data)
        elif action == 'pick':
            player = get_object_or_404(services.eligible_players(league), pk=posted_id(request, 'player_id'))
            services.make_pick(league, player, actor=request.user, expected_pick=posted_id(request, 'expected_pick'))
        elif action == 'pause':
            services.pause_draft(league, actor=request.user)
        elif action == 'resume':
            services.resume_draft(league, actor=request.user)
        elif action == 'undo':
            operations.undo_pick(league, actor=request.user, expected_pick=posted_id(request, 'expected_pick'), reason=request.POST.get('reason', ''))
        elif action == 'autopick':
            draft_tools.autopick(league, actor=request.user, expected_pick=posted_id(request, 'expected_pick'), reason=request.POST.get('reason', ''))
        elif action in {'queue', 'unqueue', 'up', 'down'}:
            if request.team is None:
                raise PermissionDenied('Join this league to manage a draft queue.')
            player = get_object_or_404(services.eligible_players(league), pk=posted_id(request, 'player_id'))
            if action == 'queue':
                draft_tools.queue_player(request.team, player, actor=request.user)
            elif action == 'unqueue':
                draft_tools.remove_queued_player(request.team, player, actor=request.user)
            else:
                draft_tools.move_queued_player(request.team, player, action, actor=request.user)
        elif action == 'clock':
            from .draft_clock import configure_clock
            from .draft_clock_views import ClockForm
            form = ClockForm(request.POST)
            if not form.is_valid():
                raise ValidationError([str(error) for errors in form.errors.values() for error in errors])
            configure_clock(league, actor=request.user, **form.cleaned_data)
        else:
            raise Http404('Draft action not found.')
    except ValidationError as exc:
        return JsonResponse({'error': ' '.join(exc.messages)}, status=409 if action in {'pick', 'undo', 'autopick'} else 400)
    except PermissionDenied as exc:
        return JsonResponse({'error': str(exc) or 'This action is unavailable.'}, status=403)
    return JsonResponse({'ok': True})


@member
@require_GET
def draft_research(request, league):
    raw_ids = request.GET.get('players', '').split(',')
    if not 1 <= len(raw_ids) <= 2 or any(not value.isascii() or not value.isdigit() or len(value) > 18 for value in raw_ids):
        raise Http404('Choose one or two players.')
    ids = list(dict.fromkeys(int(value) for value in raw_ids))
    players = list(services.eligible_players(league).filter(pk__in=ids).select_related('real_team'))
    if len(players) != len(ids):
        raise Http404('Player not found in this league.')
    previous = _selection(request, league) == 'previous'
    statistics = season_statistics(players, league, previous=previous)
    draft = Draft.objects.filter(league=league).first()
    on_clock = league.teams.filter(pk=draft.on_clock_team_id).first() if draft else None
    writable = _writable(request, league)
    can_pick = bool(writable and draft and draft.status == 'live' and on_clock and (
        league.commissioner_id == request.user.pk or (request.team and request.team.pk == on_clock.pk)))
    queue_editable = bool(writable and request.team and league.status in {'setup', 'drafting'}
                          and operations.feature_enabled(league, 'draft_queue'))
    queued_ids = {item.player_id for item in draft_tools.queued_players(request.team, actor=request.user)} if queue_editable else set()
    owners = {entry.player_id: entry.team for entry in RosterEntry.objects.filter(league=league,
        player_id__in=ids, released_at__isnull=True).select_related('team')}
    rows = [{'player': player, 'record': statistics.get(player.pk, {}),
             'can_pick': can_pick and player.pk not in owners,
             'queue_editable': queue_editable and player.pk not in owners,
             'queued': player.pk in queued_ids, 'owned_by': owners.get(player.pk),
             'has_stats': any(has_statistics(statistics.get(player.pk, {}).get(kind, {}), kind)
                              for kind in ('hitting', 'pitching'))} for player in players]
    html = render_to_string('competition/draft/research.html', context(request, research_rows=rows,
        stats_year=league.season - int(previous), draft=draft, on_clock=on_clock), request=request)
    response = JsonResponse({'html': html})
    response['Cache-Control'] = 'private, no-store'
    return response
