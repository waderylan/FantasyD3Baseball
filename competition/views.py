"""Member HTTP endpoints. Resolve a league and membership before any fantasy query."""
import datetime
from functools import wraps

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Case, CharField, F, Q, When, Window
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Greatest, Least, RowNumber
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from fantasy_baseball import clock as domain_clock
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST, require_http_methods
from django.views.decorators.cache import never_cache

from league.models import Coach, Player, RealGame, ScheduledGame
from . import forms, services, scoring
from .models import (Activity, Draft, Invitation, League, Matchup, RosterEntry,
                     SLOT_CHOICES, SLOT_LIMITS, SLOT_ELIGIBLE, StatDispute, Team, Trade, Week)


def member(view):
    @never_cache
    @wraps(view)
    def wrapped(request, league_id, *args, **kwargs):
        from .demo import is_demo_league, resolve_demo_team, SAFE_METHODS
        if not request.user.is_authenticated:
            league = League.objects.filter(pk=league_id, policy__is_demo=True).first()
            if league is None:
                return redirect_to_login(request.get_full_path())
        else:
            league = get_object_or_404(League, pk=league_id)
        if is_demo_league(league):
            if request.method not in SAFE_METHODS:
                raise PermissionDenied('Demo leagues are read-only.')
            request.league, request.team = league, resolve_demo_team(request, league)
            return view(request, league, *args, **kwargs)
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if getattr(request, 'demo_mode', False):
            return redirect('competition:overview', league_id=request.demo_league_id)
        team = league.teams.filter(owner=request.user).first()
        from fantasy_baseball.admin_site import is_meta_admin
        may_inspect = request.user.is_superuser and is_meta_admin(request.user)
        if team is None and league.commissioner_id != request.user.pk and not may_inspect:
            raise Http404('League not found.')
        request.inspection_mode = team is None and may_inspect
        request.league, request.team = league, team
        return view(request, league, *args, **kwargs)
    return wrapped


def context(request, **kwargs):
    from .operations import policy_for
    from .operations_models import default_features
    policy = policy_for(request.league)
    features = {**default_features(), **(policy.features if policy else {})}
    unread = 0
    if features['notifications'] and request.team and not getattr(request, 'demo_mode', False):
        from .community_models import Notification
        unread = Notification.objects.filter(league=request.league, recipient=request.user, read_at__isnull=True).count()
    return {'league': request.league, 'my_team': request.team,
            'is_commissioner': request.league.commissioner_id == request.user.pk and not getattr(request, 'demo_mode', False),
            'position_choices': ['C', 'IF', 'OF', 'P'], 'slot_types': SLOT_CHOICES,
            'features': features, 'policy': policy, 'unread_notifications': unread,
            'demo_mode': getattr(request, 'demo_mode', False),
            'demo_teams': request.league.teams.all() if getattr(request, 'demo_mode', False) else [],
            'inspection_mode': getattr(request, 'inspection_mode', False), **kwargs}


def render_league(request, template, **kwargs):
    return render(request, f'competition/{template}.html', context(request, **kwargs))


def error_message(request, exc):
    messages.error(request, ' '.join(exc.messages))


def posted_id(request, key):
    raw = request.POST.get(key, '')
    if not raw.isascii() or not raw.isdigit() or len(raw) > 18 or int(raw) < 1:
        raise Http404
    return int(raw)


def commissioner(request, league):
    if league.commissioner_id != request.user.pk:
        raise PermissionDenied


def available(league):
    occupied = RosterEntry.objects.filter(league=league, released_at__isnull=True).values('player_id')
    return services.eligible_players(league).exclude(pk__in=occupied).select_related('real_team')


def filtered_players(request, qs):
    search = request.GET.get('q', '').strip()[:100]
    for word in search.split():
        qs = qs.filter(Q(first_name__icontains=word) | Q(last_name__icontains=word))
    if request.GET.get('position') in {'C', 'IF', 'OF', 'P'}:
        qs = qs.filter(position=request.GET['position'])
    school_id = request.GET.get('school', '')
    if school_id:
        if not school_id.isascii() or not school_id.isdigit() or len(school_id) > 18:
            return qs.none()
        qs = qs.filter(real_team_id=int(school_id))
    return qs


@login_required
def leagues(request):
    items = League.objects.filter(Q(teams__owner=request.user) | Q(commissioner=request.user)).distinct()
    return render(request, 'competition/leagues.html', {'leagues': items})


@never_cache
@require_http_methods(['GET', 'POST'])
def register(request):
    if request.user.is_authenticated:
        next_url = request.GET.get('next', '')
        if url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
            return redirect(next_url)
        return redirect('competition:leagues')
    if request.method == 'POST':
        from .auth import reserve_registration, throttle_response
        if not reserve_registration(request.META.get('REMOTE_ADDR', 'unknown')):
            return throttle_response()
    form = forms.RegisterForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        login(request, user)
        next_url = request.POST.get('next', '')
        if url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
            return redirect(next_url)
        return redirect('competition:leagues')
    return render(request, 'competition/form.html', {'form': form, 'title': 'Create account', 'button': 'Create account', 'next': request.GET.get('next', '')})


@login_required
def league_create(request):
    form = forms.LeagueForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data.copy()
        data['conference_ids'] = list(data.pop('conferences').values_list('pk', flat=True))
        try:
            league = services.create_league(actor=request.user, **data)
            return redirect('competition:overview', league_id=league.pk)
        except ValidationError as exc:
            form.add_error(None, exc)
    return render(request, 'competition/form.html', {'form': form, 'title': 'Create league', 'button': 'Create league'})


@login_required
def join(request, token):
    invitation = get_object_or_404(Invitation.objects.select_related('league'), token=token)
    form = forms.JoinForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            team = services.join_league(token, actor=request.user, **form.cleaned_data)
            return redirect('competition:overview', league_id=team.league_id)
        except ValidationError as exc:
            form.add_error(None, exc)
    response = render(request, 'competition/form.html', {'form': form, 'title': f'Join {invitation.league.name}', 'button': 'Join league'})
    response['Referrer-Policy'] = 'no-referrer'
    return response


@member
def overview(request, league):
    from .team_statistics import league_summary
    today = domain_clock.localdate()
    week = league.weeks.filter(start_date__lte=today, end_date__gte=today).first()
    upcoming = league.weeks.filter(end_date__gte=today).first()
    summary = league_summary(league)
    return render_league(request, 'overview', teams=[row['team'] for row in summary['rows']], season_summary=summary, rows=summary['rows'], current_week=week,
                         upcoming_week=upcoming, activities=Activity.objects.filter(league=league)[:8],
                         draft=Draft.objects.filter(league=league).first())


@member
def players(request, league):
    qs = services.eligible_players(league).select_related('real_team')
    if request.GET.get('available'):
        qs = available(league)
    qs = filtered_players(request, qs)
    page = Paginator(qs.order_by('last_name', 'first_name', 'pk'), 40).get_page(request.GET.get('page'))
    ownership = {r.player_id: r.team for r in RosterEntry.objects.filter(league=league, released_at__isnull=True, player_id__in=[p.pk for p in page]).select_related('team')}
    totals = scoring.player_point_totals(list(page), league)
    rows = [{'player': p, 'team': ownership.get(p.pk), 'points': totals[p.pk]} for p in page]
    query = request.GET.copy()
    query.pop('page', None)
    return render_league(request, 'players', rows=rows, page=page, query=query.urlencode(),
                         assign_teams=league.teams.all() if league.commissioner_id == request.user.pk else [],
                         schools=services.eligible_players(league).values('real_team_id', 'real_team__name').distinct().order_by('real_team__name'))


@member
def player_detail(request, league, player_id):
    player = get_object_or_404(services.eligible_players(league).select_related('real_team'), pk=player_id)
    logs = list(player.hitting_logs.filter(game__date__year=league.season).select_related('game__away_team', 'game__home_team'))
    pitching = list(player.pitching_logs.filter(game__date__year=league.season).select_related('game__away_team', 'game__home_team'))
    from .models import StatOverride
    overrides = {(o.stat_type, o.game_id): o.data for o in StatOverride.objects.filter(league=league, player=player)}
    for kind, rows in [('hitting', logs), ('pitching', pitching)]:
        for log in rows:
            if (kind, log.game_id) in overrides:
                for key, value in overrides[kind, log.game_id].items():
                    setattr(log, key, value)
                log.league_corrected = True
    owner = RosterEntry.objects.filter(league=league, player=player, released_at__isnull=True).select_related('team').first()
    return render_league(request, 'player', player=player, hitting=logs, pitching=pitching, ownership=owner,
                         points=scoring.player_points(player, league))


@member
@require_POST
def player_action(request, league, player_id, action):
    target_team = request.team
    if request.POST.get('team_id'):
        if league.commissioner_id != request.user.pk:
            raise PermissionDenied
        target_team = league.teams.filter(pk=posted_id(request, 'team_id')).first()
    if target_team is None:
        raise PermissionDenied
    if action in {'drop', 'move'}:
        entry = get_object_or_404(target_team.roster.select_related('player'), league=league,
                                 player_id=player_id, released_at__isnull=True)
        player = entry.player
    elif action == 'add':
        player = get_object_or_404(services.eligible_players(league), pk=player_id)
    else:
        raise Http404
    try:
        if action == 'add':
            services.add_player(target_team, player, actor=request.user)
            messages.success(request, f'{player.first_name} {player.last_name} added.')
        elif action == 'drop':
            services.drop_player(target_team, player, actor=request.user)
            messages.success(request, f'{player.first_name} {player.last_name} dropped.')
        elif action == 'move':
            try:
                slot_number = int(request.POST.get('slot_number', ''))
            except ValueError:
                raise ValidationError('Select a lineup slot.')
            services.move_player(target_team, player, request.POST.get('slot_type', ''), slot_number, actor=request.user)
            messages.success(request, 'Lineup saved.')
        else:
            raise Http404
    except ValidationError as exc:
        error_message(request, exc)
    return redirect('competition:roster', league_id=league.pk, team_id=target_team.pk)


@member
def roster(request, league, team_id):
    team = get_object_or_404(league.teams, pk=team_id)
    entries = list(team.roster.filter(released_at__isnull=True).select_related('player__real_team'))
    slot_order = {key: n for n, (key, _) in enumerate(SLOT_CHOICES)}
    entries.sort(key=lambda r: (slot_order.get(r.slot_type, 99), r.slot_number))
    totals = scoring.player_point_totals([r.player for r in entries], league)
    rows = [{'entry': r, 'points': totals[r.player_id], 'needs_review': r.player.position not in SLOT_ELIGIBLE.get(r.slot_type, set())} for r in entries]
    slots = [{'type': key, 'number': n, 'label': f'{key}{n}'} for key, count in SLOT_LIMITS.items() for n in range(1, count + 1)]
    return render_league(request, 'roster', team=team, rows=rows, slots=slots,
                         has_ineligible_slot=any(row['needs_review'] for row in rows),
                         can_manage_roster=(team.owner_id == request.user.pk or league.commissioner_id == request.user.pk) and not getattr(request, 'demo_mode', False))


@member
def draft_room(request, league):
    from .draft_clock_views import clock_context
    draft = Draft.objects.filter(league=league).first()
    page = Paginator(filtered_players(request, available(league)).order_by('last_name', 'first_name', 'pk'), 40).get_page(request.GET.get('page'))
    on_clock = league.teams.filter(pk=draft.on_clock_team_id).first() if draft else None
    query = request.GET.copy()
    query.pop('page', None)
    return render_league(request, 'draft', **clock_context(league), draft=draft, page=page, query=query.urlencode(),
                         picks=draft.picks.select_related('player', 'team').order_by('-number') if draft else [],
                         on_clock=on_clock, teams=league.teams.all(), start_form=forms.DraftStartForm(initial={'rounds': league.roster_size}))


@member
@require_POST
def draft_action(request, league, action):
    try:
        if action == 'start':
            form = forms.DraftStartForm(request.POST)
            if not form.is_valid():
                raise ValidationError([str(e) for errors in form.errors.values() for e in errors])
            services.start_draft(league, actor=request.user, **form.cleaned_data)
        elif action == 'pick':
            player = get_object_or_404(services.eligible_players(league), pk=posted_id(request, 'player_id'))
            try:
                expected = int(request.POST.get('expected_pick', ''))
            except ValueError:
                raise ValidationError('Refresh the draft before making a pick.')
            services.make_pick(league, player, actor=request.user, expected_pick=expected)
        elif action == 'pause':
            services.pause_draft(league, actor=request.user)
        elif action == 'resume':
            services.resume_draft(league, actor=request.user)
        else:
            raise Http404
    except ValidationError as exc:
        error_message(request, exc)
    return redirect('competition:draft', league_id=league.pk)


@member
def schedule(request, league):
    weeks = league.weeks.prefetch_related('matchups__home', 'matchups__away')
    return render_league(request, 'schedule', weeks=weeks)


@member
def matchup(request, league, matchup_id):
    game = get_object_or_404(Matchup.objects.select_related('week', 'home', 'away'), pk=matchup_id, week__league=league)
    home_rows = scoring.team_week_breakdown(game.home, game.week)
    away_rows = scoring.team_week_breakdown(game.away, game.week) if game.away else []
    return render_league(request, 'matchup', matchup=game,
                         home_points=sum((row['points'] for row in home_rows), 0),
                         away_points=sum((row['points'] for row in away_rows), 0) if game.away else None,
                         sides=[{'team': game.home, 'rows': home_rows}] + ([{'team': game.away, 'rows': away_rows}] if game.away else []))


@member
def standings_view(request, league):
    from .team_statistics import league_summary
    summary = league_summary(league)
    return render_league(request, 'standings', rows=summary['rows'], season_summary=summary)


@member
def games(request, league):
    real_teams = services.eligible_players(league).values('real_team_id')
    qs = RealGame.objects.filter(Q(home_team_id__in=real_teams) | Q(away_team_id__in=real_teams),
        date__year=league.season, home_team__sport=league.sport, away_team__sport=league.sport).select_related('home_team', 'away_team')
    scheduled = ScheduledGame.objects.filter(conference__in=league.conferences.all(), sport=league.sport,
        date__year=league.season).order_by('date', 'game_number', 'pk')
    filter_form = forms.CollegeGamesFilterForm(request.GET)
    if filter_form.is_valid():
        values = filter_form.cleaned_data
        if values['date_from']:
            scheduled = scheduled.filter(date__gte=values['date_from'])
            qs = qs.filter(date__gte=values['date_from'])
        if values['date_to']:
            scheduled = scheduled.filter(date__lte=values['date_to'])
            qs = qs.filter(date__lte=values['date_to'])
        scheduled = scheduled.filter(status=values['status']) if values['status'] else scheduled.exclude(status='REMOVED')
        if values['status'] and values['status'] != 'FINAL':
            qs = qs.none()
    else:
        scheduled, qs = scheduled.none(), qs.none()
    scheduled = scheduled.annotate(_fixture_identity=Case(
        When(status='FINAL', start_time_utc__isnull=False, home_score__isnull=False, away_score__isnull=False,
             source_details__identity_quarantine__isnull=True,
             source_details__display_fixture_key__regex=r'^v1:[0-9a-f]{64}$',
             then=KeyTextTransform('display_fixture_key', 'source_details')),
        default=F('source_event_id'), output_field=CharField(),
    )).annotate(_fixture_row=Window(expression=RowNumber(), partition_by=[F('_fixture_identity'),
        F('date'), F('sport'), F('game_number'), F('start_time_utc'), Least('home_score', 'away_score'),
        Greatest('home_score', 'away_score')],
        order_by=F('pk').asc())).filter(_fixture_row=1)
    query = request.GET.copy()
    query.pop('page', None)
    schedule_query = request.GET.copy()
    schedule_query.pop('schedule_page', None)
    return render_league(request, 'games', page=Paginator(qs, 50).get_page(request.GET.get('page')),
        schedule_page=Paginator(scheduled, 50).get_page(request.GET.get('schedule_page')),
        filter_form=filter_form, query=query.urlencode(), schedule_query=schedule_query.urlencode())


@member
def activity(request, league):
    qs = Activity.objects.filter(league=league).select_related('team', 'actor').order_by('-created_at', '-pk')
    return render_league(request, 'activity', page=Paginator(qs, 50).get_page(request.GET.get('page')))


@member
def settings_view(request, league):
    commissioner(request, league)
    action = request.POST.get('action') if request.method == 'POST' else None
    invite_form = forms.InviteForm(request.POST if action == 'invite' else None)
    schedule_form = forms.ScheduleForm(request.POST if action == 'schedule' else None)
    scoring_form = forms.ScoringForm(request.POST if action == 'scoring' else None, scoring=league.scoring)
    conference_form = forms.ConferenceForm(request.POST if action == 'conferences' else None, initial={'conferences': league.conferences.all()})
    listing_form = forms.LeagueListingForm(request.POST if action == 'listing' else None,
        initial={'visibility': league.visibility, 'max_teams': league.max_teams})
    try:
        if action == 'listing' and listing_form.is_valid():
            services.configure_discovery(league, actor=request.user, **listing_form.cleaned_data)
            messages.success(request, 'Joining settings saved.')
            return redirect('competition:settings', league_id=league.pk)
        if action == 'invite' and invite_form.is_valid():
            services.create_invitation(league, actor=request.user, **invite_form.cleaned_data)
            messages.success(request, 'Invitation created. Copy the link below.')
            return redirect('competition:settings', league_id=league.pk)
        if action == 'schedule' and schedule_form.is_valid():
            services.generate_schedule(league, actor=request.user, **schedule_form.cleaned_data)
            messages.success(request, 'Schedule created.')
            return redirect('competition:schedule', league_id=league.pk)
        if action == 'scoring' and scoring_form.is_valid():
            services.update_scoring(league, {key: str(value) for key, value in scoring_form.cleaned_data.items()}, actor=request.user)
            messages.success(request, 'Scoring saved.')
            return redirect('competition:settings', league_id=league.pk)
        if action == 'conferences' and conference_form.is_valid():
            services.update_conferences(league, list(conference_form.cleaned_data['conferences'].values_list('pk', flat=True)), actor=request.user)
            messages.success(request, 'Player pool saved.')
            return redirect('competition:settings', league_id=league.pk)
        if action == 'freeze':
            week = get_object_or_404(league.weeks, pk=posted_id(request, 'week_id'))
            services.freeze_week(week, actor=request.user)
            messages.success(request, 'Lineups locked for this week.')
            return redirect('competition:settings', league_id=league.pk)
    except ValidationError as exc:
        error_message(request, exc)
    invitations = [{'invitation': inv, 'url': request.build_absolute_uri(reverse('competition:join', args=[inv.token]))}
                   for inv in Invitation.objects.filter(league=league).order_by('-pk')[:20]]
    return render_league(request, 'settings', invite_form=invite_form, schedule_form=schedule_form,
                         scoring_form=scoring_form, conference_form=conference_form, listing_form=listing_form,
                         invitations=invitations, weeks=league.weeks.all())


@member
@require_POST
def revoke_invitation(request, league, invitation_id):
    commissioner(request, league)
    invitation = get_object_or_404(Invitation, pk=invitation_id, league=league)
    services.revoke_invitation(invitation, actor=request.user)
    messages.success(request, 'Invitation revoked.')
    return redirect('competition:settings', league_id=league.pk)


@member
def trades(request, league):
    if getattr(request, 'demo_mode', False) or getattr(request, 'inspection_mode', False):
        return render_league(request, 'trades', trades=Trade.objects.filter(league=league).select_related('sender', 'receiver').prefetch_related('items__player'))
    if request.team is None:
        raise PermissionDenied
    initial = {}
    receiver_id, player_id = request.GET.get('receiver', ''), request.GET.get('receive', '')
    if all(raw.isascii() and raw.isdigit() and 0 < len(raw) <= 18 for raw in (receiver_id, player_id)):
        if league.roster_entries.filter(team_id=int(receiver_id), player_id=int(player_id),
                                       released_at__isnull=True).exclude(team=request.team).exists():
            initial = {'receiver': receiver_id, 'receive': [player_id]}
    form = forms.TradeForm(request.POST or None, team=request.team, initial=initial)
    if request.method == 'POST' and form.is_valid():
        receiver = get_object_or_404(league.teams, pk=form.cleaned_data['receiver'])
        try:
            services.propose_trade(request.team, receiver, form.cleaned_data['give'], form.cleaned_data['receive'], actor=request.user)
            messages.success(request, 'Trade proposed.')
            return redirect('competition:trades', league_id=league.pk)
        except ValidationError as exc:
            form.add_error(None, exc)
    return render_league(request, 'trades', form=form, trades=Trade.objects.filter(league=league).select_related('sender', 'receiver').prefetch_related('items__player'))


@member
@require_POST
def trade_action(request, league, trade_id, action):
    trade = get_object_or_404(Trade, pk=trade_id, league=league)
    try:
        if request.POST.get('commissioner_override') == '1':
            from .operations import resolve_trade
            resolve_trade(trade, action, actor=request.user, reason=request.POST.get('reason', ''))
        else:
            services.respond_trade(trade, action, actor=request.user)
        messages.success(request, 'Trade updated.')
    except ValidationError as exc:
        error_message(request, exc)
    return redirect('competition:trades', league_id=league.pk)


@member
def disputes(request, league):
    if getattr(request, 'demo_mode', False) or getattr(request, 'inspection_mode', False):
        return render_league(request, 'disputes', disputes=StatDispute.objects.filter(league=league).select_related('player', 'game__home_team', 'game__away_team', 'team'))
    if request.team is None:
        raise PermissionDenied
    kind = request.GET.get('kind', 'hitting')
    if kind not in {'hitting', 'pitching'}:
        kind = 'hitting'
    form = forms.DisputeForm(request.POST or None, league=league, kind=kind, initial={'player': request.GET.get('player'), 'game': request.GET.get('game')})
    if request.method == 'POST':
        action = request.POST.get('action', 'submit')
        try:
            if action in {'approve', 'deny', 'cancel'}:
                dispute = get_object_or_404(StatDispute, league=league, pk=posted_id(request, 'dispute_id'))
                if action == 'cancel':
                    services.cancel_dispute(dispute, actor=request.user)
                else:
                    services.review_dispute(dispute, action == 'approve', actor=request.user, note=request.POST.get('note', ''))
                messages.success(request, 'Dispute updated.')
                return redirect('competition:disputes', league_id=league.pk)
            if action == 'submit' and form.is_valid():
                services.submit_dispute(request.team, form.cleaned_data['player'], form.cleaned_data['game'], kind, form.stat_data(), actor=request.user, message=form.cleaned_data['message'])
                messages.success(request, 'Stat dispute submitted.')
                return redirect('competition:disputes', league_id=league.pk)
        except ValidationError as exc:
            if action == 'submit':
                form.add_error(None, exc)
            else:
                error_message(request, exc)
    return render_league(request, 'disputes', form=form, kind=kind, disputes=StatDispute.objects.filter(league=league).select_related('player', 'game__away_team', 'game__home_team', 'team'))


@member
def team_settings(request, league):
    if getattr(request, 'demo_mode', False):
        return render_league(request, 'team_settings', readonly=True)
    if request.team is None:
        raise PermissionDenied
    form = forms.TeamSettingsForm(request.POST or None, initial={'name': request.team.name})
    if request.method == 'POST' and form.is_valid():
        try:
            services.update_team_name(request.team, actor=request.user, **form.cleaned_data)
            messages.success(request, 'Team name saved.')
            return redirect('competition:team_settings', league_id=league.pk)
        except ValidationError as exc:
            form.add_error(None, exc)
    return render_league(request, 'team_settings', form=form)


@member
def coaches(request, league):
    from .models import CoachRosterEntry
    owned = {entry.coach.real_team_id: entry for entry in CoachRosterEntry.objects.filter(league=league, released_at__isnull=True).select_related('team', 'coach')}
    rows = []
    seen = set()
    for coach in services.eligible_coaches(league):
        if coach.real_team_id in seen:
            continue
        seen.add(coach.real_team_id)
        entry = owned.get(coach.real_team_id)
        display = entry.coach if entry else coach
        rows.append({'coach': display, 'team': entry.team if entry else None,
                     'owned_coach': entry.coach if entry else None, 'in_pool': True})
    for school_id, entry in owned.items():
        if school_id not in seen:
            rows.append({'coach': entry.coach, 'team': entry.team, 'owned_coach': entry.coach, 'in_pool': False})
    totals = scoring.coach_point_totals([row['coach'] for row in rows], league)
    for row in rows:
        row['points'] = totals[row['coach'].pk]
    rows.sort(key=lambda row: (row['coach'].real_team.name, row['coach'].pk))
    return render_league(request, 'coaches', rows=rows, coach_teams=league.teams.all())


@member
@require_POST
def coach_action(request, league, coach_id, action):
    target_team = request.team
    if request.POST.get('team_id'):
        commissioner(request, league)
        target_team = league.teams.filter(pk=posted_id(request, 'team_id')).first()
    if target_team is None:
        raise PermissionDenied
    if action == 'drop':
        entry = get_object_or_404(target_team.coach_roster.select_related('coach'), league=league,
                                 coach_id=coach_id, released_at__isnull=True)
        coach = entry.coach
    else:
        coach = get_object_or_404(services.eligible_coaches(league), pk=coach_id)
    try:
        if action == 'add':
            services.add_coach(target_team, coach, actor=request.user)
        elif action == 'drop':
            services.drop_coach(target_team, coach, actor=request.user)
        else:
            raise Http404
        messages.success(request, 'Coach roster updated.')
    except ValidationError as exc:
        error_message(request, exc)
    return redirect('competition:coaches', league_id=league.pk)
