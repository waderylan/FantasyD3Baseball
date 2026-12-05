"""Trusted fixture installation; public demo requests never call these writers."""
import datetime as dt

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from .demo import is_demo_league
from .models import Week
from .playoff_models import PlayoffConfig, PlayoffMatch, PlayoffRound, PlayoffTournament
from .playoffs import _seed_groups


@transaction.atomic
def seed_sample_playoffs(league):
    if not is_demo_league(league) or not league.conferences.exists() or league.conferences.filter(is_sample=False).exists():
        raise ValidationError('Sample playoff installation requires an explicitly flagged sample-catalog demo.')
    if league.roster_entries.exclude(player__real_team__conference__is_sample=True).exists():
        raise ValidationError('A sample bracket cannot use real catalog players.')
    if league.coach_roster_entries.exclude(coach__real_team__conference__is_sample=True).exists():
        raise ValidationError('A sample bracket cannot use real catalog coaches.')
    existing = PlayoffTournament.objects.filter(league=league, season=league.season).first()
    if existing:
        return existing
    last = league.weeks.filter(matchups__isnull=False).distinct().order_by('-number').first()
    if last is None or last.end_date >= domain_clock.localdate():
        return None
    if league.teams.count() != 4 or league.weeks.filter(number__gt=last.number).exists():
        raise ValidationError('The sample bracket requires four teams and a completed regular schedule.')
    start = last.end_date + dt.timedelta(days=1)
    config = PlayoffConfig(league=league, size=4, regular_end=last, start_date=start, tiebreakers=['points_for'])
    config.full_clean(); config.save()
    groups = _seed_groups(league, config)
    # Fictional tied sample teams use deterministic fixture order. Real league
    # seeding remains behind the audited commissioner service.
    ordered = [row for group in groups for row in sorted(group, key=lambda row: row['team_id'])]
    seeds = [{**row, 'seed': index + 1, 'points_for': str(row['points_for']), 'points_against': str(row['points_against'])}
             for index, row in enumerate(ordered)]
    tournament = PlayoffTournament.objects.create(league=league, season=league.season, size=4, seeding=seeds,
        standings_snapshot=seeds, rules={'sample': True, 'primary': 'winning_percentage', 'tiebreakers': ['points_for'],
                                        'tied_match': 'commissioner_resolution', 'scoring': league.scoring})
    for number in (1, 2):
        first = start + dt.timedelta(days=7 * (number - 1))
        week = Week.objects.create(league=league, number=last.number + number, start_date=first, end_date=first + dt.timedelta(days=6))
        round = PlayoffRound(tournament=tournament, number=number, week=week); round.full_clean(); round.save()
        for position, indices in enumerate(((0, 3), (1, 2)) if number == 1 else ((None, None),), start=1):
            match = PlayoffMatch(round=round, position=position,
                home_id=seeds[indices[0]]['team_id'] if indices[0] is not None else None,
                away_id=seeds[indices[1]]['team_id'] if indices[1] is not None else None)
            match.full_clean(); match.save()
    return tournament
