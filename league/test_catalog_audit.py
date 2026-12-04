"""Independent malformed records and read-only boundaries for catalog audits."""
import datetime
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from .catalog_audit import audit_catalog
from .models import Conference, ConferenceMembership, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam


class CatalogAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.conference = Conference.objects.create(name='Audit Conference', slug='audit')
        cls.home = RealTeam.objects.create(name='Home', abbreviation='HOME', conference=cls.conference)
        # A legitimate external opponent has no roster or membership.
        cls.away = RealTeam.objects.create(name='External Opponent', abbreviation='EXT')
        cls.other = RealTeam.objects.create(name='Other Program', abbreviation='OTHER')
        cls.softball = RealTeam.objects.create(name='Softball Program', abbreviation='SOFT', sport='softball')
        ConferenceMembership.objects.create(conference=cls.conference, team=cls.home, season=2026, sport='baseball')
        cls.player = Player.objects.create(first_name='Historical', last_name='Player', real_team=cls.home, season=2026, position='IF')
        cls.game = RealGame.objects.create(date=datetime.date(2026, 3, 1), home_team=cls.home, away_team=cls.away,
                                          winner=cls.home, source_url='https://scores.example.edu/box?id=1&view=all')
        cls.hitting = HittingGameLog.objects.create(player=cls.player, game=cls.game, ab=4, hits=2, doubles=1, runs=1)
        cls.pitching = PitchingGameLog.objects.create(player=cls.player, game=cls.game, outs=20, runs=3, er=1, win=True)

    def audit(self, **kwargs):
        return audit_catalog(season=2026, sport='baseball', **kwargs)

    def codes(self):
        return {item['code'] for item in self.audit()['errors']}

    def test_external_opponents_and_preserved_roster_omissions_are_valid(self):
        # No biography/source ID and no current source roster are required.
        report = self.audit(conferences=['audit'])
        self.assertEqual(report['errors'], [])
        self.assertEqual(report['counts'], {'memberships': 1, 'players': 1, 'games': 1, 'hitting_logs': 1, 'pitching_logs': 1})

    def test_impossible_hitting_and_pitching_lines_are_reported(self):
        for update in ({'hits': 5}, {'doubles': 3}):
            with self.subTest(update=update):
                HittingGameLog.objects.filter(pk=self.hitting.pk).update(**update)
                self.assertIn('invalid_statistics', self.codes())
                HittingGameLog.objects.filter(pk=self.hitting.pk).update(hits=2, doubles=1)
        PitchingGameLog.objects.filter(pk=self.pitching.pk).update(er=4, loss=True)
        errors = self.audit()['errors']
        self.assertTrue(any(row['code'] == 'invalid_statistics' and row['model'] == 'PitchingGameLog' for row in errors))

    def test_wrong_year_sport_and_nonparticipant_logs_are_reported(self):
        old_player = Player.objects.create(first_name='Wrong', last_name='Year', real_team=self.home, season=2025, position='P')
        unrelated = Player.objects.create(first_name='Not', last_name='Playing', real_team=self.other, season=2026, position='C')
        wrong_sport = Player.objects.create(first_name='Wrong', last_name='Sport', real_team=self.softball, season=2026, position='IF')
        for player in (old_player, unrelated, wrong_sport):
            HittingGameLog.objects.create(player=player, game=self.game)
        self.assertTrue({'log_season', 'log_sport', 'log_participant'} <= self.codes())

    def test_selected_player_attached_to_out_of_season_game_is_reported(self):
        RealGame.objects.filter(pk=self.game.pk).update(date=datetime.date(2025, 3, 1))
        self.assertIn('log_season', self.codes())

    def test_invalid_winner_and_mixed_sport_game_are_reported(self):
        RealGame.objects.filter(pk=self.game.pk).update(winner=self.other, away_team=self.softball)
        self.assertTrue({'game_winner', 'game_sport'} <= self.codes())

    def test_tracking_urls_and_reversed_fixture_duplicates_are_reported(self):
        RealGame.objects.create(date=self.game.date, home_team=self.away, away_team=self.home,
            source_url='https://SCORES.example.edu/box?view=all&id=1&utm_source=feed#box')
        self.assertTrue({'duplicate_source_url', 'duplicate_fixture'} <= self.codes())
        report = self.audit()
        RealGame.objects.exclude(pk=self.game.pk).update(game_number=2, source_url='https://scores.example.edu/box?id=2')
        self.assertEqual(self.audit()['errors'], [])
        self.assertEqual(report['counts']['games'], 2)

    def test_membership_sport_mismatch_is_reported_without_roster_inference(self):
        ConferenceMembership.objects.filter(team=self.home).update(sport='softball')
        self.assertIn('membership_sport', self.codes())

    def test_source_url_uses_model_validation_without_dns(self):
        RealGame.objects.filter(pk=self.game.pk).update(source_url='https://scores.example.edu:invalid/box')
        with patch('socket.getaddrinfo', side_effect=AssertionError('Audit used DNS')):
            self.assertIn('game_source_url', self.codes())

    def test_orphan_membership_is_reported(self):
        # Simulate a preexisting broken foreign key without retaining corruption
        # for Django's constraint check at the end of this test.
        with connection.constraint_checks_disabled():
            with connection.cursor() as cursor:
                cursor.execute('UPDATE league_conferencemembership SET team_id = %s WHERE team_id = %s', [999999, self.home.pk])
            try:
                self.assertIn('orphan_membership', self.codes())
            finally:
                with connection.cursor() as cursor:
                    cursor.execute('UPDATE league_conferencemembership SET team_id = %s WHERE team_id = %s', [self.home.pk, 999999])

    def test_conference_and_sport_filters_exclude_unrelated_corruption_and_samples(self):
        sample = Conference.objects.create(name='Sample', slug='sample', is_sample=True)
        team = RealTeam.objects.create(name='Sample Team', abbreviation='DEMO', conference=sample)
        ConferenceMembership.objects.create(team=team, conference=sample, sport='softball', season=2026)
        other_conf = Conference.objects.create(name='Other Conference', slug='other')
        ConferenceMembership.objects.create(team=self.other, conference=other_conf, sport='softball', season=2026)
        self.assertEqual(self.audit(conferences=['audit'])['errors'], [])
        self.assertIn('membership_sport', self.codes())

    def test_read_only_offline_fixed_query_count_and_json_failure_report(self):
        HittingGameLog.objects.filter(pk=self.hitting.pk).update(doubles=3)
        before = list(HittingGameLog.objects.values())
        with patch('socket.getaddrinfo', side_effect=AssertionError('Audit used DNS')), \
                patch('league.sources.fetch_source', side_effect=AssertionError('Audit fetched source')), \
                CaptureQueriesContext(connection) as queries:
            report = self.audit()
        self.assertEqual(len(queries), 7)
        self.assertTrue(all(query['sql'].lstrip().upper().startswith('SELECT') for query in queries))
        self.assertEqual(before, list(HittingGameLog.objects.values()))
        # Additional records must not introduce per-row database validation.
        for number in range(2, 12):
            game = RealGame.objects.create(date=self.game.date, home_team=self.home, away_team=self.away, game_number=number)
            HittingGameLog.objects.create(player=self.player, game=game)
        with CaptureQueriesContext(connection) as larger_queries:
            report = self.audit()
        self.assertEqual(len(larger_queries), len(queries))
        with TemporaryDirectory() as directory:
            output = io.StringIO()
            filename = Path(directory) / 'audit.json'
            with self.assertRaises(CommandError):
                call_command('audit_catalog', season=2026, sport='baseball', report=str(filename), stdout=output)
            self.assertEqual(json.loads(output.getvalue()), report)
            self.assertEqual(json.loads(filename.read_text(encoding='utf-8')), report)

    def test_unknown_conference_and_invalid_season_fail(self):
        for kwargs in ({'season': 0, 'sport': 'baseball'}, {'season': 2026, 'sport': 'baseball', 'conference': ['missing']}):
            with self.subTest(kwargs=kwargs), self.assertRaises(CommandError):
                call_command('audit_catalog', stdout=io.StringIO(), **kwargs)
