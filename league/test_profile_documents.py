import copy
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from league.catalog_discovery import discover_roster_source
from league.models import Player, PlayerProfile, RealTeam
from league.profile_documents import enrich_document_profiles
from league.profile_storage import store_player_profile
from league.roster_documents import parse_roster_document, recover_document_roster
from league.sources import SourceError
from league.test_sciac_rosters import body, DIRECTORY, REVIEW


class DocumentProfileParserTests(SimpleTestCase):
    def test_reviewed_pdf_supplies_23_positions_and_hometowns_without_measurements(self):
        rows = parse_roster_document(body(REVIEW['url']), review=REVIEW, season=2026, sport='softball')
        self.assertEqual(len(rows), 23)
        self.assertEqual(sum(bool(row['profile'].get('roster_position')) for row in rows), 23)
        self.assertEqual(sum(bool(row['profile'].get('hometown')) for row in rows), 23)
        self.assertEqual(next(row['profile']['hometown'] for row in rows if row['first_name'] == 'Aleiah'),
                         'Ewa Beach, Hawai\u2019i')
        first = rows[0]['profile']
        self.assertEqual((first['roster_position'], first['hometown']), ('2B/OF', 'Lakewood, Calif.'))
        self.assertNotIn('retrieved_at', first)
        for row in rows:
            self.assertFalse(any(key in row['profile'] for key in ('height_inches', 'weight_lbs', 'bio')))
            for evidence in row['profile']['source_fields'].values():
                self.assertEqual(evidence['document_page'], 5)
                self.assertEqual(evidence['document_team_heading'], REVIEW['team_heading'])
                self.assertEqual(evidence['document_jersey'], row['_jersey'])
                self.assertEqual(evidence['source_sha256'], REVIEW['sha256'])

    def test_optional_enrichment_matches_existing_names_and_retains_actual_capture_time(self):
        record = {'pk': 123, 'first_name': 'Natalie', 'last_name': 'Serrano', 'source_id': '', 'season': 2026}
        with patch('league.profile_documents.fetch_source', return_value=body(REVIEW['url'])) as fetch:
            result = enrich_document_profiles([record], athletics_url='https://leopardathletics.com/sports/softball/roster/2026',
                season=2026, sport='softball', capture_dir=DIRECTORY)
        self.assertEqual(result['source_url'], REVIEW['url'])
        self.assertEqual(result['records'][0]['pk'], 123)
        self.assertEqual(result['records'][0]['profile']['hometown'], 'Eastvale, Calif.')
        self.assertTrue(result['records'][0]['profile']['retrieved_at'].startswith('2026-12-05T00:47:52'))
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args.args[0], REVIEW['url'])
        with patch('league.profile_documents.fetch_source', side_effect=AssertionError('unexpected HTTP')):
            for url, season, sport in [('https://other.edu', 2026, 'softball'),
                    ('https://leopardathletics.com', 2027, 'softball'), ('https://leopardathletics.com', 2026, 'baseball')]:
                self.assertIsNone(enrich_document_profiles([record], athletics_url=url, season=season, sport=sport))
        with patch('league.profile_documents.fetch_source', return_value=body(REVIEW['url'])):
            for changed in [{**record, 'last_name': 'Other'}, {**record, 'season': 2027}]:
                with self.assertRaises(SourceError):
                    enrich_document_profiles([changed], athletics_url='https://leopardathletics.com', season=2026, sport='softball')

    def test_document_recovery_discovery_retains_profiles_without_parsing_future_html_again(self):
        with patch('league.roster_documents.fetch_source', side_effect=lambda url, **kwargs: body(url)):
            recovered = recover_document_roster(athletics_url='https://leopardathletics.com', season=2026,
                sport='softball', capture_dir=DIRECTORY)
        with patch('league.catalog_discovery.fetch_source', side_effect=SourceError('HTML is unavailable')), \
                patch('league.catalog_discovery.recover_roster', return_value=recovered), \
                patch('league.player_profiles.enrich_roster_profiles', side_effect=AssertionError('future HTML profile parse')):
            result = discover_roster_source(athletics_url='https://leopardathletics.com', existing_url='', season=2026,
                sport='softball', include_records=True, include_profiles=True)
        self.assertEqual(result['profile_counts']['roster_position'], 23)
        self.assertEqual(result['profile_counts']['hometown'], 23)
        self.assertEqual(len(result['profile_warnings']), 0)


class DocumentProfileStorageTests(TestCase):
    def setUp(self):
        self.team = RealTeam.objects.create(name='La Verne', abbreviation='LV', sport='softball',
            roster_url='https://leopardathletics.com/sports/softball/roster/{season}')
        self.player = Player.objects.create(first_name='Natalie', last_name='Serrano', real_team=self.team,
            season=2026, source_url=REVIEW['url'], position='C')
        rows = parse_roster_document(body(REVIEW['url']), review=REVIEW, season=2026, sport='softball')
        self.profile = next(row['profile'] for row in rows if row['first_name'] == 'Natalie')

    def test_pdf_only_athlete_accepts_only_reviewed_document_scope_and_preserves_missing_retrieval(self):
        saved = store_player_profile(self.player, self.profile)
        self.assertEqual(saved.hometown, 'Eastvale, Calif.')
        self.assertIsNone(saved.retrieved_at)
        self.assertEqual(saved.player_id, self.player.pk)
        saved.retrieved_at = '2026-12-05T00:47:52+00:00'
        saved.save()
        refreshed = store_player_profile(self.player, self.profile)
        self.assertIsNotNone(refreshed.retrieved_at)
        self.assertEqual(PlayerProfile.objects.count(), 1)

    def test_arbitrary_storage_files_wrong_review_scope_and_changed_facts_are_rejected(self):
        for field, value in [('source_url', REVIEW['url'] + '?other-file=1'), ('source_sha256', 'b' * 64),
                ('document_page', 4), ('document_team_heading', 'Other school'), ('document_athlete_name', 'Other Athlete'),
                ('document_jersey', '99'), ('document_row', '3 Other Athlete So. C R/R Eastvale, Calif.')]:
            profile = copy.deepcopy(self.profile)
            profile['source_fields']['hometown'][field] = value
            with self.subTest(field=field), self.assertRaises(SourceError):
                store_player_profile(self.player, profile)
        changed = copy.deepcopy(self.profile)
        changed['hometown'] = 'A made up town'
        with self.assertRaises(SourceError):
            store_player_profile(self.player, changed)
        arbitrary = copy.deepcopy(self.profile)
        arbitrary['source_url'] = 'https://s3.us-east-2.amazonaws.com/arbitrary/file.pdf'
        for evidence in arbitrary['source_fields'].values():
            evidence['source_url'] = arbitrary['source_url']
        with self.assertRaises(SourceError):
            store_player_profile(self.player, arbitrary)
        self.assertFalse(PlayerProfile.objects.exists())

    def test_pdf_review_does_not_authorize_another_program_sport_or_year(self):
        for field, value in [('roster_url', 'https://other-school.example/roster/2026'), ('sport', 'baseball')]:
            original = getattr(self.team, field)
            setattr(self.team, field, value)
            self.team.save()
            with self.assertRaises(SourceError):
                store_player_profile(self.player, self.profile)
            setattr(self.team, field, original)
        self.team.save()
        self.player.season = 2027
        self.player.save()
        with self.assertRaises(SourceError):
            store_player_profile(self.player, self.profile)
