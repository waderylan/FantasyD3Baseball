"""Control state for a single isolated, live-source season simulation."""
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from fantasy_baseball import clock


class Run(models.Model):
    class Status(models.TextChoices):
        NEW = 'new', 'New'
        BOOTSTRAP = 'bootstrap', 'Preparing'
        READY = 'ready', 'Ready'
        RUNNING = 'running', 'Running'
        PAUSED = 'paused', 'Paused'
        PARTIAL = 'partial', 'Source coverage needs review'
        FAILED = 'failed', 'Failed'
        COMPLETE = 'complete', 'Complete'

    instance_key = models.PositiveSmallIntegerField(default=1, unique=True, editable=False)
    name = models.SlugField(max_length=64)
    season = models.PositiveSmallIntegerField()
    start_date = models.DateField()
    end_date = models.DateField()
    current_at = models.DateTimeField()
    last_completed_date = models.DateField(null=True, blank=True)
    config = models.JSONField(default=dict)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NEW)
    workspace_path = models.TextField()
    source_summary = models.JSONField(default=dict)
    manager_summary = models.JSONField(default=dict)
    check_summary = models.JSONField(default=dict)
    error = models.TextField(blank=True)
    requested_until = models.DateField(null=True, blank=True)
    pause_requested = models.BooleanField(default=False)
    lease_token = models.CharField(max_length=64, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(instance_key=1), name='simulation_single_instance'),
                       models.CheckConstraint(condition=Q(end_date__gte=models.F('start_date')), name='simulation_valid_dates')]


class Day(models.Model):
    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name='days')
    date = models.DateField()
    status = models.CharField(max_length=12, default='pending')
    phase = models.CharField(max_length=32, blank=True)
    source_summary = models.JSONField(default=dict)
    manager_summary = models.JSONField(default=dict)
    check_summary = models.JSONField(default=dict)
    error = models.TextField(blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['date']
        constraints = [models.UniqueConstraint(fields=['run', 'date'], name='simulation_one_checkpoint_per_day')]


class ActionEvent(models.Model):
    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name='actions')
    key = models.CharField(max_length=200)
    date = models.DateField()
    phase = models.CharField(max_length=32)
    kind = models.CharField(max_length=80, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    league = models.ForeignKey('competition.League', null=True, blank=True, on_delete=models.SET_NULL)
    payload = models.JSONField(default=dict)
    result = models.JSONField(default=dict)
    status = models.CharField(max_length=12, default='pending')
    simulated_at = models.DateTimeField(default=clock.now)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['pk']
        constraints = [models.UniqueConstraint(fields=['run', 'key'], name='simulation_unique_action_key')]
