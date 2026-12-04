"""League member endpoints for private watchlists and draft queues."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from league.models import Player
from . import draft_tools, services
from .models import Draft
from .views import error_message, filtered_players, member, posted_id, render_league


@member
def preparation(request, league):
    watch_enabled = draft_tools.feature_enabled(league, 'watchlist')
    queue_enabled = draft_tools.feature_enabled(league, 'draft_queue')
    if not (watch_enabled or queue_enabled):
        raise Http404('Draft preparation is disabled.')
    if request.team is None:
        raise Http404('Join this league with a team to use private preparation tools.')
    watched = list(draft_tools.watched_players(league, actor=request.user)) if watch_enabled else []
    queued = list(draft_tools.queued_players(request.team, actor=request.user)) if queue_enabled else []
    watched_ids = {item.player_id for item in watched}
    queued_ids = {item.player_id for item in queued}
    occupied = set(league.roster_entries.filter(released_at__isnull=True).values_list('player_id', flat=True))
    available_only = request.GET.get('available') == '1'
    players = services.eligible_players(league)
    if available_only:
        players = players.exclude(pk__in=occupied)
    page = Paginator(filtered_players(request, players), 50).get_page(request.GET.get('page'))
    for player in page:
        player.is_watched = player.pk in watched_ids
        player.is_queued = player.pk in queued_ids
        player.is_available = player.pk not in occupied
    draft = Draft.objects.filter(league=league).first()
    query = request.GET.copy()
    query.pop('page', None)
    return render_league(request, 'preparation', watch_enabled=watch_enabled, queue_enabled=queue_enabled,
                         watched=watched, queued=queued, page=page, available_only=available_only,
                         queue_editable=league.status in {'setup', 'drafting'}, draft=draft, query=query.urlencode())


@require_POST
@member
def preparation_action(request, league, player_id, action):
    if request.team is None:
        raise Http404
    player = get_object_or_404(Player, pk=player_id)
    try:
        if action in {'watch', 'unwatch'}:
            draft_tools.watch_player(league, player, actor=request.user, watched=action == 'watch')
        elif action == 'queue':
            draft_tools.queue_player(request.team, player, actor=request.user)
        elif action == 'unqueue':
            draft_tools.remove_queued_player(request.team, player, actor=request.user)
        elif action in {'up', 'down'}:
            draft_tools.move_queued_player(request.team, player, action, actor=request.user)
        else:
            raise Http404
    except ValidationError as exc:
        error_message(request, exc)
    return redirect('competition:preparation', league_id=league.pk)


@require_POST
@member
def autopick_action(request, league):
    try:
        pick = draft_tools.autopick(league, actor=request.user, expected_pick=posted_id(request, 'expected_pick'),
                                   reason=request.POST.get('reason', ''))
        messages.success(request, f'Autopick {pick.number}: {pick.player.first_name} {pick.player.last_name}.')
    except ValidationError as exc:
        error_message(request, exc)
    return redirect('competition:draft', league_id=league.pk)
