"""Captured Carroll names resolve through its official box without aliases."""
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.test import TestCase

from league.game_processing import prepare_source_game
from league.ingestion import prepare_game_logs
from league.management.commands.restore_source_cache import restore_cache
from league.management.commands.scrape_stats import read_game
from league.models import Conference, ConferenceMembership, HittingGameLog, Player, RealGame, RealTeam
from league.published_totals import compare_published_totals
from league.source_recovery import iter_boxscore_recoveries
from league.sources import SourceError, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'carroll_identity2026'


class CapturedCarrollIdentityRecoveryTests(TestCase):
    def setUp(self):
        self.fixture = json.loads((ROOT / 'manifest.json').read_text())
        self.team = RealTeam.objects.create(**self.fixture['team'])
        conference = Conference.objects.create(name='CCIW', slug='cciw')
        ConferenceMembership.objects.create(conference=conference, team=self.team, sport='softball', season=2026)
        Player.objects.bulk_create([Player(real_team=self.team, **row) for row in self.fixture['players']])
        self.game = {**self.fixture['game'], 'date': dt.date.fromisoformat(self.fixture['game']['date'])}
        self.directory = TemporaryDirectory(); self.addCleanup(self.directory.cleanup)
        restore_cache(ROOT / 'manifest.json', self.directory.name)
        self.options = {'sport': 'softball', 'capture_dir': self.directory.name, 'refresh': False}

    def prepare(self, game=None):
        trace = {}
        result = prepare_source_game(game or self.game, self.options, imported_teams={self.team.pk}, reader=read_game,
            preparer=prepare_game_logs, recoveries=iter_boxscore_recoveries,
            published_validator=compare_published_totals, trace=trace)
        return result, trace

    def test_primary_variants_fail_but_the_exact_school_box_prepares_seventeen_lines(self):
        with patch.dict('os.environ', {'FANTASY_SOURCE_OFFLINE': '1'}), \
                patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected HTTP')):
            primary = read_game(self.game, self.options)
            with self.assertRaisesMessage(SourceError, 'Kaylee Baker'):
                prepare_game_logs(primary, game_date=self.game['date'], sport='softball', imported_teams={self.team.pk},
                    team_sources={self.game[side + '_team_name']: self.game[side + '_source'] for side in ('home', 'away')})
            (selected, parsed, prepared), trace = self.prepare()
        self.assertEqual(selected['box_score_url'], self.fixture['alternate_url'])
        self.assertEqual(sum(len(prepared[key]) for key in ('hitting', 'pitching')), 17)
        self.assertTrue(trace['independent_totals_validated'])
        self.assertTrue(trace['identity_validated'])
        self.assertIn("Auli'i Chong", trace['original_error'])
        self.assertEqual(trace['original_phase'], 'roster_identity')
        targets = {player.source_id: (player.first_name, player.last_name) for player, _ in prepared['hitting']}
        self.assertEqual(targets['16959'], ('Kaylee', 'Rutzen'))
        self.assertEqual(targets['16993'], ("Li'i", 'Chong'))
        self.assertFalse(RealGame.objects.exists()); self.assertFalse(HittingGameLog.objects.exists())
        self.assertEqual(Player.objects.count(), len(self.fixture['players']))

    def test_school_body_links_exact_ids_while_retaining_the_published_play_names(self):
        pointer = self.fixture['captures'][self.fixture['alternate_url']]
        content, _ = read_capture(ROOT / pointer['metadata'])
        soup = BeautifulSoup(content, 'html.parser')
        for suffix, name in [('/16959', 'Rutzen, Kaylee'), ('/16993', "Chong, Li'i")]:
            self.assertTrue(any(a['href'].endswith(suffix) and a.get_text(' ', strip=True) == name for a in soup.select('a[href]')))
        self.assertIn('Kaylee Baker', soup.get_text(' ', strip=True))
        self.assertIn("Auli'i Chong", soup.get_text(' ', strip=True))

    def test_identity_recovery_preserves_date_score_and_doubleheader_constraints(self):
        with patch.dict('os.environ', {'FANTASY_SOURCE_OFFLINE': '1'}):
            for changes in ({'date': self.game['date'] + dt.timedelta(days=1)}, {'home_score': 8}, {'game_number': 2}):
                with self.subTest(changes=changes), self.assertRaises(SourceError):
                    self.prepare({**self.game, **changes})
