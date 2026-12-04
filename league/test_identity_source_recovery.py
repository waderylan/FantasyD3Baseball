"""An official school box can resolve identities without guessed nicknames."""
import copy
import datetime as dt
import hashlib
import io
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.test import TestCase
from django.core.management import call_command

from .game_processing import prepare_source_game
from .ingestion import TeamIdentityConflict, prepare_game_logs
from .management.commands.scrape_stats import read_game
from .models import Conference, ConferenceMembership, HittingGameLog, Player, RealGame, RealTeam
from .published_totals import compare_published_totals
from .source_recovery import iter_boxscore_recoveries
from .sources import SourceError, canonical_url


ROOT = Path(__file__).parent / 'source_fixtures' / 'identity_recovery2026'


class IdentitySourceRecoveryTests(TestCase):
    def setUp(self):
        self.fixture = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
        self.team = RealTeam.objects.create(**self.fixture['team'])
        self.conference = Conference.objects.create(name='Little East', slug='littleeast')
        ConferenceMembership.objects.create(conference=self.conference, team=self.team, sport='softball', season=2026)
        Player.objects.bulk_create([Player(real_team=self.team, **row) for row in self.fixture['players']])
        self.game = copy.deepcopy(self.fixture['game'])
        self.game['date'] = dt.date.fromisoformat(self.game['date'])
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.cache = Path(self.directory.name)
        for url, capture in self.fixture['captures'].items():
            metadata = json.loads((ROOT / capture['metadata']).read_text(encoding='utf-8'))
            shutil.copyfile(ROOT / metadata['file'], self.cache / metadata['file'])
            shutil.copyfile(ROOT / capture['metadata'], self.cache / capture['metadata'])
            pointer = self.cache / ('url-' + hashlib.sha256(canonical_url(url).encode()).hexdigest() + '.index.json')
            pointer.write_text(json.dumps({'metadata': capture['metadata'], 'requested_url': canonical_url(url),
                'final_url': canonical_url(metadata['url'])}), encoding='utf-8')
        self.options = {'sport': 'softball', 'capture_dir': str(self.cache), 'refresh': False}

    def prepare(self, *, game=None, options=None, **overrides):
        return prepare_source_game(game or self.game, {**self.options, **(options or {})},
            **{'imported_teams': {self.team.pk}, 'reader': read_game, 'preparer': prepare_game_logs,
               'recoveries': iter_boxscore_recoveries, 'published_validator': compare_published_totals, **overrides})

    def test_actual_primary_nickname_fails_then_exact_school_fullname_passes(self):
        with patch.dict('os.environ', {'FANTASY_SOURCE_OFFLINE': '1'}), \
                patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected network request')):
            parsed = read_game(self.game, self.options)
            with self.assertRaisesMessage(SourceError, 'Sam Durrenberger'):
                prepare_game_logs(parsed, game_date=self.game['date'], sport='softball', imported_teams={self.team.pk},
                    team_sources={self.game[side + '_team_name']: self.game[side + '_source'] for side in ('home', 'away')})
            trace = {}
            selected, _, prepared = self.prepare(trace=trace)
        self.assertEqual(selected['box_score_url'], self.fixture['alternate_url'])
        self.assertEqual(trace['original_phase'], 'roster_identity')
        self.assertIn('Sam Durrenberger', trace['original_error'])
        self.assertTrue(trace['independent_totals_validated'])
        self.assertEqual(sum(len(prepared[kind]) for kind in ('hitting', 'pitching')), 12)
        target = next(player for player, stats in prepared['hitting'] if player.last_name == 'Durrenberger')
        self.assertEqual((target.first_name, target.source_id), ('Samantha', '18321'))
        self.assertFalse(RealGame.objects.exists())
        self.assertFalse(HittingGameLog.objects.exists())
        self.assertEqual(Player.objects.count(), len(self.fixture['players']))

    def test_scraper_and_read_only_auditor_share_the_same_actual_identity_fallback(self):
        for command in ('audit_game_sources', 'scrape_stats'):
            report = self.cache / (command + '.json')
            options = {'season': 2026, 'sport': 'softball', 'conference': ['littleeast'],
                'capture_dir': str(self.cache), 'report': str(report), 'stdout': io.StringIO(), 'stderr': io.StringIO()}
            if command == 'scrape_stats':
                options.update(start_date=self.game['date'].isoformat(), end_date=self.game['date'].isoformat(), dry_run=True)
            with patch.dict('os.environ', {'FANTASY_SOURCE_OFFLINE': '1'}), \
                    patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected network request')), \
                    patch('league.management.commands.' + command + '.discover_games', return_value=[self.game]):
                call_command(command, **options)
            data = json.loads(report.read_text(encoding='utf-8'))
            item = data['outcomes'][0] if command == 'audit_game_sources' else data['games'][0]
            self.assertEqual(item['status'], 'ok')
            self.assertEqual(item['recovered_url'], self.fixture['alternate_url'])
            self.assertIn('Sam Durrenberger', item['original_error'])
            if command == 'audit_game_sources':
                self.assertEqual(data['identity_validated'], 1)
                self.assertEqual(len(item['recovery_captures']), 1)
            else:
                self.assertEqual(item['phase'], 'persistence')
        self.assertFalse(RealGame.objects.exists())
        self.assertFalse(HittingGameLog.objects.exists())

    def test_no_recovery_preserves_primary_identity_failure(self):
        recoveries = Mock()
        with self.assertRaisesMessage(SourceError, 'Sam Durrenberger'):
            self.prepare(options={'no_recovery': True}, recoveries=recoveries)
        recoveries.assert_not_called()

    def test_recovery_keeps_date_score_and_doubleheader_guards(self):
        for changes in ({'date': self.game['date'] + dt.timedelta(days=1)},
                        {'home_score': self.game['home_score'] + 1}, {'game_number': 2},
                        {'away_team_name': 'Another University', 'away_source': {'aliases': []}}):
            with self.subTest(changes=changes), patch.dict('os.environ', {'FANTASY_SOURCE_OFFLINE': '1'}):
                with self.assertRaises(SourceError):
                    self.prepare(game={**self.game, **changes})
        self.assertFalse(RealGame.objects.exists())

    def test_foreign_same_season_redirect_cannot_supply_an_alternate(self):
        url = self.fixture['alternate_url']
        capture = self.fixture['captures'][url]
        metadata = json.loads((self.cache / capture['metadata']).read_text(encoding='utf-8'))
        metadata['url'] = 'https://foreign.example.edu/sports/softball/stats/2026/boxscore/15218'
        (self.cache / capture['metadata']).write_text(json.dumps(metadata), encoding='utf-8')
        pointer = self.cache / ('url-' + hashlib.sha256(canonical_url(url).encode()).hexdigest() + '.index.json')
        value = json.loads(pointer.read_text(encoding='utf-8'))
        value['final_url'] = metadata['url']
        pointer.write_text(json.dumps(value), encoding='utf-8')
        with patch.dict('os.environ', {'FANTASY_SOURCE_OFFLINE': '1'}):
            with self.assertRaisesMessage(SourceError, 'outside verified institution hosts'):
                self.prepare()
        self.assertFalse(RealGame.objects.exists())

    def test_attempts_stop_after_two_school_alternates_without_recursing(self):
        reader = Mock(return_value={})
        preparer = Mock(side_effect=SourceError('Unknown source athlete'))
        recoveries = Mock(return_value=[{
            'box_score_url': f'https://athletics.plymouth.edu/box/{number}',
            'provenance': [{'schedule_url': self.fixture['schedule_url']}],
            'expected_hosts': ['athletics.plymouth.edu'],
        } for number in range(5)])
        trace = {}
        with self.assertRaisesMessage(SourceError, 'Unknown source athlete'):
            self.prepare(reader=reader, preparer=preparer, recoveries=recoveries,
                published_validator=None, trace=trace)
        self.assertEqual(reader.call_count, 3)
        self.assertEqual(len(trace['recovery_attempts']), 2)
        recoveries.assert_called_once()
        self.assertEqual(recoveries.call_args.kwargs['maximum'], 2)

    def test_known_school_identity_conflict_never_tries_an_alternate(self):
        recoveries = Mock()
        with self.assertRaises(TeamIdentityConflict):
            self.prepare(reader=Mock(side_effect=TeamIdentityConflict('Conflicting school host')), recoveries=recoveries)
        recoveries.assert_not_called()

    def test_second_verified_alternate_can_follow_a_failed_first(self):
        candidate = next(iter_boxscore_recoveries(self.game, capture_dir=str(self.cache)))
        bad = {**candidate, 'box_score_url': 'https://athletics.plymouth.edu/unsupported-box'}

        def reader(context, options, **kwargs):
            if context['box_score_url'] == bad['box_score_url']:
                raise SourceError('Unsupported source layout')
            return read_game(context, options, **kwargs)

        trace = {}
        selected, _, _ = self.prepare(reader=reader, recoveries=Mock(return_value=[bad, candidate]), trace=trace)
        self.assertEqual(selected['box_score_url'], candidate['box_score_url'])
        self.assertIn('Unsupported source layout', trace['recovery_attempts'][0]['error'])
        self.assertEqual(trace['recovery_attempts'][1]['status'], 'ok')
