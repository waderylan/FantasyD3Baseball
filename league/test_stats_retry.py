"""Failed-event retries preserve complete calendar snapshot boundaries."""
import datetime as dt
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from league.models import Conference, ScheduledGame


class StatisticsRetryTests(TestCase):
    def setUp(self):
        self.conference = Conference.objects.create(name='Retry', slug='retry')
        self.day = dt.date(2026, 3, 1)
        self.games = [{'date': self.day, 'source_event_id': f'retry:baseball:{number}', 'sport': 'baseball',
            'away_team_name': f'Away {number}', 'home_team_name': f'Home {number}', 'game_number': 1,
            'game_time': '12:00 PM', 'away_score': 1, 'home_score': 0, 'status': 'FINAL',
            'box_score_url': f'https://example.edu/box/{number}'} for number in (1, 2)]
        self.previous = {'season': 2026, 'sport': 'baseball', 'games': [
            {'conference': 'retry', 'date': self.day.isoformat(), 'event': game['source_event_id'],
             'url': game['box_score_url'], 'status': 'ok' if index == 0 else 'error', 'error': 'Old source error.'}
            for index, game in enumerate(self.games)]}

    def run_retry(self, directory, previous=None, games=None):
        before, after = Path(directory) / 'before.json', Path(directory) / 'after.json'
        before.write_text(json.dumps(previous or self.previous))
        with patch('league.management.commands.scrape_stats.discover_games', return_value=self.games if games is None else games), \
             patch('league.management.commands.scrape_stats.read_game', return_value={}) as reader, \
             patch('league.management.commands.scrape_stats.prepare_game_logs', return_value={'hitting': [], 'pitching': [], 'omitted_teams': []}), \
             patch('league.management.commands.scrape_stats.store_game', return_value={'skipped': 0, 'lines': 0}):
            call_command('scrape_stats', conference=['retry'], season=2026, sport='baseball', start_date='2026-01-01',
                end_date='2026-12-31', retry_report=str(before), report=str(after), stdout=io.StringIO(), stderr=io.StringIO())
        return json.loads(after.read_text()), reader

    def test_retry_reads_only_failed_boxes_but_upserts_complete_calendar_snapshot(self):
        with TemporaryDirectory() as directory:
            result, reader = self.run_retry(directory)
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(reader.call_args.args[0]['source_event_id'], 'retry:baseball:2')
        self.assertEqual(len(result['games']), 1)
        self.assertEqual(result['retry']['selected_events'], ['retry:baseball:2'])
        self.assertEqual(len(result['retry']['report_sha256']), 64)
        self.assertEqual(ScheduledGame.objects.count(), 2)
        self.assertFalse(ScheduledGame.objects.filter(status='REMOVED').exists())

    def test_retry_rejects_foreign_season_sport_namespace_and_scope_before_writes(self):
        for changed in ({'season': 2027}, {'sport': 'softball'}, {'games': [{**self.previous['games'][1], 'event': 'other:baseball:2'}]},
                        {'games': [{**self.previous['games'][1], 'conference': 'other'}]}):
            with self.subTest(changed=changed), TemporaryDirectory() as directory, self.assertRaises(CommandError):
                self.run_retry(directory, previous={**self.previous, **changed})
        self.assertFalse(ScheduledGame.objects.exists())

    def test_missing_previously_failed_event_is_reported_instead_of_silently_skipped(self):
        with TemporaryDirectory() as directory:
            with self.assertRaises(CommandError):
                self.run_retry(directory, games=self.games[:1])
            report = json.loads((Path(directory) / 'after.json').read_text())
        self.assertEqual(report['failures'], 1)
        self.assertEqual(report['games'][0]['phase'], 'retry_selection')
