"""Full source audits preserve failures and resume without catalog writes."""
import datetime as dt
import hashlib
import io
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from league.management.commands.audit_game_sources import Ledger, can_resume, encode, summarize
from league.management.commands.restore_source_cache import restore_cache
from league.ingestion import discover_games
from league.models import Conference, ConferenceMembership, HittingGameLog, Player, RealGame, RealTeam
from league.sources import SourceError, read_capture


class FullSourceAuditTests(TestCase):
    def test_presto_feeds_capture_actual_season_url_without_sidearm_api(self):
        root = Path(__file__).parent / 'source_fixtures' / 'sunyac2026'
        manifest = json.loads((root / 'manifest.json').read_text())
        conference = Conference.objects.create(name='SUNYAC', slug='sunyac', adapter='presto')
        for templated in (True, False):
            conference.calendar_url = 'https://sunyacsports.com/sports/bsb/{academic_season}/schedule'
            conference.softball_calendar_url = 'https://sunyacsports.com/sports/sball/{academic_season}/schedule'
            if not templated:
                conference.calendar_url = conference.calendar_url.format(academic_season='2025-26')
                conference.softball_calendar_url = conference.softball_calendar_url.format(academic_season='2025-26')
            conference.save()
            for sport in ('baseball', 'softball'):
                with self.subTest(sport=sport, templated=templated), tempfile.TemporaryDirectory() as directory:
                    restore_cache(root / 'manifest.json', directory)
                    report = Path(directory) / 'audit.json'

                    def first_final(*args, **kwargs):
                        return [next(game for game in discover_games(*args, **kwargs) if game['status'] == 'FINAL')]

                    with patch.dict('os.environ', FANTASY_SOURCE_OFFLINE='1'), \
                            patch('league.management.commands.audit_game_sources.discover_games', side_effect=first_final), \
                            patch('league.management.commands.audit_game_sources.calendar_api_url') as sidearm_api, \
                            patch('league.management.commands.audit_game_sources.prepare_source_game', side_effect=SourceError('Box review pending')):
                        with self.assertRaises(CommandError):
                            call_command('audit_game_sources', season=2026, sport=sport, conference=['sunyac'],
                                capture_dir=directory, report=str(report), stdout=io.StringIO(), stderr=io.StringIO())
                    result = json.loads(report.read_text())
                    self.assertEqual((result['feed_failures'], result['attempted'], result['rejected']), (0, 1, 1))
                    feed = result['discovery'][0]
                    expected = manifest['evidence'][sport + '_calendar']
                    _, metadata = read_capture(root / expected['capture'])
                    self.assertEqual(feed['calendar_capture']['requested_url'], expected['url'])
                    self.assertEqual(feed['calendar_capture']['sha256'], metadata['sha256'])
                    self.assertNotIn('api_capture', feed)
                    self.assertTrue(result['all_discovered_finals_attempted'])
                    sidearm_api.assert_not_called()
        self.assertFalse(RealGame.objects.exists())
        self.assertFalse(HittingGameLog.objects.exists())

    def test_changed_source_or_calendar_context_cannot_reuse_a_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / 'events.jsonl', 'code')
            game = {'box_score_url': 'https://example.edu/box/1', 'home_score': 3}
            capture = {'sha256': 'verified-body', 'url': game['box_score_url']}
            ledger.append({'key': 'game', 'status': 'ok', 'capture': capture,
                           'context_hash': hashlib.sha256(encode(game).encode()).hexdigest()})
            with patch('league.management.commands.audit_game_sources.source_capture', return_value=capture):
                self.assertTrue(can_resume(ledger, 'game', game, directory))
                self.assertFalse(can_resume(ledger, 'game', {**game, 'home_score': 4}, directory))
            with patch('league.management.commands.audit_game_sources.source_capture', return_value={**capture, 'sha256': 'corrected-body'}):
                self.assertFalse(can_resume(ledger, 'game', game, directory))

    def test_reused_ledger_excludes_other_scopes_and_retired_calendar_events(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / 'events.jsonl', 'code')
            for slug in ('liberty', 'nescac'):
                ledger.append({'kind': 'feed', 'key': slug, 'conference': slug, 'sport': 'baseball',
                               'status': 'ok', 'finished': 1, 'final_event_ids': [slug + ':1']})
                ledger.append({'kind': 'game', 'key': slug + ':1', 'conference': slug, 'sport': 'baseball',
                               'event': slug + ':1', 'status': 'ok', 'identity_validated': True})
            scope = {'season': 2026, 'sports': ['baseball'], 'conferences': ['liberty']}
            report = summarize(ledger, **scope)
            self.assertEqual(report['attempted'], 1)
            self.assertEqual([row['conference'] for row in report['outcomes']], ['liberty'])
            ledger.append({'kind': 'feed', 'key': 'liberty', 'conference': 'liberty', 'sport': 'baseball',
                           'status': 'ok', 'finished': 0, 'final_event_ids': []})
            self.assertEqual(summarize(ledger, **scope)['attempted'], 0)
            ledger.append({'kind': 'feed', 'key': 'liberty', 'conference': 'liberty', 'sport': 'baseball',
                           'status': 'error', 'error': 'Unavailable calendar'})
            self.assertFalse(summarize(ledger, **scope)['all_discovered_finals_attempted'])

    def test_actual_box_failure_is_checkpointed_resumed_and_retried_without_catalog_writes(self):
        root = Path(__file__).parent / 'source_fixtures' / 'legacy_statistics2026'
        manifest = json.loads((root / 'manifest.json').read_text())
        case = manifest['cases'][0]
        raw, metadata = read_capture(root / case['capture'])
        game = {**case['game'], 'date': dt.date.fromisoformat(case['game']['date'])}
        conference = Conference.objects.create(name='Liberty', slug='liberty')
        team = RealTeam.objects.create(name='Vassar College', abbreviation='VAS')
        ConferenceMembership.objects.create(conference=conference, team=team, season=2026, sport='baseball')
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / 'audit.json'
            options = {'conference': ['liberty'], 'season': 2026, 'sport': 'baseball', 'capture_dir': directory,
                       'report': str(report), 'no_recovery': True, 'stdout': io.StringIO(), 'stderr': io.StringIO()}
            with patch('league.management.commands.audit_game_sources.discover_games', return_value=[game]), \
                    patch('league.management.commands.scrape_stats.fetch_source', return_value=raw) as fetch:
                with self.assertRaises(CommandError):
                    call_command('audit_game_sources', **options)
                self.assertEqual(fetch.call_count, 1)
                result = json.loads(report.read_text())
                self.assertEqual((result['attempted'], result['parsed'], result['identity_validated'], result['rejected']), (1, 1, 0, 1))
                self.assertEqual(result['outcomes'][0]['phase'], 'roster_identity')
                self.assertIn('Unmatched players', result['outcomes'][0]['error'])
                with self.assertRaises(CommandError):
                    call_command('audit_game_sources', **options)
                self.assertEqual(fetch.call_count, 1)
                with self.assertRaises(CommandError):
                    call_command('audit_game_sources', retry_errors=True, **options)
                self.assertEqual(fetch.call_count, 2)
                Player.objects.create(real_team=team, first_name='Verified', last_name='New player', position='P', season=2026)
                with self.assertRaises(CommandError):
                    call_command('audit_game_sources', **options)
                self.assertEqual(fetch.call_count, 3)
            self.assertFalse(RealGame.objects.exists())
            self.assertFalse(HittingGameLog.objects.exists())
            self.assertEqual(RealTeam.objects.count(), 1)

    def test_interrupted_last_append_is_repaired_before_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.jsonl'
            path.write_text('{"key":"complete","fingerprint":"code","status":"ok"}\n{"key":', encoding='utf-8')
            ledger = Ledger(path, 'code')
            self.assertTrue(ledger.completed('complete'))
            ledger.append({'key': 'next', 'status': 'ok'})
            self.assertEqual(len([json.loads(line) for line in path.read_text().splitlines()]), 2)

