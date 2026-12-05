"""League-specific waiver deadlines, private claims and season balances."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone
from fantasy_baseball import clock as domain_clock


class WaiverSettings(models.Model):
    league = models.OneToOneField('competition.League', on_delete=models.CASCADE, related_name='waiver_settings')
    mode = models.CharField(max_length=7, choices=[('rolling', 'Rolling priority'), ('faab', 'FAAB')], default='rolling')
    initial_budget = models.PositiveIntegerField(default=100)
    timezone_name = models.CharField(max_length=64, default='America/New_York')


class WaiverAccount(models.Model):
    league = models.ForeignKey('competition.League', on_delete=models.CASCADE, related_name='waiver_accounts')
    team = models.OneToOneField('competition.Team', on_delete=models.CASCADE, related_name='waiver_account')
    priority = models.PositiveIntegerField()
    remaining = models.PositiveIntegerField(default=100)

    class Meta:
        ordering = ['priority', 'team_id']
        constraints = [models.CheckConstraint(condition=Q(priority__gte=1), name='waiver_positive_priority')]


class WaiverRound(models.Model):
    league = models.ForeignKey('competition.League', on_delete=models.CASCADE, related_name='waiver_rounds')
    closes_at = models.DateTimeField()
    mode = models.CharField(max_length=7, choices=WaiverSettings._meta.get_field('mode').choices)
    created_at = models.DateTimeField(default=domain_clock.now)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-closes_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['league'], condition=Q(processed_at__isnull=True), name='waiver_one_open_round')]


class WaiverClaim(models.Model):
    league = models.ForeignKey('competition.League', on_delete=models.CASCADE, related_name='waiver_claims')
    round = models.ForeignKey(WaiverRound, on_delete=models.CASCADE, related_name='claims')
    team = models.ForeignKey('competition.Team', on_delete=models.CASCADE, related_name='waiver_claims')
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    player = models.ForeignKey('league.Player', on_delete=models.PROTECT, related_name='waiver_claims')
    drop_player = models.ForeignKey('league.Player', on_delete=models.PROTECT, null=True, blank=True, related_name='waiver_drops')
    rank = models.PositiveIntegerField()
    bid = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=10, default='pending', choices=[('pending', 'Pending'), ('succeeded', 'Added'), ('failed', 'Failed'), ('cancelled', 'Cancelled')])
    reason = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(default=domain_clock.now)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['rank', 'pk']
        constraints = [models.UniqueConstraint(fields=['round', 'team', 'player', 'submitted_by'], name='waiver_one_claim_per_manager'),
                       models.UniqueConstraint(fields=['round', 'team', 'rank'], name='waiver_unique_claim_rank'),
                       models.CheckConstraint(condition=Q(rank__gte=1), name='waiver_positive_claim_rank')]

    def clean(self):
        super().clean()
        if self.team_id and self.team.league_id != self.league_id:
            raise ValidationError('The claim team belongs to another league.')
        if self.round_id and self.round.league_id != self.league_id:
            raise ValidationError('The claim deadline belongs to another league.')
