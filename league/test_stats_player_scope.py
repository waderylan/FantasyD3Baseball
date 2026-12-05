"""Selected feeds share a season-aware player pool without adopting opponents."""
import datetime as dt
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from league.models import Conference, ConferenceMembership, HittingGameLog, PitchingGameLog, Player, RealTeam


class StatisticsPlayerScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.first = Conference.objects.create(name='First conference', slug='scope-first',
            calendar_url='https://first.example/calendar')
        cls.second = Conference.objects.create(name='Second conference', slug='scope-second',
            calendar_url='https://second.example/calendar')
        cls.sample = Conference.objects.create(name='Sample conference', slug='scope-sample', is_sample=True,
            calendar_url='https://sample.example/calendar')
        cls.home = cls.program('Home college', 'HOME', cls.first)
        cls.away = cls.program('Away college', 'AWAY', cls.second)
        cls.old = cls.program('Prior college', 'OLD', cls.second, season=2025)
        cls.demo = cls.program('Sample college', 'SAMPLE', cls.sample)
        cls.foreign = cls.program('Softball college', 'SOFT', cls.second, sport='softball')
        cls.unverified = cls.program('Unverified college', 'NONE', None)

    @classmethod
    def program(cls, name, abbreviation, conference, *, season=2026, sport='baseball'):
        team = RealTeam.objects.create(name=name, abbreviation=abbreviation, conference=conference, sport=sport)
        if conference:
            ConferenceMembership.objects.create(team=team, conference=conference, season=season, sport=sport)
        Player.objects.create(real_team=team, season=2026, first_name='Player', last_name=abbreviation, position='IF')
        return team

    def run_import(self, *, conferences=None, opponent=None, include=False):
        opponent = opponent or self.away
        day = dt.date(2026, 3, 1)
        game = {'date': day, 'source_event_id': f'scope-first:baseball:{opponent.pk}', 'sport': 'baseball',
            'away_team_name': opponent.name, 'home_team_name': self.home.name, 'game_number': 1,
            'game_time': '12:00 PM', 'away_score': 1, 'home_score': 0, 'status': 'FINAL',
            'box_score_url': f'https://first.example/box/{opponent.pk}'}
        parsed = {kind: {team.name: [{'first_name': 'Player', 'last_name': team.abbreviation,
                    **({'ab': 4, 'hits': 1} if kind == 'hitting' else {'outs': 3, 'so': 1})}]
                for team in (self.home, opponent)} for kind in ('hitting', 'pitching')}
        def discover(conference, **kwargs):
            return [game] if conference.pk == self.first.pk else []
        with TemporaryDirectory() as directory:
            report = Path(directory) / 'stats.json'
            with patch('league.management.commands.scrape_stats.discover_games', side_effect=discover), \
                    patch('league.management.commands.scrape_stats.read_game', return_value=parsed):
                call_command('scrape_stats', conference=conferences or [self.first.slug], season=2026,
                    sport='baseball', start_date='2026-01-01', end_date='2026-12-31',
                    include_known_opponents=include, report=str(report), stdout=io.StringIO(), stderr=io.StringIO())
            return json.loads(report.read_text())

    def test_all_selected_conferences_import_both_sides_from_one_available_feed(self):
        for selected in (['all'], [self.first.slug, self.second.slug]):
            with self.subTest(selected=selected):
                result = self.run_import(conferences=selected)
                self.assertEqual(result['games'][0]['omitted_teams'], [])
                self.assertEqual(result['player_scope']['team_ids'], [self.home.pk, self.away.pk])
                for model in (HittingGameLog, PitchingGameLog):
                    self.assertEqual(set(model.objects.values_list('player__real_team_id', flat=True)),
                        {self.home.pk, self.away.pk})

    def test_single_conference_default_still_reports_the_other_side_as_omitted(self):
        result = self.run_import()
        self.assertEqual(result['games'][0]['omitted_teams'], [self.away.name])
        self.assertEqual(result['player_scope'], {'include_known_opponents': False, 'team_ids': [self.home.pk]})
        self.assertEqual(set(HittingGameLog.objects.values_list('player__real_team_id', flat=True)), {self.home.pk})
        self.assertEqual(set(PitchingGameLog.objects.values_list('player__real_team_id', flat=True)), {self.home.pk})

    def test_explicit_known_opponents_imports_verified_other_conference_players(self):
        result = self.run_import(include=True)
        self.assertEqual(result['games'][0]['omitted_teams'], [])
        self.assertTrue(result['player_scope']['include_known_opponents'])
        self.assertEqual(result['player_scope']['team_ids'], [self.home.pk, self.away.pk])
        self.assertEqual(HittingGameLog.objects.count(), 2)
        self.assertEqual(PitchingGameLog.objects.count(), 2)

    def test_known_opponents_excludes_other_season_sport_samples_and_unverified_programs(self):
        for opponent in (self.old, self.foreign, self.demo, self.unverified):
            with self.subTest(opponent=opponent.name):
                result = self.run_import(opponent=opponent, include=True)
                self.assertEqual(result['games'][0]['omitted_teams'], [opponent.name])
                self.assertEqual(result['player_scope']['team_ids'], [self.home.pk, self.away.pk])
                self.assertFalse(HittingGameLog.objects.filter(player__real_team=opponent).exists())
                self.assertFalse(PitchingGameLog.objects.filter(player__real_team=opponent).exists())

    def test_explicit_sample_feed_is_rejected_before_discovery(self):
        with patch('league.management.commands.scrape_stats.discover_games') as discover:
            with self.assertRaisesMessage(CommandError, 'Sample conferences cannot import official statistics.'):
                call_command('scrape_stats', conference=[self.sample.slug], season=2026, stdout=io.StringIO())
        discover.assert_not_called()
