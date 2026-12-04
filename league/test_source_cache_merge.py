"""Cache merging must preserve source identity independently of shared bodies."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase

from league.source_cache import merge_caches
from league.sources import canonical_url, capture_source, fetch_source, read_capture


class SourceCacheMergeTests(SimpleTestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.destination = self.directory / 'merged'

    def capture(self, directory, url, content=b'official source', *, final=None,
                fetched='2026-01-01T00:00:00+00:00', legacy=False, transport='http'):
        directory = self.directory / directory
        metadata = capture_source(content, url=final or url, directory=directory)
        metadata.update(fetched_at=fetched, provenance={'verified_school': True})
        (directory / metadata['metadata_file']).write_text(json.dumps(metadata), encoding='utf-8')
        pointer = {'metadata': metadata['metadata_file']}
        if not legacy:
            pointer.update(requested_url=url, final_url=final or url, transport=transport)
        path = directory / ('url-' + hashlib.sha256(canonical_url(url).encode()).hexdigest() + '.index.json')
        path.write_text(json.dumps(pointer), encoding='utf-8')
        return path, metadata

    def offline_read(self, url):
        with patch.dict('os.environ', {'FANTASY_SOURCE_OFFLINE': 'True'}):
            return fetch_source(url, capture_dir=self.destination)

    def test_bad_checksum_is_reported_and_never_selected(self):
        index, metadata = self.capture('source', 'https://school.edu/bad')
        (index.parent / metadata['file']).write_bytes(b'corrupt')
        self.capture('source', 'https://school.edu/good', b'valid')
        report = merge_caches([index.parent], self.destination)
        self.assertEqual((report['verified'], report['selected_count'], report['skipped_count']), (1, 1, 1))
        self.assertIn('checksum', report['skipped'][0]['error'])
        self.assertEqual(self.offline_read('https://school.edu/good'), b'valid')
        self.assertTrue((index.parent / metadata['file']).exists())

    def test_metadata_body_and_index_paths_are_checked(self):
        index, metadata = self.capture('source', 'https://school.edu/body')
        metadata['file'] = '../outside.html'
        (index.parent / metadata['metadata_file']).write_text(json.dumps(metadata))
        other, _ = self.capture('source', 'https://school.edu/metadata')
        other.write_text(json.dumps({'metadata': '..\\outside.source.json'}))
        (index.parent / 'url-invalid.index.json').write_text('{}')
        report = merge_caches([index.parent], self.destination)
        self.assertEqual((report['verified'], report['skipped_count']), (0, 3))
        self.assertEqual(list(self.destination.glob('url-*.index.json')), [])

    def test_identical_bodies_keep_distinct_url_metadata(self):
        one, _ = self.capture('source', 'https://one.edu/2026', transport='captured-http')
        self.capture('source', 'https://two.edu/2026')
        report = merge_caches([one.parent], self.destination)
        self.assertEqual(report['selected_count'], 2)
        pointers = [json.loads(path.read_text()) for path in self.destination.glob('url-*.index.json')]
        self.assertEqual(len({pointer['metadata'] for pointer in pointers}), 2)
        for pointer in pointers:
            body, metadata = read_capture(self.destination / pointer['metadata'])
            self.assertEqual(body, b'official source')
            self.assertEqual(metadata['url'], pointer['requested_url'])
            self.assertEqual(metadata['fetched_at'], '2026-01-01T00:00:00+00:00')
            self.assertTrue(metadata['provenance']['verified_school'])
            self.assertEqual(self.offline_read(pointer['requested_url']), body)
        first = next(pointer for pointer in pointers if pointer['requested_url'].startswith('https://one.'))
        self.assertEqual(first['transport'], 'captured-http')
        self.assertEqual(len(list(self.destination.glob('*.html.gz'))), 1)

    def test_newest_verified_capture_wins_including_existing_destination(self):
        url = 'https://school.edu/2026'
        one, _ = self.capture('old', url, b'old', fetched='2025-01-01T00:00:00+00:00')
        two, _ = self.capture('new', url, b'new')
        existing, _ = self.capture('merged', url, b'newest', fetched='2027-01-01T00:00:00+00:00')
        retained = set(self.destination.iterdir())
        report = merge_caches([one.parent, two.parent], self.destination)
        self.assertEqual((report['verified'], report['selected_count'], report['superseded_count']), (3, 1, 2))
        self.assertEqual(self.offline_read(url), b'newest')
        self.assertTrue(retained <= set(self.destination.iterdir()))
        latest, _ = self.capture('latest', url, b'latest', fetched='2028-01-01T00:00:00+00:00')
        merge_caches([latest.parent], self.destination)
        self.assertEqual(self.offline_read(url), b'latest')
        self.assertTrue(existing.exists())

    def test_legacy_identity_needs_hash_proof_and_redirect_destination_agreement(self):
        one, _ = self.capture('source', 'https://school.edu/direct', legacy=True)
        self.capture('source', 'http://school.edu/upgrade', final='https://school.edu/upgrade', legacy=True)
        self.capture('source', 'https://school.edu/unproven', final='https://www.school.edu/unproven', legacy=True)
        wrong, _ = self.capture('source', 'https://school.edu/wrong')
        pointer = json.loads(wrong.read_text()); pointer['requested_url'] = 'https://elsewhere.edu/wrong'
        wrong.write_text(json.dumps(pointer))
        final, _ = self.capture('source', 'https://school.edu/final')
        pointer = json.loads(final.read_text()); pointer['final_url'] = 'https://elsewhere.edu/final'
        final.write_text(json.dumps(pointer))
        report = merge_caches([one.parent], self.destination)
        self.assertEqual((report['verified'], report['skipped_count']), (2, 3))
        self.assertEqual(self.offline_read('http://school.edu/upgrade'), b'official source')

    def test_verified_redirect_repairs_unprovable_legacy_without_overwriting_old_artifacts(self):
        url = 'https://vassarathletics.com/sports/baseball/roster/2026'
        final = url.replace('https://', 'https://www.')
        legacy, _ = self.capture('legacy', url, final=final, legacy=True)
        verified, _ = self.capture('verified', url, final=final)
        report_path = self.directory / 'report.json'
        call_command('merge_source_caches', '--source', str(legacy.parent), '--source', str(verified.parent),
                     '--destination', str(self.destination), '--report', str(report_path), verbosity=0)
        report = json.loads(report_path.read_text())
        self.assertEqual((report['selected_count'], report['skipped_count']), (1, 1))
        self.assertEqual(self.offline_read(url), b'official source')
        self.assertEqual(report['selected'][0]['final_url'], final)

    def test_corrupt_destination_artifacts_are_retained_without_reuse(self):
        index, metadata = self.capture('source', 'https://school.edu/valid')
        self.destination.mkdir()
        occupied = self.destination / (metadata['sha256'] + '.html.gz')
        occupied.write_bytes(b'broken compressed file')
        merge_caches([index.parent], self.destination)
        self.assertEqual(occupied.read_bytes(), b'broken compressed file')
        self.assertEqual(self.offline_read('https://school.edu/valid'), b'official source')
