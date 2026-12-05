"""Live draft state, authorization, privacy, and current-season research."""
import datetime as dt
from urllib.parse import parse_qs
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from league.models import Conference, ConferenceMembership, HittingGameLog, Player, PlayerCareerSeason, RealGame, RealTeam
from django.utils import timezone
from . import draft_tools, services
from .models import DraftClock, DraftPick, LeaguePolicy, Team
from .operations_models import default_features


@override_settings(ALLOWED_HOSTS=['testserver'])
class LiveDraftTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='live-owner', password='test-password')
        cls.friend = users.objects.create_user(username='live-friend', password='test-password')
        cls.outsider = users.objects.create_user(username='live-outsider')
        cls.conference = Conference.objects.create(name='Live conference', slug='live')
        cls.school = RealTeam.objects.create(name='Live college', abbreviation='LIVE', conference=cls.conference)
        cls.opponent = RealTeam.objects.create(name='Live opponent', abbreviation='OTHER')
        ConferenceMembership.objects.create(team=cls.school, conference=cls.conference, season=2026, sport='baseball')
        cls.players = [Player.objects.create(real_team=cls.school, season=2026, first_name=f'Player {index}',
                        last_name=f'Last {index}', position='IF') for index in range(8)]
        cls.league = services.create_league(actor=cls.owner, name='Live league', season=2026,
            conference_ids=[cls.conference.pk], team_name='Home', roster_size=2)
        cls.home = cls.league.teams.get(owner=cls.owner)
        cls.away = Team.objects.create(league=cls.league, owner=cls.friend, name='Away')
        cls.other_league = services.create_league(actor=cls.outsider, name='Private league', season=2026,
            conference_ids=[cls.conference.pk], team_name='Other')
        cls.game = RealGame.objects.create(home_team=cls.school, away_team=cls.opponent, date=dt.date(2026, 3, 1))
        HittingGameLog.objects.create(player=cls.players[3], game=cls.game, ab=4, hits=2, doubles=1,
            runs=1, rbi=1, sac_flies=1, sac_bunts=0)

    def setUp(self):
        self.client.force_login(self.owner)

    def url(self, name):
        return reverse('competition:' + name, args=[self.league.pk])

    def start(self):
        return services.start_draft(self.league, actor=self.owner, rounds=2)

    def test_current_stats_sort_across_pool_and_render_research(self):
        response = self.client.get(self.url('draft'), {'stats': 'current'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['rows'][0]['player'], self.players[3])
        self.assertContains(response, 'This season (2026)')
        self.assertContains(response, 'Last season (2025)')
        self.assertContains(response, 'data-draft-room')
        response = self.client.get(self.url('draft_research'), {'stats': 'current', 'players': self.players[3].pk})
        self.assertEqual(response.status_code, 200)
        self.assertIn('0.500', response.json()['html'])

    def test_state_reads_do_not_create_draft_clocks_or_revision(self):
        self.league.refresh_from_db()
        before = self.league.revision
        response = self.client.get(self.url('draft_state'), {'stats': 'current'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        payload = response.json()
        self.assertEqual(set(payload['sections']), {'status', 'players', 'sidebar', 'board'})
        self.assertFalse(DraftClock.objects.filter(league=self.league).exists())
        self.assertEqual(self.league.__class__.objects.get(pk=self.league.pk).revision, before)
        response = self.client.get(self.url('draft_state'), {'stats': 'current', 'version': payload['version']})
        self.assertTrue(response.json()['unchanged'])
        self.assertNotIn('sections', response.json())

    def test_stat_view_links_reset_invisible_sorts_and_preserve_filters(self):
        for view, sort, target, query_key in (
            ('hitting', 'ops', 'pitching', 'pitching_view_query'),
            ('pitching', 'era', 'hitting', 'hitting_view_query'),
        ):
            filters = {'stats': 'current', 'q': 'Player', 'school': str(self.school.pk),
                       'view': view, 'sort': sort, 'direction': 'asc'}
            response = self.client.get(self.url('draft'), filters)
            query = parse_qs(response.context[query_key])
            self.assertEqual(query['sort'], ['points'])
            self.assertEqual(query['direction'], ['desc'])
            self.assertEqual(query['view'], [target])
            for name in ('stats', 'q', 'school'):
                self.assertEqual(query[name], [filters[name]])
            # Direct URLs receive the same visible-column sorting rule.
            response = self.client.get(self.url('draft'), {**filters, 'view': target})
            self.assertEqual(response.context['sort'], 'points')
            self.assertEqual(response.context['direction'], 'desc')

    def test_other_clients_see_picks_and_snake_order_without_html_page_reload(self):
        self.start()
        friend = Client()
        friend.force_login(self.friend)
        before = friend.get(self.url('draft_state'), {'stats': 'current'}).json()
        result = self.client.post(self.url('draft_command'), {'action': 'pick', 'player_id': self.players[0].pk, 'expected_pick': 1})
        self.assertEqual(result.status_code, 200)
        after = friend.get(self.url('draft_state'), {'stats': 'current', 'version': before['version']}).json()
        self.assertEqual(after['current_pick'], 2)
        self.assertTrue(after['your_turn'])
        self.assertNotIn(f'data-player-row="{self.players[0].pk}"', after['sections']['players'])
        self.assertIn(self.players[0].first_name, after['sections']['board'])
        self.assertEqual(friend.post(self.url('draft_command'), {'action': 'pick', 'player_id': self.players[1].pk, 'expected_pick': 2}).status_code, 200)
        self.assertTrue(friend.get(self.url('draft_state'), {'stats': 'current'}).json()['your_turn'])

    def test_stale_pick_is_rejected_without_consuming_another_turn(self):
        self.start()
        data = {'action': 'pick', 'player_id': self.players[0].pk, 'expected_pick': 1}
        self.assertEqual(self.client.post(self.url('draft_command'), data).status_code, 200)
        self.assertEqual(self.client.post(self.url('draft_command'), data).status_code, 409)
        self.assertEqual(DraftPick.objects.count(), 1)

    def test_queue_is_private_and_updates_without_read_side_effects(self):
        self.start()
        self.client.post(self.url('draft_command'), {'action': 'queue', 'player_id': self.players[6].pk})
        self.client.post(self.url('draft_command'), {'action': 'queue', 'player_id': self.players[7].pk})
        self.client.post(self.url('draft_command'), {'action': 'up', 'player_id': self.players[7].pk})
        mine = self.client.get(self.url('draft_state'), {'stats': 'current'}).json()['sections']['sidebar']
        self.assertLess(mine.index(f'data-queue-player="{self.players[7].pk}"'), mine.index(f'data-queue-player="{self.players[6].pk}"'))
        other = Client(); other.force_login(self.friend)
        theirs = other.get(self.url('draft_state'), {'stats': 'current'}).json()['sections']['sidebar']
        self.assertNotIn('data-queue-player=', theirs)
        self.assertEqual(self.client.post(self.url('draft_command'), {'action': 'queue', 'player_id': self.players[0].pk, 'team_id': self.away.pk}).status_code, 200)
        self.assertFalse(self.away.draft_queue.exists())

    def test_disabled_queue_and_closed_leagues_reject_direct_commands(self):
        LeaguePolicy.objects.update_or_create(league=self.league, defaults={'features': {**default_features(), 'draft_queue': False}})
        self.assertEqual(self.client.post(self.url('draft_command'), {'action': 'queue', 'player_id': self.players[0].pk}).status_code, 403)
        policy = LeaguePolicy.objects.get(league=self.league)
        policy.archived_at = dt.datetime.now(dt.timezone.utc); policy.save()
        self.assertEqual(self.client.post(self.url('draft_command'), {'action': 'start', 'rounds': 2}).status_code, 400)

    def test_authentication_league_boundary_csrf_and_methods(self):
        self.assertEqual(Client().get(self.url('draft_state')).status_code, 302)
        self.assertEqual(self.client.get(reverse('competition:draft_state', args=[self.other_league.pk])).status_code, 404)
        self.assertEqual(self.client.get(self.url('draft_command')).status_code, 405)
        self.assertEqual(self.client.post(self.url('draft_state')).status_code, 405)
        csrf = Client(enforce_csrf_checks=True); csrf.force_login(self.owner)
        self.assertEqual(csrf.post(self.url('draft_command'), {'action': 'start', 'rounds': 2}).status_code, 403)
        alien = Player.objects.create(real_team=self.opponent, first_name='Outside', last_name='Pool', season=2026, position='IF')
        self.assertEqual(self.client.get(self.url('draft_research'), {'players': alien.pk, 'stats': 'current'}).status_code, 404)

    def test_pause_resume_undo_and_server_time(self):
        self.start()
        for action in ('pause', 'resume'):
            self.assertEqual(self.client.post(self.url('draft_command'), {'action': action}).status_code, 200)
            expected = 'paused' if action == 'pause' else 'live'
            self.assertEqual(self.client.get(self.url('draft_state'), {'stats': 'current'}).json()['status'], expected)
        self.client.post(self.url('draft_command'), {'action': 'pick', 'player_id': self.players[0].pk, 'expected_pick': 1})
        self.assertEqual(self.client.post(self.url('draft_command'), {'action': 'undo', 'expected_pick': 2, 'reason': 'Wrong player'}).status_code, 200)
        payload = self.client.get(self.url('draft_state'), {'stats': 'current'}).json()
        self.assertEqual((payload['current_pick'], payload['status']), (1, 'paused'))
        self.assertIsNotNone(dt.datetime.fromisoformat(payload['server_now']).tzinfo)

    def prior_summary(self, player=None, *, hits=3, ab=4):
        player = player or self.players[5]
        return PlayerCareerSeason.objects.create(player=player, season=2025, source_player_id='official-2025',
            publisher='sidearm', school_name=self.school.name,
            hitting={'games': 1, 'ab': ab, 'hits': hits, 'doubles': 0, 'triples': 0, 'hr': 0,
                'runs': 0, 'rbi': 0, 'bb': 0, 'so': 0, 'hbp': 0, 'sb': 0, 'cs': 0,
                'sac_flies': 0, 'sac_bunts': 0},
            source_url='https://school.example/services/career', bio_source_url='https://school.example/roster/player',
            source_sha256='a' * 64, bio_sha256='b' * 64, retrieved_at=timezone.now())

    def test_previous_season_board_uses_verified_summary_without_prior_player_row(self):
        self.prior_summary()
        response = self.client.get(self.url('draft'))
        row = next(row for row in response.context['rows'] if row['player'] == self.players[5])
        self.assertIsNone(row['historical_player'])
        self.assertEqual(row['hitting']['hits'], 3)
        self.assertEqual(row['points'], 3)
        self.assertContains(response, 'Last season (2025)')
        self.assertContains(response, '0.750')
        unknown = next(row for row in response.context['rows'] if row['player'] == self.players[0])
        self.assertIsNone(unknown['points'])
        self.assertFalse(unknown['has_stats'])

    def test_prior_stats_never_match_a_player_by_name_or_cross_business_year(self):
        unlinked = Player.objects.create(real_team=self.school, season=2025,
            first_name=self.players[0].first_name, last_name=self.players[0].last_name, position='IF')
        self.assertFalse(next(row for row in self.client.get(self.url('draft')).context['rows']
            if row['player'] == self.players[0])['has_stats'])
        self.prior_summary()
        from fantasy_baseball import clock
        with clock.bind(timezone.make_aware(dt.datetime(2025, 3, 1))):
            response = self.client.get(self.url('draft'))
        self.assertFalse(any(row['has_stats'] for row in response.context['rows']))

    def test_preseason_autopick_uses_prior_stats_and_keeps_missing_after_negative_known(self):
        summary = self.prior_summary(self.players[6])
        # Recorded current-season points still win when current games exist.
        self.start()
        self.assertEqual(draft_tools.autopick_candidates(self.league, self.home)[0][0], self.players[3])
        HittingGameLog.objects.all().delete()
        self.assertEqual(draft_tools.autopick_candidates(self.league, self.home)[0][0], self.players[6])
        summary.hitting.update(hits=0, so=4)
        summary.save()
        self.assertEqual(draft_tools.autopick_candidates(self.league, self.home)[0][0], self.players[6])
        from .draft_statistics import points_for_stats
        self.assertIsNone(points_for_stats({}, self.league))
        self.assertIsNone(points_for_stats({'hitting': {'games': None}}, self.league))
        self.assertIsNone(points_for_stats({'hitting': {'games': 1, 'hits': 2}}, self.league))
        self.assertIsNone(points_for_stats({'hitting': summary.hitting,
            'pitching': {'games': None, 'outs': 3}}, self.league))
        self.assertIsNone(points_for_stats({'hitting': summary.hitting,
            'pitching': {'games': None, 'win': 1}}, self.league))
