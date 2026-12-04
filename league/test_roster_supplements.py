"""Official season-statistics identities supplement rosters without guessed roles."""
import io
import json
import tempfile
from pathlib import Path
from unittest.mock import patch
from bs4 import BeautifulSoup

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from league.models import Conference, ConferenceMembership, Player, RealTeam
from league.roster_supplements import biography_season_identity, parse_stat_identities, store_supplements, supplement_records
from league.sources import SourceError, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'player_aliases2026'
URL = 'https://bantamsports.com/sports/baseball/stats/2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text())


def statistics():
    return read_capture(ROOT / MANIFEST['captures'][URL]['metadata'])[0]


def parse(content=None, **options):
    return parse_stat_identities(content or statistics(), **{'source_url': URL, 'season': 2026, 'sport': 'baseball', 'athletics_url': URL, **options})


class StatisticsIdentityTests(SimpleTestCase):
    def test_actual_played_identity_requires_correct_season_sport_school_and_linked_id(self):
        result = parse()
        self.assertEqual(len(result['identities']), 32)
        jordan = next(row for row in result['identities'] if row['source_id'] == '14234')
        self.assertEqual((jordan['first_name'], jordan['last_name'], jordan['appearances']), ('Jordan', 'Meirowitz', 1))
        self.assertTrue(jordan['source_url'].endswith('/jordan-meirowitz/14234'))
        for options in ({'season': 2027}, {'sport': 'softball'}, {'athletics_url': 'https://another-school.example'}):
            with self.subTest(options=options), self.assertRaises(SourceError):
                parse(**options)
        changed = statistics().replace(b'data-player-id="14234"', b'data-player-id="99999"')
        result = parse(changed)
        self.assertFalse(any(row['source_id'] == '14234' for row in result['identities']))
        self.assertTrue(any(row['name'] == 'Meirowitz, Jordan' for row in result['unresolved_rows']))

    def test_future_season_uses_requested_source_heading_without_fixed_registry_year(self):
        changed = statistics().replace(b'2026', b'2027')
        result = parse(changed, season=2027, source_url=URL.replace('2026', '2027'))
        self.assertTrue(all(row['season'] == 2027 for row in result['identities']))


class StatisticsSupplementTests(TestCase):
    def setUp(self):
        self.conference = Conference.objects.create(name='NESCAC', slug='nescac')
        self.team = RealTeam.objects.create(name='Trinity College (Conn.)', abbreviation='TRICT',
                                          roster_url='https://bantamsports.com/sports/baseball/roster/2026')
        ConferenceMembership.objects.create(conference=self.conference, team=self.team, season=2026, sport='baseball')
        self.identities = parse()['identities']

    def test_actual_next_year_bio_maps_to_explicit_historical_id_without_renaming(self):
        fixture = Path(__file__).parent / 'source_fixtures' / 'season_identity2026'
        bio = read_capture(next(fixture.glob('*.source.json')))[0]
        self.team.roster_url = 'https://emuroyals.com/sports/baseball/roster/2026'
        player = Player.objects.create(real_team=self.team, season=2026, first_name='Michael',
                                      last_name='Duncan', position='IF', source_id='4522')
        identity = {'first_name': 'Michael', 'last_name': 'Duncan', 'source_id': '4783', 'season': 2026,
                    'source_url': 'https://emuroyals.com/sports/baseball/roster/michael-duncan/4783',
                    'statistics_url': 'https://emuroyals.com/sports/baseball/stats/2026', 'appearances': 10,
                    'display_names': [{'first_name': 'Michael', 'last_name': 'Duncan'}]}
        with patch('league.roster_supplements.fetch_source', return_value=bio):
            result = supplement_records(self.team, [identity], season=2026, allow_unknown_positions=True)
        self.assertEqual(result['records'], [])
        mapping = result['provenance'][0]['season_identity']
        self.assertEqual((mapping['source_id'], mapping['linked_source_id']), ('4522', '4783'))
        self.assertEqual(len(mapping['biography_sha256']), 64)
        self.assertEqual(Player.objects.get().pk, player.pk)
        self.assertEqual(Player.objects.get().source_id, '4522')
        # Same-name biographies, another sport and ambiguous requested-year IDs
        # cannot be accepted through the optional unknown-position path.
        ambiguous = BeautifulSoup(bio, 'html.parser')
        for anchor in ambiguous.select('a.sidearm-link-dropdown-link-stats-season[data-params]'):
            anchor.string = '2026'
        variants = [bio.replace(b'>Michael</span>', b'>Other</span>'),
                    bio.replace(b'"path": "baseball"', b'"path": "softball"'), str(ambiguous).encode()]
        for changed in variants:
            with self.subTest(), patch('league.roster_supplements.fetch_source', return_value=changed), self.assertRaises(SourceError):
                supplement_records(self.team, [identity], season=2026, allow_unknown_positions=True)

    def test_command_previews_and_imports_actual_missing_source_id_only_with_unknown_opt_in(self):
        for row in self.identities:
            if row['source_id'] != '14234':
                Player.objects.create(real_team=self.team, first_name=row['first_name'], last_name=row['last_name'],
                                      source_id=row['source_id'], source_url=row['source_url'], season=2026, position='IF')

        def source(url, **kwargs):
            if url == URL:
                return statistics()
            raise SourceError('HTTP 404: the linked biography is unavailable.')

        with tempfile.TemporaryDirectory() as directory, patch('league.roster_supplements.fetch_source', side_effect=source):
            report = Path(directory) / 'supplements.json'
            options = {'season': 2026, 'sport': 'baseball', 'team': ['TRICT'], 'conference': ['nescac'],
                       'report': str(report), 'stdout': io.StringIO(), 'stderr': io.StringIO()}
            with self.assertRaises(CommandError):
                call_command('sync_roster_supplements', **options)
            self.assertEqual(Player.objects.count(), 31)
            call_command('sync_roster_supplements', dry_run=True, allow_unknown_positions=True, **options)
            self.assertEqual(json.loads(report.read_text())['sources'][0]['would_import'], 1)
            self.assertEqual(Player.objects.count(), 31)
            call_command('sync_roster_supplements', allow_unknown_positions=True, **options)
            jordan = Player.objects.get(real_team=self.team, season=2026, source_id='14234')
            self.assertEqual((jordan.first_name, jordan.last_name, jordan.position, jordan.photo_url), ('Jordan', 'Meirowitz', 'UNK', ''))
            self.assertEqual(Player.objects.count(), 32)
            call_command('sync_roster_supplements', allow_unknown_positions=True, **options)
            self.assertEqual(Player.objects.count(), 32)
            self.assertEqual(Player.objects.filter(position='IF').count(), 31)

    def test_staff_biography_cannot_be_imported_as_unknown(self):
        identity = next(row for row in self.identities if row['source_id'] == '14234')
        bio = b'''<title>2026 Baseball Roster</title><h2 class="sidearm-roster-player-heading"><span class="sidearm-roster-player-name">Jordan Meirowitz</span></h2><div class="sidearm-roster-player-fields"><span class="sidearm-roster-player-field-label">Position</span><span>Manager</span></div>'''
        for role in (b'Manager', b'Assistant Coach'):
            with self.subTest(role=role), patch('league.roster_supplements.fetch_source', return_value=bio.replace(b'Manager', role)), self.assertRaisesMessage(SourceError, 'staff role'):
                supplement_records(self.team, [identity], season=2026, allow_unknown_positions=True)
        self.assertFalse(Player.objects.exists())

    def test_invalid_later_record_rolls_back_complete_team_supplement(self):
        base = {'first_name': 'Verified', 'last_name': 'Player', 'season': 2026, 'source_id': 'first',
                'source_url': 'https://bantamsports.com/sports/baseball/roster/verified/1', 'photo_url': '', 'position': 'UNK'}
        with self.assertRaises(ValidationError):
            store_supplements(self.team, [base, {**base, 'source_id': 'second', 'last_name': 'Other', 'position': 'Invalid'}])
        self.assertFalse(Player.objects.exists())

