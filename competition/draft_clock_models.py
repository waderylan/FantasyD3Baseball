"""League draft timer configuration and the current turn deadline."""
from django.db import models
from django.db.models import Q


class DraftClock(models.Model):
    league = models.OneToOneField('competition.League', on_delete=models.CASCADE, related_name='draft_clock')
    timeout_seconds = models.PositiveSmallIntegerField(default=0)
    deadline = models.DateTimeField(null=True, blank=True)
    remaining_seconds = models.PositiveSmallIntegerField(null=True, blank=True)
    pick_number = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(timeout_seconds=0) | Q(timeout_seconds__gte=15, timeout_seconds__lte=3600), name='competition_clock_timeout_range'),
            models.CheckConstraint(condition=Q(pick_number__gte=1), name='competition_clock_positive_pick'),
        ]
