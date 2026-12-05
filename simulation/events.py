"""Commit each simulated HTTP action and its retry key atomically."""
import json

from django.core.exceptions import ValidationError
from django.db import transaction

from fantasy_baseball import clock
from simulation.isolation import require_simulation_instance
from simulation.models import ActionEvent, Run


def perform_action(run, key, callback, *, date, phase, kind='', actor=None, league=None, payload=None):
    require_simulation_instance()
    if not isinstance(key, str) or not key or len(key) > 200:
        raise ValidationError('Simulation action requires a stable key of 1-200 characters.')
    with transaction.atomic():
        Run.objects.select_for_update().get(pk=run.pk)
        event, created = ActionEvent.objects.get_or_create(run=run, key=key,
            defaults={'date': date, 'phase': phase, 'kind': kind, 'actor': actor, 'league': league, 'payload': payload or {}})
        if not created:
            if (event.date, event.phase, event.kind, event.actor_id, event.league_id, event.payload) != (
                    date, phase, kind, getattr(actor, 'pk', None), getattr(league, 'pk', None), payload or {}):
                raise ValidationError('Simulation action key was reused with different input.')
            if event.status == 'complete':
                return event.result
            raise ValidationError('Simulation action has an unfinished conflicting record.')
        result = callback()
        json.dumps(result, allow_nan=False)
        event.result, event.status, event.completed_at = result, 'complete', clock.now()
        event.save(update_fields=['result', 'status', 'completed_at'])
        return result
