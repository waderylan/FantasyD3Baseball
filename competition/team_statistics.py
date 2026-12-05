"""Read-only regular-season totals from each week's credited starting lineup."""
import datetime as dt
from collections import defaultdict
from decimal import Decimal
from types import SimpleNamespace

from django.db.models import Q
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from league.models import HittingGameLog, PitchingGameLog, RealGame
from . import scoring
from .models import CoachLineup, CoachRosterEntry, Lineup, RosterEntry, StatOverride


HITTING_FIELDS = ('ab', 'runs', 'hits', 'doubles', 'triples', 'hr', 'rbi', 'bb', 'so', 'sb', 'cs', 'hbp')
PITCHING_FIELDS = ('outs', 'hits', 'runs', 'er', 'bb', 'so', 'hr', 'win', 'loss', 'save_game')


def _empty_row(team):
    return {'team': team, 'wins': 0, 'losses': 0, 'ties': 0, 'pct': Decimal('0'),
            'points_for': Decimal('0'), 'points_against': Decimal('0'), 'points': Decimal('0'),
            'hitting_points': Decimal('0'), 'pitching_points': Decimal('0'), 'coach_points': Decimal('0'),
            'coach_wins': 0, 'hitting': {**dict.fromkeys((*HITTING_FIELDS, 'games'), 0), 'average': None},
            'pitching': {**dict.fromkeys((*PITCHING_FIELDS, 'games'), 0), 'innings': '0.0', 'era': None, 'whip': None}}


def _lineup_credits(league, weeks, team_ids):
    """Use snapshots, or the same ownership boundary used when a week freezes."""
    players, coaches = defaultdict(set), defaultdict(set)
    locked = [week.pk for week in weeks if week.locked_at is not None]
    if locked:
        for week_id, team_id, player_id in Lineup.objects.filter(week__league=league, week_id__in=locked,
                team__league=league, team_id__in=team_ids, player__isnull=False).exclude(slot_type='BN').values_list('week_id', 'team_id', 'player_id'):
            players[player_id].add((week_id, team_id))
        for week_id, team_id, school_id in CoachLineup.objects.filter(week__league=league, week_id__in=locked,
                team__league=league, team_id__in=team_ids, coach__real_team__sport=league.sport).values_list('week_id', 'team_id', 'coach__real_team_id'):
            coaches[school_id].add((week_id, team_id))
    unlocked = [week for week in weeks if week.locked_at is None]
    if unlocked:
        boundaries = {week.pk: timezone.make_aware(dt.datetime.combine(week.start_date, dt.time.min)) for week in unlocked}
        earliest, latest = min(boundaries.values()), max(boundaries.values())
        filters = {'league': league, 'team_id__in': team_ids, 'team__league': league, 'acquired_at__lte': latest}
        intervals = Q(released_at__isnull=True) | Q(released_at__gt=earliest)
        entries = RosterEntry.objects.filter(**filters).filter(intervals).exclude(slot_type='BN').values_list('team_id', 'player_id', 'acquired_at', 'released_at')
        staff = CoachRosterEntry.objects.filter(**filters, coach__real_team__sport=league.sport).filter(intervals).values_list('team_id', 'coach__real_team_id', 'acquired_at', 'released_at')
        for rows, target in ((entries, players), (staff, coaches)):
            for team_id, asset_id, acquired, released in rows:
                for week_id, cutoff in boundaries.items():
                    if acquired <= cutoff and (released is None or released > cutoff):
                        target[asset_id].add((week_id, team_id))
    return players, coaches


def league_summary(league, *, as_of=None):
    """All teams, completed-week standings, and credited stats through the league clock.

    Reading this summary never freezes lineups. A locked empty lineup stays
    empty; an unlocked week uses ownership at its start, including released
    assets. Bench players, future games and dates excluded by the league score
    nothing. Regular-season byes retain points without creating a played game.
    """
    today = domain_clock.localdate()
    as_of = min(as_of or today, today)
    through = min(as_of, dt.date(league.season, 12, 31))
    records = {team.pk: _empty_row(team) for team in league.teams.select_related('owner')}
    weeks = list(league.weeks.filter(playoff_round__isnull=True, start_date__lte=through,
        end_date__gte=dt.date(league.season, 1, 1)).prefetch_related('matchups'))
    result = {'rows': [], 'as_of': through, 'started_weeks': len(weeks),
              'completed_weeks': sum(week.end_date < as_of for week in weeks),
              'credited_games': 0, 'latest_game_date': None}
    if not records or not weeks:
        result['rows'] = sorted(records.values(), key=lambda row: row['team'].name)
        return result
    periods = {week.pk: (max(week.start_date, dt.date(league.season, 1, 1)),
                         min(week.end_date, through), set(map(str, week.excluded_dates))) for week in weeks}

    def included(week_id, date):
        start, end, excluded = periods[week_id]
        return start <= date <= end and date.isoformat() not in excluded

    player_credits, coach_credits = _lineup_credits(league, weeks, records)
    weekly_points = defaultdict(lambda: Decimal('0'))
    weights = scoring._weights(league)
    credited_games = set()

    def add_game(game_id, date):
        credited_games.add(game_id)
        if result['latest_game_date'] is None or date > result['latest_game_date']:
            result['latest_game_date'] = date

    if player_credits:
        filters = {'player_id__in': player_credits, 'player__season': league.season,
                   'player__real_team__sport': league.sport,
                   'game__date__range': (min(period[0] for period in periods.values()), through)}
        corrections = {(row['player_id'], row['game_id'], row['stat_type']): row
            for row in StatOverride.objects.filter(league=league, **filters).values('player_id', 'game_id', 'game__date', 'stat_type', 'data')}

        def credit(kind, player_id, game_id, date, data, fields, calculate):
            points = calculate(data, weights)
            for week_id, team_id in player_credits[player_id]:
                if not included(week_id, date):
                    continue
                row = records[team_id]
                for field in fields:
                    row[kind][field] += int(getattr(data, field))
                row[kind]['games'] += 1
                row[f'{kind}_points'] += points
                row['points'] += points
                weekly_points[week_id, team_id] += points
                add_game(game_id, date)

        for kind, model, fields, calculate in (
                ('hitting', HittingGameLog, HITTING_FIELDS, scoring.hitting_points),
                ('pitching', PitchingGameLog, PITCHING_FIELDS, scoring.pitching_points)):
            for log in model.objects.filter(**filters).values('player_id', 'game_id', 'game__date', *fields):
                correction = corrections.pop((log['player_id'], log['game_id'], kind), None)
                data = SimpleNamespace(**(correction['data'] if correction else log))
                credit(kind, log['player_id'], log['game_id'], log['game__date'], data, fields, calculate)
        for (player_id, game_id, kind), correction in corrections.items():
            fields, calculate = (HITTING_FIELDS, scoring.hitting_points) if kind == 'hitting' else (PITCHING_FIELDS, scoring.pitching_points)
            credit(kind, player_id, game_id, correction['game__date'], SimpleNamespace(**correction['data']), fields, calculate)
    if coach_credits:
        for game in RealGame.objects.filter(winner_id__in=coach_credits, winner__sport=league.sport,
                date__range=(min(period[0] for period in periods.values()), through)).values('pk', 'winner_id', 'date'):
            for week_id, team_id in coach_credits[game['winner_id']]:
                if included(week_id, game['date']):
                    row = records[team_id]
                    row['coach_wins'] += 1
                    row['coach_points'] += weights['coach_win']
                    row['points'] += weights['coach_win']
                    weekly_points[week_id, team_id] += weights['coach_win']
                    add_game(game['pk'], game['date'])
    for week in weeks:
        if week.end_date >= as_of:
            continue
        for matchup in week.matchups.all():
            home, away = records.get(matchup.home_id), records.get(matchup.away_id)
            if home is None:
                continue
            hp = weekly_points[week.pk, matchup.home_id]
            home['points_for'] += hp
            if away is None:
                continue
            ap = weekly_points[week.pk, matchup.away_id]
            home['points_against'] += ap
            away['points_for'] += ap
            away['points_against'] += hp
            if hp == ap:
                home['ties'] += 1
                away['ties'] += 1
            elif hp > ap:
                home['wins'] += 1
                away['losses'] += 1
            else:
                away['wins'] += 1
                home['losses'] += 1
    for row in records.values():
        played = row['wins'] + row['losses'] + row['ties']
        row['pct'] = (Decimal(row['wins']) + Decimal(row['ties']) / 2) / played if played else Decimal('0')
        batting, pitching = row['hitting'], row['pitching']
        batting['average'] = Decimal(batting['hits']) / batting['ab'] if batting['ab'] else None
        pitching['innings'] = f"{pitching['outs'] // 3}.{pitching['outs'] % 3}"
        pitching['era'] = Decimal(pitching['er'] * (21 if league.sport == 'softball' else 27)) / pitching['outs'] if pitching['outs'] else None
        pitching['whip'] = Decimal((pitching['hits'] + pitching['bb']) * 3) / pitching['outs'] if pitching['outs'] else None
    result['rows'] = sorted(records.values(), key=lambda row: (-row['pct'], -row['points_for'], row['team'].name))
    result['credited_games'] = len(credited_games)
    return result
