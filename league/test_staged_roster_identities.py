"""Requested-season played identity metadata completes rosters before writes."""
import json
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from league.models import RealTeam
from league.roster_supplements import (SupplementIdentityError, complete_roster_identities,
                                       parse_stat_identities, supplement_records)
from league.sources import SourceError, parse_roster, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'staged_roster_identity2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text())
ROSTER_URL = 'https://clusports.com/sports/softball/roster/2026'
STATS_URL = 'https://clusports.com/sports/softball/stats/2026'
BIO_URL = 'https://clusports.com/sports/softball/roster/nadia-collins/8448'


def body(url):
    return read_capture(ROOT / MANIFEST['captures'][url]['metadata'])[0]


class StagedRosterIdentityTests(SimpleTestCase):
    def setUp(self):
        self.team = RealTeam(name='California Lutheran University', abbreviation='SCICLU', sport='softball', roster_url=ROSTER_URL)
        self.primary = parse_roster(body(ROSTER_URL), source_url=ROSTER_URL, season=2026, sport='softball')
        self.identity = MANIFEST['identity']

    def fetch(self, url, **kwargs):
        if url == STATS_URL:
            return body(STATS_URL)
        if url == BIO_URL:
            raise SourceError('HTTP404: the linked biography is unavailable.')
        raise AssertionError(f'Unexpected source request: {url}')

    def test_actual_requested_season_identity_is_staged_as_unknown_only_with_explicit_opt_in(self):
        self.assertFalse(any(row['source_id'] == '8448' for row in self.primary))
        identities = parse_stat_identities(body(STATS_URL), source_url=STATS_URL, season=2026,
                                          sport='softball', athletics_url=ROSTER_URL)
        self.assertIn(self.identity, identities['identities'])
        with patch('league.roster_supplements.fetch_source', side_effect=self.fetch):
            with self.assertRaisesRegex(SourceError, 'Nadia Collins: position not verified'):
                complete_roster_identities(self.team, self.primary, season=2026)
            completed = complete_roster_identities(self.team, self.primary, season=2026, allow_unknown_positions=True)
        self.assertEqual(completed['added'], 1)
        nadia = next(row for row in completed['records'] if row['source_id'] == '8448')
        self.assertEqual((nadia['first_name'], nadia['last_name'], nadia['position'], nadia['photo_url']),
                         ('Nadia', 'Collins', 'UNK', ''))
        self.assertEqual(completed['records'][:len(self.primary)], self.primary)
        self.assertFalse(any(key in nadia for key in ('ab', 'hits', 'appearances', 'statistics_url')))
        self.assertEqual(next(row for row in completed['provenance'] if row['source_id'] == '8448')['result'], 'unknown_position')
        self.assertFalse(self.team.pk)

    def test_wrong_identity_sport_path_and_year_cannot_use_unknown_position_opt_in(self):
        bio = '''<title>2026 Softball Roster</title><h2 class="sidearm-roster-player-heading"><span class="sidearm-roster-player-name">Nadia Collins</span></h2><div class="sidearm-roster-player-fields"><span class="sidearm-roster-player-field-label">Position</span><span>OF</span></div>'''
        for changed in (bio.replace('Nadia Collins', 'Another Athlete'), bio.replace('Softball', 'Baseball'),
                        bio.replace('>OF<', '>Assistant Coach<')):
            with self.subTest(bio=changed), patch('league.roster_supplements.fetch_source', return_value=changed), self.assertRaises(SourceError):
                supplement_records(self.team, [self.identity], season=2026, primary_records=self.primary, allow_unknown_positions=True)
        for identity in ({**self.identity, 'season': 2027},
                         {**self.identity, 'source_url': BIO_URL.replace('/softball/', '/baseball/')},
                         {**self.identity, 'source_url': BIO_URL.replace('clusports.com', 'another.example.edu')}):
            with self.subTest(identity=identity), self.assertRaises(SourceError):
                supplement_records(self.team, [identity], season=2026, primary_records=self.primary, allow_unknown_positions=True)

    def test_future_profile_does_not_supply_requested_season_position(self):
        future = '''<title>2027 Softball Roster</title><h2 class="sidearm-roster-player-heading"><span class="sidearm-roster-player-name">Nadia Collins</span></h2><div class="sidearm-roster-player-fields"><span class="sidearm-roster-player-field-label">Position</span><span>OF</span></div>'''
        with patch('league.roster_supplements.fetch_source', return_value=future):
            result = supplement_records(self.team, [self.identity], season=2026, primary_records=self.primary,
                                        allow_unknown_positions=True)
        self.assertEqual(result['records'][0]['position'], 'UNK')
        self.assertEqual(result['records'][0]['photo_url'], '')

    def test_conflicting_known_id_rejects_and_blank_id_enrichment_preserves_primary_position(self):
        primary = {'first_name': 'Nadia', 'last_name': 'Collins', 'source_id': '9999', 'source_url': '',
                   'photo_url': '', 'position': 'OF', 'class_year': 'SR', 'season': 2026}
        with patch('league.roster_supplements.fetch_source', side_effect=self.fetch):
            with self.assertRaisesRegex(SupplementIdentityError, 'conflicts with a known primary'):
                complete_roster_identities(self.team, [*self.primary, primary], season=2026, allow_unknown_positions=True)
            blank = {**primary, 'source_id': ''}
            result = complete_roster_identities(self.team, [*self.primary, blank], season=2026)
        self.assertEqual(result['added'], 0)
        self.assertEqual(result['enriched'], 1)
        nadia = next(row for row in result['records'] if row['source_id'] == '8448')
        self.assertEqual((nadia['position'], nadia['class_year']), ('OF', 'SR'))
        proof = next(row for row in result['provenance'] if row['source_id'] == '8448')
        self.assertEqual(proof['position_source']['source'], 'primary_roster')

    def test_known_primary_id_name_and_position_remain_authoritative_without_bio_fetch(self):
        primary = {'first_name': 'Nadiya', 'last_name': 'Collins', 'source_id': '8448', 'source_url': BIO_URL,
                   'photo_url': '', 'position': 'OF', 'season': 2026}
        with patch('league.roster_supplements.fetch_source', side_effect=AssertionError('Known athlete required no bio')):
            result = supplement_records(self.team, [self.identity], season=2026, primary_records=[primary],
                                        allow_unknown_positions=True)
        self.assertEqual(result['records'], [])
        self.assertEqual(result['alias_candidates'][0]['canonical_first_name'], 'Nadiya')
