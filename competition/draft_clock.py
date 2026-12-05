"""Explicit timer lifecycle; only the operator processor makes expired picks."""
import datetime
import math

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from . import operations, services
from .models import Activity, Draft, DraftClock, League, SiteAudit


def enabled(league):
    return operations.feature_enabled(league, 'draft_clock') is True


def sync_turn(league, draft, *, action, now=None):
    """Caller holds the league write lock; reads never create or update clocks."""
    clock = DraftClock.objects.filter(league=league).first()
    if clock is None:
        return
    now = now or domain_clock.now()
    seconds = clock.timeout_seconds
    if not enabled(league) or not seconds or draft.status == 'complete':
        clock.deadline = clock.remaining_seconds = None
    elif action == 'pause':
        clock.remaining_seconds = max(0, math.ceil((clock.deadline - now).total_seconds())) if clock.deadline else seconds
        clock.deadline = None
    elif action == 'undo':
        clock.deadline, clock.remaining_seconds = None, seconds
    elif draft.status == 'live':
        duration = clock.remaining_seconds if action == 'resume' and clock.remaining_seconds is not None else seconds
        clock.deadline = now + datetime.timedelta(seconds=duration)
        clock.remaining_seconds = None
    else:
        clock.deadline, clock.remaining_seconds = None, seconds
    clock.pick_number = draft.current_pick
    clock.save(update_fields=['deadline', 'remaining_seconds', 'pick_number'])


@transaction.atomic
def configure_clock(league, *, actor, timeout_seconds):
    league = services._lock(league)
    operations._admin(league, actor)
    operations.check_writable(league, actor)
    if type(timeout_seconds) is not int or (timeout_seconds != 0 and not 15 <= timeout_seconds <= 3600):
        raise ValidationError('Choose no timer or a whole number from 15 to 3600 seconds.')
    if timeout_seconds and not enabled(league):
        raise ValidationError('Enable draft clock in League controls first.')
    clock, _ = DraftClock.objects.get_or_create(league=league)
    before = {'timeout_seconds': clock.timeout_seconds}
    clock.timeout_seconds = timeout_seconds
    clock.save(update_fields=['timeout_seconds'])
    draft = Draft.objects.filter(league=league).first()
    if draft:
        sync_turn(league, draft, action='configure')
    operations._audit(league, actor, 'draft_clock_settings', 'Changed the draft pick timer.', before,
                      {'timeout_seconds': timeout_seconds})
    return DraftClock.objects.get(pk=clock.pk)


@transaction.atomic
def tick_draft(league_id, *, expected_pick, expected_deadline, now=None):
    """Consume at most one observed expired turn; no user is impersonated."""
    if type(expected_pick) is not int or expected_pick < 1 or expected_deadline is None:
        return None
    league = League.objects.filter(pk=league_id).first()
    if league is None:
        return None
    league = services._lock(league)
    now = now or domain_clock.now()
    if not enabled(league) or not league.commissioner.is_active:
        transaction.set_rollback(True)
        return None
    policy = operations.policy_for(league)
    if policy and (policy.is_demo or policy.suspended_at or policy.archived_at):
        transaction.set_rollback(True)
        return None
    if league.conferences.filter(is_sample=True).exists():
        transaction.set_rollback(True)
        return None
    draft = Draft.objects.filter(league=league).first()
    clock = DraftClock.objects.filter(league=league).first()
    if (league.status != 'drafting' or draft is None or draft.status != 'live' or clock is None
            or not clock.timeout_seconds or clock.deadline is None or clock.deadline > now
            or draft.current_pick != expected_pick or clock.pick_number != expected_pick
            or clock.deadline != expected_deadline):
        transaction.set_rollback(True)
        return None
    from .draft_tools import autopick_candidates
    team = league.teams.get(pk=draft.on_clock_team_id)
    for player, method in autopick_candidates(league, team):
        try:
            with transaction.atomic():
                pick = services._commit_pick(league, draft, player, actor=None)
        except ValidationError:
            # Restore in-memory values changed before a rejected savepoint.
            draft.refresh_from_db()
            league.refresh_from_db()
            continue
        description = f'Draft clock pick {pick.number}: {team.name} selected {player.first_name} {player.last_name}; method: {method}.'
        Activity.objects.create(league=league, team=team, actor=None, kind='draft_clock_pick', description=description)
        SiteAudit.objects.create(league=league, actor=None, action='draft_clock_pick', reason='Pick timer expired; processed by tick_drafts.',
            before={'current_pick': expected_pick, 'deadline': expected_deadline.isoformat()},
            after={'pick': pick.number, 'team_id': team.pk, 'player_id': player.pk, 'method': method, 'source': 'draft_clock'})
        return pick
    raise ValidationError('No available player can be drafted without preventing the draft from finishing.')
