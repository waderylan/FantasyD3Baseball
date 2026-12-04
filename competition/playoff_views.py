from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST, require_http_methods

from . import operations, playoffs
from .playoff_forms import GenerateBracketForm, PlayoffConfigForm, ReasonForm, ResolveTieForm
from .playoff_models import PlayoffConfig, PlayoffMatch, PlayoffTournament
from .views import commissioner, member, render_league


def _enabled(league):
    if not operations.feature_enabled(league, 'playoffs'):
        raise Http404('Playoffs are disabled in this league.')


@member
@require_http_methods(['GET', 'POST'])
def playoffs_view(request, league):
    _enabled(league)
    config = PlayoffConfig.objects.filter(league=league).first()
    tournament = PlayoffTournament.objects.filter(league=league, season=league.season).select_related('champion').first()
    action = request.POST.get('action') if request.method == 'POST' else None
    config_form = PlayoffConfigForm(request.POST if action == 'configure' else None, prefix='config', league=league, config=config)
    generate_form = GenerateBracketForm(request.POST if action == 'generate' else None, prefix='generate', league=league, size=config.size if config else 4)
    process_form = ReasonForm(request.POST if action == 'process' else None, prefix='process')
    if request.method == 'POST':
        commissioner(request, league)
        form = {'configure': config_form, 'generate': generate_form, 'process': process_form}.get(action)
        if form is None:
            raise Http404
        if form.is_valid():
            try:
                values = form.cleaned_data
                if action == 'configure':
                    playoffs.configure_playoffs(league, actor=request.user, reason=values['reason'],
                        **{key: values[key] for key in ('size', 'regular_end', 'start_date', 'tiebreakers')})
                elif action == 'generate':
                    playoffs.generate_bracket(league, actor=request.user, reason=values['reason'], seed_order=values['seed_order'])
                else:
                    playoffs.process_playoffs(league, actor=request.user, reason=values['reason'])
                messages.success(request, 'Playoffs updated.')
                return redirect('competition:playoffs', league_id=league.pk)
            except ValidationError as exc:
                form.add_error(None, exc)
    rounds = []
    if tournament:
        for round in tournament.rounds.select_related('week').prefetch_related(
                Prefetch('matches', queryset=PlayoffMatch.objects.select_related('home', 'away', 'winner'))):
            for match in round.matches.all():
                if match.state == 'tied':
                    match.resolution_form = ResolveTieForm(league=league, match=match, prefix=f'resolve-{match.pk}')
            rounds.append(round)
    return render_league(request, 'playoffs', config=config, tournament=tournament, rounds=rounds,
                         config_form=config_form, generate_form=generate_form, process_form=process_form)


@member
@require_POST
def resolve_tie_view(request, league, match_id):
    _enabled(league); commissioner(request, league)
    match = get_object_or_404(PlayoffMatch.objects.select_related('round__tournament'), pk=match_id,
                             round__tournament__league=league, round__tournament__season=league.season)
    form = ResolveTieForm(request.POST, league=league, match=match, prefix=f'resolve-{match.pk}')
    if form.is_valid():
        try:
            playoffs.resolve_playoff_tie(league, match, form.cleaned_data['winner'], actor=request.user,
                                         reason=form.cleaned_data['reason'])
            messages.success(request, 'Tied playoff result resolved.')
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
    else:
        messages.error(request, 'Choose a participating team and enter a reason.')
    return redirect('competition:playoffs', league_id=league.pk)
