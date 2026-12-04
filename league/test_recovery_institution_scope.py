"""An alternate schedule cannot select a campus by coincident fixture facts."""
import datetime as dt
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from league.game_processing import prepare_source_game
from league.published_totals import TotalsAuditError
from league.source_recovery import iter_boxscore_recoveries
from league.sources import SourceError


class RecoveryInstitutionScopeTests(SimpleTestCase):
    def setUp(self):
        self.game = {'sport': 'baseball', 'date': dt.date(2026, 3, 8), 'game_number': 1,
            'home_team_name': 'Wheaton College', 'home_source': {'aliases': ['Wheaton']},
            'away_team_name': 'Amherst College', 'away_source': {'athletics_url': 'https://athletics.amherst.edu'},
            'home_score': 4, 'away_score': 1, 'box_score_url': 'https://conference.example/primary'}

    def test_missing_host_and_two_wheaton_campuses_authorize_no_recovery_from_either_side(self):
        with patch('league.source_recovery.fetch_source') as fetch:
            self.assertEqual(list(iter_boxscore_recoveries(self.game)), [])
        fetch.assert_not_called()

    def test_unique_source_host_excludes_the_other_campus(self):
        self.game['home_source']['athletics_url'] = 'https://athletics.wheaton.edu'
        row = {'date': self.game['date'], 'time': 'noon', 'at': 'home', 'opponent': 'Amherst College',
               'school_score': 4, 'opponent_score': 1, 'box_score_url': 'https://athletics.wheaton.edu/box/1'}
        with patch('league.source_recovery.fetch_source', return_value=b'captured') as fetch, \
                patch('league.source_recovery.parse_school_schedule', return_value=[row]):
            candidate = next(iter_boxscore_recoveries(self.game))
        self.assertEqual(candidate['box_score_url'], row['box_score_url'])
        self.assertNotIn('wheatoncollegelyons.com', ' '.join(str(call) for call in fetch.call_args_list))

    def test_verified_institution_migration_does_not_become_a_false_campus_conflict(self):
        self.game['home_team_name'] = 'St. John Fisher University'
        self.game['home_source'] = {'aliases': ['St. John Fisher']}
        old = 'https://athletics.sjfc.edu/sports/baseball/schedule/2026?grid=true'
        new = 'https://sjfathletics.com/sports/baseball/schedule/2026?grid=true'
        row = {'date': self.game['date'], 'time': 'noon', 'at': 'home', 'opponent': 'Amherst College',
               'school_score': 4, 'opponent_score': 1, 'box_score_url': 'https://sjfathletics.com/box/1'}
        with patch('league.source_recovery._school_urls', side_effect=lambda game, side: [old, new] if side == 'home' else []), \
                patch('league.source_recovery.fetch_source', return_value=b'captured'), \
                patch('league.source_recovery.parse_school_schedule', return_value=[row]):
            candidate = next(iter_boxscore_recoveries(self.game))
        self.assertEqual(candidate['box_score_url'], row['box_score_url'])
        self.assertEqual(set(candidate['expected_hosts']), {'athletics.sjfc.edu', 'sjfathletics.com'})

    def test_unique_registry_school_without_feed_host_remains_recoverable(self):
        self.game['home_team_name'] = 'Amherst College'; self.game['home_source'] = {'aliases': ['Amherst']}
        self.game['away_team_name'] = 'Unregistered Opponent'; self.game['away_source'] = {}
        row = {'date': self.game['date'], 'time': 'noon', 'at': 'home', 'opponent': 'Unregistered Opponent',
               'school_score': 4, 'opponent_score': 1, 'box_score_url': 'https://athletics.amherst.edu/box/1'}
        with patch('league.source_recovery.fetch_source', return_value=b'captured'), \
                patch('league.source_recovery.parse_school_schedule', return_value=[row]):
            self.assertEqual(next(iter_boxscore_recoveries(self.game))['box_score_url'], row['box_score_url'])

    def test_a_bad_first_alternate_total_tries_only_the_second_authorized_body(self):
        seen = []
        def reader(game, options, *, phase, content_sink):
            content_sink(game['box_score_url'].encode()); phase('calendar_scores')
            return {'hitting': {}, 'pitching': {}}
        def validate(body, parsed):
            seen.append(body)
            if body == b'https://school.example/bad':
                raise TotalsAuditError('Published team totals disagree.')
            return {'body': body.decode()}
        preparer = Mock(side_effect=[SourceError('Unmatched players'), {'hitting': [], 'pitching': []}])
        candidates = [{'box_score_url': 'https://school.example/' + name,
            'expected_hosts': ['school.example'], 'provenance': [{'schedule_url': 'https://school.example/schedule'}]}
            for name in ('bad', 'good')]
        trace = {}
        selected, _, _ = prepare_source_game(self.game, {'sport': 'baseball'}, imported_teams=set(), reader=reader,
            preparer=preparer, recoveries=Mock(return_value=candidates), published_validator=validate, trace=trace)
        self.assertEqual(selected['box_score_url'], 'https://school.example/good')
        self.assertEqual(seen, [b'https://conference.example/primary', b'https://school.example/bad', b'https://school.example/good'])
        self.assertEqual(trace['recovery_attempts'][0]['error_class'], 'TotalsAuditError')
        self.assertEqual(trace['independent_published_totals']['body'], 'https://school.example/good')
        self.assertEqual(preparer.call_count, 2)
