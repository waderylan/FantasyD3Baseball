"""Catalog research built from shared player statistics, without fantasy state."""
import datetime as dt
from decimal import Decimal, ROUND_HALF_UP

from django import forms
from django.db.models import OuterRef, Subquery

from fantasy_baseball import clock
from league.models import CLASS_YEAR_CHOICES, Conference, ConferenceMembership, POSITION_CHOICES, RealTeam
from league.player_statistics import eligible_players, player_game_lines, player_totals, rolling_series, summarize


HITTING_METRICS = [('slugging', 'SLG'), ('average', 'AVG'), ('obp', 'OBP'), ('ops', 'OPS'), ('iso', 'ISO'),
    ('babip', 'BABIP'), ('hits', 'H'), ('hr', 'HR'), ('rbi', 'RBI'), ('runs', 'R'), ('total_bases', 'TB'),
    ('bb', 'BB'), ('sb', 'SB'), ('k_pct', 'K%'), ('bb_pct', 'BB%')]
PITCHING_METRICS = [('era', 'ERA'), ('whip', 'WHIP'), ('k_bb', 'K/BB'), ('k_pct', 'K%'), ('bb_pct', 'BB%'),
    ('k_bb_pct', 'K−BB%'), ('so', 'K'), ('bb', 'BB'), ('outs', 'Outs'), ('win', 'W'), ('save_game', 'SV'),
    ('pitches_per_inning', 'Pitches/IP'), ('strike_pct', 'Strike%')]
HITTING_EXTRA_COLUMNS = [('runs', 'R'), ('doubles', '2B'), ('triples', '3B'), ('so', 'K'), ('cs', 'CS'),
    ('hbp', 'HBP'), ('sac_flies', 'SF'), ('sac_bunts', 'SH'), ('strikeouts_looking', 'KL'),
    ('grounded_into_double_plays', 'GDP'), ('putouts', 'PO'), ('assists', 'A'), ('errors', 'E'),
    ('plate_appearances', 'PA'), ('fielding_pct', 'FPCT')]
PITCHING_EXTRA_COLUMNS = [('hits', 'H'), ('runs', 'R'), ('er', 'ER'), ('hr', 'HR'), ('loss', 'L'),
    ('batters_faced', 'BF'), ('hit_batters', 'HBP'), ('intentional_walks', 'IBB'), ('wild_pitches', 'WP'),
    ('balks', 'BK'), ('groundouts', 'GO'), ('flyouts', 'FO'), ('pitches', 'NP'), ('strikes', 'Strikes'),
    ('k_per_game', 'K per game'), ('bb_per_game', 'BB per game')]
HITTING_METRICS += [(key, label) for key, label in HITTING_EXTRA_COLUMNS if key not in dict(HITTING_METRICS)]
PITCHING_METRICS += [(key, label) for key, label in PITCHING_EXTRA_COLUMNS if key not in dict(PITCHING_METRICS)]
DEFAULT_COLUMNS = {'hitting': ['hits', 'hr', 'average', 'slugging', 'obp', 'ops'],
                   'pitching': ['so', 'bb', 'era', 'whip', 'k_bb', 'k_bb_pct']}
LOWER_BETTER = {'era', 'whip', 'bb_pct', 'pitches_per_inning'}
THREE_PLACES = {'average', 'slugging', 'obp', 'ops', 'iso', 'babip', 'fielding_pct'}
RATE_METRICS = THREE_PLACES | {'era', 'whip', 'k_bb', 'k_pct', 'bb_pct', 'k_bb_pct', 'pitches_per_inning', 'strike_pct'}
SPLIT_CHOICES = [('all', 'All games'), ('home', 'Listed home'), ('away', 'Listed away'),
                 ('conference', 'Conference opponents'), ('nonconference', 'Other opponents')]


def metric_lower(kind, metric):
    if kind == 'hitting':
        return metric in {'so', 'k_pct', 'strikeouts_looking', 'cs', 'grounded_into_double_plays', 'errors'}
    return metric in LOWER_BETTER | {'bb', 'hits', 'runs', 'er', 'hr', 'loss', 'hit_batters', 'wild_pitches',
                                    'balks', 'intentional_walks', 'bb_per_game'}


def formatted(value, metric):
    if value is None:
        return '—'
    if metric in THREE_PLACES:
        return format(Decimal(value).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP), 'f')
    if metric in RATE_METRICS:
        return format(Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP), 'f')
    return str(value)


class ResearchForm(forms.Form):
    q = forms.CharField(label='Player', max_length=100, required=False)
    sport = forms.ChoiceField(choices=[('baseball', 'Baseball'), ('softball', 'Softball')])
    season = forms.IntegerField(min_value=2000, max_value=2100)
    kind = forms.ChoiceField(label='Stats', choices=[('hitting', 'Hitting'), ('pitching', 'Pitching')])
    range = forms.ChoiceField(label='Period', choices=[('season', 'Season'), ('7', 'Last 7 days'),
        ('14', 'Last 14 days'), ('30', 'Last 30 days'), ('custom', 'Custom dates')])
    mode = forms.ChoiceField(label='View', choices=[('leaders', 'Leaders'), ('hot', 'Hot'), ('cold', 'Cold')])
    metric = forms.ChoiceField(label='Sort by', choices=HITTING_METRICS)
    columns = forms.MultipleChoiceField(required=False, choices=HITTING_METRICS, widget=forms.CheckboxSelectMultiple)
    order = forms.ChoiceField(label='Order', choices=[('best', 'Best first'), ('worst', 'Worst first')], required=False)
    conference = forms.ModelChoiceField(queryset=Conference.objects.none(), to_field_name='slug', required=False, empty_label='All conferences')
    school = forms.ModelChoiceField(queryset=RealTeam.objects.none(), required=False, empty_label='All schools')
    position = forms.ChoiceField(required=False, choices=[('', 'All positions'), *POSITION_CHOICES])
    class_year = forms.ChoiceField(label='Class', required=False, choices=[('', 'All classes'), *CLASS_YEAR_CHOICES])
    start = forms.DateField(label='From', required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    end = forms.DateField(label='Through', required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    min_ab = forms.IntegerField(label='Minimum AB', min_value=0, max_value=10000, required=False)
    min_ip = forms.CharField(label='Minimum IP', max_length=8, required=False,
        widget=forms.NumberInput(attrs={'min': '0', 'max': '1000', 'step': '0.1'}))
    min_games = forms.IntegerField(label='Minimum games', min_value=1, max_value=500, required=False)
    max_whip = forms.DecimalField(label='WHIP at most', min_value=0, max_value=100, decimal_places=3, required=False)
    min_k_bb = forms.DecimalField(label='K/BB at least', min_value=0, max_value=1000, decimal_places=3, required=False)
    max_era = forms.DecimalField(label='ERA at most', min_value=0, max_value=1000, decimal_places=3, required=False)
    min_ops = forms.DecimalField(label='OPS at least', min_value=0, max_value=10, decimal_places=3, required=False)
    min_slg = forms.DecimalField(label='SLG at least', min_value=0, max_value=4, decimal_places=3, required=False)

    def __init__(self, data):
        params = data.copy()
        params.setdefault('season', str(clock.current_year()))
        params.setdefault('sport', 'baseball')
        params.setdefault('kind', 'hitting')
        params.setdefault('mode', 'leaders')
        params.setdefault('range', '14' if params.get('mode') in {'hot', 'cold'} else 'season')
        params.setdefault('metric', 'era' if params.get('kind') == 'pitching' else 'slugging')
        params.setdefault('min_ab', '10')
        params.setdefault('min_ip', '3')
        params.setdefault('min_games', '1')
        inactive = (('min_ops', 'min_slg') if params.get('kind') == 'pitching' else
                    ('max_whip', 'min_k_bb', 'max_era') if params.get('kind') == 'hitting' else ())
        for key in inactive:
            params.pop(key, None)
        if 'columns' not in params:
            defaults = DEFAULT_COLUMNS.get(params.get('kind'), DEFAULT_COLUMNS['hitting'])
            if hasattr(params, 'setlist'):
                params.setlist('columns', defaults)
            else:
                params['columns'] = defaults
        super().__init__(params)
        if params.get('kind') == 'pitching':
            self.fields['metric'].choices = PITCHING_METRICS
            self.fields['columns'].choices = PITCHING_METRICS
        raw_year = str(params.get('season', ''))
        year = int(raw_year) if raw_year.isascii() and raw_year.isdigit() and len(raw_year) == 4 else clock.current_year()
        members = ConferenceMembership.objects.filter(season=year, sport=params.get('sport'),
            team__sport=params.get('sport'), conference__is_sample=False).exclude(team__conference__is_sample=True)
        self.fields['conference'].queryset = Conference.objects.filter(pk__in=members.values('conference_id'))
        if params.get('conference'):
            members = members.filter(conference__slug=params['conference'])
        self.fields['school'].queryset = RealTeam.objects.filter(pk__in=members.values('team_id'))

    def clean(self):
        data = super().clean()
        if data.get('range') == 'custom' and (not data.get('start') or not data.get('end')):
            self.add_error('start', 'Choose both dates.')
        if data.get('start') and data.get('end') and data['start'] > data['end']:
            self.add_error('end', 'Choose a date on or after From.')
        for key in ('start', 'end'):
            if data.get(key) and data.get('season') and data[key].year != data['season']:
                self.add_error(key, 'Choose a date in this season.')
        return data

    def clean_min_ip(self):
        from league.sources import parse_outs, SourceError
        value = self.cleaned_data.get('min_ip', '').strip() or '0'
        try:
            if parse_outs(value) > 3000:
                raise SourceError('Choose 0–1000 innings.')
        except SourceError as exc:
            raise forms.ValidationError(str(exc))
        return value


def source_players(data):
    players = eligible_players(data['season'], data['sport'])
    members = ConferenceMembership.objects.filter(season=data['season'], sport=data['sport'],
        team_id=OuterRef('real_team_id'), conference__is_sample=False)
    players = players.annotate(conference_name=Subquery(members.values('conference__name')[:1]),
                              conference_slug=Subquery(members.values('conference__slug')[:1]))
    if data.get('conference'):
        players = players.filter(real_team__conference_memberships__season=data['season'],
            real_team__conference_memberships__conference=data['conference'])
    if data.get('school'):
        players = players.filter(real_team=data['school'])
    for field in ('position', 'class_year'):
        if data.get(field):
            players = players.filter(**{field: data[field]})
    for word in data.get('q', '').split():
        from django.db.models import Q
        players = players.filter(Q(first_name__icontains=word) | Q(last_name__icontains=word))
    return players.order_by('last_name', 'first_name', 'pk')


def date_window(data):
    season = data['season']
    end = min(clock.localdate(), dt.date(season, 12, 31))
    first = dt.date(season, 1, 1)
    if data['range'] == 'custom':
        return data['start'], min(data['end'], end)
    if data['range'] in {'7', '14', '30'}:
        first = max(first, end - dt.timedelta(days=int(data['range']) - 1))
    return first, end


def qualified(stats, data):
    kind = data['kind']
    if stats['games'] < (data.get('min_games') or 1):
        return False
    if kind == 'hitting' and stats['ab'] < (data.get('min_ab') or 0):
        return False
    if kind == 'pitching':
        from league.sources import parse_outs
        if stats['outs'] < parse_outs(str(data.get('min_ip') or '0')):
            return False
    thresholds = [('min_ops', 'ops', True), ('min_slg', 'slugging', True)] if kind == 'hitting' else [
        ('max_whip', 'whip', False), ('min_k_bb', 'k_bb', True), ('max_era', 'era', False)]
    for form_key, metric, lower in thresholds:
        threshold = data.get(form_key)
        if threshold is None:
            continue
        if metric not in stats or stats[metric] is None:
            return False
        if lower and stats[metric] < threshold or not lower and stats[metric] > threshold:
            return False
    return True


def ranked_rows(players, data, *, start=None, end=None, trends=False):
    players = list(players)
    first, last = (start, end) if start is not None else date_window(data)
    totals = player_totals(players, start_date=first, end_date=last)
    metric, kind = data['metric'], data['kind']
    prior = {}
    if trends or data.get('mode') in {'hot', 'cold'}:
        length = max(1, (last - first).days + 1)
        prior = player_totals(players, start_date=first - dt.timedelta(days=length), end_date=first - dt.timedelta(days=1))
    rows = []
    for player in players:
        stats = totals[player.pk][kind]
        value = stats.get(metric)
        if value is None or not qualified(stats, data):
            continue
        previous = prior.get(player.pk, {}).get(kind)
        change = value - previous[metric] if previous and previous.get(metric) is not None and qualified(previous, data) else None
        if data.get('mode') in {'hot', 'cold'} and change is None:
            continue
        if data.get('mode') in {'hot', 'cold'}:
            improvement = -change if metric_lower(kind, metric) else change
            if data['mode'] == 'hot' and improvement <= 0 or data['mode'] == 'cold' and improvement >= 0:
                continue
        row = {'player': player, 'stats': stats, 'hitting': totals[player.pk]['hitting'],
               'pitching': totals[player.pk]['pitching'], 'value': value, 'change': change,
               'value_display': formatted(value, metric), 'change_display': formatted(change, metric)}
        rows.append(row)
    lower = metric_lower(kind, metric)
    if data.get('mode') in {'hot', 'cold'}:
        rows.sort(key=lambda row: ((-row['change'] if lower else row['change']) *
            (-1 if data['mode'] == 'hot' else 1), row['player'].last_name, row['player'].pk))
    else:
        reverse = (not lower) != (data.get('order') == 'worst')
        rows.sort(key=lambda row: ((-row['value'] if reverse else row['value']), row['player'].last_name, row['player'].pk))
    for rank, row in enumerate(rows, 1):
        row['rank'] = rank
    return rows, first, last


def metric_cells(stats, kind):
    metrics = HITTING_METRICS[:6] if kind == 'hitting' else PITCHING_METRICS[:6]
    return [{'key': key, 'label': label, 'value': formatted(stats.get(key), key)} for key, label in metrics]


def standout_games(players, kind, start, end):
    players = list(players)
    lines = player_game_lines(players, start_date=start, end_date=end)
    output = []
    for player in players:
        for row in lines[player.pk][kind]:
            stats = summarize([row], kind, sport=player.real_team.sport)
            if kind == 'hitting' and stats['ab'] < 3 or kind == 'pitching' and stats['outs'] < 3:
                continue
            value = stats['total_bases'] if kind == 'hitting' else stats['so']
            output.append({'player': player, 'stats': stats, 'value': value, 'value_display': str(value),
                'game_id': row['game_id'], 'game_date': row['date'], 'game_number': row['game_number']})
    output.sort(key=lambda row: (-row['value'], -row['stats'].get('outs', row['stats'].get('rbi', 0)),
                                row['player'].last_name, row['game_id']))
    return output[:10]


def profile_research(player, params=None, *, lines=None):
    """The same chart and rate cells appear on college profiles and analysis pages."""
    params = params or {}
    kind = params.get('kind', 'pitching' if player.position == 'P' else 'hitting')
    kind = kind if kind in {'hitting', 'pitching'} else 'hitting'
    options = PITCHING_METRICS if kind == 'pitching' else HITTING_METRICS
    metric = params.get('metric', 'era' if kind == 'pitching' else 'slugging')
    metric = metric if metric in dict(options) else options[0][0]
    raw_window = str(params.get('window', '5'))
    window = int(raw_window) if raw_window in {'1', '3', '5', '10'} else 5
    if lines is None:
        lines = player_game_lines([player])[player.pk]
    else:
        from league.player_statistics import HITTING_FIELDS, HITTING_OPTIONAL, PITCHING_FIELDS, PITCHING_OPTIONAL
        normalized = {}
        for key, fields in [('hitting', (*HITTING_FIELDS, *HITTING_OPTIONAL)),
                            ('pitching', (*PITCHING_FIELDS, *PITCHING_OPTIONAL))]:
            normalized[key] = [{'game_id': row.game_id, 'date': row.game.date, 'game_number': row.game.game_number,
                **{field: getattr(row, field, None) for field in fields}} for row in lines[key]]
            normalized[key].sort(key=lambda row: (row['date'], row['game_number'], row['game_id']))
        lines = normalized
    totals = {key: summarize(rows, key, sport=player.real_team.sport) for key, rows in lines.items()}
    career_rows = career_research(player)
    for row in career_rows:
        for key, fields in [('hitting', ('ab', 'hits', 'bb', 'hbp', 'plate_appearances')),
                            ('pitching', ('outs', 'so', 'bb', 'hits', 'batters_faced'))]:
            stats = row[key]
            row['has_' + key] = bool(stats) and (row.get('summary_only', False) or bool(stats.get('games')) or
                any(stats.get(field) not in (None, 0) for field in fields))
    career_series = [{'label': str(row['season']), 'value': row[kind].get(metric),
        'display_value': formatted(row[kind].get(metric), metric),
        'player_id': row['player'].pk if row['player'] else None} for row in reversed(career_rows)]
    series = rolling_series(player, kind=kind, metric=metric, window=window, lines=lines[kind])
    for point in series:
        point['display_value'] = formatted(point['value'], metric)
    return {'kind': kind, 'metric': metric, 'metric_label': dict(options)[metric],
        'metric_options': options, 'window': window, 'window_options': [1, 3, 5, 10], 'totals': totals,
        'cells': metric_cells(totals[kind], kind), 'lines': lines,
        'career_rows': career_rows, 'career_series': career_series,
        'has_career_hitting': any(row['has_hitting'] for row in career_rows),
        'has_career_pitching': any(row['has_pitching'] for row in career_rows),
        'extra_hitting': [{'key': key, 'label': label, 'value': formatted(totals['hitting'].get(key), key),
            'known': totals['hitting']['known_games'].get(key, totals['hitting']['games'])} for key, label in HITTING_EXTRA_COLUMNS],
        'extra_pitching': [{'key': key, 'label': label, 'value': formatted(totals['pitching'].get(key), key),
            'known': totals['pitching']['known_games'].get(key, totals['pitching']['games'])} for key, label in PITCHING_EXTRA_COLUMNS],
        'series': series}


def career_research(player):
    from django.db.models import Q
    from league.models import PlayerCareerLink, PlayerCareerSeason
    has_summary = PlayerCareerSeason.objects.filter(player=player, season__lt=clock.current_year()).exists()
    has_link = False if has_summary else PlayerCareerLink.objects.filter(Q(player=player) | Q(other_player=player)).exists()
    if not has_summary and not has_link:
        return []
    from league.careers import career_statistics
    return career_statistics(player)
