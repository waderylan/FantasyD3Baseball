"""Private statistical discovery, source-event alerts, and league boundaries."""
import datetime as dt
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from fantasy_baseball import clock
from league.models import Conference, ConferenceMembership, HittingGameLog, Player, RealGame, RealTeam
from . import services, stat_feed
from .models import DraftQueueItem
from .stat_feed_models import SavedStatSearch, StatFeedAlert, StatFollow


@override_settings(ALLOWED_HOSTS=['testserver'])
class StatFeedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.reader = users.objects.create_user(username='stat-reader')
        cls.other = users.objects.create_user(username='stat-other')
        cls.commissioner = users.objects.create_user(username='stat-commissioner')
        cls.conference = Conference.objects.create(name='Stat conference', slug='stat-conf')
        cls.school = RealTeam.objects.create(name='Stat college', abbreviation='STAT', conference=cls.conference)
        cls.opponent = RealTeam.objects.create(name='Stat opponent', abbreviation='OPP')
        ConferenceMembership.objects.create(team=cls.school, conference=cls.conference, season=2026, sport='baseball')
        cls.player = Player.objects.create(real_team=cls.school, season=2026, first_name='Followed', last_name='Hitter', position='IF')
        cls.second = Player.objects.create(real_team=cls.school, season=2026, first_name='Other', last_name='Hitter', position='IF')
        cls.game = RealGame.objects.create(home_team=cls.school, away_team=cls.opponent, date=dt.date(2026, 3, 1))
        HittingGameLog.objects.create(player=cls.player, game=cls.game, ab=4, hits=1, sac_flies=0, sac_bunts=0)

    def setUp(self):
        self.client.force_login(self.reader)
        self.filters = {'season': '2026', 'sport': 'baseball', 'kind': 'hitting', 'range': 'season',
            'mode': 'leaders', 'metric': 'slugging', 'min_ab': '4', 'min_games': '1', 'min_slg': '0.5'}

    def url(self, name, *args):
        return reverse('competition:' + name, args=args)

    def new_game(self, *, player=None, date=None, hits=4):
        game = RealGame.objects.create(home_team=self.school, away_team=self.opponent,
            date=date or dt.date(2026, 3, 2))
        HittingGameLog.objects.create(player=player or self.player, game=game, ab=4, hits=hits, sac_flies=0, sac_bunts=0)
        return game

    def test_account_without_a_fantasy_team_can_follow_and_read_own_feed(self):
        for _ in range(2):
            response = self.client.post(self.url('follow_stat_player', self.player.pk), {'action': 'follow'})
            self.assertEqual(response.status_code, 302)
        self.assertEqual(StatFollow.objects.filter(owner=self.reader).count(), 1)
        response = self.client.get(self.url('stat_feed'), {'season': 2026})
        self.assertContains(response, 'Followed Hitter')
        self.assertContains(response, 'Stats only')
        self.assertEqual(response.context['selected_league'], None)
        self.assertFalse(self.reader.fantasy_teams.exists())

    def test_other_accounts_and_commissioners_cannot_read_private_follows_or_searches(self):
        stat_feed.follow_player(self.player, actor=self.reader)
        search = stat_feed.save_search(self.filters, actor=self.reader, name='Private search secret')
        self.client.force_login(self.commissioner)
        response = self.client.get(self.url('stat_feed'), {'season': 2026, 'owner': self.reader.pk})
        self.assertNotContains(response, 'Followed Hitter')
        self.assertNotContains(response, 'Private search secret')
        self.assertEqual(self.client.post(self.url('remove_stat_search', search.pk)).status_code, 403)
        self.assertTrue(SavedStatSearch.objects.filter(pk=search.pk).exists())

    def test_follows_and_saved_searches_reject_demo_sources_and_invalid_filters(self):
        sample = Conference.objects.create(name='Demo', slug='stat-demo', is_sample=True)
        school = RealTeam.objects.create(name='Fake', abbreviation='FAKE', conference=sample)
        ConferenceMembership.objects.create(team=school, conference=sample, season=2026, sport='baseball')
        player = Player.objects.create(real_team=school, season=2026, first_name='Fake', last_name='Player', position='IF')
        with self.assertRaises(ValidationError):
            stat_feed.follow_player(player, actor=self.reader)
        with self.assertRaises(ValidationError):
            stat_feed.save_search({**self.filters, 'school': '9999999'}, actor=self.reader, name='Invalid')
        response = self.client.get(self.url('save_stat_search'), {**self.filters, 'sport': 'invalid'})
        self.assertEqual(response.status_code, 400)

    def test_save_preview_and_feed_get_have_no_write_or_read_side_effects(self):
        response = self.client.get(self.url('save_stat_search'), self.filters)
        self.assertContains(response, 'Notify on new matches')
        self.assertEqual(SavedStatSearch.objects.count(), 0)
        search = stat_feed.save_search(self.filters, actor=self.reader, name='Power search')
        alert = StatFeedAlert.objects.create(owner=self.reader, kind='search_match', event_key='test:read', title='Private update',
            target_path=self.url('statistics'), search=search)
        self.assertEqual(self.client.get(self.url('stat_feed'), {'season': 2026}).status_code, 200)
        alert.refresh_from_db(); search.refresh_from_db()
        self.assertIsNone(alert.read_at)
        self.assertIsNone(search.last_checked_at)

    def test_duplicate_search_save_is_idempotent_and_does_not_reset_baseline(self):
        first = stat_feed.save_search(self.filters, actor=self.reader, name='First')
        second = stat_feed.save_search(self.filters, actor=self.reader, name='Renamed')
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(SavedStatSearch.objects.count(), 1)
        self.assertEqual(second.name, 'Renamed')

    def test_saved_search_preserves_repeated_column_filters(self):
        search = stat_feed.save_search({**self.filters, 'columns': ['average', 'slugging']},
            actor=self.reader, name='Selected columns')
        self.assertEqual(search.filters['columns'], ['average', 'slugging'])
        response = self.client.get(self.url('stat_feed'), {'season': 2026})
        self.assertContains(response, 'columns=average')
        self.assertContains(response, 'columns=slugging')

    def test_only_new_followed_source_games_create_alerts_and_repeat_is_safe(self):
        stat_feed.follow_player(self.player, actor=self.reader)
        self.assertEqual(stat_feed.process_stat_alerts()['player_alerts'], 0)
        game = self.new_game()
        self.assertEqual(stat_feed.process_stat_alerts()['player_alerts'], 1)
        self.assertEqual(stat_feed.process_stat_alerts()['player_alerts'], 0)
        alert = StatFeedAlert.objects.get(owner=self.reader)
        self.assertEqual(alert.game_id, game.pk)
        self.assertEqual(alert.player_id, self.player.pk)
        self.assertEqual(alert.kind, 'player_game')
        self.assertEqual(StatFeedAlert.objects.filter(owner=self.other).count(), 0)

    def test_equal_source_timestamps_do_not_lose_a_new_game_or_alert_existing_games(self):
        follow = stat_feed.follow_player(self.player, actor=self.reader)
        search = stat_feed.save_search(self.filters, actor=self.reader, name='Same tick')
        # Windows wall-clock reads can share a timestamp across separate writes.
        follow.source_since = search.source_since
        follow.save(update_fields=['source_since'])
        game = self.new_game()
        HittingGameLog.objects.filter(game=game).update(entered_at=search.source_since)
        result = stat_feed.process_stat_alerts()
        self.assertEqual(result, {'player_alerts': 1, 'search_alerts': 1})
        self.assertEqual(StatFeedAlert.objects.filter(game=self.game).count(), 0)
        self.assertEqual(stat_feed.process_stat_alerts(), {'player_alerts': 0, 'search_alerts': 0})

    def test_follow_retries_a_late_committing_import_with_an_older_timestamp(self):
        follow = stat_feed.follow_player(self.player, actor=self.reader)
        original = stat_feed._new_games
        def late_import(*args, **kwargs):
            games = original(*args, **kwargs)
            game = self.new_game()
            HittingGameLog.objects.filter(game=game).update(entered_at=follow.source_since - dt.timedelta(seconds=1))
            return games
        with patch.object(stat_feed, '_new_games', side_effect=late_import):
            self.assertEqual(stat_feed.process_stat_alerts()['player_alerts'], 0)
        self.assertEqual(stat_feed.process_stat_alerts()['player_alerts'], 1)
        self.assertEqual(stat_feed.process_stat_alerts()['player_alerts'], 0)

    def test_search_retries_an_import_committed_after_its_read_plan(self):
        search = stat_feed.save_search(self.filters, actor=self.reader, name='Late source')
        self.new_game(player=self.second, hits=0)
        original = stat_feed.research.ranked_rows
        def late_import(*args, **kwargs):
            result = original(*args, **kwargs)
            game = self.new_game(date=dt.date(2026, 3, 3))
            HittingGameLog.objects.filter(game=game).update(entered_at=search.source_since - dt.timedelta(seconds=1))
            return result
        with patch.object(stat_feed.research, 'ranked_rows', side_effect=late_import):
            self.assertEqual(stat_feed.process_stat_alerts()['search_alerts'], 0)
        search.refresh_from_db()
        self.assertEqual(search.matched_player_ids, [])
        self.assertEqual(stat_feed.process_stat_alerts()['search_alerts'], 1)
        self.assertEqual(stat_feed.process_stat_alerts()['search_alerts'], 0)

    def test_future_source_games_are_not_lost_when_business_date_advances(self):
        with patch.object(clock, 'localdate', return_value=dt.date(2026, 3, 1)):
            search = stat_feed.save_search(self.filters, actor=self.reader, name='Future source')
            self.new_game()
            self.new_game(date=dt.date(2027, 3, 1))
            self.assertEqual(stat_feed.process_stat_alerts()['search_alerts'], 0)
            search.refresh_from_db()
            self.assertEqual(len(search.source_state['pending']['hitting']), 1)
        with patch.object(clock, 'localdate', return_value=dt.date(2026, 3, 2)):
            self.assertEqual(stat_feed.process_stat_alerts()['search_alerts'], 1)
            search.refresh_from_db()
            self.assertEqual(search.source_state['pending']['hitting'], [])

    def test_feed_research_navigation_preserves_selected_sport_and_season(self):
        response = self.client.get(self.url('stat_feed'), {'season': 2025, 'sport': 'softball'})
        self.assertEqual(response.context['stats_nav_query'], 'season=2025&sport=softball')
        response = self.client.get(self.url('stat_feed'), {'season': 2026})
        self.assertEqual(response.context['stats_nav_query'], 'season=2026&sport=baseball')

    def test_catalog_ranking_runs_outside_the_alert_write_transaction(self):
        original = stat_feed.research.ranked_rows
        initial_savepoints = list(connection.savepoint_ids)
        def check_transaction(*args, **kwargs):
            self.assertEqual(connection.savepoint_ids, initial_savepoints)
            return original(*args, **kwargs)
        with patch.object(stat_feed.research, 'ranked_rows', side_effect=check_transaction):
            stat_feed.save_search(self.filters, actor=self.reader, name='Short writes')
            self.new_game()
            self.assertEqual(stat_feed.process_stat_alerts()['search_alerts'], 1)

    def test_initial_search_baseline_retries_an_import_committed_after_ranking(self):
        original = stat_feed.research.ranked_rows
        calls = []
        def late_import(*args, **kwargs):
            result = original(*args, **kwargs)
            if not calls:
                self.new_game()
            calls.append(True)
            return result
        with patch.object(stat_feed.research, 'ranked_rows', side_effect=late_import):
            search = stat_feed.save_search(self.filters, actor=self.reader, name='Consistent baseline')
        self.assertEqual(len(calls), 2)
        self.assertIn(self.player.pk, search.matched_player_ids)
        self.new_game(date=dt.date(2026, 3, 3))
        self.assertEqual(stat_feed.process_stat_alerts()['search_alerts'], 0)

    def test_continuously_changing_initial_source_has_a_bounded_visible_error(self):
        original = stat_feed.research.ranked_rows
        calls = []
        def changing_import(*args, **kwargs):
            result = original(*args, **kwargs)
            self.new_game(date=dt.date(2026, 3, 2 + len(calls)))
            calls.append(True)
            return result
        with patch.object(stat_feed.research, 'ranked_rows', side_effect=changing_import):
            response = self.client.post(self.url('save_stat_search'),
                {**self.filters, 'name': 'Changing source', 'alerts_enabled': 'on'})
        self.assertEqual(len(calls), 3)
        self.assertContains(response, 'Statistics changed while saving. Try again.', status_code=400)
        self.assertEqual(SavedStatSearch.objects.count(), 0)

    def test_existing_source_corrections_update_research_without_new_game_alerts(self):
        stat_feed.follow_player(self.player, actor=self.reader)
        stat_feed.save_search(self.filters, actor=self.reader, name='New games only')
        HittingGameLog.objects.filter(player=self.player).update(hits=4)
        self.assertEqual(stat_feed.process_stat_alerts(), {'player_alerts': 0, 'search_alerts': 0})

    def test_future_wrong_side_and_sample_opponent_stats_never_emit_alerts(self):
        stat_feed.follow_player(self.player, actor=self.reader)
        self.new_game(date=dt.date(2027, 1, 1))
        alien = RealTeam.objects.create(name='Unrelated', abbreviation='ALIEN')
        unrelated = RealGame.objects.create(home_team=alien, away_team=self.opponent, date=dt.date(2026, 3, 3))
        HittingGameLog.objects.create(player=self.player, game=unrelated, ab=4, hits=4)
        self.assertEqual(stat_feed.process_stat_alerts()['player_alerts'], 0)

    def test_source_threshold_entry_creates_one_private_alert_and_no_initial_spam(self):
        search = stat_feed.save_search(self.filters, actor=self.reader, name='Power hitters')
        self.assertEqual(search.matched_player_ids, [])
        self.assertEqual(stat_feed.process_stat_alerts()['search_alerts'], 0)
        self.new_game()
        result = stat_feed.process_stat_alerts()
        search.refresh_from_db()
        self.assertEqual(result['search_alerts'], 1)
        self.assertEqual(stat_feed.process_stat_alerts()['search_alerts'], 0)
        alert = StatFeedAlert.objects.get(kind='search_match')
        self.assertIn('Power hitters', alert.title)
        self.assertEqual(alert.owner, self.reader)
        self.assertIn('0.625', alert.body)

    def test_matching_existing_players_are_the_initial_baseline(self):
        self.new_game()
        search = stat_feed.save_search(self.filters, actor=self.reader, name='Already matched')
        self.assertIn(self.player.pk, search.matched_player_ids)
        self.assertEqual(stat_feed.process_stat_alerts()['search_alerts'], 0)

    def test_processor_respects_inactive_accounts_and_disabled_alerts(self):
        follow = stat_feed.follow_player(self.player, actor=self.reader)
        follow.alerts_enabled = False; follow.save()
        self.new_game()
        self.assertEqual(stat_feed.process_stat_alerts()['player_alerts'], 0)
        follow.alerts_enabled = True; follow.save()
        self.reader.is_active = False; self.reader.save()
        self.assertEqual(stat_feed.process_stat_alerts()['player_alerts'], 0)

    def test_mark_read_and_source_actions_require_owner_csrf_and_post(self):
        alert = StatFeedAlert.objects.create(owner=self.reader, kind='player_game', event_key='owned:1', title='Owned',
            target_path=self.url('statistics'))
        self.assertEqual(self.client.get(self.url('follow_stat_player', self.player.pk)).status_code, 405)
        self.assertEqual(self.client.get(self.url('read_stat_alerts')).status_code, 405)
        csrf = Client(enforce_csrf_checks=True); csrf.force_login(self.reader)
        self.assertEqual(csrf.post(self.url('follow_stat_player', self.player.pk), {'action': 'follow'}).status_code, 403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(self.url('read_stat_alerts'), {'alert_id': alert.pk}).status_code, 403)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(self.url('read_stat_alerts'), {'alert_id': alert.pk}).status_code, 302)
        alert.refresh_from_db(); self.assertIsNotNone(alert.read_at)
        response = self.client.post(self.url('follow_stat_player', self.player.pk), {'action': 'follow', 'next': 'https://attacker.example/'})
        self.assertEqual(response.url, self.url('stat_feed'))

    def test_fantasy_context_and_queue_commands_are_explicitly_league_scoped(self):
        mine = services.create_league(actor=self.reader, name='My selected league', season=2026,
            conference_ids=[self.conference.pk], team_name='My team')
        private = services.create_league(actor=self.other, name='Foreign league secret', season=2026,
            conference_ids=[self.conference.pk], team_name='Foreign team secret')
        stat_feed.follow_player(self.player, actor=self.reader)
        response = self.client.get(self.url('stat_feed'), {'season': 2026, 'league': mine.pk})
        self.assertContains(response, 'My selected league')
        self.assertNotContains(response, 'Foreign league secret')
        self.assertNotContains(response, 'Foreign team secret')
        self.assertEqual(self.client.get(self.url('stat_feed'), {'league': private.pk}).status_code, 400)
        action = self.url('stat_feed_player_action', mine.pk, self.player.pk, 'queue')
        self.assertEqual(self.client.post(action).status_code, 302)
        self.assertEqual(DraftQueueItem.objects.get().team.league_id, mine.pk)
        self.assertEqual(self.client.post(self.url('stat_feed_player_action', private.pk, self.player.pk, 'queue')).status_code, 404)

    def test_research_pages_expose_follow_and_save_controls(self):
        self.assertContains(self.client.get(self.url('player_analysis', self.player.pk)), self.url('follow_stat_player', self.player.pk))
        self.assertContains(self.client.get(self.url('statistics'), self.filters), self.url('save_stat_search'))

    def test_local_processor_command_has_bounded_options(self):
        call_command('process_stat_alerts', stdout=StringIO())
        for values in ({'limit': 0}, {'iterations': 0}, {'interval': float('nan')}, {'owner': -1}):
            with self.subTest(values=values), self.assertRaises(CommandError):
                call_command('process_stat_alerts', stdout=StringIO(), **values)
