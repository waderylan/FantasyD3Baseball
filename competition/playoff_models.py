"""League-local postseason configuration and immutable scored results."""
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone
from fantasy_baseball import clock as domain_clock


TIEBREAKERS = [('points_for', 'Points scored'), ('head_to_head', 'Head-to-head percentage'),
               ('wins', 'Wins'), ('points_against', 'Fewest points allowed')]


def default_playoff_tiebreakers():
    return ['points_for', 'head_to_head']


def validate_playoff_tiebreakers(value):
    if not isinstance(value, list) or any(type(item) is not str for item in value):
        raise ValidationError('Choose an ordered list of seeding tiebreakers.')
    if len(value) != len(set(value)) or not set(value) <= {key for key, label in TIEBREAKERS}:
        raise ValidationError('Choose each supported tiebreaker at most once.')


class PlayoffConfig(models.Model):
    league = models.OneToOneField('competition.League', on_delete=models.CASCADE, related_name='playoff_config')
    size = models.PositiveSmallIntegerField(choices=[(n, str(n)) for n in (2, 4, 6, 8)], default=4)
    regular_end = models.ForeignKey('competition.Week', on_delete=models.PROTECT, related_name='+')
    start_date = models.DateField()
    tiebreakers = models.JSONField(default=default_playoff_tiebreakers, blank=True, validators=[validate_playoff_tiebreakers])

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(size__in=[2, 4, 6, 8]), name='competition_playoff_size')]

    def clean(self):
        validate_playoff_tiebreakers(self.tiebreakers)
        if self.regular_end_id and self.league_id and self.start_date:
            if self.regular_end.league_id != self.league_id:
                raise ValidationError('Select a regular-season week in this league.')
            if self.regular_end.end_date.year != self.league.season or self.start_date.year != self.league.season:
                raise ValidationError('Playoffs must use the current league season.')
            if self.start_date <= self.regular_end.end_date:
                raise ValidationError('Playoffs must begin after the regular season.')


class PlayoffTournament(models.Model):
    league = models.ForeignKey('competition.League', on_delete=models.CASCADE, related_name='playoff_tournaments')
    season = models.PositiveSmallIntegerField()
    size = models.PositiveSmallIntegerField()
    seeding = models.JSONField(default=list)
    standings_snapshot = models.JSONField(default=list)
    rules = models.JSONField(default=dict)
    champion = models.ForeignKey('competition.Team', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(default=domain_clock.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['league', 'season'], name='competition_one_postseason')]


class PlayoffRound(models.Model):
    tournament = models.ForeignKey(PlayoffTournament, on_delete=models.CASCADE, related_name='rounds')
    number = models.PositiveSmallIntegerField()
    week = models.OneToOneField('competition.Week', on_delete=models.PROTECT, related_name='playoff_round')

    class Meta:
        ordering = ['number']
        constraints = [models.UniqueConstraint(fields=['tournament', 'number'], name='competition_playoff_round')]

    def clean(self):
        if self.week_id and self.tournament_id and self.week.league_id != self.tournament.league_id:
            raise ValidationError('The playoff round and week must belong to the same league.')
        if self.week_id and self.tournament_id and (self.week.start_date.year != self.tournament.season or self.week.end_date.year != self.tournament.season):
            raise ValidationError('The playoff week must use the tournament season.')


class PlayoffMatch(models.Model):
    round = models.ForeignKey(PlayoffRound, on_delete=models.CASCADE, related_name='matches')
    position = models.PositiveSmallIntegerField()
    home = models.ForeignKey('competition.Team', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    away = models.ForeignKey('competition.Team', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    winner = models.ForeignKey('competition.Team', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    state = models.CharField(max_length=10, choices=[('pending', 'Pending'), ('bye', 'Bye'), ('tied', 'Tied'), ('final', 'Final')], default='pending')
    home_points = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    away_points = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    frozen_at = models.DateTimeField(null=True, blank=True)
    score_snapshot = models.JSONField(default=dict, blank=True)
    resolution_reason = models.TextField(blank=True)

    class Meta:
        ordering = ['position']
        constraints = [models.UniqueConstraint(fields=['round', 'position'], name='competition_playoff_match'),
                       models.CheckConstraint(condition=Q(home__isnull=True) | Q(away__isnull=True) | ~Q(home=models.F('away')), name='competition_playoff_no_self')]

    def clean(self):
        if not self.round_id:
            return
        league_id = self.round.tournament.league_id
        if any(team is not None and team.league_id != league_id for team in (self.home, self.away, self.winner)):
            raise ValidationError('Every playoff team must belong to this league.')
        if self.winner_id and self.winner_id not in (self.home_id, self.away_id):
            raise ValidationError('The winner must participate in this match.')
        if self.state in ('tied', 'final'):
            if not all((self.home_id, self.away_id, self.frozen_at)) or self.home_points is None or self.away_points is None:
                raise ValidationError('A scored playoff result requires two teams and frozen points.')
            if self.state == 'tied' and (self.home_points != self.away_points or self.winner_id):
                raise ValidationError('A tied match must have equal points and no winner.')
            if self.state == 'final' and not self.winner_id:
                raise ValidationError('A final match requires a winner.')
            if self.state == 'final' and self.home_points == self.away_points and not self.resolution_reason.strip():
                raise ValidationError('A resolved tie requires an audited reason.')
            if self.state == 'final' and self.home_points != self.away_points:
                expected = self.home_id if self.home_points > self.away_points else self.away_id
                if self.winner_id != expected:
                    raise ValidationError('The recorded winner must have the higher frozen score.')
        if self.state == 'bye' and (bool(self.home_id) == bool(self.away_id) or not self.winner_id):
            raise ValidationError('A bye requires exactly one participating winner.')
        if self.state == 'pending' and (self.winner_id or self.frozen_at):
            raise ValidationError('A pending match cannot have a recorded result.')
