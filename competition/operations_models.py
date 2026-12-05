"""League controls and an append-only record of privileged changes."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from fantasy_baseball import clock as domain_clock


def default_features():
    return {'watchlist': True, 'draft_queue': True, 'autopick': False, 'trades': True, 'coaches': True,
            'waivers': False, 'draft_clock': False, 'playoffs': True, 'notifications': True, 'trade_block': True}


class LeaguePolicy(models.Model):
    league = models.OneToOneField('competition.League', on_delete=models.CASCADE, related_name='policy')
    features = models.JSONField(default=default_features)
    roster_locked = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True, blank=True)
    suspended_at = models.DateTimeField(null=True, blank=True)
    suspension_reason = models.TextField(blank=True)
    is_demo = models.BooleanField(default=False, db_index=True)


class SiteAuditQuerySet(models.QuerySet):
    def update(self, **kwargs):
        # Django's deletion collector clears SET_NULL references when an actor
        # or league is removed. Preserve the audit content through those deletes.
        if kwargs and set(kwargs) <= {'actor', 'actor_id', 'league', 'league_id'} and all(value is None for value in kwargs.values()):
            return super().update(**kwargs)
        raise ValidationError('Audit entries cannot be edited.')

    def delete(self):
        raise ValidationError('Audit entries cannot be deleted.')


class SiteAudit(models.Model):
    objects = SiteAuditQuerySet.as_manager()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    league = models.ForeignKey('competition.League', on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=50)
    reason = models.TextField()
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    created_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        ordering = ['-created_at', '-pk']

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError('Audit entries cannot be edited.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Audit entries cannot be deleted.')
