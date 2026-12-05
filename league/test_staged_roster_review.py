"""Independent identity boundaries for roster-only staged supplementation."""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from league.roster_supplements import complete_roster_identities, supplement_records
from league.roster_recovery import parse_roster_with_biographies
from league.sources import SourceError


class StagedRosterReviewTests(SimpleTestCase):
    def setUp(self):
        self.team = SimpleNamespace(pk=None, name='Verified College', abbreviation='VERIFY', sport='softball',
            roster_url='https://athletics.example.edu/sports/softball/roster/2026')

    def primary(self, *, first='Nadia', last='Collins', source_id='100', position='OF'):
        return {'first_name': first, 'last_name': last, 'source_id': source_id, 'position': position,
                'season': 2026, 'class_year': 'SO', 'photo_url': 'https://athletics.example.edu/photo.jpg',
                'source_url': f'https://athletics.example.edu/sports/softball/roster/player/{source_id}'}

    def identity(self, *, first='Nadia', last='Collins', source_id='8448', season=2026):
        return {'first_name': first, 'last_name': last, 'source_id': source_id, 'season': season,
                'source_url': f'https://athletics.example.edu/sports/softball/roster/player/{source_id}',
                'statistics_url': f'https://athletics.example.edu/sports/softball/stats/{season}',
                'appearances': 7, 'display_names': [{'first_name': first, 'last_name': last}]}

    def biography(self, *, name='Nadia Collins', sport='Softball', position='Pitcher'):
        return f'''<title>2026 {sport} Roster</title>
          <h2 class="sidearm-roster-player-heading"><span class="sidearm-roster-player-name">{name}</span></h2>
          <div class="sidearm-roster-player-fields"><span class="sidearm-roster-player-field-label">Position</span><span>{position}</span></div>'''.encode()

    def source(self, identities):
        return {'identities': identities, 'unresolved_rows': [], 'source_failures': [],
                'url': 'https://athletics.example.edu/sports/softball/stats/2026', 'sha256': '0' * 64}

    def test_unknown_opt_in_cannot_waive_a_wrong_biography_identity_sport_or_staff_role(self):
        for body in (self.biography(name='Other Athlete'), self.biography(sport='Baseball'),
                     self.biography(position='Assistant Coach')):
            with self.subTest(body=body), patch('league.roster_supplements.fetch_source', return_value=body):
                with self.assertRaises(SourceError):
                    supplement_records(self.team, [self.identity()], season=2026,
                        primary_records=[], allow_unknown_positions=True)

    def test_a_statistics_name_cannot_replace_a_different_known_primary_source_id(self):
        primary = self.primary()
        with patch('league.roster_supplements.discover_stat_identities', return_value=self.source([self.identity()])), \
                patch('league.roster_supplements.fetch_source', side_effect=SourceError('HTTP 404')):
            with self.assertRaises(SourceError):
                complete_roster_identities(self.team, [primary], season=2026, allow_unknown_positions=True)
        self.assertEqual(primary, self.primary())

    def test_known_primary_identity_position_and_media_are_preserved_without_database_or_bio_queries(self):
        primary = self.primary()
        with patch('league.roster_supplements.fetch_source', side_effect=AssertionError('Known primary must not fetch a biography')):
            result = supplement_records(self.team, [self.identity(source_id='100')], season=2026,
                primary_records=[primary], allow_unknown_positions=True)
        self.assertEqual(result['records'], [])
        self.assertEqual(primary, self.primary())

    def test_complete_roster_adds_only_metadata_and_never_merges_similar_names(self):
        primary = self.primary()
        identity = self.identity(first='Nadya')
        # Published numbers can establish an appearance; they cannot enter a
        # Player record or become fabricated game lines or fantasy points.
        identity.update(hits=999, rbi=999, fantasy_points='99999')
        with patch('league.roster_supplements.discover_stat_identities', return_value=self.source([identity])), \
                patch('league.roster_supplements.fetch_source', side_effect=SourceError('HTTP 404')):
            result = complete_roster_identities(self.team, [primary], season=2026, allow_unknown_positions=True)
        records = result['records']
        self.assertEqual(len(records), 2)
        by_id = {record['source_id']: record for record in records}
        self.assertEqual(by_id['100'], primary)
        self.assertEqual((by_id['8448']['first_name'], by_id['8448']['source_id'], by_id['8448']['position']), ('Nadya', '8448', 'UNK'))
        self.assertTrue(all(set(record) <= {'first_name', 'last_name', 'source_id', 'position', 'season',
            'class_year', 'photo_url', 'source_url'} for record in records))

    def test_unavailable_profile_still_requires_explicit_unknown_position_permission(self):
        with patch('league.roster_supplements.fetch_source', side_effect=SourceError('HTTP 404')):
            with self.assertRaisesRegex(SourceError, 'unknown-position|position not verified'):
                supplement_records(self.team, [self.identity()], season=2026, primary_records=[])
            result = supplement_records(self.team, [self.identity()], season=2026,
                primary_records=[], allow_unknown_positions=True)
        self.assertEqual(len(result['records']), 1)
        self.assertEqual((result['records'][0]['position'], result['records'][0]['photo_url']), ('UNK', ''))

    def test_primary_known_position_does_not_require_unknown_opt_in_to_add_a_missing_id(self):
        primary = self.primary(source_id='')
        supported = self.primary(first='Other', last='Athlete', source_id='200')
        with patch('league.roster_supplements.discover_stat_identities', return_value=self.source([self.identity()])), \
                patch('league.roster_supplements.fetch_source', side_effect=SourceError('HTTP 404')):
            result = complete_roster_identities(self.team, [primary, supported], season=2026)
        self.assertEqual(len(result['records']), 2)
        nadia = next(record for record in result['records'] if record['first_name'] == 'Nadia')
        self.assertEqual((nadia['source_id'], nadia['position']), ('8448', 'OF'))

    def test_conflicting_requested_season_staff_role_cannot_become_unknown(self):
        bio = self.biography() + b'''<div class="sidearm-roster-player-fields"><span class="sidearm-roster-player-field-label">Position</span><span>Assistant Coach</span></div>'''
        with patch('league.roster_supplements.fetch_source', return_value=bio):
            with self.assertRaises(SourceError):
                supplement_records(self.team, [self.identity()], season=2026,
                    primary_records=[], allow_unknown_positions=True)

    def test_primary_roster_recovery_cannot_swallow_a_requested_season_staff_conflict(self):
        roster = '''<h1>2026 Softball Roster</h1><table><thead><tr><th>Name</th><th>Pos.</th></tr></thead><tbody>
          <tr><td><a href="/sports/softball/roster/nadia-collins/8448">Nadia Collins</a></td><td></td></tr></tbody></table>'''
        bio = self.biography() + b'''<div class="sidearm-roster-player-fields"><span class="sidearm-roster-player-field-label">Position</span><span>Assistant Coach</span></div>'''
        with patch('league.roster_recovery.fetch_source', return_value=bio):
            with self.assertRaises(SourceError):
                parse_roster_with_biographies(roster, source_url=self.team.roster_url,
                    season=2026, sport='softball', allow_unknown_positions=True)
