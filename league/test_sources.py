import copy
import datetime as dt
import json
import tempfile
from pathlib import Path

from django.test import SimpleTestCase, TestCase
from django.core.management import call_command
from unittest.mock import patch
import os

from league.ingestion import prepare_game_logs, resolve_team, store_game, store_schedule
from league.catalog_discovery import discover_roster_source, parse_standings, standings_for_season
from league.management.commands.backtest_sources import replay_manifest
from league.management.commands.sync_rosters import store_roster, roster_difference
from league.models import Conference, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam, ScheduledGame
from league.sources import SourceError, canonical_url, capture_source, fetch_source, match_name, parse_boxscore, parse_calendar_json, parse_outs, parse_position, parse_roster, read_capture
from league.management.commands.restore_source_cache import restore_cache


FIXTURE_ROOT = Path(__file__).parent / 'source_fixtures' / '2026'


class CapturedSourceTests(SimpleTestCase):
    def test_team_display_fallback_rejects_conflicting_geographic_qualifiers(self):
        from league.sources import _team_label
        teams = {'Trinity University (TX)': ['Trinity'], 'Other College': []}
        self.assertEqual(_team_label('Trinity (Texas) 1', teams), 'Trinity University (TX)')
        self.assertEqual(_team_label("Saint Mary's (Minn.) 10", {"Saint Mary's (MN)": [], 'Other College': []}), "Saint Mary's (MN)")
        with self.assertRaisesMessage(SourceError, 'Cannot identify'):
            _team_label('Trinity (Conn.) 1', teams)
        teams = {'Johnson & Wales (RI)': ['Johnson & Wales'], 'Other College': []}
        with self.assertRaisesMessage(SourceError, 'Cannot identify'):
            _team_label('Johnson & Wales (Charlotte) 1', teams)

    def test_school_name_alias_keeps_jwu_campuses_separate(self):
        event = {'id': 1, 'date': '2026-03-01T12:00:00', 'location_indicator': 'H',
                 'school': {'title': 'Clark University'}, 'opponent': {'title': 'Johnson & Wales (N.C.)'}}
        game = parse_calendar_json(json.dumps([event]), conference_slug='test', source_url='https://example.org',
                                   start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31))[0]
        self.assertIn('Johnson & Wales (Charlotte)', game['away_source']['aliases'])
        event['opponent']['title'] = 'Johnson & Wales (RI)'
        game = parse_calendar_json(json.dumps([event]), conference_slug='test', source_url='https://example.org',
                                   start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31))[0]
        self.assertNotIn('Johnson & Wales (Charlotte)', game['away_source']['aliases'])

    def test_statcrew_truncation_with_long_given_name_is_unique(self):
        player = {'first_name': 'Christian', 'last_name': 'Clark'}
        self.assertEqual(match_name('Christian', 'Cl', [player]), player)
        with self.assertRaisesMessage(SourceError, 'Ambiguous truncated'):
            match_name('Christian', 'Cl', [player, {'first_name': 'Christian', 'last_name': 'Cline'}])
        self.assertIsNone(match_name('Christian', 'C', [player]))
        compound = {'first_name': 'Ashleigh', 'last_name': 'von der Linden'}
        self.assertEqual(match_name('Ashleigh', 'von der Lin', [compound]), compound)
        self.assertIsNone(match_name('Ashleigh', 'von der Li', [compound]))

    def test_explicit_two_letter_initials_distinguish_same_surname(self):
        players = [{'first_name': 'Gricelda', 'last_name': 'Castro'}, {'first_name': 'Gwen', 'last_name': 'Castro'}]
        self.assertEqual(match_name('Gr.', 'Castro', players), players[0])
        self.assertEqual(match_name('Gw.', 'Castro', players), players[1])
        with self.assertRaisesMessage(SourceError, 'Ambiguous player initial'):
            match_name('G.', 'Castro', players)
        self.assertIsNone(match_name('Gr', 'Castro', players))

    def calendar_event(self, *, event_id, complete=True, opponent='Away College'):
        return {'id': event_id, 'date': '2026-03-01T12:00:00', 'location_indicator': 'H',
                'school': {'title': 'Home College'}, 'opponent': {'title': opponent},
                'sport': {'global_sport_shortname': 'baseball'},
                'result': {'team_score': '2', 'opponent_score': '1'} if complete else None}

    def test_final_unknown_participant_has_explicit_error_and_valid_siblings_continue(self):
        good = self.calendar_event(event_id=1)
        bad = self.calendar_event(event_id=2, opponent=None)
        options = {'conference_slug': 'test', 'source_url': 'https://example.org/calendar',
                   'start': dt.date(2026, 1, 1), 'end': dt.date(2026, 12, 31)}
        with self.assertRaisesMessage(SourceError, 'participant identity'):
            parse_calendar_json(json.dumps([good, bad]), **options)
        errors = []
        games = parse_calendar_json(json.dumps([good, bad]), errors=errors, **options)
        self.assertEqual(len(games), 1)
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]['source_id'], 2)

    def test_official_2026_sources_replay_without_network_or_database(self):
        report = replay_manifest(FIXTURE_ROOT / 'manifest.json')
        self.assertEqual(report['failed'], 0, report)
        self.assertGreaterEqual(report['passed'], 40)

    def test_capture_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            metadata = capture_source(b'roster', url='https://example.org/roster', directory=directory)
            (Path(directory) / metadata['file']).write_bytes(b'changed')
            with self.assertRaisesMessage(SourceError, 'checksum'):
                read_capture(Path(directory) / (metadata['sha256'] + '.source.json'))

    def test_identical_bodies_keep_separate_source_url_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            first = capture_source(b'[]', url='https://example.org/season/2026', directory=directory, content_type='application/json')
            second = capture_source(b'[]', url='https://example.org/season/2027', directory=directory, content_type='application/json')
            self.assertNotEqual(first['metadata_file'], second['metadata_file'])
            self.assertEqual(read_capture(Path(directory) / first['metadata_file'])[1]['url'], first['url'])
            self.assertEqual(read_capture(Path(directory) / second['metadata_file'])[1]['url'], second['url'])

    def test_restored_capture_cache_runs_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            url = 'https://example.org/calendar?year=2026'
            metadata = capture_source(b'[]', url=url, directory=root, content_type='application/json')
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({'captures': {url: {'metadata': metadata['metadata_file'], 'final_url': url}}}))
            cache = root / 'cache'
            self.assertEqual(restore_cache(manifest, cache), 1)
            with patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}), patch('league.sources._public_url', side_effect=AssertionError('Network used')):
                self.assertEqual(fetch_source(url, capture_dir=cache), b'[]')
                with self.assertRaisesMessage(SourceError, 'offline source mode'):
                    fetch_source('https://example.org/missing', capture_dir=cache)

    def test_source_url_keeps_encoded_identity_and_doubleheader_parameters(self):
        one = canonical_url('https://example.org/box?id=a%2Fb%2Bc&game=1&utm_source=x#stats')
        two = canonical_url('https://example.org/box?id=a%2Fb%2Bc&game=2')
        self.assertIn('id=a%2Fb%2Bc', one)
        self.assertNotEqual(one, two)
        self.assertNotIn('utm_source', one)

    def test_baseball_outs_never_use_decimal_innings(self):
        self.assertEqual(parse_outs('6.2'), 20)
        for invalid in ('6.3', 'NaN', '-1', '', '1.10'):
            with self.assertRaises(SourceError):
                parse_outs(invalid)

    def test_positions_include_softball_designated_player_and_named_infield(self):
        self.assertEqual(parse_position('DP'), 'IF')
        self.assertEqual(parse_position('First Base'), 'IF')
        self.assertEqual(parse_position('OF/RHP'), 'P')
        with self.assertRaises(SourceError):
            parse_position('R/R')

    def test_initial_and_suffix_matching_rejects_ambiguous_names(self):
        players = [{'first_name': 'John', 'last_name': 'Collins'}, {'first_name': 'Jack', 'last_name': 'Collins'}]
        with self.assertRaisesMessage(SourceError, 'Ambiguous'):
            match_name('J.', 'Collins', players)
        self.assertEqual(match_name('Stephen', 'Walker', [{'first_name': 'Stephen', 'last_name': 'Walker III'}])['first_name'], 'Stephen')
        self.assertIsNone(match_name('Jack', 'Collins', [{'first_name': 'John', 'last_name': 'Collins'}]))

    def test_statcrew_truncation_is_limited_to_fixed_width_names(self):
        players = [{'first_name': 'Connor', 'last_name': 'Schmiedlin'}]
        self.assertEqual(match_name('C.', 'Schmiedli', players), players[0])
        self.assertIsNone(match_name('C.', 'Schm', players))

    def test_roster_must_match_requested_sport_and_season(self):
        manifest = json.loads((FIXTURE_ROOT / 'manifest.json').read_text())
        case = next(case for case in manifest['cases'] if case['kind'] == 'roster')
        content, metadata = read_capture(FIXTURE_ROOT / case['capture'])
        with self.assertRaisesMessage(SourceError, '2027'):
            parse_roster(content, source_url=metadata['url'], season=2027)
        with self.assertRaisesMessage(SourceError, 'softball'):
            parse_roster(content, source_url=metadata['url'], season=2026, sport='softball')

    def test_unknown_positions_require_explicit_ineligible_mode(self):
        content = '<title>2027 Baseball Roster</title><table><thead><tr><th>Name</th><th>Pos.</th></tr></thead><tbody><tr><td><a href="/player/42">John Smith</a></td><td></td></tr></tbody></table>'
        with self.assertRaises(SourceError):
            parse_roster(content, source_url='https://example.org/roster', season=2027)
        rows = parse_roster(content, source_url='https://example.org/roster', season=2027, allow_unknown_positions=True)
        self.assertEqual(rows[0]['position'], 'UNK')
        with self.assertRaisesMessage(SourceError, 'staff classification'):
            parse_roster(content.replace('<td></td>', '<td>Asst.</td>'), source_url='https://example.org/roster', season=2027,
                         allow_unknown_positions=True)

    def test_boxscore_date_must_match_calendar_date(self):
        manifest = json.loads((FIXTURE_ROOT / 'manifest.json').read_text())
        case = next(case for case in manifest['cases'] if case['kind'] == 'boxscore')
        content, metadata = read_capture(FIXTURE_ROOT / case['capture'])
        with self.assertRaisesMessage(SourceError, 'differs from calendar'):
            parse_boxscore(content, teams=case['teams'], game_date=dt.date(2027, 1, 1))

    def test_missing_pitching_hr_column_is_derived_from_official_play_events(self):
        manifest = json.loads((FIXTURE_ROOT / 'manifest.json').read_text())
        case = next(case for case in manifest['cases'] if case['name'] == 'liberty baseball boxscore 2026-03-29 1')
        content, _ = read_capture(FIXTURE_ROOT / case['capture'])
        parsed = parse_boxscore(content, teams=case['teams'])
        pitcher = next(row for row in parsed['pitching']['St. Lawrence University'] if row['last_name'] == 'Zuhlsdorf')
        self.assertEqual(pitcher['hr'], 1)
        self.assertEqual(sum(row['hr'] for row in parsed['pitching']['St. Lawrence University']), 1)

    def test_unattributable_hr_allowed_is_reported_instead_of_zero(self):
        from bs4 import BeautifulSoup
        manifest = json.loads((FIXTURE_ROOT / 'manifest.json').read_text())
        case = next(case for case in manifest['cases'] if case['name'] == 'liberty baseball boxscore 2026-03-29 1')
        content, _ = read_capture(FIXTURE_ROOT / case['capture'])
        soup = BeautifulSoup(content, 'html.parser')
        for table in soup.select('table'):
            if table.caption and ('Top of ' in table.caption.get_text() or 'Bottom of ' in table.caption.get_text()):
                table.decompose()
        with self.assertRaisesMessage(SourceError, 'play-by-play attributes'):
            parse_boxscore(str(soup), teams=case['teams'])

    def test_future_season_discovery_rejects_unpublished_standings(self):
        conference = Conference(name='Test', slug='test', website_url='https://example.org')
        with patch('league.catalog_discovery.fetch_source', return_value=b'<title>2026 Baseball Standings</title>'):
            with self.assertRaisesMessage(SourceError, 'No published 2027'):
                standings_for_season(conference, season=2027, sport='baseball')

    def test_roster_discovery_follows_school_navigation_and_validates_year(self):
        roster = b'<title>2027 Softball Roster</title><table><thead><tr><th>Name</th><th>Pos.</th></tr></thead><tbody><tr><td><a href="/players/42">Jane Doe</a></td><td>P</td></tr></tbody></table>'
        landing = b'<a href="/teams/softball/2027/players">Softball Roster</a>'
        def source(url, **kwargs):
            if url == 'https://school.example/sports/softball':
                return landing
            if url == 'https://school.example/teams/softball/2027/players':
                return roster
            raise SourceError('Route missing')
        with patch('league.catalog_discovery.fetch_source', side_effect=source):
            discovered = discover_roster_source(athletics_url='https://school.example', existing_url='', season=2027, sport='softball')
            self.assertEqual(discovered['players'], 1)
            self.assertEqual(discovered['url'], 'https://school.example/teams/softball/2027/players')


class CatalogImportTests(TestCase):
    def test_official_host_precedes_legacy_opponent_alias(self):
        self.away.roster_url = 'https://real-school.example/sports/baseball/roster/2026'
        self.away.save(update_fields=['roster_url'])
        old = RealTeam.objects.create(name='Old display', abbreviation='OLD', aliases=['Publisher display'])
        self.assertEqual(resolve_team('Old display', sport='baseball', athletics_url='https://www.real-school.example'), self.away)
        self.assertEqual(resolve_team('Publisher display', sport='baseball'), old)
        softball = RealTeam.objects.create(name='Same school softball', abbreviation='SOFT', sport='softball', roster_url=self.away.roster_url)
        self.assertEqual(resolve_team('Old display', sport='softball', athletics_url='https://real-school.example'), softball)

    def test_schedule_does_not_create_unknown_or_merge_ambiguous_opponents(self):
        first = RealTeam.objects.create(name='One external', abbreviation='EXT1', aliases=['Shared display'])
        second = RealTeam.objects.create(name='Other external', abbreviation='EXT2', aliases=['Shared display'])
        count = RealTeam.objects.count()
        base = {**self.game, 'source_event_id': 'test:baseball:7', 'game_time': '', 'status': 'FINAL'}
        store_schedule(self.conference, [{**base, 'away_team_name': 'Shared display'},
                                         {**base, 'source_event_id': 'test:baseball:8', 'away_team_name': 'Unverified external'}])
        self.assertEqual(RealTeam.objects.count(), count)
        self.assertEqual(ScheduledGame.objects.count(), 2)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.aliases, ['Shared display'])
        self.assertEqual(second.aliases, ['Shared display'])

    def setUp(self):
        self.conference = Conference.objects.create(name='Test Conference', slug='test', website_url='https://example.org')
        self.away = RealTeam.objects.create(name='Away College', abbreviation='AWAY', conference=self.conference)
        self.home = RealTeam.objects.create(name='Home College', abbreviation='HOME', conference=self.conference)
        self.player = Player.objects.create(first_name='John', last_name='Smith', position='P', real_team=self.away, season=2026)
        self.game = {'date': dt.date(2026, 3, 1), 'away_team_name': self.away.name, 'home_team_name': self.home.name,
                     'game_number': 1, 'box_score_url': 'https://example.org/game/1', 'away_score': 1, 'home_score': 0,
                     'sport': 'baseball'}

    def test_dry_run_creates_no_game_or_stats(self):
        prepared = {'hitting': [(self.player, {'ab': 1})], 'pitching': [(self.player, {'outs': 3})]}
        result = store_game(self.game, prepared, dry_run=True)
        self.assertEqual(result['lines'], 2)
        self.assertFalse(RealGame.objects.exists())
        self.assertFalse(HittingGameLog.objects.exists())
        self.assertFalse(PitchingGameLog.objects.exists())

    def test_partial_import_can_add_missing_team_or_stat_type(self):
        prepared = {'hitting': [(self.player, {'ab': 1})], 'pitching': []}
        store_game(self.game, prepared)
        store_game(self.game, {'hitting': [(self.player, {'ab': 1})], 'pitching': [(self.player, {'outs': 3})]})
        self.assertEqual(RealGame.objects.count(), 1)
        self.assertEqual(PitchingGameLog.objects.get().outs, 3)
        self.assertEqual(store_game(self.game, {'hitting': [(self.player, {'ab': 1})], 'pitching': [(self.player, {'outs': 3})]})['skipped'], 1)

    def test_same_row_count_does_not_hide_corrected_official_stats(self):
        store_game(self.game, {'hitting': [(self.player, {'ab': 1})], 'pitching': []})
        result = store_game(self.game, {'hitting': [(self.player, {'ab': 3})], 'pitching': []})
        self.assertEqual(result['skipped'], 0)
        self.assertEqual(HittingGameLog.objects.get(player=self.player).ab, 3)

    def test_identical_lines_repair_missing_or_incorrect_winner_and_corrected_tie(self):
        prepared = {'hitting': [(self.player, {'ab': 1})], 'pitching': [(self.player, {'outs': 3})]}
        store_game(self.game, prepared)
        original = RealGame.objects.get()
        for stale_winner in (None, self.home):
            RealGame.objects.filter(pk=original.pk).update(winner=stale_winner)
            self.assertEqual(store_game(self.game, prepared)['skipped'], 0)
            self.assertEqual(RealGame.objects.get().winner_id, self.away.pk)
        tied = {**self.game, 'home_score': 1}
        self.assertEqual(store_game(tied, prepared)['skipped'], 0)
        self.assertIsNone(RealGame.objects.get().winner_id)
        self.assertEqual(store_game(tied, prepared)['skipped'], 1)
        self.assertEqual(RealGame.objects.get().pk, original.pk)
        self.assertEqual((HittingGameLog.objects.count(), PitchingGameLog.objects.count()), (1, 1))

    def test_default_complete_import_removes_replaced_identity_and_keeps_opponent(self):
        stale = Player.objects.create(first_name='Stale', last_name='Name', position='C', real_team=self.away, season=2026)
        opponent = Player.objects.create(first_name='Opponent', last_name='Batter', position='C', real_team=self.home, season=2026)
        store_game(self.game, {'hitting': [(stale, {'ab': 1}), (opponent, {'ab': 2})], 'pitching': []})
        store_game(self.game, {'hitting': [(self.player, {'ab': 3})], 'pitching': []})
        self.assertFalse(HittingGameLog.objects.filter(player=stale).exists())
        self.assertTrue(HittingGameLog.objects.filter(player=opponent).exists())

    def test_forced_complete_team_import_replaces_stale_rows_and_keeps_omitted_opponent(self):
        stale = Player.objects.create(first_name='Incorrect', last_name='Identity', position='C', real_team=self.away, season=2026)
        opponent = Player.objects.create(first_name='Opponent', last_name='Batter', position='C', real_team=self.home, season=2026)
        store_game(self.game, {'hitting': [(stale, {'ab': 1}), (opponent, {'ab': 2})], 'pitching': []})
        result = store_game(self.game, {'hitting': [(self.player, {'ab': 3})], 'pitching': [(self.player, {'outs': 3})]}, force=True)
        self.assertEqual(result['removed_stale_logs'], 1)
        self.assertFalse(HittingGameLog.objects.filter(player=stale).exists())
        self.assertEqual(HittingGameLog.objects.get(player=opponent).ab, 2)
        self.assertEqual(HittingGameLog.objects.get(player=self.player).ab, 3)

    def test_different_doubleheader_urls_remain_distinct_games(self):
        prepared = {'hitting': [(self.player, {'ab': 1})], 'pitching': [(self.player, {'outs': 3})]}
        store_game(self.game, prepared)
        second = {**self.game, 'game_number': 2, 'box_score_url': 'https://example.org/game/2'}
        store_game(second, prepared)
        self.assertEqual(RealGame.objects.count(), 2)
        self.assertEqual(HittingGameLog.objects.count(), 2)

    def test_unmatched_row_rejects_whole_game(self):
        parsed = {'hitting': {self.away.name: [{'first_name': 'Unknown', 'last_name': 'Player', 'ab': 1}]},
                  'pitching': {self.away.name: [{'first_name': 'John', 'last_name': 'Smith', 'outs': 3}]}}
        with self.assertRaisesMessage(SourceError, 'game not imported'):
            prepare_game_logs(parsed, game_date=self.game['date'], sport='baseball')
        self.assertFalse(RealGame.objects.exists())

    def test_roster_source_identity_is_scoped_to_team_and_season(self):
        first = {'first_name': 'Jane', 'last_name': 'Doe', 'position': 'OF', 'season': 2026,
                 'source_id': '42', 'source_url': 'https://example.org/roster/jane/42', 'photo_url': '', 'class_year': 'JR'}
        store_roster(self.away, [first])
        store_roster(self.away, [{**first, 'season': 2027, 'class_year': 'SR'}])
        store_roster(self.home, [first])
        self.assertEqual(Player.objects.filter(source_id='42').count(), 3)
        store_roster(self.away, [first])
        self.assertEqual(Player.objects.filter(source_id='42').count(), 3)

    def test_schedule_update_preserves_both_doubleheader_games(self):
        base = {'date': self.game['date'], 'away_team_name': self.away.name, 'home_team_name': self.home.name,
                'sport': 'baseball', 'game_time': '12:00 PM', 'status': 'UPCOMING', 'away_score': None,
                'home_score': None, 'box_score_url': '', 'game_number': 1, 'source_event_id': 'test:baseball:1'}
        second = {**base, 'source_event_id': 'test:baseball:2', 'game_number': 2, 'game_time': '3:00 PM'}
        store_schedule(self.conference, [base, second])
        store_schedule(self.conference, [{**base, 'status': 'FINAL', 'away_score': 1, 'home_score': 0}])
        self.assertEqual(ScheduledGame.objects.count(), 2)
        self.assertEqual(ScheduledGame.objects.get(source_event_id='test:baseball:2').status, 'UPCOMING')

    def test_upcoming_tba_never_creates_a_real_program_placeholder(self):
        event = {'id': 1, 'date': '2026-03-01T12:00:00', 'location_indicator': 'H',
                 'school': {'title': self.home.name}, 'opponent': {'title': None}, 'result': None}
        games = parse_calendar_json(json.dumps([event]), conference_slug='test', source_url='https://example.org',
                                    start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31))
        count = RealTeam.objects.count()
        store_schedule(self.conference, games)
        self.assertEqual(ScheduledGame.objects.get().away_team_name, 'TBA')
        self.assertEqual(RealTeam.objects.count(), count)

    def test_program_abbreviations_are_distinct_per_sport(self):
        softball = RealTeam.objects.create(name=self.away.name, abbreviation=self.away.abbreviation, sport='softball')
        self.assertNotEqual(softball.pk, self.away.pk)

    def test_future_season_source_bootstrap_never_seeds_membership(self):
        from io import StringIO
        from league.models import ConferenceMembership
        count = RealTeam.objects.count()
        call_command('setup_catalog', season=2027, sources_only=True, stdout=StringIO())
        self.assertEqual(RealTeam.objects.count(), count)
        self.assertFalse(ConferenceMembership.objects.exists())

    def test_complete_roster_reports_unverified_rows_without_deleting_history(self):
        source = [{'first_name': 'Jane', 'last_name': 'Doe', 'position': 'P', 'season': 2026,
                   'class_year': 'JR', 'source_id': '42', 'source_url': 'https://example.org/42', 'photo_url': ''}]
        result = store_roster(self.away, source, complete_source=True)
        self.assertEqual([row['id'] for row in result['unverified_database_players']], [self.player.pk])
        self.assertTrue(Player.objects.filter(pk=self.player.pk).exists())
