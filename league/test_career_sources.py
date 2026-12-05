"""Captured official career facts support prior-season drafts without fake rosters."""
import copy
import datetime as dt
import json
import os
from decimal import Decimal
from io import StringIO
from pathlib import Path
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from fantasy_baseball import clock
from .career_sources import collect_player_career, parse_presto_career, parse_sidearm_career, sidearm_identity
from .career_storage import store_player_career
from .careers import previous_season_statistics
from .management.commands.restore_source_cache import restore_cache
from .models import Conference, ConferenceMembership, Player, PlayerCareerLink, PlayerCareerSeason, RealGame, RealTeam
from .sources import SourceError, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'career2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))


class OfficialCareerSourceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        conference = Conference.objects.create(name='Career source verification', slug='career-proof')
        cls.players = {}
        for case in MANIFEST['cases']:
            school, _ = RealTeam.objects.get_or_create(abbreviation=case['team_abbreviation'], sport=case['sport'],
                defaults={'name': case['team_name'], 'roster_url': case['roster_url']})
            ConferenceMembership.objects.get_or_create(team=school, season=2026, defaults={'sport': case['sport'], 'conference': conference})
            cls.players[case['last_name']] = Player.objects.create(real_team=school, season=2026,
                first_name=case['first_name'], last_name=case['last_name'], source_id=case['source_id'],
                source_url=case['source_url'], position='P' if case['last_name'] == 'Izzo' else 'IF')

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.cache = Path(self.directory.name) / 'captures'
        restore_cache(ROOT / 'manifest.json', self.cache)
        offline = patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'})
        offline.start()
        self.addCleanup(offline.stop)
        no_network = patch('league.sources._public_url', side_effect=AssertionError('No network during captured replay'))
        no_network.start()
        self.addCleanup(no_network.stop)
        business = clock.bind(timezone.make_aware(dt.datetime(2026, 2, 1)))
        business.__enter__()
        self.addCleanup(business.__exit__, None, None, None)

    def collect(self, last):
        return collect_player_career(self.players[last], capture_dir=str(self.cache), years=[2025])

    def test_four_actual_biographies_supply_previous_season_hitting_pitching_and_softball(self):
        for last in self.players:
            packet = self.collect(last)
            self.assertEqual(store_player_career(self.players[last], packet)['seasons_written'], 1)
            self.assertEqual(store_player_career(self.players[last], packet)['seasons_written'], 0)
        rows = previous_season_statistics(self.players.values())
        miller = rows[self.players['Miller'].pk]
        self.assertIsNone(miller['player'])
        self.assertEqual(miller['hitting']['ab'], 149)
        self.assertEqual(miller['hitting']['plate_appearances'], 182)
        self.assertEqual(miller['hitting']['ops'], Decimal(74) / 182 + Decimal(76) / 149)
        izzo = rows[self.players['Izzo'].pk]
        self.assertEqual(izzo['pitching']['outs'], 16)
        self.assertEqual(izzo['pitching']['era'], Decimal(81) / 16)
        self.assertEqual(izzo['hitting'], {})
        jahnle = rows[self.players['Jahnle'].pk]
        self.assertEqual(jahnle['pitching']['outs'], 9)
        self.assertEqual(jahnle['pitching']['era'], Decimal(210) / 9)
        self.assertIsNone(jahnle['pitching']['pitches'])
        lucibello = rows[self.players['Lucibello'].pk]
        self.assertEqual(lucibello['hitting']['plate_appearances'], 2)
        self.assertEqual(lucibello['hitting']['slugging'], 3)
        self.assertEqual(lucibello['hitting']['sb'], 0)
        self.assertIsNone(lucibello['pitching']['era'])
        self.assertFalse(RealGame.objects.exists())
        self.assertEqual(Player.objects.count(), 4)
        self.assertEqual(ConferenceMembership.objects.filter(season=2025).count(), 0)

    def test_metadata_keeps_original_capture_time_and_source_checksums(self):
        packet = self.collect('Miller')['seasons'][0]
        metadata = json.loads(next(self.cache.glob('url-*.index.json')).read_text())
        self.assertEqual(len(packet['bio_sha256']), 64)
        self.assertEqual(len(packet['source_sha256']), 64)
        source_meta = next(json.loads(path.read_text()) for path in self.cache.glob('*.source.json')
            if json.loads(path.read_text()).get('sha256') == packet['source_sha256'])
        self.assertEqual(packet['retrieved_at'], source_meta['fetched_at'])

    def test_explicit_historical_source_id_links_existing_record_without_name_guessing(self):
        current = self.players['Miller']
        prior = Player.objects.create(real_team=current.real_team, season=2025, source_id='18090',
            first_name='Published', last_name='Historical nickname', position='C')
        store_player_career(current, self.collect('Miller'))
        self.assertEqual(PlayerCareerLink.objects.count(), 1)
        self.assertEqual(previous_season_statistics([current])[current.pk]['player'], prior)
        self.assertEqual(Player.objects.get(pk=prior.pk).last_name, 'Historical nickname')

    def test_malformed_later_annual_record_rolls_back_the_complete_athlete_report(self):
        packet = self.collect('Miller')
        bad = copy.deepcopy(packet['seasons'][0])
        bad['season'] = bad['identity_evidence']['season_params']['year'] = 2024
        bad['hitting']['hits'] = -1
        packet['seasons'].append(bad)
        with self.assertRaises(SourceError):
            store_player_career(self.players['Miller'], packet)
        self.assertFalse(PlayerCareerSeason.objects.exists())

    def test_wrong_athlete_or_sport_json_does_not_replace_the_verified_snapshot(self):
        current = self.players['Miller']
        store_player_career(current, self.collect('Miller'))
        bio_info = MANIFEST['captures'][current.source_url]
        bio, _ = read_capture(ROOT / bio_info['metadata'])
        _, identities = sidearm_identity(bio, player=current)
        api = next(url for url in MANIFEST['captures'] if 'rp_id=18733' in url and 'career-stats' in url)
        data = json.loads(read_capture(ROOT / MANIFEST['captures'][api]['metadata'])[0])
        for mutation in ('athlete', 'sport'):
            bad = copy.deepcopy(data)
            if mutation == 'athlete':
                bad['2025']['name'] = 'Other Person'
            else:
                bad['2025']['scheduled_innings'] = 7
            with self.assertRaises(SourceError):
                parse_sidearm_career(json.dumps(bad), player=current, identities=identities)
        self.assertEqual(PlayerCareerSeason.objects.get().hitting['hits'], 43)

    def test_command_preview_apply_scope_and_unprivileged_actor(self):
        report = Path(self.directory.name) / 'report.json'
        arguments = {'season': 2026, 'sport': 'baseball', 'player': [self.players['Miller'].pk],
            'year': [2025], 'capture_dir': str(self.cache), 'report': str(report), 'stdout': StringIO()}
        call_command('sync_player_careers', **arguments)
        self.assertFalse(PlayerCareerSeason.objects.exists())
        call_command('sync_player_careers', apply=True, **arguments)
        self.assertEqual(PlayerCareerSeason.objects.count(), 1)
        get_user_model().objects.create_user('ordinary-manager')
        with self.assertRaises(CommandError):
            call_command('sync_player_careers', apply=True, actor='ordinary-manager', **arguments)
        self.assertEqual(PlayerCareerSeason.objects.get().hitting['hits'], 43)

    def test_presto_rejects_missing_or_conflicting_historical_identity(self):
        from bs4 import BeautifulSoup
        player = self.players['Lucibello']
        bio, _ = read_capture(ROOT / MANIFEST['captures'][player.source_url]['metadata'])
        for mutation in ('missing', 'conflict'):
            soup = BeautifulSoup(bio, 'html.parser')
            anchors = [anchor for table in soup.select('table')
                if table.caption and 'Career Stats' in table.caption.get_text()
                for anchor in table.select('tbody tr > :first-child a[href]')
                if anchor.get_text(strip=True) == '2024-25']
            self.assertGreater(len(anchors), 1)
            if mutation == 'missing':
                anchors[0].unwrap()
            else:
                anchors[-1]['href'] = anchors[-1]['href'].rsplit('/', 1)[0] + '/different_athlete'
            with self.assertRaises(SourceError):
                parse_presto_career(str(soup), player=player)

