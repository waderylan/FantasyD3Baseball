"""Authorization, queue ordering, flags, and atomic autopick regressions."""
import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import include, path, reverse
from django.utils import timezone

from league.models import Conference, ConferenceMembership, HittingGameLog, Player, RealGame, RealTeam
from . import draft_tools, services
from .models import Activity, DraftPick, LeaguePolicy, RosterEntry, SiteAudit, Team
from .operations_models import default_features
from .preparation import DraftQueueItem, WatchedPlayer
from .preparation_urls import urlpatterns as preparation_patterns
from .urls import urlpatterns as core_patterns


urlpatterns = [path('', include((core_patterns + preparation_patterns, 'competition')))]


@override_settings(ROOT_URLCONF=__name__, ALLOWED_HOSTS=['testserver'], DEBUG=True)
class DraftToolsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='commissioner')
        cls.friend = users.objects.create_user(username='friend')
        cls.outsider = users.objects.create_user(username='outsider')
        cls.conference = Conference.objects.create(name='Liberty', slug='liberty')
        cls.other_conference = Conference.objects.create(name='Other', slug='other')
        cls.school = RealTeam.objects.create(name='Home', abbreviation='HOME', conference=cls.conference)
        ConferenceMembership.objects.create(team=cls.school, conference=cls.conference, season=2026, sport='baseball')
        cls.other_school = RealTeam.objects.create(name='Other', abbreviation='OTHER', conference=cls.other_conference)
        ConferenceMembership.objects.create(team=cls.other_school, conference=cls.other_conference, season=2026, sport='baseball')
        cls.players = [Player.objects.create(first_name='Player', last_name=f'{i:02}', position='IF', season=2026, real_team=cls.school) for i in range(8)]
        cls.other_player = Player.objects.create(first_name='Outside', last_name='Pool', position='IF', season=2026, real_team=cls.other_school)
        cls.league = services.create_league(actor=cls.owner, name='Friends', season=2026, conference_ids=[cls.conference.pk], team_name='Home')
        cls.home = cls.league.teams.get(owner=cls.owner)
        cls.away = Team.objects.create(league=cls.league, owner=cls.friend, name='Away')
        cls.other_league = services.create_league(actor=cls.outsider, name='Other', season=2026, conference_ids=[cls.conference.pk], team_name='Other')

    def policy(self, **features):
        return LeaguePolicy.objects.update_or_create(league=self.league, defaults={'features': {**default_features(), **features}})[0]

    def start(self, rounds=2):
        self.policy(autopick=True)
        return services.start_draft(self.league, actor=self.owner, rounds=rounds)

    def url(self, action=None, player=None):
        if action:
            return reverse('competition:preparation_action', args=[self.league.pk, (player or self.players[0]).pk, action])
        return reverse('competition:preparation', args=[self.league.pk])

    def test_watchlist_is_private_idempotent_and_league_scoped(self):
        for _ in range(2):
            draft_tools.watch_player(self.league, self.players[0], actor=self.owner)
        self.assertEqual(WatchedPlayer.objects.count(), 1)
        self.assertEqual(draft_tools.watched_players(self.league, actor=self.owner).count(), 1)
        self.assertFalse(draft_tools.watched_players(self.league, actor=self.friend).exists())
        with self.assertRaises(PermissionDenied):
            draft_tools.watched_players(self.other_league, actor=self.owner)
        for _ in range(2):
            draft_tools.watch_player(self.league, self.players[0], actor=self.owner, watched=False)
        self.assertFalse(WatchedPlayer.objects.exists())

    def test_owned_players_can_be_watched_but_outside_players_cannot(self):
        services.add_player(self.away, self.players[0], actor=self.friend)
        draft_tools.watch_player(self.league, self.players[0], actor=self.owner)
        with self.assertRaises(ValidationError):
            draft_tools.watch_player(self.league, self.other_player, actor=self.owner)
        with self.assertRaises(ValidationError):
            draft_tools.queue_player(self.home, self.players[0], actor=self.owner)
        with self.assertRaises(ValidationError):
            draft_tools.queue_player(self.home, self.other_player, actor=self.owner)

    def test_queue_owner_permissions_include_commissioner_privacy(self):
        draft_tools.queue_player(self.away, self.players[0], actor=self.friend)
        for actor in (self.owner, self.outsider):
            with self.assertRaises(PermissionDenied):
                draft_tools.queued_players(self.away, actor=actor)
            with self.assertRaises(PermissionDenied):
                draft_tools.queue_player(self.away, self.players[1], actor=actor)
            with self.assertRaises(PermissionDenied):
                draft_tools.remove_queued_player(self.away, self.players[0], actor=actor)
            with self.assertRaises(PermissionDenied):
                draft_tools.move_queued_player(self.away, self.players[0], 'down', actor=actor)

    def test_queue_order_is_stable_and_duplicates_do_not_change_it(self):
        for player in self.players[:3]:
            draft_tools.queue_player(self.home, player, actor=self.owner)
        draft_tools.queue_player(self.home, self.players[0], actor=self.owner)
        draft_tools.move_queued_player(self.home, self.players[2], 'up', actor=self.owner)
        self.assertEqual(list(draft_tools.queued_players(self.home, actor=self.owner).values_list('player_id', flat=True)), [self.players[i].pk for i in (0, 2, 1)])
        draft_tools.move_queued_player(self.home, self.players[0], 'up', actor=self.owner)
        draft_tools.move_queued_player(self.home, self.players[0], 'down', actor=self.owner)
        draft_tools.remove_queued_player(self.home, self.players[2], actor=self.owner)
        self.assertEqual(list(draft_tools.queued_players(self.home, actor=self.owner).values_list('player_id', flat=True)), [self.players[i].pk for i in (0, 1)])

    def test_flags_block_direct_reads_and_mutations(self):
        self.policy(watchlist=False, draft_queue=False)
        for call in (
            lambda: draft_tools.watch_player(self.league, self.players[0], actor=self.owner),
            lambda: draft_tools.watched_players(self.league, actor=self.owner),
            lambda: draft_tools.queue_player(self.home, self.players[0], actor=self.owner),
            lambda: draft_tools.queued_players(self.home, actor=self.owner),
        ):
            with self.assertRaises(PermissionDenied):
                call()
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertEqual(self.client.post(self.url('watch')).status_code, 403)
        self.assertEqual(self.client.post(self.url('queue')).status_code, 403)

    def test_disabled_autopick_and_noncommissioner_are_rejected(self):
        draft = self.start()
        self.policy(autopick=False)
        with self.assertRaises(PermissionDenied):
            draft_tools.autopick(self.league, actor=self.owner, expected_pick=1, reason='Absent')
        self.policy(autopick=True)
        with self.assertRaises(PermissionDenied):
            draft_tools.autopick(self.league, actor=self.friend, expected_pick=1, reason='Absent')
        self.assertFalse(DraftPick.objects.filter(draft=draft).exists())

    def test_autopick_uses_queue_and_records_actor_reason_and_method(self):
        draft_tools.queue_player(self.home, self.players[3], actor=self.owner)
        self.start()
        pick = draft_tools.autopick(self.league, actor=self.owner, expected_pick=1, reason='Manager disconnected')
        self.assertEqual(pick.player, self.players[3])
        audit = SiteAudit.objects.get(action='draft_autopick')
        self.assertEqual(audit.actor, self.owner)
        self.assertEqual(audit.reason, 'Manager disconnected')
        self.assertEqual(audit.after['method'], 'private queue')
        self.assertEqual(audit.after['player_id'], self.players[3].pk)
        self.assertTrue(Activity.objects.filter(league=self.league, kind='draft_autopick').exists())

    def test_stale_or_missing_reason_autopick_has_no_side_effects(self):
        draft = self.start()
        for expected, reason in ((2, 'Absent'), (True, 'Absent'), (1, ' ')):
            with self.assertRaises(ValidationError):
                draft_tools.autopick(self.league, actor=self.owner, expected_pick=expected, reason=reason)
        self.assertFalse(draft.picks.exists())
        self.assertFalse(RosterEntry.objects.filter(league=self.league).exists())
        self.assertFalse(SiteAudit.objects.exists())

    def test_autopick_skips_owned_queue_candidates(self):
        draft_tools.queue_player(self.away, self.players[0], actor=self.friend)
        draft_tools.queue_player(self.away, self.players[2], actor=self.friend)
        self.start()
        services.make_pick(self.league, self.players[0], actor=self.owner, expected_pick=1)
        pick = draft_tools.autopick(self.league, actor=self.owner, expected_pick=2, reason='Absent')
        self.assertEqual(pick.player, self.players[2])
        self.assertEqual(list(draft_tools.queued_players(self.away, actor=self.friend).values_list('player_id', flat=True)), [])

    def test_candidate_feasibility_failure_rolls_back_then_tries_next(self):
        for player in self.players[:2]:
            draft_tools.queue_player(self.home, player, actor=self.owner)
        self.start()
        with patch('competition.services._draft_can_finish', side_effect=[False, True]):
            pick = draft_tools.autopick(self.league, actor=self.owner, expected_pick=1, reason='Absent')
        self.assertEqual(pick.player, self.players[1])
        self.assertFalse(RosterEntry.objects.filter(league=self.league, player=self.players[0]).exists())
        self.assertEqual(DraftPick.objects.count(), 1)
        self.assertEqual(Activity.objects.filter(league=self.league, kind='draft_pick').count(), 1)

    def test_unfinishable_autopick_commits_nothing(self):
        draft = self.start()
        with patch('competition.services._draft_can_finish', return_value=False):
            with self.assertRaises(ValidationError):
                draft_tools.autopick(self.league, actor=self.owner, expected_pick=1, reason='Absent')
        draft.refresh_from_db()
        self.assertEqual(draft.current_pick, 1)
        self.assertFalse(RosterEntry.objects.filter(league=self.league).exists())
        self.assertFalse(SiteAudit.objects.exists())

    def test_autopick_preserves_last_position_another_team_needs(self):
        Player.objects.all().delete()
        pool = []
        for position, count in (('C', 2), ('IF', 12), ('OF', 8), ('P', 14)):
            pool.extend(Player.objects.create(first_name=f'{position}{index}', last_name='Pool', position=position, season=2026, real_team=self.school) for index in range(count))
        draft = self.start(rounds=18)
        services.make_pick(self.league, pool[0], actor=self.owner, expected_pick=1)
        services.make_pick(self.league, pool[2], actor=self.friend, expected_pick=2)
        services.make_pick(self.league, pool[3], actor=self.friend, expected_pick=3)
        draft_tools.queue_player(self.home, pool[1], actor=self.owner)
        pick = draft_tools.autopick(self.league, actor=self.owner, expected_pick=4, reason='Absent')
        self.assertNotEqual(pick.player_id, pool[1].pk)
        self.assertFalse(RosterEntry.objects.filter(league=self.league, player=pool[1]).exists())
        draft.refresh_from_db()
        self.assertEqual(draft.current_pick, 5)

    def test_fallback_uses_actual_league_scoring_and_deterministic_name(self):
        game = RealGame.objects.create(home_team=self.school, away_team=self.other_school, date=datetime.date(2026, 3, 1))
        HittingGameLog.objects.create(player=self.players[3], game=game, ab=2, hits=2)
        self.start()
        pick = draft_tools.autopick(self.league, actor=self.owner, expected_pick=1, reason='No queue')
        self.assertEqual(pick.player, self.players[3])
        pick2 = draft_tools.autopick(self.league, actor=self.owner, expected_pick=2, reason='No queue')
        self.assertEqual(pick2.player, self.players[0])

    def test_disabled_queue_is_ignored_by_autopick(self):
        draft_tools.queue_player(self.home, self.players[3], actor=self.owner)
        self.start()
        self.policy(autopick=True, draft_queue=False)
        pick = draft_tools.autopick(self.league, actor=self.owner, expected_pick=1, reason='Queue disabled')
        self.assertEqual(pick.player, self.players[0])

    def test_closed_and_demo_leagues_reject_mutations(self):
        policy = self.policy()
        for field in ('archived_at', 'suspended_at', 'is_demo'):
            setattr(policy, field, True if field == 'is_demo' else timezone.now())
            policy.save()
            with self.assertRaises((ValidationError, PermissionDenied)):
                draft_tools.watch_player(self.league, self.players[0], actor=self.owner)
            with self.assertRaises((ValidationError, PermissionDenied)):
                draft_tools.queue_player(self.home, self.players[0], actor=self.owner)
            setattr(policy, field, False if field == 'is_demo' else None)

    def test_http_post_only_csrf_and_other_league_boundaries(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url('watch')).status_code, 405)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        self.assertEqual(client.post(self.url('watch')).status_code, 403)
        other_url = reverse('competition:preparation', args=[self.other_league.pk])
        self.assertEqual(self.client.get(other_url).status_code, 404)
        self.assertEqual(self.client.post(self.url('watch', self.other_player)).status_code, 302)
        self.assertFalse(WatchedPlayer.objects.exists())

    def test_private_lists_render_and_mutate_through_forms(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(self.url('watch')).status_code, 302)
        self.assertEqual(self.client.post(self.url('queue')).status_code, 302)
        response = self.client.get(self.url())
        self.assertContains(response, 'Watchlist')
        self.assertContains(response, 'Draft queue')
        self.assertEqual(len(response.context['watched']), 1)
        self.assertEqual(len(response.context['queued']), 1)
        self.client.force_login(self.friend)
        response = self.client.get(self.url())
        self.assertEqual(response.context['watched'], [])
        self.assertEqual(response.context['queued'], [])
