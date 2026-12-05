"""Private player research and draft preparation records."""
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from fantasy_baseball import clock as domain_clock


class WatchedPlayer(models.Model):
    league = models.ForeignKey('competition.League', on_delete=models.CASCADE, related_name='watched_players')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='watched_players')
    player = models.ForeignKey('league.Player', on_delete=models.CASCADE, related_name='watchers')
    created_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        app_label = 'competition'
        ordering = ['player__last_name', 'player__first_name', 'pk']
        constraints = [models.UniqueConstraint(fields=['league', 'owner', 'player'], name='competition_unique_watch')]


class DraftQueueItem(models.Model):
    team = models.ForeignKey('competition.Team', on_delete=models.CASCADE, related_name='draft_queue')
    player = models.ForeignKey('league.Player', on_delete=models.CASCADE, related_name='draft_queue_items')
    rank = models.PositiveIntegerField()
    created_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        app_label = 'competition'
        ordering = ['rank', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['team', 'player'], name='competition_unique_queue_player'),
            models.UniqueConstraint(fields=['team', 'rank'], name='competition_unique_queue_rank'),
            models.CheckConstraint(condition=Q(rank__gte=1), name='competition_positive_queue_rank'),
        ]
