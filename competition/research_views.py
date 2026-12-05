"""Authenticated source research; membership in a fantasy league is unnecessary."""
import csv
import datetime as dt
from decimal import Decimal

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from fantasy_baseball import clock
from league.player_statistics import eligible_players, player_totals, summarize
from . import research


def _demo(request):
    return redirect('competition:players', league_id=request.demo_league_id) if getattr(request, 'demo_mode', False) else None


def _navigation(params, *, season=None, sport=None, kind=None):
    query = params.copy()
    for key in ('page', 'players', 'player', 'week', 'format', 'mode'):
        query.pop(key, None)
    for key, value in (('season', season), ('sport', sport), ('kind', kind)):
        if value is not None:
            query[key] = str(value)
    hot = query.copy()
    if hot.get('range', 'season') == 'season':
        hot['range'] = '14'
    weekly = query.copy()
    weekly['range'] = 'season'
    weekly.pop('start', None)
    weekly.pop('end', None)
    return {'stats_nav_query': query.urlencode(), 'hot_nav_query': hot.urlencode(), 'weekly_nav_query': weekly.urlencode()}


def _comparison_filters(params):
    return [(key, value) for key, values in params.lists() for value in values
            if key not in {'q', 'page', 'format', 'players', 'player'}]


def _stat_columns(form):
    kind, metric = form.data.get('kind'), form.data.get('metric')
    choices = dict(form.fields['columns'].choices)
    selected_keys = form.cleaned_data.get('columns', research.DEFAULT_COLUMNS.get(kind, research.DEFAULT_COLUMNS['hitting']))
    keys = [(key, choices[key]) for key in selected_keys if key in choices]
    if metric in dict(form.fields['metric'].choices) and metric not in dict(keys):
        keys.append((metric, dict(form.fields['metric'].choices)[metric]))
    columns = []
    for key, label in keys:
        query = form.data.copy()
        query.pop('page', None)
        query.pop('format', None)
        query['metric'] = key
        selected = key == metric
        query['order'] = 'worst' if selected and form.data.get('order', 'best') != 'worst' else 'best'
        lower = research.metric_lower(kind, key)
        ascending = lower if form.data.get('order', 'best') != 'worst' else not lower
        columns.append({'key': key, 'label': label, 'selected': selected,
            'sort': ('ascending' if ascending else 'descending') if selected else '',
            'url': '?' + query.urlencode()})
    return columns


def _csv_cell(value):
    if value is None:
        return ''
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@', '\t', '\r')):
        return "'" + value
    return value


def _csv_response(rows, kind, season, columns=None):
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="d3-{kind}-{season}.csv"'
    fields = ['games', 'ab', 'hits', 'hr', 'rbi', 'average', 'slugging', 'obp', 'ops', 'iso', 'babip',
        'bb', 'so', 'sac_flies', 'sac_bunts', 'plate_appearances'] if kind == 'hitting' else [
        'games', 'outs', 'ip', 'hits', 'er', 'bb', 'so', 'era', 'whip', 'k_bb', 'batters_faced',
        'k_pct', 'bb_pct', 'k_bb_pct', 'pitches', 'strikes', 'hit_batters', 'intentional_walks']
    if columns is not None:
        fields = list(dict.fromkeys((['games', 'ab'] if kind == 'hitting' else ['games', 'outs', 'ip']) +
                                   [column['key'] for column in columns]))
    writer = csv.writer(response)
    writer.writerow(['player', 'school', 'sport', 'season', *fields, 'first_imported_game', 'last_imported_game'])
    for row in rows:
        player, stats = row['player'], row['stats']
        writer.writerow([_csv_cell(value) for value in [f'{player.first_name} {player.last_name}', player.real_team.name,
            player.real_team.sport, player.season, *(stats.get(key) for key in fields), stats['first_game'], stats['last_game']]])
    return response


@never_cache
@login_required
@require_safe
def statistics(request):
    if response := _demo(request):
        return response
    form = research.ResearchForm(request.GET)
    rows, first, last = [], None, None
    if form.is_valid():
        rows, first, last = research.ranked_rows(research.source_players(form.cleaned_data), form.cleaned_data)
        if request.GET.get('format') == 'csv':
            return _csv_response(rows, form.cleaned_data['kind'], form.cleaned_data['season'], _stat_columns(form))
    query = form.data.copy()
    query.pop('page', None)
    query.pop('format', None)
    page = Paginator(rows, 40).get_page(request.GET.get('page'))
    columns = _stat_columns(form)
    for row in page:
        row['stat_cells'] = [{'value': research.formatted(row['stats'].get(col['key']), col['key']),
                              'selected': col['selected']} for col in columns]
    return render(request, 'competition/research/statistics.html', {'form': form,
        'page': page, 'columns': columns, 'query': query.urlencode(),
        'start_date': first, 'end_date': last, 'metric_label': dict(form.fields['metric'].choices).get(form.data.get('metric')),
        'kind': form.cleaned_data.get('kind', 'hitting'), 'mode': form.cleaned_data.get('mode', 'leaders'),
        'comparison_filters': _comparison_filters(form.data), **_navigation(form.data)},
        status=200 if form.is_valid() else 400)


class WeekForm(forms.Form):
    week = forms.DateField(label='Week of', widget=forms.DateInput(attrs={'type': 'date'}))


@never_cache
@login_required
@require_safe
def weekly_report(request):
    if response := _demo(request):
        return response
    params = request.GET.copy()
    today = clock.localdate()
    monday = today - dt.timedelta(days=today.weekday() + 7)
    params.setdefault('week', monday.isoformat())
    week_form = WeekForm(params)
    params.setdefault('range', 'season')
    params.setdefault('mode', 'leaders')
    params.setdefault('min_ab', '10')
    params.setdefault('min_ip', '3')
    form = research.ResearchForm(params)
    best, worst, improvers, standouts = [], [], [], []
    first, last = None, None
    valid = form.is_valid() and week_form.is_valid()
    if valid:
        first = week_form.cleaned_data['week']
        first -= dt.timedelta(days=first.weekday())
        if first.year != form.cleaned_data['season']:
            week_form.add_error('week', 'Choose a week in this season.')
            valid = False
        else:
            last = min(first + dt.timedelta(days=6), dt.date(first.year, 12, 31), today)
            data = {**form.cleaned_data, 'mode': 'leaders', 'order': 'best'}
            players = list(research.source_players(data))
            rows, _, _ = research.ranked_rows(players, data, start=first, end=last, trends=True)
            best, worst = rows[:10], list(reversed(rows))[:10]
            standouts = research.standout_games(players, data['kind'], first, last)
            lower = research.metric_lower(data['kind'], data['metric'])
            improvers = [row for row in rows if row['change'] is not None and
                (row['change'] < 0 if lower else row['change'] > 0)]
            improvers.sort(key=lambda row: row['change'] if lower else -row['change'])
            improvers = improvers[:10]
    base_query = params.copy()
    base_query.pop('week', None)
    return render(request, 'competition/research/weekly.html', {'form': form, 'week_form': week_form,
        'best': best, 'worst': worst, 'improvers': improvers, 'standouts': standouts,
        'start_date': first, 'end_date': last,
        'previous_week': (first - dt.timedelta(days=7)).isoformat() if first else '',
        'next_week': (first + dt.timedelta(days=7)).isoformat() if first and first + dt.timedelta(days=7) <= today else '',
        'query': base_query.urlencode(), 'kind': form.cleaned_data.get('kind', 'hitting'),
        'metric_label': dict(form.fields['metric'].choices).get(form.data.get('metric')),
        **_navigation(form.data)}, status=200 if valid else 400)


@never_cache
@login_required
@require_safe
def player_analysis(request, player_id):
    if response := _demo(request):
        return response
    from league.models import Player
    player = get_object_or_404(Player.objects.select_related('real_team'), pk=player_id)
    if not eligible_players(player.season, player.real_team.sport).filter(pk=player.pk).exists():
        raise Http404
    profile = research.profile_research(player, request.GET)
    splits = []
    lines = profile['lines'][profile['kind']]
    for key, label in research.SPLIT_CHOICES:
        included = [row for row in lines if key == 'all' or key == 'home' and row['home'] or
            key == 'away' and not row['home'] or key == 'conference' and row['conference'] or
            key == 'nonconference' and not row['conference']]
        stats = summarize(included, profile['kind'], sport=player.real_team.sport)
        splits.append({'label': label, 'games': stats['games'], 'sample': stats.get('ab') if profile['kind'] == 'hitting' else stats['ip'],
                       'cells': research.metric_cells(stats, profile['kind'])})
    months = []
    for month in range(1, 13):
        first = dt.date(player.season, month, 1)
        end = dt.date(player.season + (month == 12), month % 12 + 1, 1) - dt.timedelta(days=1)
        stats = summarize([row for row in lines if first <= row['date'] <= end], profile['kind'], sport=player.real_team.sport)
        if stats['games']:
            months.append({'label': first.strftime('%B'), 'games': stats['games'],
                'sample': stats.get('ab') if profile['kind'] == 'hitting' else stats['ip'],
                'cells': research.metric_cells(stats, profile['kind'])})
    return render(request, 'competition/research/player_analysis.html', {'player': player,
        'research': profile, 'splits': splits, 'months': months,
        **_navigation(request.GET, season=player.season, sport=player.real_team.sport, kind=profile['kind'])})


@never_cache
@login_required
@require_safe
def player_comparison(request):
    if response := _demo(request):
        return response
    form = research.ResearchForm(request.GET)
    error = ''
    raw = request.GET.get('players', '')
    ids = raw.split(',') if raw else request.GET.getlist('player')
    if len(ids) > 4 or any(not value.isascii() or not value.isdigit() or len(value) > 18 for value in ids):
        error = 'Choose up to four players from the statistics table.'
        ids = []
    selected, comparisons, similar = [], [], []
    if form.is_valid():
        data = form.cleaned_data
        pool = research.source_players({**data, 'q': ''})
        candidates = list(pool)
        by_id = {player.pk: player for player in candidates}
        if ids and any(int(value) not in by_id for value in ids):
            raise Http404('Choose players in this sport, season, and conference.')
        selected = [by_id[key] for key in dict.fromkeys(map(int, ids))]
        first, last = research.date_window(data)
        all_totals = player_totals(candidates, start_date=first, end_date=last)
        metrics = research.HITTING_METRICS[:6] if data['kind'] == 'hitting' else research.PITCHING_METRICS[:6]
        for key, label in metrics:
            peers = [all_totals[p.pk][data['kind']][key] for p in candidates
                     if research.qualified(all_totals[p.pk][data['kind']], data) and all_totals[p.pk][data['kind']].get(key) is not None]
            cells = []
            for player in selected:
                value = all_totals[player.pk][data['kind']].get(key)
                percentile = None
                if value is not None and peers:
                    bettered = sum(other >= value if research.metric_lower(data['kind'], key) else other <= value for other in peers)
                    percentile = round(100 * bettered / len(peers))
                cells.append({'value': research.formatted(value, key), 'percentile': percentile, 'samples': len(peers)})
            comparisons.append({'label': label, 'cells': cells})
        if selected:
            anchor = all_totals[selected[0].pk][data['kind']]
            scales = {}
            for key, _ in metrics:
                values = [all_totals[p.pk][data['kind']].get(key) for p in candidates]
                values = [value for value in values if value is not None]
                scales[key] = max(values) - min(values) if values else 0
            matches = []
            for player in candidates:
                stats = all_totals[player.pk][data['kind']]
                if player.pk in {p.pk for p in selected} or not research.qualified(stats, data):
                    continue
                distances = [abs(stats[key] - anchor[key]) / scales[key] for key, _ in metrics
                    if scales[key] and stats.get(key) is not None and anchor.get(key) is not None]
                if len(distances) >= 2:
                    matches.append((sum(distances) / len(distances), player))
            matches.sort(key=lambda pair: (pair[0], pair[1].last_name, pair[1].pk))
            similar = [pair[1] for pair in matches[:6]]
        if data.get('q'):
            candidates = list(research.source_players(data)[:30])
        else:
            candidates = candidates[:30]
    else:
        candidates = []
    query = form.data.copy()
    query.pop('players', None)
    query.pop('player', None)
    return render(request, 'competition/research/compare.html', {'form': form, 'selected': selected,
        'comparisons': comparisons, 'similar': similar, 'candidates': candidates,
        'selected_ids': ','.join(str(p.pk) for p in selected), 'selected_id_list': [p.pk for p in selected],
        'error': error, 'query': query.urlencode(), 'comparison_filters': _comparison_filters(form.data),
        **_navigation(form.data)}, status=400 if error or not form.is_valid() else 200)
