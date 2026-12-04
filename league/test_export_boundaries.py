import datetime as dt
from io import StringIO
import json
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from league.models import Conference, ConferenceMembership, RealGame, RealTeam, ScheduledGame


class SourceExportBoundaryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.previous = Conference.objects.create(name='Previous', slug='previous')
        cls.current = Conference.objects.create(name='Current', slug='current')
        cls.sample = Conference.objects.create(name='Synthetic', slug='synthetic', is_sample=True)
        cls.moving = RealTeam.objects.create(name='Moving', abbreviation='MOVE', conference=cls.current)
        cls.opponent = RealTeam.objects.create(name='Opponent', abbreviation='OPP')
        cls.synthetic = RealTeam.objects.create(name='Sample school', abbreviation='SAMPLE', conference=cls.sample)
        cls.stale_sample = RealTeam.objects.create(name='Sample without current link', abbreviation='STALE')
        for season, conference in [(2025, cls.previous), (2026, cls.current)]:
            ConferenceMembership.objects.create(team=cls.moving, conference=conference, season=season)
        ConferenceMembership.objects.create(team=cls.synthetic, conference=cls.sample, season=2026)
        ConferenceMembership.objects.create(team=cls.stale_sample, conference=cls.sample, season=2026)
        cls.old_game = RealGame.objects.create(date=dt.date(2025, 4, 1), home_team=cls.moving, away_team=cls.opponent)
        # The selected member is away, and both sides are members, respectively.
        cls.new_game = RealGame.objects.create(date=dt.date(2026, 4, 1), home_team=cls.opponent, away_team=cls.moving)
        cls.doubleheader = RealGame.objects.create(date=cls.new_game.date, home_team=cls.opponent,
                                                  away_team=cls.moving, game_number=2)
        ConferenceMembership.objects.create(team=cls.opponent, conference=cls.current, season=2026)
        cls.sample_game = RealGame.objects.create(date=cls.new_game.date, home_team=cls.synthetic, away_team=cls.moving)
        cls.stale_sample_game = RealGame.objects.create(date=cls.new_game.date, home_team=cls.moving, away_team=cls.stale_sample)
        cls.unscoped_game = RealGame.objects.create(date=dt.date(2024, 4, 1), home_team=cls.moving, away_team=cls.opponent)
        for conference in [cls.previous, cls.current, cls.sample, None]:
            ScheduledGame.objects.create(date=cls.new_game.date, conference=conference,
                                         home_team_name='Home', away_team_name='Away',
                                         source_event_id=f'{conference.slug if conference else "external"}:1')

    def export(self, command, **options):
        output = StringIO()
        call_command(command, stdout=output, **options)
        return json.loads(output.getvalue())

    def stats(self, **options):
        return self.export('export_stats', start_date='2024-01-01', end_date='2026-12-31', **options)['games']

    def test_stats_use_membership_for_each_game_year_across_realignment(self):
        previous = self.stats(conference='previous')
        self.assertEqual([(game['date'], game['game_number']) for game in previous], [('2025-04-01', 1)])
        current = self.stats(conference='current')
        self.assertEqual([(game['date'], game['game_number']) for game in current],
                         [('2026-04-01', 1), ('2026-04-01', 2)])

    def test_current_team_conference_does_not_supply_missing_season_membership(self):
        self.assertNotIn(self.unscoped_game.date.isoformat(), [game['date'] for game in self.stats(conference='current')])

    def test_membership_sport_must_match_requested_sport(self):
        ConferenceMembership.objects.filter(team=self.moving, season=2025).update(sport='softball')
        self.assertEqual(self.stats(conference='previous'), [])

    def test_all_and_default_stats_exclude_sample_teams_and_keep_unscoped_real_games(self):
        for scope in [{}, {'conference': 'all'}]:
            with self.subTest(scope=scope):
                games = self.stats(**scope)
                self.assertEqual(len(games), 4)
                self.assertTrue(any(game['date'] == '2024-04-01' for game in games))
                self.assertTrue(all('SAMPLE' not in (game['home_team'], game['away_team']) for game in games))
                self.assertTrue(all('STALE' not in (game['home_team'], game['away_team']) for game in games))
        self.assertEqual(self.stats(conference='synthetic'), [])

    def test_selected_real_conference_cannot_include_game_against_sample_team(self):
        games = self.stats(conference='current')
        self.assertEqual(len(games), 2)
        self.assertTrue(all({game['home_team'], game['away_team']} == {'MOVE', 'OPP'} for game in games))

    def test_schedule_all_and_default_exclude_only_marked_sample_sources(self):
        for scope in [{}, {'conference': 'all'}]:
            with self.subTest(scope=scope):
                games = self.export('export_schedule', **scope)['schedule']
                self.assertEqual({game['conference'] for game in games}, {'previous', 'current', None})
        self.assertEqual(self.export('export_schedule', conference='synthetic')['schedule'], [])
        selected = self.export('export_schedule', conference='current')['schedule']
        self.assertEqual([game['source_event_id'] for game in selected], ['current:1'])

    def test_send_uses_the_same_filtered_stats_payload(self):
        with patch('league.management.commands.export_stats.post_payload', return_value={'status': 'ok'}) as send:
            self.export('export_stats', start_date='2024-01-01', end_date='2026-12-31', conference='previous',
                        send=True, url='https://example.edu', secret='test-only')
        payload = send.call_args.args[2]
        self.assertEqual([game['date'] for game in payload['games']], ['2025-04-01'])

    def test_send_uses_the_same_filtered_schedule_payload(self):
        with patch('league.management.commands.export_schedule.post_payload', return_value={'status': 'ok'}) as send:
            self.export('export_schedule', conference='all', send=True, url='https://example.edu', secret='test-only')
        payload = send.call_args.args[2]
        self.assertEqual({game['conference'] for game in payload['schedule']}, {'previous', 'current', None})
