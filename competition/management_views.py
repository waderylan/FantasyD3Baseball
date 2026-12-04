"""Commissioner tools and the superuser-only site console."""
import json
from functools import wraps

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import operations, services
from .models import League, LeaguePolicy, Lineup, RosterEntry, SiteAudit, Team
from .operations_models import default_features
from .views import member, commissioner, context, error_message, posted_id, render_league


class ReasonForm(forms.Form):
    reason = forms.CharField(max_length=2000, widget=forms.Textarea, label='Reason')


class PolicyForm(ReasonForm):
    roster_locked = forms.BooleanField(required=False, label='Lock member roster changes')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        labels = {'watchlist': 'Player watchlists', 'draft_queue': 'Private draft queues', 'autopick': 'Commissioner autopick', 'trades': 'Trades', 'coaches': 'Coaching staff slot',
                  'waivers': 'Waiver claims', 'draft_clock': 'Draft clock', 'playoffs': 'Playoffs',
                  'notifications': 'In-app notifications', 'trade_block': 'Trade block'}
        for key in default_features():
            self.fields[key] = forms.BooleanField(required=False, label=labels[key])
        self.fields['coaches'].help_text = 'Turning this off removes coaching staff from future lineups. Locked weeks keep their recorded points.'


def site_admin(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        operations._site_admin(request.user)
        return view(request, *args, **kwargs)
    return wrapped


@member
def controls(request, league):
    commissioner(request, league)
    policy = operations.policy_for(league)
    initial = {'roster_locked': policy.roster_locked if policy else False, **default_features(), **(policy.features if policy else {})}
    form = PolicyForm(request.POST if request.POST.get('action') == 'policy' else None, initial=initial)
    if request.method == 'POST':
        action = request.POST.get('action')
        reason = request.POST.get('reason', '')
        try:
            if action == 'policy' and form.is_valid():
                values = form.cleaned_data
                operations.update_policy(league, actor=request.user, roster_locked=values['roster_locked'], features={k: values[k] for k in default_features()}, reason=values['reason'])
            elif action == 'rename':
                operations.rename_league(league, request.POST.get('name', ''), actor=request.user, reason=reason)
            elif action == 'transfer':
                owner = get_object_or_404(get_user_model(), pk=posted_id(request, 'owner_id'))
                operations.transfer_commissioner(league, owner, actor=request.user, reason=reason)
                messages.success(request, 'Commissioner role transferred.')
                return redirect('competition:overview', league_id=league.pk)
            elif action == 'reset':
                operations.reset_competition(league, actor=request.user, confirmation=request.POST.get('confirmation', ''), reason=reason)
            elif action == 'manual_start':
                operations.activate_without_draft(league, actor=request.user, reason=reason)
            elif action in {'archive', 'unarchive'}:
                operations.archive_league(league, action == 'archive', actor=request.user, reason=reason)
            elif action == 'excluded':
                week = get_object_or_404(league.weeks, pk=posted_id(request, 'week_id'))
                dates = [item.strip() for item in request.POST.get('dates', '').split(',') if item.strip()]
                services.update_excluded_dates(week, dates, actor=request.user)
            else:
                if action == 'policy':
                    return render_league(request, 'controls', form=form, policy=policy, teams=league.teams.select_related('owner'), weeks=league.weeks.all())
                raise Http404
            messages.success(request, 'League updated.')
            return redirect('competition:controls', league_id=league.pk)
        except ValidationError as exc:
            error_message(request, exc)
    return render_league(request, 'controls', form=form, policy=policy, teams=league.teams.select_related('owner'), weeks=league.weeks.all())


@member
def manage_teams(request, league):
    commissioner(request, league)
    if request.method == 'POST':
        team = get_object_or_404(league.teams, pk=posted_id(request, 'team_id'))
        reason = request.POST.get('reason', '')
        action = request.POST.get('action')
        try:
            if action == 'rename':
                services.update_team_name(team, request.POST.get('name', ''), actor=request.user)
            elif action == 'reassign':
                owner = get_user_model().objects.filter(username=request.POST.get('username', ''), is_active=True).first()
                if owner is None:
                    raise ValidationError('No active account has that username.')
                operations.reassign_team(team, owner, actor=request.user, reason=reason)
            elif action == 'remove':
                operations.remove_team(team, actor=request.user, reason=reason)
            else:
                raise Http404
            messages.success(request, 'Team updated.')
            return redirect('competition:manage_teams', league_id=league.pk)
        except ValidationError as exc:
            error_message(request, exc)
    return render_league(request, 'manage_teams', teams=league.teams.select_related('owner'), weeks=league.weeks.all())


@member
def correct_lineup(request, league, team_id, week_id):
    commissioner(request, league)
    team = get_object_or_404(league.teams, pk=team_id)
    week = get_object_or_404(league.weeks, pk=week_id)
    from .models import SLOT_LIMITS
    history_ids = RosterEntry.objects.filter(team=team).values('player_id')
    candidates = services.eligible_players(league).filter(Q(pk__in=history_ids) | Q(lineup__team=team, lineup__week=week)).distinct()
    choices = [('', 'Empty')] + [(p.pk, str(p)) for p in candidates]
    form = ReasonForm(request.POST or None)
    saved = {(r.slot_type, r.slot_number): r.player_id for r in Lineup.objects.filter(team=team, week=week)}
    for kind, count in SLOT_LIMITS.items():
        for number in range(1, count + 1):
            key = f'{kind}_{number}'
            form.fields[key] = forms.ChoiceField(choices=choices, required=False, label=f'{kind}{number}', initial=saved.get((kind, number), ''))
    if request.method == 'POST' and form.is_valid():
        assignments = [{'slot_type': kind, 'slot_number': n, 'player_id': int(form.cleaned_data[f'{kind}_{n}']) if form.cleaned_data[f'{kind}_{n}'] else None}
                       for kind, count in SLOT_LIMITS.items() for n in range(1, count + 1)]
        try:
            operations.correct_lineup(team, week, assignments, actor=request.user, reason=form.cleaned_data['reason'])
            messages.success(request, 'Weekly lineup corrected.')
            return redirect('competition:manage_teams', league_id=league.pk)
        except ValidationError as exc:
            form.add_error(None, exc)
    return render_league(request, 'lineup_correction', team=team, week=week, form=form)


@member
@require_POST
def undo_pick(request, league):
    commissioner(request, league)
    try:
        operations.undo_pick(league, actor=request.user, expected_pick=posted_id(request, 'expected_pick'), reason=request.POST.get('reason', ''))
        messages.success(request, 'Last pick undone. The draft is paused.')
    except ValidationError as exc:
        error_message(request, exc)
    return redirect('competition:draft', league_id=league.pk)


@member
def export_league(request, league):
    commissioner(request, league)
    data = {'name': league.name, 'season': league.season, 'sport': league.sport, 'scoring': league.scoring,
            'visibility': league.visibility, 'max_teams': league.max_teams,
            'conferences': list(league.conferences.values('name', 'slug')),
            'teams': list(league.teams.values('id', 'name', 'owner__username')),
            'rosters': list(league.roster_entries.values('team_id', 'player_id', 'player__first_name', 'player__last_name', 'slot_type', 'slot_number', 'acquired_at', 'released_at')),
            'weeks': list(league.weeks.values('id', 'number', 'start_date', 'end_date', 'excluded_dates', 'locked_at')),
            'matchups': list(league.weeks.values('number', 'matchups__home_id', 'matchups__away_id')),
            'lineups': list(Lineup.objects.filter(week__league=league).values('team_id', 'week_id', 'player_id', 'slot_type', 'slot_number')),
            'disputes': list(league.disputes.values('team_id', 'player_id', 'game_id', 'stat_type', 'proposed_data', 'status'))}
    from .league_export import feature_state
    data.update(feature_state(league, actor=request.user))
    response = HttpResponse(json.dumps(data, default=str, indent=2), content_type='application/json')
    response['Content-Disposition'] = f'attachment; filename="league-{league.pk}-{league.season}.json"'
    response['Cache-Control'] = 'private, no-store'
    return response


@site_admin
def site_console(request):
    qs = League.objects.select_related('commissioner').annotate(team_count=Count('teams', distinct=True)).order_by('-created_at')
    search = request.GET.get('q', '').strip()[:100]
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(commissioner__username__icontains=search))
    if request.GET.get('sport') in {'baseball', 'softball'}:
        qs = qs.filter(sport=request.GET['sport'])
    from django.core.paginator import Paginator
    page = Paginator(qs, 50).get_page(request.GET.get('page'))
    return render(request, 'competition/site_console.html', {'page': page, 'league_count': League.objects.count(), 'user_count': get_user_model().objects.count()})


@site_admin
def site_league(request, league_id):
    league = get_object_or_404(League.objects.select_related('commissioner'), pk=league_id)
    if request.method == 'POST':
        owner = None
        if request.POST.get('action') == 'recover_commissioner':
            owner = get_object_or_404(get_user_model(), pk=posted_id(request, 'owner_id'))
        try:
            operations.site_league_control(league, request.POST.get('action'), actor=request.user, reason=request.POST.get('reason', ''), new_commissioner=owner)
            messages.success(request, 'Site control applied.')
            return redirect('competition:site_league', league_id=league.pk)
        except ValidationError as exc:
            error_message(request, exc)
    return render(request, 'competition/site_league.html', {'inspected_league': league, 'teams': league.teams.select_related('owner'), 'policy': operations.policy_for(league),
                   'audit': SiteAudit.objects.filter(league=league).select_related('actor')[:100]})
