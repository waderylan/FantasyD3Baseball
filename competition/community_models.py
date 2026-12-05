"""League announcements, personal notifications, and advertised trades."""
from django.conf import settings
from django.db import models
from django.utils import timezone
from fantasy_baseball import clock as domain_clock


class Notification(models.Model):
    KINDS = [('draft', 'Draft turns'), ('trade', 'Trades'), ('lineup', 'Lineup locks'), ('announcement', 'Announcements')]
    league = models.ForeignKey('competition.League', on_delete=models.CASCADE, related_name='notifications')
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='fantasy_notifications')
    kind = models.CharField(max_length=16, choices=KINDS)
    event_key = models.CharField(max_length=160)
    title = models.CharField(max_length=160)
    body = models.CharField(max_length=500, blank=True)
    target_path = models.CharField(max_length=255)
    created_at = models.DateTimeField(default=domain_clock.now)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['league', 'recipient', 'event_key'], name='competition_notification_event')]
        indexes = [models.Index(fields=['recipient', 'league', 'read_at'], name='competition_notification_inbox')]


class NotificationPreference(models.Model):
    league = models.ForeignKey('competition.League', on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    draft = models.BooleanField(default=True)
    trade = models.BooleanField(default=True)
    lineup = models.BooleanField(default=True)
    announcement = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['league', 'owner'], name='competition_notification_preference')]


class Announcement(models.Model):
    league = models.ForeignKey('competition.League', on_delete=models.CASCADE, related_name='announcements')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    title = models.CharField(max_length=120)
    body = models.TextField(max_length=4000)
    created_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        ordering = ['-created_at', '-pk']


class TradeListing(models.Model):
    league = models.ForeignKey('competition.League', on_delete=models.CASCADE, related_name='trade_listings')
    team = models.ForeignKey('competition.Team', on_delete=models.CASCADE, related_name='trade_listings')
    player = models.ForeignKey('league.Player', on_delete=models.CASCADE, related_name='trade_listings')
    note = models.CharField(max_length=280, blank=True)
    active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        ordering = ['-updated_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['team', 'player'], name='competition_unique_trade_listing')]


class TradeNeed(models.Model):
    team = models.OneToOneField('competition.Team', on_delete=models.CASCADE, related_name='trade_need')
    positions = models.JSONField(default=list)
    note = models.CharField(max_length=280, blank=True)
    updated_at = models.DateTimeField(default=domain_clock.now)
