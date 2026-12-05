"""Notifications share their source transaction; rolled-back events stay invisible."""
import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from . import operations, services
from .community_models import Announcement, Notification, NotificationPreference
from .models import Team


def _enabled(league):
    policy = operations.policy_for(league)
    return operations.feature_enabled(league, 'notifications') and not (
        policy and (policy.is_demo or policy.archived_at or policy.suspended_at))


def emit(league, recipient_id, kind, event_key, title, body, target_path):
    """Internal event writer. Event keys are stable IDs, never user-provided text."""
    if kind not in dict(Notification.KINDS) or not _enabled(league):
        return None
    if not Team.objects.filter(league=league, owner_id=recipient_id, owner__is_active=True).exists():
        return None
    preference = NotificationPreference.objects.filter(league=league, owner_id=recipient_id).first()
    if preference and not getattr(preference, kind):
        return None
    if not target_path.startswith('/') or target_path.startswith('//'):
        raise ValueError('Notification targets must be local paths.')
    return Notification.objects.get_or_create(league=league, recipient_id=recipient_id, event_key=event_key,
        defaults={'kind': kind, 'title': title, 'body': body, 'target_path': target_path})[0]


def draft_turn(draft):
    if draft.status != 'live' or draft.on_clock_team_id is None:
        return
    team = Team.objects.filter(pk=draft.on_clock_team_id, league_id=draft.league_id).first()
    if team:
        emit(draft.league, team.owner_id, 'draft', f'draft:{draft.pk}:pick:{draft.current_pick}',
             'Your turn to draft', f'{team.name} has pick {draft.current_pick}.',
             reverse('competition:draft', args=[draft.league_id]))


def trade_event(trade):
    if trade.sender.league_id != trade.league_id or trade.receiver.league_id != trade.league_id:
        return
    path = reverse('competition:trades', args=[trade.league_id])
    if trade.status == 'pending':
        emit(trade.league, trade.receiver.owner_id, 'trade', f'trade:{trade.pk}:pending',
             'Trade offer received', f'{trade.sender.name} proposed a trade with {trade.receiver.name}.', path)
    else:
        for team in (trade.sender, trade.receiver):
            emit(trade.league, team.owner_id, 'trade', f'trade:{trade.pk}:{trade.status}',
                 f'Trade {trade.get_status_display().lower()}',
                 f'{trade.sender.name} / {trade.receiver.name}', path)


def inbox_for(league, actor):
    services._member(league, actor, writable=False)
    return Notification.objects.filter(league=league, recipient=actor,
        league__teams__owner=actor).distinct() if operations.feature_enabled(league, 'notifications') else Notification.objects.none()


@transaction.atomic
def mark_read(league, *, actor, notification_id=None):
    league = services._lock(league)
    services._member(league, actor)
    operations.check_writable(league, actor, feature='notifications')
    items = inbox_for(league, actor)
    if notification_id is not None:
        if type(notification_id) is not int or not items.filter(pk=notification_id).exists():
            raise PermissionDenied('Notification not found.')
        items = items.filter(pk=notification_id)
    # No joined updates: ownership was checked above while holding the league lock.
    return Notification.objects.filter(pk__in=items.values('pk'), read_at__isnull=True).update(read_at=domain_clock.now())


@transaction.atomic
def update_preferences(league, *, actor, values):
    league = services._lock(league)
    services._member(league, actor)
    operations.check_writable(league, actor, feature='notifications')
    keys = {key for key, _ in Notification.KINDS}
    if not Team.objects.filter(league=league, owner=actor).exists():
        raise PermissionDenied('A league team is required.')
    if not isinstance(values, dict) or set(values) != keys or any(type(value) is not bool for value in values.values()):
        raise ValidationError('Choose a setting for each notification type.')
    return NotificationPreference.objects.update_or_create(league=league, owner=actor, defaults=values)[0]


@transaction.atomic
def announce(league, *, actor, title, body):
    league = services._lock(league)
    services._commissioner(league, actor)
    operations.check_writable(league, actor, feature='notifications')
    title = services._text(title, 'Title', 120)
    body = services._text(body, 'Announcement', 4000)
    announcement = Announcement.objects.create(league=league, author=actor, title=title, body=body)
    operations._audit(league, actor, 'announcement', f'Posted announcement: {title}',
                      after={'announcement_id': announcement.pk, 'title': title, 'body': body})
    for recipient_id in league.teams.values_list('owner_id', flat=True):
        emit(league, recipient_id, 'announcement', f'announcement:{announcement.pk}', title, body[:500],
             reverse('competition:inbox', args=[league.pk]) + f'#announcement-{announcement.pk}')
    return announcement


@transaction.atomic
def lineup_reminders(league, *, now=None, hours=24):
    league = services._lock(league)
    if type(hours) is not int or not 1 <= hours <= 168:
        raise ValidationError('Reminder window must be 1-168 hours.')
    now = domain_clock.now() if now is None else now
    if timezone.is_naive(now):
        raise ValidationError('Reminder time must include a timezone.')
    if league.status != 'active' or not league.commissioner.is_active or not _enabled(league):
        transaction.set_rollback(True)
        return 0
    until = now + datetime.timedelta(hours=hours)
    count = 0
    weeks = league.weeks.filter(locked_at__isnull=True, start_date__gte=domain_clock.localdate(now),
                               start_date__lte=domain_clock.localdate(until))
    for week in weeks:
        deadline = services._boundary(week)
        if not now < deadline <= until:
            continue
        teams = league.teams.select_related('owner')
        from .playoff_models import PlayoffMatch, PlayoffRound
        if PlayoffRound.objects.filter(week=week, tournament__league=league).exists():
            participants = PlayoffMatch.objects.filter(round__week=week, round__tournament__league=league,
                home__isnull=False, away__isnull=False).exclude(state='bye').values_list('home_id', 'away_id')
            teams = teams.filter(pk__in={pk for pair in participants for pk in pair})
        for team in teams:
            key = f'week:{week.pk}:lineup:{deadline.isoformat()}'
            before = Notification.objects.filter(league=league, recipient_id=team.owner_id, event_key=key).exists()
            item = emit(league, team.owner_id, 'lineup', key, 'Lineup lock approaching',
                f'Week {week.number} locks {timezone.localtime(deadline).strftime("%b %d at %I:%M %p %Z")}.',
                reverse('competition:roster', args=[league.pk, team.pk]))
            count += int(item is not None and not before)
    if not count:
        transaction.set_rollback(True)
    return count
