"""Owner-only waiver claims and explicit commissioner deadline processing."""
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from fantasy_baseball import clock as domain_clock
from django.views.decorators.http import require_POST, require_GET

from . import services, waivers
from .operations import feature_enabled
from .waiver_forms import WaiverClaimForm, WaiverDeadlineForm
from .waiver_models import WaiverAccount, WaiverClaim, WaiverRound, WaiverSettings
from .views import member, render_league, error_message, commissioner


def _feature(league):
    if not feature_enabled(league, 'waivers'):
        raise Http404('Waivers are disabled.')


@require_GET
@member
def waiver_page(request, league):
    _feature(league)
    round = waivers.pending_round(league)
    config = WaiverSettings.objects.filter(league=league).first()
    claims = WaiverClaim.objects.none()
    account = None
    if request.team and (request.user.is_authenticated or getattr(request, 'demo_mode', False)):
        claim_owner = request.team.owner if getattr(request, 'demo_mode', False) else request.user
        claims = WaiverClaim.objects.filter(league=league, team=request.team, submitted_by=claim_owner).select_related('player', 'drop_player', 'round').order_by('-round__closes_at', 'rank', 'pk')
        account = WaiverAccount.objects.filter(league=league, team=request.team).first()
    selected = None
    form = None
    if request.GET.get('player'):
        if len(request.GET['player']) > 18 or not request.GET['player'].isascii() or not request.GET['player'].isdigit():
            raise Http404
        selected = get_object_or_404(services.eligible_players(league), pk=request.GET['player'])
        if request.team and round and round.closes_at > domain_clock.now():
            existing = claims.filter(round=round, player=selected).first()
            form = WaiverClaimForm(team=request.team, round=round, initial={'player_id': selected.pk,
                'bid': existing.bid if existing else 0, 'drop_player': existing.drop_player_id if existing else None})
    deadline_form = WaiverDeadlineForm(initial={'mode': config.mode, 'initial_budget': config.initial_budget, 'timezone_name': config.timezone_name}) if config else WaiverDeadlineForm()
    local_deadline = round.closes_at.astimezone(ZoneInfo(config.timezone_name)).strftime('%Y-%m-%d %H:%M %Z') if round and config else ''
    return render_league(request, 'waivers', waiver_round=round, waiver_config=config, waiver_account=account,
        local_deadline=local_deadline, selected_player=selected, claim_form=form, deadline_form=deadline_form,
        page=Paginator(claims, 50).get_page(request.GET.get('page')),
        priorities=WaiverAccount.objects.filter(league=league).select_related('team'),
        deadline_open=bool(round and round.closes_at > domain_clock.now()))


@require_POST
@member
def waiver_submit(request, league):
    _feature(league)
    if request.team is None:
        raise Http404
    round = waivers.pending_round(league)
    if round is None:
        raise Http404('There is no open waiver deadline.')
    form = WaiverClaimForm(request.POST, team=request.team, round=round)
    if form.is_valid():
        player = get_object_or_404(services.eligible_players(league), pk=form.cleaned_data['player_id'])
        try:
            waivers.submit_claim(request.team, player, actor=request.user, bid=form.cleaned_data['bid'], drop_player=form.cleaned_data['drop_player'])
            messages.success(request, 'Claim submitted.')
        except ValidationError as exc:
            error_message(request, exc)
    else:
        messages.error(request, 'Check the player, bid and optional drop.')
    return redirect('competition:waivers', league_id=league.pk)


@require_POST
@member
def waiver_claim_action(request, league, claim_id, action):
    _feature(league)
    claim = get_object_or_404(WaiverClaim, pk=claim_id, league=league, team=request.team, submitted_by=request.user)
    try:
        waivers.change_claim(claim, actor=request.user, action=action)
    except ValidationError as exc:
        error_message(request, exc)
    return redirect('competition:waivers', league_id=league.pk)


@require_POST
@member
def waiver_open(request, league):
    _feature(league)
    commissioner(request, league)
    form = WaiverDeadlineForm(request.POST)
    if form.is_valid():
        try:
            waivers.open_round(league, actor=request.user, **form.cleaned_data)
            messages.success(request, 'Waiver deadline opened.')
        except ValidationError as exc:
            error_message(request, exc)
    else:
        for errors in form.errors.values():
            messages.error(request, ' '.join(errors))
    return redirect('competition:waivers', league_id=league.pk)


@require_POST
@member
def waiver_round_action(request, league, round_id, action):
    _feature(league)
    round = get_object_or_404(WaiverRound, pk=round_id, league=league)
    try:
        if action == 'process':
            result = waivers.process_round(round, actor=request.user)
            messages.success(request, f'{result["succeeded"]} claims added; {result["failed"]} claims failed.')
        elif action == 'cancel':
            waivers.cancel_round(round, actor=request.user)
            messages.success(request, 'Waiver deadline cancelled.')
        else:
            raise Http404
    except ValidationError as exc:
        error_message(request, exc)
    return redirect('competition:waivers', league_id=league.pk)
