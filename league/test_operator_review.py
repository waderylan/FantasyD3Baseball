"""Independent transfer and full-audit checkpoint safety regressions."""
import hashlib
import datetime as dt
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.serializers.base import DeserializationError
from django.test import TestCase

from competition.models import League, RosterEntry, Team
from .management.commands.audit_game_sources import Ledger, audit_fingerprint, can_resume, encode, source_capture
from .ingestion import TeamIdentityConflict, schedule_snapshot_plan, store_schedule
from .models import Conference, Player, RealTeam, ScheduledGame
from .sources import SourceError, canonical_url, capture_source, parse_calendar_json, read_capture


class CatalogTransferReviewTests(TestCase):
    def setUp(self):
        self.conference = Conference.objects.create(name='Source name', slug='transfer-review')
        self.school = RealTeam.objects.create(name='School', abbreviation='REV', conference=self.conference)
        self.player = Player.objects.create(real_team=self.school, season=2026, first_name='Pat', last_name='Athlete', position='IF')
        user = get_user_model().objects.create_user(username='transfer-review-owner')
        league = League.objects.create(name='Private', season=2026, commissioner=user)
        team = Team.objects.create(league=league, owner=user, name='Private')
        self.entry = RosterEntry.objects.create(league=league, team=team, player=self.player, slot_type='IF', slot_number=1)

    def export(self, directory):
        filename = Path(directory) / 'catalog.json'
        call_command('dump_scraper_fixture', season=2026, output=str(filename), stdout=io.StringIO())
        return filename

    def test_unsourced_transfer_over_verified_identity_rejects_the_entire_import(self):
        with TemporaryDirectory() as directory:
            filename = self.export(directory)
            self.player.source_id = 'verified-42'
            self.player.save(update_fields=['source_id'])
            self.conference.name = 'Keep target name'
            self.conference.save(update_fields=['name'])
            with self.assertRaises((CommandError, DeserializationError)):
                call_command('loaddata', str(filename), stdout=io.StringIO())
        self.player.refresh_from_db()
        self.conference.refresh_from_db()
        self.entry.refresh_from_db()
        self.assertEqual(self.player.source_id, 'verified-42')
        self.assertEqual(self.conference.name, 'Keep target name')
        self.assertEqual(self.entry.player_id, self.player.pk)
        self.assertEqual(Player.objects.count(), 1)

    def test_different_verified_ids_remain_separate_and_keep_private_ownership(self):
        self.player.source_id = 'source-42'
        self.player.save(update_fields=['source_id'])
        with TemporaryDirectory() as directory:
            filename = self.export(directory)
            self.player.source_id = 'target-99'
            self.player.save(update_fields=['source_id'])
            call_command('loaddata', str(filename), stdout=io.StringIO())
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.player_id, self.player.pk)
        self.assertEqual(set(Player.objects.values_list('source_id', flat=True)), {'source-42', 'target-99'})

    def test_new_verified_id_cannot_choose_unsourced_row_among_same_name_candidates(self):
        self.player.source_id = 'source-42'
        self.player.save(update_fields=['source_id'])
        with TemporaryDirectory() as directory:
            filename = self.export(directory)
            self.player.source_id = ''
            self.player.save(update_fields=['source_id'])
            Player.objects.create(real_team=self.school, season=2026, source_id='target-99', first_name='Pat', last_name='Athlete', position='P')
            with self.assertRaises((CommandError, DeserializationError)):
                call_command('loaddata', str(filename), stdout=io.StringIO())
        self.player.refresh_from_db()
        self.assertEqual(self.player.source_id, '')
        self.assertFalse(Player.objects.filter(source_id='source-42').exists())


class AuditCheckpointReviewTests(TestCase):
    def test_nonmember_program_identities_invalidate_the_audit_fingerprint(self):
        before = audit_fingerprint(2026, ['baseball'])
        outsider = RealTeam.objects.create(name='External program', abbreviation='EXT', sport='baseball', roster_url='https://external.example.edu/roster')
        after_creation = audit_fingerprint(2026, ['baseball'])
        self.assertNotEqual(before, after_creation)
        outsider.aliases = ['Ambiguous publisher display']
        outsider.save(update_fields=['aliases'])
        self.assertNotEqual(after_creation, audit_fingerprint(2026, ['baseball']))

    def test_recovery_setting_changes_the_audit_fingerprint(self):
        self.assertNotEqual(audit_fingerprint(2026, ['baseball']), audit_fingerprint(2026, ['baseball'], no_recovery=True))

    def checkpoint(self, directory, **changes):
        game = {'box_score_url': 'https://conference.example.edu/box/1', 'home_score': 3}
        schedule = 'https://school.example.edu/sports/baseball/schedule/2026?grid=true'
        original = {'requested_url': game['box_score_url'], 'url': game['box_score_url'], 'sha256': 'original-body'}
        recovered = {'requested_url': 'https://school.example.edu/box/2', 'url': 'https://school.example.edu/box/2', 'sha256': 'alternate-body'}
        authorization = {'requested_url': schedule, 'url': schedule, 'sha256': 'schedule-body'}
        ledger = Ledger(Path(directory) / 'events.jsonl', 'code')
        ledger.append({'key': 'game', 'status': 'ok', 'capture': recovered, 'original_capture': original,
            'recovered_url': recovered['url'], 'recovery': [{'schedule_url': schedule}],
            'recovery_captures': [authorization], 'context_hash': hashlib.sha256(encode(game).encode()).hexdigest(), **changes})
        return ledger, game, {row['requested_url']: row for row in (original, recovered, authorization)}

    def test_changed_school_schedule_cannot_reuse_a_recovered_pass(self):
        with TemporaryDirectory() as directory:
            ledger, game, captures = self.checkpoint(directory)
            with patch('league.management.commands.audit_game_sources.source_capture', side_effect=lambda url, root: captures[url]):
                self.assertTrue(can_resume(ledger, 'game', game, directory))
                schedule = ledger.latest['game']['recovery_captures'][0]['requested_url']
                captures[schedule] = {**captures[schedule], 'sha256': 'changed-schedule-body'}
                self.assertFalse(can_resume(ledger, 'game', game, directory))

    def test_legacy_recovered_pass_without_schedule_capture_needs_revalidation(self):
        with TemporaryDirectory() as directory:
            ledger, game, captures = self.checkpoint(directory, recovery_captures=[])
            with patch('league.management.commands.audit_game_sources.source_capture', side_effect=lambda url, root: captures[url]):
                self.assertFalse(can_resume(ledger, 'game', game, directory))

    def test_no_recovery_mode_cannot_resume_an_alternate_source_result(self):
        with TemporaryDirectory() as directory:
            ledger, game, captures = self.checkpoint(directory)
            with patch('league.management.commands.audit_game_sources.source_capture', side_effect=lambda url, root: captures[url]):
                self.assertFalse(can_resume(ledger, 'game', game, directory, no_recovery=True))

    def test_source_capture_rejects_a_cache_pointer_for_another_requested_url(self):
        with TemporaryDirectory() as directory:
            url = 'https://school.example.edu/box/1'
            metadata = capture_source(b'public response', url=url, directory=directory)
            index = Path(directory) / ('url-' + hashlib.sha256(canonical_url(url).encode()).hexdigest() + '.index.json')
            index.write_text(json.dumps({'metadata': metadata['metadata_file'], 'requested_url': 'https://other.example.edu/box/2', 'final_url': url}), encoding='utf-8')
            with self.assertRaises(SourceError):
                source_capture(url, directory)

    def test_recovered_command_result_records_its_school_capture_and_rechecks_changes(self):
        Conference.objects.create(name='Audit review', slug='audit-review')
        with TemporaryDirectory() as directory:
            _, base, snapshots = self.checkpoint(directory)
            recovered = 'https://school.example.edu/box/2'
            schedule = 'https://school.example.edu/sports/baseball/schedule/2026?grid=true'
            game = {**base, 'status': 'FINAL', 'date': dt.date(2026, 3, 1), 'source_event_id': 'audit-review:baseball:1',
                    'home_team_name': 'Home', 'away_team_name': 'Away', 'away_score': 1, 'game_number': 1}
            parsed = {'totals': {}, 'hitting': {'Home': [{}]}, 'pitching': {'Away': [{}]}}

            def read(context, options, *, phase, content_sink):
                if context['box_score_url'] == base['box_score_url']:
                    raise SourceError('Primary box does not validate.')
                content_sink(b'<html>captured alternate</html>')
                return parsed

            filename = Path(directory) / 'command-audit.json'
            options = {'conference': ['audit-review'], 'season': 2026, 'sport': 'baseball', 'capture_dir': directory,
                       'report': str(filename), 'stdout': io.StringIO()}
            with patch('league.management.commands.audit_game_sources.discover_games', return_value=[game]), \
                    patch('league.management.commands.audit_game_sources.source_capture', side_effect=lambda url, root: snapshots.get(url)), \
                    patch('league.management.commands.audit_game_sources.read_game', side_effect=read) as reader, \
                    patch('league.management.commands.audit_game_sources.iter_boxscore_recoveries', return_value=[{'box_score_url': recovered, 'provenance': [{'schedule_url': schedule}]}]), \
                    patch('league.management.commands.audit_game_sources.compare_published_totals', return_value={}), \
                    patch('league.management.commands.audit_game_sources.prepare_game_logs', return_value={'hitting': [], 'pitching': [], 'omitted_teams': []}):
                call_command('audit_game_sources', **options)
                report = json.loads(filename.read_text())
                self.assertEqual(report['outcomes'][0]['recovery_captures'], [snapshots[schedule]])
                call_command('audit_game_sources', **options)
                self.assertEqual(reader.call_count, 2)
                snapshots[schedule] = {**snapshots[schedule], 'sha256': 'new authorization bytes'}
                call_command('audit_game_sources', **options)
                self.assertEqual(reader.call_count, 4)
            self.assertFalse(Player.objects.exists())


class ScheduleSnapshotConflictTests(TestCase):
    def test_actual_liberty_wheaton_host_conflict_preserves_the_rest_of_the_feed(self):
        root = Path(__file__).parent / 'source_fixtures' / 'game_coverage2026'
        manifest = json.loads((root / 'manifest.json').read_text())
        feed = next(feed for feed in manifest['discovery'] if feed['conference'] == 'liberty' and feed['sport'] == 'baseball')
        body, _ = read_capture(root / manifest['captures'][feed['calendar_api_url']]['metadata'])
        games = parse_calendar_json(body, conference_slug='liberty', source_url=feed['calendar_url'], sport='baseball',
            start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31))
        conference = Conference.objects.create(name='Liberty', slug='liberty')
        RealTeam.objects.create(name='Wheaton College (Mass.)', abbreviation='WHEATONMA', aliases=['Wheaton (Mass.)'],
            roster_url='https://wheatoncollegelyons.com/sports/baseball/roster/2026')
        RealTeam.objects.create(name='Wesleyan University', abbreviation='WES', roster_url='https://athletics.wesleyan.edu/sports/baseball/roster/2026')
        errors = []
        result = store_schedule(conference, games, complete=True, sport='baseball', start=dt.date(2026, 1, 1),
            end=dt.date(2026, 12, 31), source_errors=errors)
        self.assertIn('liberty:baseball:67921', result['quarantined_events'])
        self.assertGreater(result['created'], 300)
        self.assertFalse(ScheduledGame.objects.filter(source_event_id='liberty:baseball:67921').exists())
        self.assertEqual(result['removals_blocked'], 'quarantined_source_records')

    def scenario(self):
        conference = Conference.objects.create(name='Snapshot review', slug='snapshot-review')
        first = RealTeam.objects.create(name='First College', abbreviation='FIRST', roster_url='https://first.example.edu/roster')
        RealTeam.objects.create(name='Second College', abbreviation='SECOND', roster_url='https://second.example.edu/roster')
        day = dt.date(2026, 3, 1)
        stale = ScheduledGame.objects.create(conference=conference, sport='baseball', date=day,
            source_event_id='snapshot-review:baseball:old', home_team_name='Home', away_team_name='Away')
        game = {'source_event_id': 'snapshot-review:baseball:new', 'sport': 'baseball', 'date': day,
            'home_team_name': first.name, 'away_team_name': 'External Opponent', 'status': 'UPCOMING',
            'home_source': {'athletics_url': 'https://second.example.edu'}}
        return conference, day, stale, game

    def test_known_school_host_conflict_aborts_upserts_and_omission_removals(self):
        conference, day, stale, game = self.scenario()
        healthy = {**game, 'source_event_id': 'snapshot-review:baseball:healthy', 'home_source': {'athletics_url': 'https://first.example.edu'}}
        with self.assertRaises(TeamIdentityConflict):
            store_schedule(conference, [healthy, game], complete=True, sport='baseball', start=day, end=day)
        stale.refresh_from_db()
        self.assertEqual(stale.status, 'UPCOMING')
        self.assertEqual(ScheduledGame.objects.count(), 1)

    def test_collected_conflict_updates_healthy_rows_and_blocks_all_removals(self):
        conference, day, stale, game = self.scenario()
        bad = ScheduledGame.objects.create(conference=conference, source_event_id=game['source_event_id'], sport='baseball',
            date=day, home_team_name='First College', away_team_name='External Opponent', status='FINAL', home_score=3, away_score=1,
            source_details={'display_fixture_key': 'v1:' + 'a' * 64, 'preserved': 'yes'})
        healthy = {**game, 'source_event_id': 'snapshot-review:baseball:healthy', 'home_source': {'athletics_url': 'https://first.example.edu'}}
        errors = []
        result = store_schedule(conference, [game, healthy], complete=True, sport='baseball', start=day, end=day, source_errors=errors)
        self.assertEqual((result['created'], result['removed'], len(errors)), (1, 0, 1))
        self.assertEqual(result['removals_blocked'], 'quarantined_source_records')
        self.assertEqual(result['quarantined_events'], [game['source_event_id']])
        bad.refresh_from_db()
        stale.refresh_from_db()
        self.assertEqual(bad.status, 'FINAL')
        self.assertNotIn('display_fixture_key', bad.source_details)
        self.assertEqual(bad.source_details['preserved'], 'yes')
        self.assertEqual(bad.source_details['identity_quarantine']['blocked_display_keys'], ['v1:' + 'a' * 64])
        self.assertEqual(stale.status, 'UPCOMING')
        corrected = {**game, 'home_source': {'athletics_url': 'https://first.example.edu'},
                     'source_details': {'display_fixture_key': 'v1:' + 'a' * 64}}
        store_schedule(conference, [corrected], source_errors=[])
        bad.refresh_from_db()
        self.assertNotIn('identity_quarantine', bad.source_details)
        self.assertEqual(bad.source_details['display_fixture_key'], 'v1:' + 'a' * 64)

    def test_dry_run_collects_the_same_conflict_without_changing_rows(self):
        conference, day, _, game = self.scenario()
        before = list(ScheduledGame.objects.values())
        errors = []
        result = schedule_snapshot_plan(conference, [game], sport='baseball', start=day, end=day, source_errors=errors)
        self.assertEqual((result['quarantined_events'], len(errors)), ([game['source_event_id']], 1))
        self.assertEqual(result['removals_blocked'], 'quarantined_source_records')
        self.assertEqual(before, list(ScheduledGame.objects.values()))

    def test_schedule_command_reports_the_conflict_and_commits_the_healthy_game(self):
        conference, day, stale, game = self.scenario()
        healthy = {**game, 'source_event_id': 'snapshot-review:baseball:healthy', 'home_source': {'athletics_url': 'https://first.example.edu'}}
        with TemporaryDirectory() as directory, patch('league.management.commands.scrape_schedule.discover_games', return_value=[game, healthy]):
            filename = Path(directory) / 'schedule.json'
            with self.assertRaises(CommandError):
                call_command('scrape_schedule', conference=[conference.slug], season=2026, sport='baseball',
                    start_date=day.isoformat(), end_date=day.isoformat(), report=str(filename), stdout=io.StringIO())
            report = json.loads(filename.read_text())
        self.assertEqual(report['failures'], 1)
        self.assertEqual((report['sources'][0]['validated_games'], report['sources'][0]['quarantined_events']), (1, [game['source_event_id']]))
        self.assertTrue(ScheduledGame.objects.filter(source_event_id=healthy['source_event_id']).exists())
        stale.refresh_from_db()
        self.assertEqual(stale.status, 'UPCOMING')

    def test_stats_command_still_checks_healthy_boxes_after_schedule_conflict(self):
        conference, day, stale, game = self.scenario()
        game.update(status='FINAL', home_score=3, away_score=1, box_score_url='https://first.example.edu/bad-box')
        healthy = {**game, 'source_event_id': 'snapshot-review:baseball:healthy', 'box_score_url': 'https://first.example.edu/good-box',
                   'home_source': {'athletics_url': 'https://first.example.edu'}}
        with TemporaryDirectory() as directory, \
                patch('league.management.commands.scrape_stats.discover_games', return_value=[game, healthy]), \
                patch('league.management.commands.scrape_stats.read_game', return_value={}) as reader, \
                patch('league.management.commands.scrape_stats.prepare_game_logs', return_value={'hitting': [], 'pitching': [], 'omitted_teams': []}), \
                patch('league.management.commands.scrape_stats.store_game', return_value={'skipped': 0, 'lines': 0}) as stored:
            filename = Path(directory) / 'stats.json'
            with self.assertRaises(CommandError):
                call_command('scrape_stats', conference=[conference.slug], season=2026, sport='baseball',
                    start_date=day.isoformat(), end_date=day.isoformat(), report=str(filename), stdout=io.StringIO(), stderr=io.StringIO())
            report = json.loads(filename.read_text())
        self.assertEqual(report['failures'], 1)
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(stored.call_count, 1)
        self.assertEqual(reader.call_args.args[0]['source_event_id'], healthy['source_event_id'])
        outcomes = {row['event']: row for row in report['games']}
        self.assertEqual(outcomes[healthy['source_event_id']]['status'], 'ok')
        self.assertEqual((outcomes[game['source_event_id']]['status'], outcomes[game['source_event_id']]['phase']), ('error', 'schedule_identity'))
        stale.refresh_from_db()
        self.assertEqual(stale.status, 'UPCOMING')
