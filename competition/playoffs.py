"""Authorized postseason seeding and manual, idempotent weekly processing."""
import datetime as dt
import json
from copy import copy
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction

from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from . import operations, scoring, services
from .models import CoachLineup, Lineup, Matchup, Team, Week
from .playoff_models import PlayoffConfig, PlayoffMatch, PlayoffRound, PlayoffTournament


def _authorize(league, actor, reason):
    league = services._lock(league)
    services._commissioner(league, actor)
    operations.check_writable(league, actor, feature='playoffs')
    return league, operations._reason(reason)


def _require_active(league):
    if league.status != 'active':
        raise ValidationError('Start league play before generating or processing playoffs.')


@transaction.atomic
def configure_playoffs(league, *, actor, size, regular_end, start_date, tiebreakers, reason):
    league, reason = _authorize(league, actor, reason)
    if PlayoffTournament.objects.filter(league=league, season=league.season).exists():
        raise ValidationError('The generated bracket has frozen its configuration.')
    if not isinstance(regular_end, Week) or regular_end.league_id != league.pk:
        raise ValidationError('Select a regular-season week in this league.')
    regular_end = Week.objects.filter(pk=regular_end.pk, league=league).first()
    if regular_end is None:
        raise ValidationError('Select a current regular-season week in this league.')
    config = PlayoffConfig.objects.filter(league=league).first() or PlayoffConfig(league=league)
    config.size, config.regular_end, config.start_date, config.tiebreakers = size, regular_end, start_date, tiebreakers
    config.full_clean()
    config.save()
    operations._audit(league, actor, 'playoff_configured', reason, after={'size': size, 'regular_end': regular_end.pk,
        'start_date': start_date.isoformat(), 'tiebreakers': tiebreakers})
    return config


def _seed_groups(league, config):
    weeks = list(league.weeks.filter(number__lte=config.regular_end.number).prefetch_related('matchups'))
    if not weeks or any(week.end_date >= domain_clock.localdate() for week in weeks):
        raise ValidationError('The regular season must finish before seeding playoffs.')
    if any(week.start_date.year != league.season or week.end_date.year != league.season for week in weeks):
        raise ValidationError('Regular-season weeks must use this league season.')
    teams = list(league.teams.all())
    records = {team.pk: {'team_id': team.pk, 'name': team.name, 'wins': 0, 'losses': 0, 'ties': 0,
                         'points_for': Decimal('0'), 'points_against': Decimal('0')} for team in teams}
    for week in weeks:
        services._freeze(week)
    totals = scoring._frozen_week_totals(league, weeks, records)
    encounters = []
    for week in weeks:
        seen = set()
        for matchup in week.matchups.all():
            participants = [pk for pk in (matchup.home_id, matchup.away_id) if pk is not None]
            if any(pk not in records or pk in seen for pk in participants):
                raise ValidationError('Regular-season matchup teams must belong to this league and play once per week.')
            seen.update(participants)
            home = records[matchup.home_id]; hp = totals[week.pk, matchup.home_id]
            home['points_for'] += hp
            if matchup.away_id is None:
                continue
            away = records[matchup.away_id]; ap = totals[week.pk, matchup.away_id]
            away['points_for'] += ap; home['points_against'] += ap; away['points_against'] += hp
            home['ties' if hp == ap else 'wins' if hp > ap else 'losses'] += 1
            away['ties' if hp == ap else 'wins' if ap > hp else 'losses'] += 1
            encounters.append((matchup.home_id, matchup.away_id, hp, ap))
        if seen != set(records):
            raise ValidationError('Every team needs a regular-season matchup or bye in each scoring week.')
    def percentage(row):
        games = row['wins'] + row['losses'] + row['ties']
        return Fraction(2 * row['wins'] + row['ties'], 2 * games) if games else Fraction(0)
    def split(group, key):
        buckets = defaultdict(list)
        for row in group:
            buckets[key(row)].append(row)
        return [buckets[value] for value in sorted(buckets, reverse=True)]
    groups = split(list(records.values()), percentage)
    for rule in config.tiebreakers:
        refined = []
        for group in groups:
            if rule == 'head_to_head':
                ids = {row['team_id'] for row in group}
                pair_counts = defaultdict(int); games = defaultdict(int); earned = defaultdict(int)
                for home, away, hp, ap in encounters:
                    if home in ids and away in ids:
                        pair_counts[tuple(sorted((home, away)))] += 1
                        games[home] += 1; games[away] += 1
                        earned[home] += 1 if hp == ap else 2 if hp > ap else 0
                        earned[away] += 1 if hp == ap else 2 if ap > hp else 0
                balanced = len(pair_counts) == len(ids) * (len(ids) - 1) // 2 and len(set(pair_counts.values())) == 1
                key = lambda row: Fraction(earned[row['team_id']], 2 * games[row['team_id']]) if balanced and games[row['team_id']] else Fraction(0)
            else:
                key = lambda row: -row[rule] if rule == 'points_against' else row[rule]
            refined.extend(split(group, key))
        groups = refined
    return groups


def _ordered_seeds(groups, size, requested):
    if requested is not None and (not isinstance(requested, (list, tuple)) or len(requested) != size
                                 or any(type(pk) is not int for pk in requested) or len(set(requested)) != size):
        raise ValidationError('Choose a different current-league team for every seed.')
    result = []
    for group in groups:
        if len(result) == size:
            break
        available = min(len(group), size - len(result))
        if requested is None:
            if len(group) > 1:
                raise ValidationError('Seeding remains tied. Choose the qualifying seed order and record a reason.')
            picks = [group[0]['team_id']]
        else:
            picks = requested[len(result):len(result) + available]
            if not set(picks) <= {row['team_id'] for row in group}:
                raise ValidationError('Manual seed choices may resolve tied teams only.')
        result.extend(next(row for row in group if row['team_id'] == pk) for pk in picks)
    if len(result) != size:
        raise ValidationError('There are fewer teams than the configured playoff size.')
    return result


def _advance(tournament):
    changed = 0
    for round in tournament.rounds.order_by('number'):
        round.full_clean()
        for match in round.matches.order_by('position'):
            match.full_clean()
            if not match.winner_id:
                continue
            following = tournament.rounds.filter(number=round.number + 1).first()
            if following is None:
                if tournament.champion_id and tournament.champion_id != match.winner_id:
                    raise ValidationError('A completed championship cannot be replaced.')
                if not tournament.champion_id:
                    tournament.champion_id, tournament.completed_at = match.winner_id, domain_clock.now()
                    tournament.save(update_fields=['champion', 'completed_at']); changed += 1
                continue
            target = following.matches.get(position=(match.position + 1) // 2)
            field = 'home' if match.position % 2 else 'away'
            current = getattr(target, field + '_id')
            if current == match.winner_id:
                continue
            if current or target.frozen_at or target.state != 'pending':
                raise ValidationError('Advancement conflicts with a recorded playoff participant or result.')
            setattr(target, field + '_id', match.winner_id)
            target.full_clean(); target.save(update_fields=[field]); changed += 1
    return changed


@transaction.atomic
def generate_bracket(league, *, actor, reason, seed_order=None):
    league, reason = _authorize(league, actor, reason)
    _require_active(league)
    existing = PlayoffTournament.objects.filter(league=league, season=league.season).first()
    if existing:
        return existing
    config = PlayoffConfig.objects.select_related('regular_end').filter(league=league).first()
    if config is None:
        raise ValidationError('Configure playoffs first.')
    config.full_clean()
    if league.weeks.filter(number__gt=config.regular_end.number).exists():
        raise ValidationError('The selected week must end the existing regular-season schedule.')
    groups = _seed_groups(league, config)
    seeds = _ordered_seeds(groups, config.size, seed_order)
    layout = [1, 2]
    while len(layout) < config.size:
        complement = len(layout) * 2 + 1
        layout = [number for seed in layout for number in (seed, complement - seed)]
    rounds = (len(layout)).bit_length() - 1
    if (config.start_date + dt.timedelta(days=rounds * 7 - 1)).year != league.season:
        raise ValidationError('Every playoff week must stay within this league season.')
    snapshot = [{**row, 'seed': index + 1, 'points_for': str(row['points_for']), 'points_against': str(row['points_against'])} for index, row in enumerate(seeds)]
    tournament = PlayoffTournament.objects.create(league=league, season=league.season, size=config.size, seeding=snapshot,
        standings_snapshot=[{**row, 'points_for': str(row['points_for']), 'points_against': str(row['points_against'])} for group in groups for row in group],
        rules={'primary': 'winning_percentage', 'tiebreakers': config.tiebreakers, 'tied_match': 'commissioner_resolution', 'scoring': league.scoring})
    for number in range(1, rounds + 1):
        start = config.start_date + dt.timedelta(days=(number - 1) * 7)
        week = Week.objects.create(league=league, number=config.regular_end.number + number, start_date=start, end_date=start + dt.timedelta(days=6))
        round = PlayoffRound.objects.create(tournament=tournament, number=number, week=week)
        for position in range(1, len(layout) // (2 ** number) + 1):
            match = PlayoffMatch(round=round, position=position)
            if number == 1:
                ids = [seeds[seed - 1]['team_id'] if seed <= config.size else None for seed in layout[2 * position - 2:2 * position]]
                match.home_id, match.away_id = ids
                if None in ids:
                    match.state, match.winner_id = 'bye', next(pk for pk in ids if pk is not None)
            match.full_clean(); match.save()
    _advance(tournament)
    operations._audit(league, actor, 'playoff_generated', reason, after={'tournament': tournament.pk, 'seeding': snapshot, 'rules': tournament.rules})
    return tournament


@transaction.atomic
def process_playoffs(league, *, actor, reason):
    league, reason = _authorize(league, actor, reason)
    _require_active(league)
    tournament = PlayoffTournament.objects.filter(league=league, season=league.season).first()
    if tournament is None:
        raise ValidationError('Generate a bracket first.')
    changed = _advance(tournament)
    scoring_league = copy(league)
    scoring_league.scoring = tournament.rules['scoring']
    for round in tournament.rounds.select_related('week').order_by('number'):
        if round.week.end_date >= domain_clock.localdate():
            continue
        pending = list(round.matches.filter(state='pending', home__isnull=False, away__isnull=False).select_related('home', 'away'))
        if not pending:
            continue
        for match in pending:
            match.full_clean()
        services._freeze(round.week)
        totals = scoring._frozen_week_totals(scoring_league, [round.week], {pk for match in pending for pk in (match.home_id, match.away_id)})
        for match in pending:
            match.home_points = totals[round.week_id, match.home_id]
            match.away_points = totals[round.week_id, match.away_id]
            match.frozen_at = domain_clock.now()
            match.score_snapshot = {'scoring': scoring_league.scoring, 'excluded_dates': round.week.excluded_dates,
                'coach_lineups': list(CoachLineup.objects.filter(week=round.week, team_id__in=[match.home_id, match.away_id]).values('team_id', 'coach_id', 'coach__real_team_id')),
                'lineups': list(Lineup.objects.filter(week=round.week, team_id__in=[match.home_id, match.away_id]).exclude(slot_type='BN').values('team_id', 'player_id', 'slot_type', 'slot_number'))}
            if match.home_points == match.away_points:
                match.state = 'tied'
            else:
                match.state = 'final'; match.winner_id = match.home_id if match.home_points > match.away_points else match.away_id
            match.full_clean(); match.save(); changed += 1
        changed += _advance(tournament)
    if changed:
        operations._audit(league, actor, 'playoff_processed', reason, after={'tournament': tournament.pk, 'changes': changed})
    return changed


@transaction.atomic
def resolve_playoff_tie(league, match, winner, *, actor, reason):
    league, reason = _authorize(league, actor, reason)
    _require_active(league)
    if not isinstance(match, PlayoffMatch) or not PlayoffMatch.objects.filter(pk=match.pk).exists():
        raise ValidationError('Select an existing playoff match.')
    match = PlayoffMatch.objects.select_related('round__tournament', 'round__week').get(pk=match.pk)
    if match.round.tournament.league_id != league.pk or match.round.tournament.season != league.season:
        raise ValidationError('Select a playoff match in this league and season.')
    if not isinstance(winner, Team) or winner.league_id != league.pk or winner.pk not in (match.home_id, match.away_id):
        raise ValidationError('Select a participating team in this league.')
    winner = Team.objects.filter(pk=winner.pk, league=league).first()
    if winner is None:
        raise ValidationError('Select a current participating team in this league.')
    if match.state == 'final' and match.resolution_reason and match.winner_id == winner.pk:
        return match
    if match.state != 'tied' or match.frozen_at is None or match.round.week.end_date >= domain_clock.localdate():
        raise ValidationError('Only a completed, frozen tied match can be resolved.')
    match.winner, match.state, match.resolution_reason = winner, 'final', reason
    match.full_clean(); match.save(update_fields=['winner', 'state', 'resolution_reason'])
    _advance(match.round.tournament)
    operations._audit(league, actor, 'playoff_tie_resolved', reason, after={'match': match.pk, 'winner': winner.pk,
        'home_points': str(match.home_points), 'away_points': str(match.away_points)})
    return match


@transaction.atomic
def clear_playoffs_for_reset(league):
    """Internal reset hook, after the caller's commissioner/confirmation checks.

    Return retained audit data; clear postseason weeks before the caller clears
    the regular schedule. This hook deliberately ignores feature flags so a
    disabled postseason cannot strand protected week references.
    """
    tournaments = PlayoffTournament.objects.filter(league=league)
    weeks = list(PlayoffRound.objects.filter(tournament__league=league).values_list('week_id', flat=True))
    snapshot = {'tournaments': list(tournaments.values('id', 'season', 'seeding', 'standings_snapshot', 'rules', 'champion_id')),
                'configuration': list(PlayoffConfig.objects.filter(league=league).values('size', 'regular_end_id', 'start_date', 'tiebreakers')),
                'rounds': list(PlayoffRound.objects.filter(tournament__league=league).values('number', 'week_id', 'week__start_date', 'week__end_date')),
                'matches': list(PlayoffMatch.objects.filter(round__tournament__league=league).values(
                    'id', 'round__number', 'home_id', 'away_id', 'winner_id', 'state', 'home_points', 'away_points', 'frozen_at', 'score_snapshot', 'resolution_reason')),
                'playoff_week_ids': weeks}
    PlayoffConfig.objects.filter(league=league).delete()
    tournaments.delete()
    Week.objects.filter(league=league, pk__in=weeks).delete()
    return json.loads(json.dumps(snapshot, cls=DjangoJSONEncoder))
