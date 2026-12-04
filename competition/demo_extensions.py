"""Trusted, deterministic examples confined to explicitly reserved demo leagues."""
import datetime

from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone

from .community_models import Announcement, Notification, TradeListing, TradeNeed
from .models import LeaguePolicy
from .operations_models import default_features
from .waiver_models import WaiverAccount, WaiverClaim, WaiverRound, WaiverSettings


def seed_community_examples(league):
    policy = LeaguePolicy.objects.filter(league=league, is_demo=True).first()
    teams = list(league.teams.order_by('pk').select_related('owner'))
    if not policy or not teams or league.conferences.filter(is_sample=False).exists() or any(team.owner.is_active for team in teams):
        raise CommandError('Sample examples require an isolated read-only demo league.')
    policy.features = {**default_features(), 'waivers': True}
    policy.save(update_fields=['features'])
    moment = timezone.make_aware(datetime.datetime(league.season, 3, 23, 18))
    announcement = Announcement.objects.create(league=league, author=league.commissioner,
        title='League notes', body='Lineups lock on Monday. Review the player pool and trade block before setting your team.', created_at=moment)
    WaiverSettings.objects.update_or_create(league=league, defaults={'mode': 'faab', 'initial_budget': 100})
    round = WaiverRound.objects.create(league=league, mode='faab', closes_at=moment, processed_at=moment,
                                      created_at=moment - datetime.timedelta(days=2))
    # The source program relation is explicit; no real catalog or league is read.
    from . import services
    target = services.eligible_players(league).exclude(
        pk__in=league.roster_entries.filter(released_at__isnull=True).values('player_id')).order_by('pk').first()
    for index, team in enumerate(teams):
        entry = team.roster.filter(released_at__isnull=True, slot_type='BN').select_related('player').first()
        TradeListing.objects.create(league=league, team=team, player=entry.player,
            note='Open to an offer for pitching.' if index % 2 == 0 else 'Looking for an outfielder.', updated_at=moment)
        TradeNeed.objects.create(team=team, positions=['P'] if index % 2 == 0 else ['OF'], note='Bench players available.', updated_at=moment)
        WaiverAccount.objects.create(league=league, team=team, priority=index + 1, remaining=100)
        if target:
            WaiverClaim.objects.create(league=league, round=round, team=team, submitted_by=team.owner,
                player=target, drop_player=entry.player, bid=10 + index, rank=1, status='cancelled',
                reason='Cancelled before the deadline.', created_at=moment - datetime.timedelta(days=1),
                resolved_at=moment - datetime.timedelta(hours=1))
        Notification.objects.create(league=league, recipient=team.owner, kind='announcement',
            event_key=f'demo:announcement:{announcement.pk}', title=announcement.title, body=announcement.body,
            target_path=reverse('competition:inbox', args=[league.pk]) + f'#announcement-{announcement.pk}', created_at=moment)
        Notification.objects.create(league=league, recipient=team.owner, kind='draft', event_key=f'demo:draft:{league.draft.pk}',
            title='Draft complete', body=f'{team.name} completed the draft. Your roster has 18 players.',
            target_path=reverse('competition:roster', args=[league.pk, team.pk]), created_at=moment - datetime.timedelta(days=2))
