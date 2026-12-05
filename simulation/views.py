"""Local operator controls; source HTTP is performed only by the worker."""
import datetime
import ipaddress
import json
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from zoneinfo import ZoneInfo

from competition.models import League, Team
from league.models import HittingGameLog, PitchingGameLog, Player, RealGame, ScheduledGame
from league.catalog_sources import CONFERENCES
from .forms import AdvanceForm, SetupForm, ViewAsForm
from .isolation import current_run, require_simulation_instance
from .models import Day, Run


def operator(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not getattr(settings, 'SIMULATION_MODE', False):
            raise Http404
        try:
            require_simulation_instance()
        except ImproperlyConfigured as exc:
            raise Http404 from exc
        try:
            local = ipaddress.ip_address(request.META.get('REMOTE_ADDR', '')).is_loopback
        except ValueError:
            local = False
        if not local:
            return HttpResponseForbidden('Simulation controls require a local connection.')
        run = getattr(request, 'simulation_run', None) or current_run()
        if run is None:
            raise Http404('No simulation is configured.')
        request.simulation_run = run
        request.simulation_current_at = run.current_at
        return view(request, run, *args, **kwargs)
    return wrapped


def next_date(run):
    return run.last_completed_date + datetime.timedelta(days=1) if run.last_completed_date else run.start_date


def setup_initial(run):
    return {'start_date': run.start_date, 'end_date': run.end_date, **run.config,
            'roster_size': run.config.get('roster_size', 18)}


def display_actions(items):
    rows = list(items)
    for row in rows:
        row.display_kind = row.kind.replace('_', ' ').replace(':', ' ').capitalize()
    return rows


def source_progress(run):
    workspace = require_simulation_instance()
    path = workspace / 'artifacts' / f'run-{run.pk}' / 'sources' / 'progress.json'
    try:
        if path.is_symlink() or workspace not in path.resolve().parents:
            return {}
        with path.open('rb') as stream:
            content = stream.read(4097)
        if len(content) > 4096:
            return {}
        data = json.loads(content)
        if not isinstance(data, dict):
            return {}
        return {'stage': str(data.get('current_stage', ''))[:160],
                'status': str(data.get('status', ''))[:24],
                'requests': max(0, int(data.get('request_count', 0)))}
    except (OSError, ValueError, TypeError):
        return {}


def context(run, *, setup_form=None):
    days = Paginator(run.days.order_by('-date'), 30)
    upcoming = next_date(run)
    active = run.status in {'bootstrap', 'running'} or bool(run.lease_token)
    can_continue = run.status == 'ready' or (run.status == 'partial' and run.config.get('allow_partial_sources'))
    queued = bool(can_continue and run.requested_until and upcoming <= run.requested_until and not run.pause_requested)
    return {'run': run, 'setup_form': setup_form or SetupForm(initial=setup_initial(run), season=run.season),
        'advance_form': AdvanceForm(initial={'until': run.end_date}), 'next_date': upcoming,
        'can_edit': run.status == 'new', 'poll': active or queued,
        'busy': active, 'has_days_left': upcoming <= run.end_date,
        'prepared': run.config.get('_bootstrap_phase') == 'done' or bool(run.manager_summary.get('leagues')),
        'counts': {'players': Player.objects.filter(season=run.season).count(),
            'schedules': ScheduledGame.objects.filter(date__year=run.season).count(),
            'games': RealGame.objects.filter(date__year=run.season).count(),
            'hitting': HittingGameLog.objects.filter(game__date__year=run.season).count(),
            'pitching': PitchingGameLog.objects.filter(game__date__year=run.season).count()},
        'display_conferences': [CONFERENCES.get(slug, {}).get('name', slug)
            for slug in run.config.get('conferences', [])],
        'has_source_gaps': run.source_summary.get('status') == 'partial' or run.days.filter(
            source_summary__status='partial').exists(),
        'days_paginator': days,
        'leagues': League.objects.prefetch_related('teams').order_by('sport', 'pk'),
        'actors': get_user_model().objects.filter(is_active=True).filter(
            Q(fantasy_teams__isnull=False) | Q(is_superuser=True)).distinct().order_by('username'),
        'actions': display_actions(run.actions.select_related('actor', 'league').order_by('-pk')[:30]),
        'source_progress': source_progress(run),
        'wall_now': timezone.now()}


@operator
@require_GET
def dashboard(request, run):
    data = context(run)
    data['page'] = data.pop('days_paginator').get_page(request.GET.get('page'))
    return render(request, 'simulation/dashboard.html', data)


@operator
@require_POST
def configure(request, run):
    form = SetupForm(request.POST, season=run.season)
    if form.is_valid():
        with transaction.atomic():
            locked = Run.objects.select_for_update().get(pk=run.pk)
            if locked.status != 'new':
                messages.error(request, 'Setup is locked after roster discovery starts.')
                return redirect('simulation:dashboard')
            data = dict(form.cleaned_data)
            locked.start_date, locked.end_date = data.pop('start_date'), data.pop('end_date')
            data['first_week_date'] = data['first_week_date'].isoformat()
            locked.config = {**locked.config, **data}
            locked.current_at = datetime.datetime.combine(locked.start_date, datetime.time.min, tzinfo=ZoneInfo(settings.TIME_ZONE))
            locked.updated_at = timezone.now()
            locked.save(update_fields=['start_date', 'end_date', 'config', 'current_at', 'updated_at'])
        messages.success(request, 'Setup saved.')
        return redirect('simulation:dashboard')
    data = context(run, setup_form=form)
    data['page'] = data.pop('days_paginator').get_page(1)
    return render(request, 'simulation/dashboard.html', data, status=400)


@operator
@require_POST
def action(request, run, action):
    from . import engine
    try:
        if action == 'bootstrap':
            engine.queue_bootstrap(run.pk)
            messages.success(request, 'Roster discovery queued.')
        elif action in {'next', 'advance'}:
            until = next_date(run)
            if action == 'advance':
                form = AdvanceForm(request.POST)
                if not form.is_valid():
                    raise ValidationError('Choose the last date to run.')
                until = form.cleaned_data['until']
            engine.queue_advance(run.pk, until)
            messages.success(request, f'Queued through {until:%b %d, %Y}.')
        elif action == 'pause':
            engine.pause_run(run.pk)
            messages.success(request, 'Pause requested. The current step will finish first.')
        elif action == 'resume':
            engine.resume_run(run.pk)
            messages.success(request, 'Simulation resumed.')
        elif action == 'allow-partial':
            with transaction.atomic():
                locked = Run.objects.select_for_update().get(pk=run.pk)
                if locked.status != 'partial' or locked.lease_token:
                    raise ValidationError('Only a stopped source-review step can continue with partial data.')
                locked.config = {**locked.config, 'allow_partial_sources': True}
                locked.save(update_fields=['config'])
                engine.resume_run(run.pk)
            messages.success(request, 'Continuing with available sources. Unresolved source failures remain in the reports.')
        else:
            raise Http404
    except (ValidationError, ValueError) as exc:
        messages.error(request, ' '.join(exc.messages) if hasattr(exc, 'messages') else str(exc))
    return redirect('simulation:dashboard')


@operator
@require_POST
def view_as(request, run):
    form = ViewAsForm(request.POST)
    if not form.is_valid():
        raise Http404
    user = get_object_or_404(get_user_model(), pk=form.cleaned_data['user_id'], is_active=True)
    # A marked instance is created empty and contains only its synthetic users.
    if not Team.objects.filter(owner=user).exists() and not user.is_superuser:
        raise Http404
    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    return redirect('competition:leagues')


@operator
@require_GET
def day_detail(request, run, day_id):
    day = get_object_or_404(Day, run=run, pk=day_id)
    actions = display_actions(run.actions.filter(date=day.date).select_related('actor', 'league').order_by('pk'))
    return render(request, 'simulation/day.html', {'run': run, 'day': day, 'actions': actions})


@operator
@require_GET
def day_report(request, run, day_id):
    day = get_object_or_404(Day, run=run, pk=day_id)
    response = JsonResponse({'date': day.date, 'status': day.status, 'phase': day.phase,
        'sources': day.source_summary, 'managers': day.manager_summary, 'checks': day.check_summary,
        'error': day.error}, json_dumps_params={'indent': 2})
    response['Content-Disposition'] = f'attachment; filename="simulation-{day.date.isoformat()}.json"'
    return response
