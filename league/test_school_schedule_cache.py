"""Cache-only school verification across all conference and sport feeds."""
import datetime as dt
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase
from django.core.management import call_command

from .schedule_audit import audit_schedules
from .sources import canonical_url, capture_source, read_capture


FIXTURES = Path(__file__).parent / 'source_fixtures'
CALENDARS = FIXTURES / 'game_coverage2026'
SCHOOLS = FIXTURES / 'school_schedule2026'


class SchoolScheduleCacheTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manifest = json.loads((CALENDARS / 'manifest.json').read_text(encoding='utf-8'))
        cls.feed = next(feed for feed in cls.manifest['discovery'] if feed['conference'] == 'cciw' and feed['sport'] == 'baseball')
        events = json.loads(read_capture(CALENDARS / cls.manifest['captures'][cls.feed['calendar_api_url']]['metadata'])[0])
        cls.event = next(event for event in events if event['id'] == 88586)

    def calendar(self, directory, event=None, feed=None):
        feed, event = feed or self.feed, event or self.event
        root = Path(directory)
        metadata = capture_source(json.dumps([event]).encode(), url=feed['calendar_api_url'], directory=root, content_type='application/json', compress=True)
        manifest = {'season': 2026, 'discovery': [feed], 'captures': {feed['calendar_api_url']: {'metadata': metadata['metadata_file']}}}
        path = root / 'manifest.json'
        path.write_text(json.dumps(manifest), encoding='utf-8')
        return path

    def school(self, directory, *, event=None, heading=None, final_url=None, fixture_manifest=False):
        event = event or self.event
        name = event['school']['title']
        requested = canonical_url(event['school']['athletics_website'].rstrip('/') + '/sports/baseball/schedule/2026?grid=true')
        date = dt.date.fromisoformat(event['date'][:10]).strftime('%B %d, %Y')
        result = event['result']
        html = f'<title>{heading or "2026 Baseball Schedule - " + name}</title><table><tr class="sidearm-schedule-game"><td>{date} (Friday)</td><td>{event["time"]}</td><td>Home</td><td>Opponent</td><td>{result["status"]}, {result["team_score"]}-{result["opponent_score"]}</td><td><span class="sidearm-schedule-game-links-boxscore"><a href="/sports/baseball/stats/2026/opponent/boxscore/{event["nexus_game_id"]}">Box</a></span></td></tr></table>'
        root = Path(directory)
        metadata = capture_source(html.encode(), url=final_url or requested, directory=root, compress=True)
        pointer = {'requested_url': requested, 'final_url': final_url or requested, 'metadata': metadata['metadata_file']}
        if fixture_manifest:
            (root / 'manifest.json').write_text(json.dumps({'captures': {requested: pointer}}), encoding='utf-8')
        else:
            index = root / ('url-' + hashlib.sha256(requested.encode()).hexdigest() + '.index.json')
            index.write_text(json.dumps(pointer), encoding='utf-8')
        return root, requested

    def test_valid_cache_is_read_without_network_or_database_and_without_modification(self):
        with TemporaryDirectory() as directory:
            manifest = self.calendar(Path(directory) / 'calendar')
            cache, _ = self.school(Path(directory) / 'school')
            before = {str(path): path.read_bytes() for path in Path(directory).rglob('*') if path.is_file()}
            with patch('socket.getaddrinfo', side_effect=AssertionError('DNS used')), patch('league.sources.fetch_source', side_effect=AssertionError('Fetch used')):
                output = io.StringIO()
                call_command('audit_schedules', manifest=str(manifest), season=2026, sport='baseball', capture_dir=[str(cache)], stdout=output)
                report = json.loads(output.getvalue())
            self.assertEqual((report['school_coverage']['compared_school_sports'], report['school_coverage']['linked_rows']), (1, 1))
            self.assertEqual(report['failures'], 0)
            self.assertEqual(before, {str(path): path.read_bytes() for path in Path(directory).rglob('*') if path.is_file()})

    def test_wrong_heading_year_sport_or_school_never_counts_as_coverage(self):
        for heading in ('2025 Baseball Schedule - North Park University', '2026 Softball Schedule - North Park University',
                '2026 Baseball Schedule - Unrelated College',
                '2025 Baseball Schedule - North Park University</title><h2>2026 Baseball News</h2><title>'):
            with self.subTest(heading=heading), TemporaryDirectory() as directory:
                manifest = self.calendar(Path(directory) / 'calendar')
                cache, _ = self.school(Path(directory) / 'school', heading=heading)
                report = audit_schedules(manifest_path=manifest, season=2026, sport='baseball', capture_dirs=[cache])
                self.assertEqual(report['school_coverage']['compared_school_sports'], 0)
                self.assertEqual(len(report['school_coverage']['rejected_captures']), 1)

    def test_unverified_cross_school_redirect_is_rejected(self):
        with TemporaryDirectory() as directory:
            manifest = self.calendar(Path(directory) / 'calendar')
            cache, _ = self.school(Path(directory) / 'school', final_url='https://different-school.edu/sports/baseball/schedule/2026')
            report = audit_schedules(manifest_path=manifest, season=2026, sport='baseball', capture_dirs=[cache])
            self.assertEqual(report['school_coverage']['compared_school_sports'], 0)
            self.assertIn('unverified school host', report['school_coverage']['rejected_captures'][0]['error'])

    def test_duplicate_worker_caches_and_fixture_manifests_count_one_school(self):
        with TemporaryDirectory() as directory:
            manifest = self.calendar(Path(directory) / 'calendar')
            first, _ = self.school(Path(directory) / 'first')
            second, _ = self.school(Path(directory) / 'second', fixture_manifest=True)
            report = audit_schedules(manifest_path=manifest, season=2026, sport='baseball', capture_dirs=[first, second])
            self.assertEqual((report['school_coverage']['compared_school_sports'], report['school_coverage']['linked_rows']), (1, 1))

    def test_supported_identity_without_readable_schedule_rows_remains_unverified(self):
        with TemporaryDirectory() as directory:
            manifest = self.calendar(Path(directory) / 'calendar')
            cache, requested = self.school(Path(directory) / 'school')
            metadata = capture_source(b'<title>2026 Baseball Schedule - North Park University</title><div id="app"></div>',
                                      url=requested, directory=cache, compress=True)
            index = next(cache.glob('url-*.index.json'))
            index.write_text(json.dumps({'metadata': metadata['metadata_file'], 'requested_url': requested, 'final_url': requested}), encoding='utf-8')
            report = audit_schedules(manifest_path=manifest, season=2026, sport='baseball', capture_dirs=[cache])
            self.assertEqual(report['school_coverage']['compared_school_sports'], 0)
            self.assertEqual(len(report['school_coverage']['unsupported_captures']), 1)
            self.assertEqual(report['school_coverage']['status'], 'partial')
            self.assertEqual(report['school_coverage']['feed_coverage_status'], 'partial')

    def test_checksum_or_cache_identity_corruption_cannot_count_as_school_evidence(self):
        for damage in ('checksum', 'index'):
            with self.subTest(damage=damage), TemporaryDirectory() as directory:
                manifest = self.calendar(Path(directory) / 'calendar')
                cache, _ = self.school(Path(directory) / 'school')
                if damage == 'checksum':
                    next(cache.glob('*.gz')).write_bytes(b'corrupted response')
                else:
                    next(cache.glob('url-*.index.json')).rename(cache / ('url-' + '0' * 64 + '.index.json'))
                report = audit_schedules(manifest_path=manifest, season=2026, sport='baseball', capture_dirs=[cache])
                self.assertEqual(report['school_coverage']['compared_school_sports'], 0)
                self.assertGreater(report['failures'], 0)

    def test_checked_in_school_captures_cover_every_conference_and_sport_feed(self):
        with patch('socket.getaddrinfo', side_effect=AssertionError('DNS used')):
            report = audit_schedules(manifest_path=CALENDARS / 'manifest.json', season=2026, sport='all')
        coverage = report['school_coverage']
        self.assertEqual(len(coverage['feeds']), 20)
        self.assertTrue(all(feed['compared_schools'] >= 1 for feed in coverage['feeds']))
        self.assertEqual((coverage['status'], coverage['feed_coverage_status']), ('partial', 'complete'))
        self.assertEqual((coverage['compared_school_sports'], coverage['linked_rows'], len(coverage['missing_captures'])), (120, 4647, 73))
        self.assertEqual({row['url'].split('/')[2] for row in coverage['rejected_captures']}, {'www.njcugothicknights.com'})
        self.assertEqual(report, json.loads((SCHOOLS / 'report.reviewed.json').read_text(encoding='utf-8')))
