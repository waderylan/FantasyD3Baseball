"""Complete official SCIAC roster captures, strict PDF recovery, and imports."""
import json
import os
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from pypdf import PdfReader
import io

from league.catalog_discovery import discover_roster_source, parse_standings
from league.models import ConferenceMembership, Player, RealTeam
from league.roster_documents import DOCUMENTS, parse_document_rows, parse_roster_document, recover_document_roster, _enrich_identities
from league.roster_recovery import recover_roster
from league.sources import SourceError, parse_roster, read_capture, parse_program_logo

DIRECTORY = Path(__file__).parent / 'source_fixtures' / 'sciac_rosters2026'
MANIFEST = json.loads((DIRECTORY / 'manifest.json').read_text())
REVIEW = DOCUMENTS[('leopardathletics.com', 'softball', 2026)]


def body(url):
    return read_capture(DIRECTORY / MANIFEST['captures'][url]['metadata'])[0]


class SciacRosterTests(SimpleTestCase):
    def test_official_2026_membership_has_nine_baseball_and_eight_softball_programs(self):
        for sport, count in [('baseball', 9), ('softball', 8)]:
            url = 'https://thesciac.org/standings.aspx?path=' + sport
            members = parse_standings(body(url), source_url=url, season=2026, sport=sport)
            self.assertEqual(len(members), count)
            self.assertEqual(any('Caltech' in row['label'] for row in members), sport == 'baseball')

    def test_every_captured_official_roster_has_explicit_positions_and_photos(self):
        players = photos = logos = 0
        for source in MANIFEST['sources']:
            if source.get('recovery'):
                with patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}), patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected DNS')):
                    result = recover_document_roster(athletics_url='https://' + source['host'], season=2026,
                                                      sport=source['sport'], capture_dir=DIRECTORY)
                records, logo = result['records'], result['logo_url']
            else:
                content = body(source['url'])
                records = parse_roster(content, source_url=source['url'], season=2026, sport=source['sport'])
                logo = parse_program_logo(content, source_url=source['url'])
            with self.subTest(school=source['school'], sport=source['sport']):
                self.assertEqual(len(records), source['players'])
                self.assertEqual(sum(bool(row['photo_url']) for row in records), source['photos'])
                self.assertTrue(all(row['season'] == 2026 and row['position'] in {'P', 'C', 'IF', 'OF'} for row in records))
                self.assertEqual(logo, source['logo_url'])
            players += len(records)
            photos += sum(bool(row['photo_url']) for row in records)
            logos += bool(logo)
        self.assertEqual((players, photos, logos), (520, 513, 17))

    def test_pdf_scope_checksum_and_metadata_are_required(self):
        content = body(REVIEW['url'])
        for season, sport, raw in [(2027, 'softball', content), (2026, 'baseball', content),
                                   (2026, 'softball', content + b'changed')]:
            with self.subTest(season=season, sport=sport), self.assertRaises(SourceError):
                parse_roster_document(raw, review=REVIEW, season=season, sport=sport)
        with patch('league.roster_documents.PdfReader') as reader:
            reader.return_value.is_encrypted = False
            reader.return_value.pages = [None] * 10
            reader.return_value.metadata = {'/CreationDate': 'D:20270504'}
            with self.assertRaisesMessage(SourceError, 'metadata'):
                parse_roster_document(content, review=REVIEW, season=2026, sport='softball')

    def test_pdf_rows_reject_wrong_program_duplicate_identity_and_missing_position(self):
        text = PdfReader(io.BytesIO(body(REVIEW['url']))).pages[4].extract_text()
        for wrong in [text.replace('No. 3 La Verne LEOPARDS', 'No. 3 Other LEOPARDS'),
                      text.replace('Kylee Knight', 'Julia Miramontes'),
                      text.replace('2 Kylee Knight', '1 Kylee Knight'),
                      text.replace('Sr. 2B/OF', 'Sr. '), text.replace('Sr. 2B/OF', 'Sr. XYZ')]:
            with self.subTest(wrong=wrong[:45]), self.assertRaises(SourceError):
                parse_document_rows(wrong, team_heading=REVIEW['team_heading'], season=2026,
                                     source_url=REVIEW['url'], expected_players=23)

    def test_pdf_ids_require_exact_requested_season_name_and_jersey(self):
        records = parse_roster_document(body(REVIEW['url']), review=REVIEW, season=2026, sport='softball')
        stats_url = 'https://leopardathletics.com/sports/softball/stats/2026'
        content = body(stats_url)
        with self.assertRaisesMessage(SourceError, 'jersey'):
            _enrich_identities([{**records[0], '_jersey': '99'}], content, source_url=stats_url, season=2026, sport='softball')
        changed = [{**records[0], 'last_name': 'Miramontes-Other'}]
        _enrich_identities(changed, content, source_url=stats_url, season=2026, sport='softball')
        self.assertEqual(changed[0]['source_id'], '')

    def test_actual_future_roster_is_rejected_then_dated_document_recovers_23(self):
        url = 'https://leopardathletics.com/sports/softball/roster/2026'
        with self.assertRaises(SourceError):
            parse_roster(body(url), source_url=url, season=2026, sport='softball')
        with patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}), patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected DNS')):
            result = recover_roster(athletics_url='https://leopardathletics.com', existing_url=url,
                                    season=2026, sport='softball', capture_dir=DIRECTORY)
        self.assertEqual(len(result['records']), 23)
        self.assertEqual(sum(bool(row['source_id']) for row in result['records']), 21)
        self.assertEqual({(row['first_name'], row['last_name']) for row in result['records'] if not row['source_id']},
                         {('Natalie', 'Serrano'), ('Ava', 'Chacon')})
        self.assertEqual(result['provenance'][0]['sha256'], REVIEW['sha256'])
        self.assertIsNone(recover_document_roster(athletics_url='https://other.edu', season=2026, sport='softball'))
        self.assertIsNone(recover_document_roster(athletics_url='https://leopardathletics.com', season=2027, sport='softball'))
        with patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}), patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected DNS')):
            found = discover_roster_source(athletics_url='https://leopardathletics.com', existing_url=url,
                                            season=2026, sport='softball', capture_dir=DIRECTORY, include_records=True)
        self.assertEqual(found['players'], 23)
        self.assertEqual(found['url'], url)
        self.assertEqual(found['logo_url'], result['logo_url'])

    def test_logo_requires_explicit_primary_brand_and_discovery_retains_it(self):
        self.assertEqual(parse_program_logo('<img src="/opponent.png"><img src="/footer-logo.png">', source_url='https://example.edu'), '')
        source = MANIFEST['sources'][0]
        with patch('league.catalog_discovery.fetch_source', return_value=body(source['url'])):
            result = discover_roster_source(athletics_url='https://' + source['host'], existing_url=source['url'],
                                             season=2026, sport=source['sport'])
        self.assertEqual(result['logo_url'], source['logo_url'])


class SciacRosterImportTests(TestCase):
    def test_full_17_program_import_is_idempotent_and_complete(self):
        call_command('setup_catalog', season=2026, sport='all', conference=['sciac'], verbosity=0)
        with patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}), patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected DNS')):
            for sport in ('baseball', 'softball'):
                call_command('sync_rosters', season=2026, sport=sport, conference=['sciac'], capture_dir=str(DIRECTORY), verbosity=0)
            before = list(Player.objects.order_by('pk').values())
            for sport in ('baseball', 'softball'):
                call_command('sync_rosters', season=2026, sport=sport, conference=['sciac'], capture_dir=str(DIRECTORY), verbosity=0)
        self.assertEqual(list(Player.objects.order_by('pk').values()), before)
        self.assertEqual(len(before), 520)
        self.assertEqual(ConferenceMembership.objects.filter(season=2026).count(), 17)
        self.assertEqual(RealTeam.objects.exclude(logo_url='').count(), 17)
        self.assertEqual(Player.objects.exclude(photo_url='').count(), 513)
        self.assertFalse(Player.objects.filter(position='UNK').exists())
        self.assertFalse(RealTeam.objects.filter(sport='softball', abbreviation='SCICALTECH').exists())
