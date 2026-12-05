"""Account-private source research with an explicitly selected fantasy league."""
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.http import QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from fantasy_baseball import clock
from league.models import Player
from league.player_statistics import eligible_players, player_totals
from . import operations, scoring, services, stat_feed
from .models import DraftQueueItem, League, RosterEntry
from .stat_feed_models import SavedStatSearch, StatFeedAlert, StatFollow
from .waivers import pending_round
from .research_views import _navigation


def _real_leagues(actor):
    return League.objects.filter(Q(teams__owner=actor) | Q(commissioner=actor)).exclude(
        policy__is_demo=True).exclude(conferences__is_sample=True).distinct()


def _next(request, default='competition:stat_feed'):
    candidate = request.POST.get('next', '')
    if candidate.startswith('/') and not candidate.startswith('//') and url_has_allowed_host_and_scheme(
            candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return candidate
    return reverse(default)


def _reject_demo(request):
    if getattr(request, 'demo_mode', False):
        raise PermissionDenied('Demo leagues are read-only.')


class FeedForm(forms.Form):
    sport = forms.ChoiceField(required=False, choices=[('', 'Both sports'), ('baseball', 'Baseball'), ('softball', 'Softball')])
    season = forms.IntegerField(min_value=2000, max_value=2100)
    league = forms.ModelChoiceField(queryset=League.objects.none(), required=False, empty_label='Stats only')

    def __init__(self, data, *, actor):
        params = data.copy()
        leagues = _real_leagues(actor)
        raw_league = str(params.get('league', ''))
        selected = leagues.filter(pk=int(raw_league)).first() if raw_league.isascii() and raw_league.isdigit() and len(raw_league) <= 18 else None
        params.setdefault('season', str(selected.season if selected else clock.current_year()))
        params.setdefault('sport', selected.sport if selected else '')
        super().__init__(params)
        self.fields['league'].queryset = leagues


class SaveSearchForm(forms.Form):
    name = forms.CharField(max_length=80, label='Name')
    alerts_enabled = forms.BooleanField(required=False, initial=True, label='Notify on new matches')


@never_cache
@login_required
@require_GET
def feed(request):
    _reject_demo(request)
    form = FeedForm(request.GET, actor=request.user)
    follows, rows, selected_league, my_team, can_change = StatFollow.objects.none(), [], None, None, False
    waiver_pending, queue_enabled = False, False
    if form.is_valid():
        data = form.cleaned_data
        selected_league = data['league']
        pool = eligible_players(data['season'], data['sport'])
        follows = StatFollow.objects.filter(owner=request.user, player__in=pool).select_related('player__real_team')
        page = Paginator(follows, 40).get_page(request.GET.get('page'))
        players = [item.player for item in page]
        totals = player_totals(players)
        ownership, points, in_pool, queued = {}, {}, set(), set()
        if selected_league:
            my_team = selected_league.teams.filter(owner=request.user).first()
            in_pool = set(services.eligible_players(selected_league).filter(pk__in=[player.pk for player in players]).values_list('pk', flat=True))
            ownership = {entry.player_id: entry.team for entry in RosterEntry.objects.filter(league=selected_league,
                player_id__in=in_pool, released_at__isnull=True).select_related('team')}
            points = scoring.player_point_totals([player for player in players if player.pk in in_pool], selected_league,
                end_date=clock.localdate())
            try:
                operations.check_writable(selected_league, request.user)
                can_change = my_team is not None
            except (ValidationError, PermissionDenied):
                pass
            waiver_pending = operations.feature_enabled(selected_league, 'waivers') and pending_round(selected_league) is not None
            queue_enabled = operations.feature_enabled(selected_league, 'draft_queue') and selected_league.status in {'setup', 'drafting'}
            if my_team and queue_enabled:
                queued = set(DraftQueueItem.objects.filter(team=my_team, team__league=selected_league,
                    player_id__in=in_pool).values_list('player_id', flat=True))
        for item in page:
            player = item.player
            rows.append({'follow': item, 'player': player, **totals[player.pk], 'in_pool': player.pk in in_pool,
                'team': ownership.get(player.pk), 'points': points.get(player.pk), 'queued': player.pk in queued})
    else:
        page = Paginator(follows, 40).get_page(1)
    searches = list(SavedStatSearch.objects.filter(owner=request.user))
    for search in searches:
        search.open_url = reverse('competition:statistics') + '?' + urlencode(search.filters, doseq=True)
    query = request.GET.copy(); query.pop('page', None)
    navigation = QueryDict('', mutable=True)
    navigation['season'] = str(form.cleaned_data.get('season', clock.current_year()))
    navigation['sport'] = form.cleaned_data.get('sport') or (selected_league.sport if selected_league else 'baseball')
    return render(request, 'competition/research/feed.html', {'feed_form': form, 'rows': rows, 'page': page,
        **_navigation(navigation),
        'query': query.urlencode(), 'searches': searches,
        'alerts': StatFeedAlert.objects.filter(owner=request.user)[:30],
        'unread_count': StatFeedAlert.objects.filter(owner=request.user, read_at__isnull=True).count(),
        'selected_league': selected_league, 'selected_team': my_team, 'can_change': can_change,
        'waiver_pending': waiver_pending, 'queue_enabled': queue_enabled}, status=200 if form.is_valid() else 400)


@never_cache
@login_required
@require_POST
def follow(request, player_id):
    _reject_demo(request)
    player = get_object_or_404(Player.objects.select_related('real_team'), pk=player_id)
    action = request.POST.get('action')
    if action not in {'follow', 'unfollow'}:
        raise Http404('Follow action not found.')
    try:
        stat_feed.follow_player(player, actor=request.user, followed=action == 'follow')
        messages.success(request, 'Player followed.' if action == 'follow' else 'Player unfollowed.')
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    return redirect(_next(request))


@never_cache
@login_required
@require_http_methods(['GET', 'POST'])
def save_search(request):
    _reject_demo(request)
    values = request.POST if request.method == 'POST' else request.GET
    filters, research_form, error = {}, None, None
    try:
        filters, research_form = stat_feed.canonical_filters(values)
    except ValidationError as exc:
        error = ' '.join(exc.messages)
    form = SaveSearchForm(request.POST if request.method == 'POST' else
        {'name': 'My statistics search', 'alerts_enabled': True})
    if error:
        form.add_error(None, error)
    if request.method == 'POST' and not error and form.is_valid():
        try:
            stat_feed.save_search(filters, actor=request.user, **form.cleaned_data)
        except ValidationError as exc:
            form.add_error(None, ' '.join(exc.messages))
        else:
            messages.success(request, 'Search saved.')
            return redirect('competition:stat_feed')
    items = [(key, item) for key, value in filters.items() for item in (value if isinstance(value, list) else [value])]
    return render(request, 'competition/research/save_search.html', {'save_form': form, 'filter_items': items,
        'research_form': research_form}, status=400 if error or request.method == 'POST' else 200)


@never_cache
@login_required
@require_POST
def remove_search(request, search_id):
    _reject_demo(request)
    stat_feed.delete_search(search_id, actor=request.user)
    return redirect('competition:stat_feed')


@never_cache
@login_required
@require_POST
def mark_read(request):
    _reject_demo(request)
    raw = request.POST.get('alert_id', '')
    if raw and (not raw.isascii() or not raw.isdigit() or len(raw) > 18):
        raise Http404
    stat_feed.mark_alerts_read(actor=request.user, alert_id=int(raw) if raw else None)
    return redirect(_next(request))


@never_cache
@login_required
@require_POST
def player_action(request, league_id, player_id, action):
    _reject_demo(request)
    league = get_object_or_404(_real_leagues(request.user), pk=league_id)
    team = get_object_or_404(league.teams, owner=request.user)
    player = get_object_or_404(services.eligible_players(league), pk=player_id)
    try:
        if action in {'queue', 'unqueue'}:
            from . import draft_tools
            if action == 'queue':
                draft_tools.queue_player(team, player, actor=request.user)
            else:
                draft_tools.remove_queued_player(team, player, actor=request.user)
            messages.success(request, 'Draft queue updated.')
        elif action == 'add':
            services.add_player(team, player, actor=request.user)
            messages.success(request, 'Player added.')
        else:
            raise Http404
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    return redirect(_next(request))
