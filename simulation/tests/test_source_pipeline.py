"""Exercise normal live-source paths using an HTTP fixture server substitute."""
import datetime as dt
import hashlib
import io
import json
import tempfile
import urllib.error
import urllib.parse
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.db import connection, transaction
from django.test import TransactionTestCase

from league.catalog_discovery import discover_roster_source
from league.catalog_sources import conference_teams
from league.models import ConferenceMembership, HittingGameLog, Player, PlayerProfile, RealGame, RealTeam, ScheduledGame
from league.sources import SourceError, canonical_url, fetch_source, read_capture
from django.core.management import call_command
from simulation.models import Run
from simulation.source_pipeline import bootstrap_sources, ingest_source_day, _source_lock, _stage, _io_path, _scope


FIXTURES = Path(__file__).resolve().parents[2] / 'league' / 'source_fixtures'
ROSTERS = FIXTURES / 'sciac_rosters2026'
SOURCES = FIXTURES / 'sciac2026'
ROSTER_MANIFEST = json.loads((ROSTERS / 'manifest.json').read_text())
SOURCE_MANIFEST = json.loads((SOURCES / 'manifest.json').read_text())


class Response(io.BytesIO):
    status = 200

    def __init__(self, body, url, content_type='text/html'):
        super().__init__(body)
        self.url = url
        self.headers = {'Content-Type': content_type}

    def geturl(self):
        return self.url


class SourcePipelineTests(TransactionTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.workspace = Path(self.directory.name)
        self.run = Run.objects.create(name='source-test', season=2026, start_date=dt.date(2026, 1, 1),
            end_date=dt.date(2026, 12, 31), current_at=dt.datetime(2026, 1, 1, 12, tzinfo=dt.timezone.utc),
            workspace_path=str(self.workspace), config={'conferences': ['sciac'], 'sports': ['baseball']})
        self.responses = {}
        for root, manifest in ((SOURCES, SOURCE_MANIFEST), (ROSTERS, ROSTER_MANIFEST)):
            for url, info in manifest['captures'].items():
                self.responses[canonical_url(url)] = (root / info['metadata'], info.get('final_url'))
        self.requests = []
        self.api_events = None
        self.day = None
        self.failed_url = None

    def artifact_directory(self, run, *parts):
        root = self.workspace / 'artifacts' / f'run-{run.pk}'
        target = root.joinpath(*parts)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def open_response(self, request, **kwargs):
        self.assertFalse(connection.in_atomic_block, 'HTTP occurred under a database transaction')
        url = canonical_url(request.full_url)
        self.requests.append(url)
        if self.failed_url and url == canonical_url(self.failed_url):
            raise urllib.error.HTTPError(url, 503, 'Unavailable', {}, None)
        if '/services/responsive-calendar.ashx?' in url and self.api_events is not None:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            self.assertEqual(query['start'], [self.day.isoformat()])
            self.assertEqual(query['end'], [self.day.isoformat() + ' 23:59:59'])
            return Response(json.dumps(self.api_events).encode(), url, 'application/json')
        if url not in self.responses:
            raise urllib.error.HTTPError(url, 404, 'No fixture', {}, None)
        metadata_path, final_url = self.responses[url]
        body, metadata = read_capture(metadata_path)
        return Response(body, final_url or metadata['url'], metadata['content_type'])

    def live_fixture_transport(self):
        self.enterContext(patch('simulation.source_pipeline.require_simulation_instance', return_value=self.workspace))
        self.enterContext(patch('simulation.source_pipeline.artifact_directory', side_effect=self.artifact_directory))
        self.enterContext(patch('league.sources._public_url'))
        self.enterContext(patch('league.sources.time.sleep'))
        opener = self.enterContext(patch('league.sources.urllib.request.build_opener'))
        opener.return_value.open.side_effect = self.open_response
        # These transport fixtures cover primary rosters and game imports.
        # Dedicated staged-identity tests exercise actual school statistics and
        # unavailable biographies; keep that independent source cohort separate.
        self.metadata_completer = self.enterContext(patch('league.roster_supplements.complete_roster_identities',
            side_effect=lambda team, records, **kwargs: {'records': records, 'fixture_metadata_stub': True}))

    def test_ordinary_database_and_open_transactions_are_rejected_before_http(self):
        with self.assertRaises(ImproperlyConfigured):
            bootstrap_sources(self.run)
        self.live_fixture_transport()
        with transaction.atomic(), self.assertRaisesRegex(SourceError, 'outside database transactions'):
            bootstrap_sources(self.run)
        self.assertEqual(self.requests, [])

    def test_fresh_standings_and_rosters_bootstrap_canonical_identities_without_calendars_or_logs(self):
        self.live_fixture_transport()
        result = bootstrap_sources(self.run)
        self.assertEqual(result['status'], 'ok', result['errors'])
        self.assertEqual(result['roster_discovery_policy'], 3)
        self.assertEqual(self.metadata_completer.call_count, 9)
        self.assertEqual(result['counts']['programs_applied'], 9)
        self.assertEqual(set(RealTeam.objects.values_list('abbreviation', flat=True)),
                         {row[1] for row in conference_teams('sciac', 'baseball')})
        self.assertEqual(ConferenceMembership.objects.filter(season=2026, sport='baseball').count(), 9)
        self.assertGreater(Player.objects.count(), 250)
        self.assertGreater(PlayerProfile.objects.count(), 0)
        self.assertEqual(result['counts']['player_profiles'], PlayerProfile.objects.count())
        self.assertTrue(PlayerProfile.objects.filter(height_inches__isnull=False).exists())
        for profile in PlayerProfile.objects.select_related('player'):
            for evidence in profile.source_fields.values():
                self.assertEqual(evidence['season'], profile.player.season)
                self.assertEqual(len(evidence['source_sha256']), 64)
        self.assertEqual((ScheduledGame.objects.count(), RealGame.objects.count(), HittingGameLog.objects.count()), (0, 0, 0))
        self.assertFalse(any('calendar' in url for url in self.requests))
        self.assertEqual(len(self.requests), 10)
        self.assertEqual(sum(step['request_count'] for step in result['steps']), 10)
        capture_path = Path(result['steps'][0]['capture_directory'])
        self.assertEqual(capture_path.name, '1')
        self.assertEqual(len(capture_path.parent.name), 16)
        path = Path(result['report_path'])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), result['report_sha256'])
        again = bootstrap_sources(self.run)
        self.assertEqual(again['status'], 'ok')
        self.assertEqual(len(self.requests), 10)

    def test_strict_bootstrap_keeps_other_rosters_unapplied_when_one_program_fails(self):
        self.live_fixture_transport()
        def source(**kwargs):
            if 'cmsathletics.org' in kwargs['athletics_url']:
                raise SourceError('Verified school roster is unavailable.')
            return discover_roster_source(**kwargs)
        with patch('league.catalog_discovery.discover_roster_source', side_effect=source):
            result = bootstrap_sources(self.run)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(Player.objects.count(), 0)
        self.assertEqual(RealTeam.objects.count(), 0)
        self.assertEqual(ConferenceMembership.objects.count(), 0)
        self.assertTrue(any('Claremont' in error.get('program', '') for error in result['errors']))

    def test_explicit_partial_bootstrap_imports_only_ready_programs_and_retains_coverage_on_resume(self):
        self.run.config['allow_partial_sources'] = True
        self.run.save(update_fields=['config'])
        self.live_fixture_transport()
        def source(**kwargs):
            if 'cmsathletics.org' in kwargs['athletics_url']:
                raise SourceError('Roster points to a different school; blocked.')
            return discover_roster_source(**kwargs)
        with patch('league.catalog_discovery.discover_roster_source', side_effect=source):
            result = bootstrap_sources(self.run)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['counts']['programs_applied'], 8)
        self.assertEqual(RealTeam.objects.count(), 8)
        self.assertFalse(RealTeam.objects.filter(abbreviation='SCICMS').exists())
        calls = len(self.requests)
        resumed = bootstrap_sources(self.run)
        self.assertEqual(resumed['status'], 'partial')
        self.assertEqual(resumed['errors'], result['errors'])
        self.assertEqual(len(self.requests), calls)
        self.assertNotEqual(resumed['report_path'], result['report_path'])
        self.assertTrue(Path(result['report_path']).exists())

    def test_reviewed_partial_approval_reuses_completed_discovery_and_applies_only_ready_rosters(self):
        self.live_fixture_transport()
        def source(**kwargs):
            if 'cmsathletics.org' in kwargs['athletics_url']:
                raise SourceError('Unavailable roster remains an explicit coverage gap.')
            return discover_roster_source(**kwargs)
        with patch('league.catalog_discovery.discover_roster_source', side_effect=source):
            strict = bootstrap_sources(self.run)
        self.assertEqual(strict['status'], 'partial')
        self.assertEqual(Player.objects.count(), 0)
        calls = len(self.requests)
        self.run.config['allow_partial_sources'] = True
        self.run.save(update_fields=['config'])
        approved = bootstrap_sources(self.run)
        self.assertEqual(approved['status'], 'partial')
        self.assertEqual(approved['counts']['programs_applied'], 8)
        self.assertEqual(approved['errors'], strict['errors'])
        self.assertFalse(RealTeam.objects.filter(abbreviation='SCICMS').exists())
        self.assertEqual(len(self.requests), calls)
        self.assertTrue(approved['steps'][0]['resumed'])
        self.assertTrue(Path(strict['steps'][0]['report_path']).exists())

    def prepare_day(self):
        self.live_fixture_transport()
        result = bootstrap_sources(self.run)
        self.assertEqual(result['status'], 'ok', result['errors'])
        self.case = next(row for row in SOURCE_MANIFEST['boxscores'] if row['game']['source_event_id'] == 'sciac:baseball:60022')
        feed = next(row for row in SOURCE_MANIFEST['feeds'] if row['sport'] == 'baseball')
        raw, _ = read_capture(SOURCES / feed['api_capture'])
        self.api_events = [row for row in json.loads(raw) if str(row['id']) == '60022']
        self.day = dt.date.fromisoformat(self.case['game']['date'])
        self.run.current_at = dt.datetime.combine(self.day, dt.time(12), dt.timezone.utc)
        self.run.save(update_fields=['current_at'])

    def test_day_calls_normal_commands_with_fresh_exact_window_and_box_only_stats(self):
        self.prepare_day()
        result = ingest_source_day(self.run, self.day)
        self.assertEqual(result['status'], 'ok', result['errors'])
        self.assertEqual([row['command'] for row in result['steps']], ['scrape_schedule', 'scrape_stats'])
        self.assertEqual(result['counts']['boxscores_attempted'], 1)
        self.assertEqual(result['counts']['games_persisted'], 1)
        self.assertEqual(RealGame.objects.count(), 1)
        self.assertGreater(HittingGameLog.objects.count(), 0)
        self.assertFalse(RealGame.objects.exclude(date=self.day).exists())
        self.assertFalse(any('stats.aspx' in url for url in self.requests))
        calls, rows = len(self.requests), list(HittingGameLog.objects.values())
        resumed = ingest_source_day(self.run, self.day)
        self.assertEqual(resumed['status'], 'ok')
        self.assertTrue(all(step['resumed'] for step in resumed['steps']))
        self.assertEqual(calls, len(self.requests))
        self.assertEqual(rows, list(HittingGameLog.objects.values()))

    def test_failed_day_requires_explicit_retry_and_preserves_earlier_attempt_evidence(self):
        self.prepare_day()
        self.failed_url = self.case['url']
        failed = ingest_source_day(self.run, self.day)
        self.assertEqual(failed['status'], 'partial')
        self.assertEqual(RealGame.objects.count(), 0)
        calls = len(self.requests)
        ingest_source_day(self.run, self.day)
        self.assertEqual(calls, len(self.requests))
        self.failed_url = None
        success = ingest_source_day(self.run, self.day, retry_failed=True)
        self.assertEqual(success['status'], 'ok', success['errors'])
        self.assertTrue(success['steps'][0]['resumed'])
        self.assertEqual(success['steps'][1]['attempt'], 2)
        self.assertTrue(Path(failed['steps'][1]['report_path']).exists())
        self.assertTrue(Path(success['steps'][1]['report_path']).exists())

    def test_future_or_unbootstrapped_day_and_preloaded_games_are_blocked(self):
        self.live_fixture_transport()
        with self.assertRaisesRegex(SourceError, 'controller day'):
            ingest_source_day(self.run, dt.date(2026, 1, 2))
        with self.assertRaisesRegex(SourceError, 'bootstrap'):
            ingest_source_day(self.run, dt.date(2026, 1, 1))
        home = RealTeam.objects.create(name='Home', abbreviation='H')
        away = RealTeam.objects.create(name='Away', abbreviation='A')
        RealGame.objects.create(home_team=home, away_team=away, date=dt.date(2026, 7, 1))
        with self.assertRaisesRegex(SourceError, 'empty game catalog'):
            bootstrap_sources(self.run)
        self.assertEqual(self.requests, [])

    def test_file_lock_prevents_two_source_workers_and_releases_after_failure(self):
        root = self.workspace / 'lock-test'
        root.mkdir()
        with self.assertRaisesRegex(ValueError, 'worker failed'):
            with _source_lock(root):
                with self.assertRaisesRegex(SourceError, 'Another source worker'):
                    with _source_lock(root):
                        self.fail('Concurrent worker acquired source lock')
                raise ValueError('worker failed')
        with _source_lock(root):
            pass

    def test_changed_scope_and_tampered_checkpoint_are_rejected_before_new_http(self):
        self.live_fixture_transport()
        result = bootstrap_sources(self.run)
        calls = len(self.requests)
        self.run.config['sports'] = ['softball']
        self.run.save(update_fields=['config'])
        with self.assertRaisesRegex(SourceError, 'scope changed'):
            bootstrap_sources(self.run)
        self.run.config['sports'] = ['baseball']
        self.run.save(update_fields=['config'])
        Path(result['steps'][-1]['report_path']).write_text('{}')
        with self.assertRaisesRegex(SourceError, 'checksum'):
            bootstrap_sources(self.run)
        self.assertEqual(len(self.requests), calls)

    def test_capture_metadata_survives_a_64_character_run_name_and_long_windows_path(self):
        self.live_fixture_transport()
        root = self.workspace / 'base' / '.local' / 'simulations' / ('r' * 64) / 'artifacts' / 'run-1' / 'sources'
        root.mkdir(parents=True)
        def cleanup_long_capture_files():
            # Only unlink files beneath this test's explicitly allocated root;
            # TemporaryDirectory can then remove the empty directories normally.
            self.assertIn(self.workspace.resolve(), root.resolve().parents)
            for path in _io_path(root / 'c').rglob('*'):
                if path.is_file():
                    path.unlink()
        self.addCleanup(cleanup_long_capture_files)
        url = 'https://thesciac.org/calendar.aspx?path=baseball'
        def operation(output, captures):
            fetch_source(url, capture_dir=captures)
            paths = list(captures.glob('*.source.json'))
            self.assertTrue(paths)
            self.assertGreater(max(len(str(path)) for path in paths), 260)
            self.assertTrue(all(read_capture(path)[0] for path in paths))
            return {'status': 'ok', 'errors': []}
        result = _stage(root, '2026-02-07-scrape_schedule-sciac-baseball', {'season': 2026}, operation)
        self.assertEqual(result['status'], 'ok', result.get('errors'))
        self.assertEqual(result['request_count'], 1)

    def test_progress_reports_begin_and_error_without_exposing_urls_or_changing_stats(self):
        root = self.workspace / 'progress-test'
        root.mkdir()
        def operation(output, captures):
            progress = json.loads((root / 'progress.json').read_text())
            self.assertEqual(progress['current_stage'], 'discover-sciac-baseball')
            self.assertEqual(progress['status'], 'running')
            self.assertEqual(progress['request_count'], 0)
            raise SourceError('https://source.example/private?secret=never-display')
        result = _stage(root, 'discover-sciac-baseball', {'season': 2026}, operation)
        self.assertEqual(result['status'], 'partial')
        progress = json.loads((root / 'progress.json').read_text())
        self.assertEqual(set(progress), {'current_stage', 'status', 'updated_at', 'request_count'})
        self.assertEqual(progress['status'], 'partial')
        self.assertNotIn('secret', json.dumps(progress))
        self.assertEqual((ScheduledGame.objects.count(), RealGame.objects.count(), HittingGameLog.objects.count()), (0, 0, 0))

    def test_progress_updates_request_counts_and_resume_never_uses_progress_as_a_checkpoint(self):
        self.live_fixture_transport()
        root = self.workspace / 'progress-live'
        root.mkdir()
        scope = {'season': 2026, 'allow_partial_sources': False}
        def operation(output, captures):
            fetch_source('https://thesciac.org/calendar.aspx?path=baseball')
            progress = json.loads((root / 'progress.json').read_text())
            self.assertEqual(progress['status'], 'running')
            self.assertEqual(progress['request_count'], 1)
            return {'status': 'ok', 'errors': [], 'counts': {'programs_ready': 9}}
        first = _stage(root, 'discover-sciac-baseball', scope, operation)
        self.assertEqual(json.loads((root / 'progress.json').read_text())['programs_ready'], 9)
        (root / 'progress.json').write_text('untrusted telemetry is not a checkpoint')
        resumed = _stage(root, 'discover-sciac-baseball', scope,
                         lambda *args: self.fail('Completed source stage was executed again'))
        progress = json.loads((root / 'progress.json').read_text())
        self.assertEqual(progress['status'], 'resumed')
        self.assertEqual(progress['request_count'], 1)
        self.assertEqual(first['report_sha256'], resumed['report_sha256'])

    def test_fresh_profile_policy_does_not_reuse_primary_only_discovery_checkpoint(self):
        self.live_fixture_transport()
        root = self.artifact_directory(self.run, 'sources')
        old = _stage(root, 'discover-sciac-baseball', _scope(self.run),
                     lambda *args: {'status': 'ok', 'errors': [], 'data': {'primary_only_fixture': True}})
        result = bootstrap_sources(self.run)
        self.assertEqual(result['status'], 'ok', result['errors'])
        self.assertEqual(result['roster_discovery_policy'], 3)
        self.assertGreater(len(self.requests), 0)
        self.assertTrue(result['steps'][0]['stage'].startswith('discover-v3-'))
        self.assertEqual(hashlib.sha256(Path(old['report_path']).read_bytes()).hexdigest(), old['report_sha256'])

    def test_supplemental_limitation_preserves_ready_primary_program_on_partial_approval(self):
        self.live_fixture_transport()
        self.metadata_completer.side_effect = lambda team, records, **kwargs: {
            'records': records, 'status': 'unsupported' if team.abbreviation == 'SCICMS' else 'complete',
            'limitations': [{'reason': 'Unsupported supplemental publisher.'}] if team.abbreviation == 'SCICMS' else []}
        strict = bootstrap_sources(self.run)
        self.assertEqual(strict['status'], 'partial')
        self.assertEqual(strict['counts']['programs_ready'], 9)
        self.assertEqual(RealTeam.objects.count(), 0)
        self.assertEqual(strict['errors'][0]['category'], 'completeness_limitation')
        self.run.config['allow_partial_sources'] = True
        self.run.save(update_fields=['config'])
        approved = bootstrap_sources(self.run)
        self.assertEqual(approved['status'], 'partial')
        self.assertEqual(approved['counts']['programs_applied'], 9)
        self.assertTrue(RealTeam.objects.filter(abbreviation='SCICMS').exists())

    def test_completed_policy_one_run_keeps_its_original_daily_scope_and_reports_policy_one(self):
        self.live_fixture_transport()
        root = self.artifact_directory(self.run, 'sources')
        scope = _scope(self.run)
        call_command('setup_catalog', season=2026, conference=['sciac'], sources_only=True, stdout=io.StringIO())
        discovery = _stage(root, 'discover-sciac-baseball', scope,
                           lambda *args: {'status': 'ok', 'errors': [], 'counts': {'programs_ready': 9}})
        applied = _stage(root, 'bootstrap-apply', scope,
                         lambda *args: {'status': 'ok', 'errors': [], 'counts': {'programs_applied': 9}})
        before = (discovery['report_sha256'], applied['report_sha256'])
        resumed = bootstrap_sources(self.run)
        self.assertEqual(resumed['roster_discovery_policy'], 1)
        self.assertEqual(self.requests, [])
        self.api_events = []
        self.day = self.run.start_date
        result = ingest_source_day(self.run, self.day)
        self.assertEqual(result['status'], 'ok', result['errors'])
        self.assertEqual(result['roster_discovery_policy'], 1)
        self.assertEqual(before, tuple(hashlib.sha256(Path(row['report_path']).read_bytes()).hexdigest()
                                       for row in (discovery, applied)))

    def test_completed_policy_two_rosters_remain_readable_without_profile_retrieval(self):
        self.live_fixture_transport()
        root = self.artifact_directory(self.run, 'sources')
        scope = _scope(self.run)
        call_command('setup_catalog', season=2026, conference=['sciac'], sources_only=True, stdout=io.StringIO())
        discovery = _stage(root, 'discover-v2-sciac-baseball', scope,
            lambda *args: {'status': 'ok', 'errors': [], 'counts': {'programs_ready': 9}})
        applied = _stage(root, 'bootstrap-apply-v2', scope,
            lambda *args: {'status': 'ok', 'errors': [], 'counts': {'programs_applied': 9}})
        resumed = bootstrap_sources(self.run)
        self.assertEqual(resumed['roster_discovery_policy'], 2)
        self.assertEqual(self.requests, [])
        self.assertFalse(PlayerProfile.objects.exists())
        self.day, self.api_events = self.run.start_date, []
        result = ingest_source_day(self.run, self.day)
        self.assertEqual(result['roster_discovery_policy'], 2)
        for old in (discovery, applied):
            self.assertEqual(hashlib.sha256(Path(old['report_path']).read_bytes()).hexdigest(), old['report_sha256'])

    def test_biography_option_is_explicit_and_part_of_fresh_source_scope(self):
        self.assertNotIn('include_roster_bios', _scope(self.run))
        self.run.config['include_roster_bios'] = True
        self.run.save(update_fields=['config'])
        self.assertTrue(_scope(self.run)['include_roster_bios'])
        self.live_fixture_transport()
        from league.player_profiles import enrich_roster_profiles
        def listing_only(content, records, **kwargs):
            self.assertTrue(kwargs.pop('include_bios'))
            return enrich_roster_profiles(content, records, include_bios=False, **kwargs)
        with patch('league.player_profiles.enrich_roster_profiles', side_effect=listing_only) as enrichment:
            result = bootstrap_sources(self.run)
        self.assertEqual(result['status'], 'ok', result['errors'])
        self.assertEqual(enrichment.call_count, 9)
        self.assertGreater(PlayerProfile.objects.count(), 0)
