import datetime
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from league.models import Conference, ConferenceMembership, Player, RealTeam
from . import notifications, services, trade_block
from .community_models import Announcement, Notification, NotificationPreference, TradeListing, TradeNeed
from .models import Draft, LeaguePolicy, RosterEntry, SiteAudit, Team, Trade, Week
from .operations_models import default_features


class CommunityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='community-owner')
        cls.friend = users.objects.create_user(username='community-friend')
        cls.outsider = users.objects.create_user(username='community-outsider')
        cls.conference = Conference.objects.create(name='College conference', slug='community')
        cls.school = RealTeam.objects.create(name='Source school', abbreviation='CMS', conference=cls.conference)
        ConferenceMembership.objects.create(team=cls.school, conference=cls.conference, season=2026, sport='baseball')
        cls.players = [Player.objects.create(first_name=f'First{i}', last_name=f'Last{i}', position='IF',
            season=2026, real_team=cls.school) for i in range(8)]
        cls.league = services.create_league(actor=cls.owner, name='Community league', season=2026,
            conference_ids=[cls.conference.pk], team_name='Home', roster_size=2)
        cls.home = cls.league.teams.get()
        cls.away = Team.objects.create(league=cls.league, owner=cls.friend, name='Away')

    def active(self):
        self.league.status = 'active'
        self.league.save(update_fields=['status'])

    def flags(self, **values):
        return LeaguePolicy.objects.update_or_create(league=self.league,
            defaults={'features': {**default_features(), **values}})[0]

    def notification(self, recipient=None, key='test', title='Private message'):
        return notifications.emit(self.league, (recipient or self.friend).pk, 'trade', key,
            title, 'Private details', reverse('competition:trades', args=[self.league.pk]))

    def test_real_draft_turns_go_only_to_current_owner_once(self):
        draft = services.start_draft(self.league, actor=self.owner, rounds=1)
        first = Notification.objects.get()
        self.assertEqual((first.recipient_id, first.kind), (self.owner.pk, 'draft'))
        draft.save()
        self.assertEqual(Notification.objects.count(), 1)
        services.make_pick(self.league, self.players[0], actor=self.owner, expected_pick=1)
        self.assertEqual(list(Notification.objects.order_by('pk').values_list('recipient_id', flat=True)),
                         [self.owner.pk, self.friend.pk])
        services.make_pick(self.league, self.players[1], actor=self.friend, expected_pick=2)
        self.assertEqual(Notification.objects.count(), 2)

    def test_trade_notifications_follow_real_offer_and_resolution(self):
        self.active()
        services.add_player(self.home, self.players[0], actor=self.owner)
        services.add_player(self.away, self.players[1], actor=self.friend)
        trade = services.propose_trade(self.home, self.away, [self.players[0].pk], [self.players[1].pk], actor=self.owner)
        self.assertEqual(Notification.objects.get().recipient_id, self.friend.pk)
        services.respond_trade(trade, 'deny', actor=self.friend)
        self.assertEqual(Notification.objects.count(), 3)
        trade.save()
        self.assertEqual(Notification.objects.count(), 3)

    def test_source_transaction_rollback_removes_notifications(self):
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                Trade.objects.create(league=self.league, sender=self.home, receiver=self.away)
                self.assertEqual(Notification.objects.count(), 1)
                raise RuntimeError('source operation failed')
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(Trade.objects.count(), 0)

    def test_preferences_and_feature_switch_stop_new_events(self):
        values = {key: True for key, _ in Notification.KINDS}
        notifications.update_preferences(self.league, actor=self.friend, values={**values, 'trade': False})
        self.assertIsNone(self.notification())
        self.flags(notifications=False)
        self.assertIsNone(self.notification(self.owner))
        with self.assertRaises(ValidationError):
            notifications.announce(self.league, actor=self.owner, title='Closed', body='Should fail')

    def test_personal_inbox_never_leaks_to_commissioner_or_other_league(self):
        item = self.notification()
        self.assertFalse(notifications.inbox_for(self.league, self.owner).exists())
        with self.assertRaises(PermissionDenied):
            notifications.mark_read(self.league, actor=self.owner, notification_id=item.pk)
        with self.assertRaises(PermissionDenied):
            notifications.inbox_for(self.league, self.outsider)
        self.assertEqual(notifications.mark_read(self.league, actor=self.friend, notification_id=item.pk), 1)
        self.assertEqual(notifications.mark_read(self.league, actor=self.friend), 0)
        other = services.create_league(actor=self.owner, name='Other private league', season=2026,
            conference_ids=[self.conference.pk], team_name='Owner')
        with self.assertRaises(PermissionDenied):
            notifications.mark_read(other, actor=self.owner, notification_id=item.pk)

    def test_replaced_manager_cannot_read_old_notifications(self):
        self.notification()
        self.away.owner = self.outsider
        self.away.save(update_fields=['owner'])
        with self.assertRaises(PermissionDenied):
            notifications.inbox_for(self.league, self.friend)
        self.assertFalse(notifications.inbox_for(self.league, self.outsider).exists())

    def test_new_on_clock_manager_gets_turn_alert_and_private_queue_is_cleared(self):
        from . import operations
        from .preparation import DraftQueueItem
        DraftQueueItem.objects.create(team=self.home, player=self.players[0], rank=1)
        services.start_draft(self.league, actor=self.owner, rounds=1)
        operations.reassign_team(self.home, self.outsider, actor=self.owner, reason='New manager')
        self.assertFalse(DraftQueueItem.objects.filter(team=self.home).exists())
        self.assertTrue(notifications.inbox_for(self.league, self.outsider).filter(kind='draft').exists())

    def test_announcements_require_commissioner_and_keep_audit_and_preferences(self):
        with self.assertRaises(PermissionDenied):
            notifications.announce(self.league, actor=self.friend, title='Not allowed', body='text')
        announcement = notifications.announce(self.league, actor=self.owner, title='Draft Friday', body='Bring your queue.')
        self.assertEqual(Notification.objects.count(), 2)
        self.assertEqual(SiteAudit.objects.get(action='announcement').after['announcement_id'], announcement.pk)
        self.client.force_login(self.friend)
        response = self.client.get(reverse('competition:inbox', args=[self.league.pk]))
        self.assertContains(response, 'Bring your queue.')
        self.assertNotContains(response, 'Post an announcement')

    def test_lineup_reminders_use_local_midnight_and_deduplicate(self):
        self.active()
        Week.objects.create(league=self.league, number=1, start_date=datetime.date(2026, 12, 7), end_date=datetime.date(2026, 12, 13))
        now = timezone.make_aware(datetime.datetime(2026, 12, 6, 12))
        self.assertEqual(notifications.lineup_reminders(self.league, now=now, hours=24), 2)
        self.assertEqual(notifications.lineup_reminders(self.league, now=now, hours=24), 0)
        self.assertIn('Dec 07 at 12:00 AM EST', Notification.objects.first().body)
        output = StringIO()
        call_command('send_lineup_reminders', league=self.league.pk, stdout=output)
        self.assertIn('Created ', output.getvalue())

    def test_demo_and_suspended_leagues_emit_nothing_and_reject_mutations(self):
        policy = self.flags()
        policy.is_demo = True
        policy.save(update_fields=['is_demo'])
        self.assertIsNone(self.notification())
        with self.assertRaises(PermissionDenied):
            notifications.announce(self.league, actor=self.owner, title='Demo', body='text')
        policy.is_demo = False
        policy.suspended_at = timezone.now()
        policy.save()
        self.assertIsNone(self.notification())

    def test_postseason_reminders_only_go_to_playing_teams(self):
        from .playoff_models import PlayoffTournament, PlayoffRound, PlayoffMatch
        self.active()
        Team.objects.create(league=self.league, owner=self.outsider, name='Eliminated')
        week = Week.objects.create(league=self.league, number=4, start_date=datetime.date(2026, 12, 7), end_date=datetime.date(2026, 12, 13))
        tournament = PlayoffTournament.objects.create(league=self.league, season=2026, size=2)
        round = PlayoffRound.objects.create(tournament=tournament, number=1, week=week)
        PlayoffMatch.objects.create(round=round, position=1, home=self.home, away=self.away)
        now = timezone.make_aware(datetime.datetime(2026, 12, 6, 12))
        self.assertEqual(notifications.lineup_reminders(self.league, now=now), 2)
        self.assertFalse(Notification.objects.filter(recipient=self.outsider).exists())

    def test_member_cannot_mark_someone_else_read_through_post(self):
        item = self.notification()
        self.client.force_login(self.owner)
        response = self.client.post(reverse('competition:read_notifications', args=[self.league.pk]), {'notification_id': item.pk})
        self.assertEqual(response.status_code, 403)
        item.refresh_from_db()
        self.assertIsNone(item.read_at)
        self.assertEqual(self.client.get(reverse('competition:read_notifications', args=[self.league.pk])).status_code, 405)

    def test_trade_block_is_owner_only_and_sport_season_scoped_by_owned_roster(self):
        self.active()
        services.add_player(self.home, self.players[0], actor=self.owner)
        with self.assertRaises(PermissionDenied):
            trade_block.list_player(self.home, self.players[0], actor=self.friend)
        with self.assertRaises(ValidationError):
            trade_block.list_player(self.home, self.players[1], actor=self.owner)
        listing = trade_block.list_player(self.home, self.players[0], actor=self.owner, note='Looking for pitching')
        self.assertEqual(list(trade_block.listings(self.league)), [listing])
        other = services.create_league(actor=self.friend, name='Other', season=2026,
            conference_ids=[self.conference.pk], team_name='Other')
        self.assertFalse(trade_block.listings(other).exists())

    def test_trade_listing_disappears_after_drop_even_if_release_bypasses_signal(self):
        self.active()
        entry = services.add_player(self.home, self.players[0], actor=self.owner)
        trade_block.list_player(self.home, self.players[0], actor=self.owner)
        RosterEntry.objects.filter(pk=entry.pk).update(released_at=timezone.now())
        self.assertFalse(trade_block.listings(self.league).exists())

    def test_trade_and_drop_retire_listing_without_changing_history(self):
        self.active()
        services.add_player(self.home, self.players[0], actor=self.owner)
        services.add_player(self.away, self.players[1], actor=self.friend)
        listing = trade_block.list_player(self.home, self.players[0], actor=self.owner)
        trade = services.propose_trade(self.home, self.away, [self.players[0].pk], [self.players[1].pk], actor=self.owner)
        services.respond_trade(trade, 'accept', actor=self.friend)
        listing.refresh_from_db()
        self.assertFalse(listing.active)
        self.assertEqual(RosterEntry.objects.filter(player=self.players[0]).count(), 2)
        self.assertFalse(trade_block.listings(self.league).exists())

    def test_needs_validation_and_commissioner_cannot_edit_other_manager(self):
        self.active()
        with self.assertRaises(PermissionDenied):
            trade_block.update_needs(self.away, actor=self.owner, positions=['P'])
        for positions in (['P', 'P'], ['UNKNOWN'], 'P', [None]):
            with self.assertRaises(ValidationError):
                trade_block.update_needs(self.away, actor=self.friend, positions=positions)
        need = trade_block.update_needs(self.away, actor=self.friend, positions=['C', 'P'], note='Need innings')
        self.assertEqual(need.positions, ['C', 'P'])

    def test_trade_block_ui_prefills_valid_trade_and_escapes_notes(self):
        self.active()
        services.add_player(self.away, self.players[0], actor=self.friend)
        trade_block.list_player(self.away, self.players[0], actor=self.friend, note='<script>bad()</script>')
        self.client.force_login(self.owner)
        response = self.client.get(reverse('competition:trade_block', args=[self.league.pk]))
        self.assertContains(response, '&lt;script&gt;bad()&lt;/script&gt;')
        response = self.client.get(reverse('competition:trades', args=[self.league.pk]),
            {'receiver': self.away.pk, 'receive': self.players[0].pk})
        self.assertEqual(response.context['form'].initial['receiver'], str(self.away.pk))
        self.assertEqual(response.context['form'].initial['receive'], [str(self.players[0].pk)])

    def test_disabled_trade_block_and_demo_posts_are_rejected(self):
        self.active()
        services.add_player(self.home, self.players[0], actor=self.owner)
        self.flags(trade_block=False)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse('competition:trade_block', args=[self.league.pk])).status_code, 404)
        with self.assertRaises(ValidationError):
            trade_block.list_player(self.home, self.players[0], actor=self.owner)
        policy = self.flags()
        policy.is_demo = True
        policy.save(update_fields=['is_demo'])
        self.assertEqual(self.client.post(reverse('competition:trade_block', args=[self.league.pk]),
            {'action': 'needs', 'positions': ['P']}).status_code, 403)

    def test_csrf_is_required_for_inbox_and_trade_block_writes(self):
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        for name in ('inbox', 'read_notifications', 'trade_block'):
            self.assertEqual(client.post(reverse('competition:' + name, args=[self.league.pk]), {}).status_code, 403)

    def test_commissioner_export_includes_public_feature_state_and_only_own_claims(self):
        import datetime
        from . import waivers
        from .waiver_models import WaiverAccount
        self.active()
        self.flags(waivers=True)
        round = waivers.open_round(self.league, actor=self.owner, mode='faab',
            closes_at=timezone.now() + datetime.timedelta(hours=1))
        own = waivers.submit_claim(self.home, self.players[0], actor=self.owner, bid=7)
        other = waivers.submit_claim(self.away, self.players[1], actor=self.friend, bid=73)
        WaiverAccount.objects.filter(team=self.away).update(remaining=77)
        self.client.force_login(self.owner)
        response = self.client.get(reverse('competition:export', args=[self.league.pk]))
        data = response.json()
        self.assertIn('playoffs', data)
        self.assertEqual(data['waivers']['configuration']['mode'], 'faab')
        self.assertEqual([row['bid'] for row in data['waivers']['my_claims']], [7])
        self.assertTrue(all('remaining' not in row for row in data['waivers']['priorities']))
        self.assertNotIn('notifications', data)
        self.assertNotIn('draft_queue', data)
        self.assertIn('private', response['Cache-Control'])
        self.assertIn('no-store', response['Cache-Control'])

    def test_close_custom_scores_remain_distinct_on_matchup_and_standings(self):
        from league.models import HittingGameLog, RealGame, RealTeam
        from .models import Matchup, default_scoring
        values = default_scoring()
        values.update(single='1.25', bb='0.09')
        services.update_scoring(self.league, values, actor=self.owner)
        acquired = timezone.make_aware(datetime.datetime(2026, 2, 1))
        for team, player in ((self.home, self.players[0]), (self.away, self.players[1])):
            RosterEntry.objects.create(league=self.league, team=team, player=player,
                slot_type='IF', acquired_at=acquired)
        week = Week.objects.create(league=self.league, number=1, start_date=datetime.date(2026, 3, 2), end_date=datetime.date(2026, 3, 8))
        matchup = Matchup.objects.create(week=week, home=self.home, away=self.away)
        opponent = RealTeam.objects.create(name='Precision opponent', abbreviation='PREC')
        game = RealGame.objects.create(date=datetime.date(2026, 3, 3), home_team=self.school, away_team=opponent)
        HittingGameLog.objects.create(game=game, player=self.players[0], ab=1, hits=1)
        HittingGameLog.objects.create(game=game, player=self.players[1], ab=1, hits=1, bb=1)
        self.client.force_login(self.owner)
        response = self.client.get(reverse('competition:matchup', args=[self.league.pk, matchup.pk]))
        self.assertContains(response, '<div class="score">1.25</div>', html=True)
        self.assertContains(response, '<div class="score">1.34</div>', html=True)
        response = self.client.get(reverse('competition:standings', args=[self.league.pk]))
        self.assertContains(response, '1.25')
        self.assertContains(response, '1.34')

    def test_school_coach_wins_cannot_be_rostered_twice_under_two_staff_names(self):
        from league.models import Coach
        self.active()
        head = Coach.objects.create(real_team=self.school, first_name='Head', last_name='Coach')
        assistant = Coach.objects.create(real_team=self.school, first_name='Assistant', last_name='Coach')
        services.add_coach(self.home, head, actor=self.owner)
        with self.assertRaises(ValidationError):
            services.add_coach(self.away, assistant, actor=self.friend)
        self.client.force_login(self.owner)
        response = self.client.get(reverse('competition:coaches', args=[self.league.pk]))
        self.assertEqual({row['team'].pk for row in response.context['rows']}, {self.home.pk})
        self.assertContains(response, reverse('competition:coach_action', args=[self.league.pk, head.pk, 'drop']))
        self.assertNotContains(response, reverse('competition:coach_action', args=[self.league.pk, assistant.pk, 'drop']))
        services.drop_coach(self.home, head, actor=self.owner)
        services.add_coach(self.away, assistant, actor=self.friend)
