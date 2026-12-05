"""Account-private follows, saved statistical searches, and source alerts."""
from django.conf import settings
from django.db import models
from django.utils import timezone

from fantasy_baseball import clock


class StatFollow(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='stat_follows')
    player = models.ForeignKey('league.Player', on_delete=models.CASCADE, related_name='stat_followers')
    alerts_enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=clock.now)
    # Source imports use real retrieval time even in a historical simulator.
    source_since = models.DateTimeField(default=timezone.now, editable=False)
    baseline_game_ids = models.JSONField(default=list, editable=False)
    last_checked_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        ordering = ['player__last_name', 'player__first_name', 'pk']
        constraints = [models.UniqueConstraint(fields=['owner', 'player'], name='competition_stat_follow_once')]


class SavedStatSearch(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='stat_searches')
    name = models.CharField(max_length=80)
    filters = models.JSONField(default=dict)
    fingerprint = models.CharField(max_length=64, editable=False)
    alerts_enabled = models.BooleanField(default=True)
    matched_player_ids = models.JSONField(default=list, editable=False)
    source_state = models.JSONField(default=dict, editable=False)
    source_since = models.DateTimeField(default=timezone.now, editable=False)
    last_checked_at = models.DateTimeField(null=True, editable=False)
    created_at = models.DateTimeField(default=clock.now)

    class Meta:
        ordering = ['name', 'pk']
        constraints = [models.UniqueConstraint(fields=['owner', 'fingerprint'], name='competition_saved_stat_search_once')]


class StatFeedAlert(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='stat_feed_alerts')
    kind = models.CharField(max_length=16, choices=[('player_game', 'Player game'), ('search_match', 'Search match')])
    event_key = models.CharField(max_length=160)
    title = models.CharField(max_length=180)
    body = models.CharField(max_length=500, blank=True)
    target_path = models.CharField(max_length=500)
    player = models.ForeignKey('league.Player', null=True, on_delete=models.SET_NULL)
    game = models.ForeignKey('league.RealGame', null=True, on_delete=models.SET_NULL)
    follow = models.ForeignKey(StatFollow, null=True, on_delete=models.SET_NULL)
    search = models.ForeignKey(SavedStatSearch, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=clock.now)
    read_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['owner', 'event_key'], name='competition_stat_feed_event_once')]
        indexes = [models.Index(fields=['owner', 'read_at'], name='competition_stat_feed_unread')]
