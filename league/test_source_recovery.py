"""Recovery checks against the official Hobart 2026 season schedule."""
import datetime as dt
import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.source_recovery import parse_school_schedule, recover_boxscore
from league.sources import SourceError, canonical_url, capture_source, read_capture


FIXTURE = Path(__file__).parent / 'source_fixtures' / '2026' / 'eb01339d7d6047925c63d3769da7862002240d67a11ccb9071ffc59555374f81.source.json'
SCHEDULE_URL = 'https://hwsathletics.com/sports/baseball/schedule/2026?grid=true'
BOX_URL = 'https://hwsathletics.com/sports/baseball/stats/2026/university-of-mount-union/boxscore/32156'


class OfficialSchoolRecoveryTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.content, _ = read_capture(FIXTURE)

    def setUp(self):
        self.game = {'source_event_id': 'liberty:baseball:69307', 'date': dt.date(2026, 5, 16),
                     'sport': 'baseball', 'away_team_name': 'Mount Union', 'home_team_name': 'Hobart College',
                     'away_score': 1, 'home_score': 10, 'game_number': 1, 'box_score_url': '',
                     'away_source': {'aliases': []}, 'home_source': {'aliases': ['Hobart', 'HOB']}}

    def recover(self, game=None, content=None):
        with patch('league.source_recovery.fetch_source', return_value=content if content is not None else self.content), \
             patch('league.source_recovery._school_urls', side_effect=lambda game, side: [SCHEDULE_URL] if side == 'home' else []):
            return recover_boxscore(game or self.game)

    def test_real_missing_conference_link_recovers_from_exact_school_result(self):
        recovered = self.recover()
        self.assertEqual(recovered['box_score_url'], BOX_URL)
        evidence = recovered['provenance'][0]
        self.assertEqual(evidence['schedule_url'], SCHEDULE_URL)
        self.assertEqual(evidence['date'], '2026-05-16')
        self.assertEqual((evidence['school_score'], evidence['opponent_score']), (10, 1))
        self.assertEqual(evidence['game_number'], 1)

    def test_refresh_rechecks_the_official_school_schedule(self):
        with patch('league.source_recovery.fetch_source', return_value=self.content) as fetch, \
             patch('league.source_recovery._school_urls', return_value=[SCHEDULE_URL]):
            recovered = recover_boxscore(self.game, capture_dir='review-cache', refresh=True)
        self.assertEqual(recovered['box_score_url'], BOX_URL)
        fetch.assert_called_once_with(SCHEDULE_URL, capture_dir='review-cache', refresh=True, expected_hosts={'hwsathletics.com'})

    def test_same_year_foreign_redirect_cannot_authorize_box_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            metadata = capture_source(self.content, url='https://foreign.example.edu/sports/baseball/schedule/2026', directory=directory)
            index = Path(directory) / ('url-' + hashlib.sha256(canonical_url(SCHEDULE_URL).encode()).hexdigest() + '.index.json')
            index.write_text(json.dumps({'metadata': metadata['metadata_file'], 'requested_url': SCHEDULE_URL,
                                         'final_url': metadata['url']}), encoding='utf-8')
            with patch('league.source_recovery._school_urls', side_effect=lambda game, side: [SCHEDULE_URL] if side == 'home' else []), \
                    patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected DNS')):
                self.assertIsNone(recover_boxscore(self.game, capture_dir=directory))

    def test_another_opponent_on_the_same_day_is_not_a_doubleheader(self):
        rows = parse_school_schedule(self.content, source_url=SCHEDULE_URL, season=2026, sport='baseball')
        may16 = [row for row in rows if row['date'] == self.game['date']]
        self.assertEqual([row['opponent'] for row in may16], ['Salisbury University', 'University of Mount Union'])
        self.assertEqual(self.recover()['box_score_url'], BOX_URL)

    def test_recovery_never_rewrites_conflicting_fixture_identity(self):
        for changes in ({'date': dt.date(2026, 5, 17)}, {'away_team_name': 'Plattsburgh'},
                        {'home_score': 11}, {'away_score': None}, {'game_number': 2}):
            with self.subTest(changes=changes):
                self.assertIsNone(self.recover({**self.game, **changes}))

    def test_existing_failed_url_is_not_returned_as_recovery(self):
        self.assertIsNone(self.recover({**self.game, 'box_score_url': BOX_URL}))

    def test_source_requires_the_requested_sport_and_season(self):
        for season, sport in ((2027, 'baseball'), (2026, 'softball')):
            with self.subTest(season=season, sport=sport):
                with self.assertRaises(SourceError):
                    parse_school_schedule(self.content, source_url=SCHEDULE_URL, season=season, sport=sport)

    def test_result_decision_must_agree_with_final_scores(self):
        soup = BeautifulSoup(self.content, 'html.parser')
        row = next(row for row in soup.select('tr.sidearm-schedule-game') if '/boxscore/32156' in str(row))
        cells = row.find_all('td', recursive=False)
        cells[8].string = 'L, 10-1'
        with self.assertRaises(SourceError):
            parse_school_schedule(str(soup), source_url=SCHEDULE_URL, season=2026, sport='baseball')

    def test_doubleheader_recovery_uses_chronological_game_number(self):
        game = {**self.game, 'date': dt.date(2026, 2, 20), 'away_team_name': 'Hanover College',
                'away_score': 3, 'home_score': 5, 'game_number': 2}
        recovered = self.recover(game)
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered['provenance'][0]['game_number'], 2)
        self.assertIsNone(self.recover({**game, 'game_number': 1}))

    def test_recovery_does_not_accept_unknown_doubleheader_times(self):
        soup = BeautifulSoup(self.content, 'html.parser')
        for row in soup.select('tr.sidearm-schedule-game'):
            cells = row.find_all('td', recursive=False)
            if cells and 'February 20, 2026' in cells[0].get_text():
                cells[1].string = 'TBA'
        game = {**self.game, 'date': dt.date(2026, 2, 20), 'away_team_name': 'Hanover College',
                'away_score': 3, 'home_score': 5, 'game_number': 2}
        self.assertIsNone(self.recover(game, str(soup)))

    def test_schedule_fetch_failure_leaves_original_fixture_unresolved(self):
        with patch('league.source_recovery.fetch_source', side_effect=SourceError('blocked source')):
            self.assertIsNone(recover_boxscore(self.game))
