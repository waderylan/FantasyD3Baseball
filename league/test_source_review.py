"""Independent ingestion regressions, including damaged real publisher captures."""
import datetime as dt
import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase

from league.ingestion import prepare_game_logs, store_game, validate_game_totals
from league.management.commands.sync_rosters import store_roster
from league.models import HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam
from league.sources import SourceError, capture_source, fetch_source, parse_boxscore, parse_roster, read_capture


FIXTURES = Path(__file__).parent / 'source_fixtures' / '2026'


class IndependentSourceValidationTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        manifest = json.loads((FIXTURES / 'manifest.json').read_text(encoding='utf-8'))
        cls.case = next(case for case in manifest['cases'] if case['kind'] == 'boxscore' and case['sport'] == 'baseball')
        cls.content, cls.metadata = read_capture(FIXTURES / cls.case['capture'])

    def parse(self, content):
        return parse_boxscore(content, teams=self.case['teams'], game_date=dt.date.fromisoformat(self.case['date']))

    def batting_table(self):
        soup = BeautifulSoup(self.content, 'html.parser')
        table = next(table for table in soup.select('table') if {'AB', 'H', 'RBI', 'BB', 'SO'} <=
                     {cell.get_text(' ', strip=True).upper() for cell in table.select('thead tr:last-child th')})
        return soup, table

    def test_real_capture_baseline_has_both_opponents_and_stat_types(self):
        parsed = self.parse(self.content)
        for kind in ('hitting', 'pitching'):
            self.assertEqual(set(parsed[kind]), set(self.case['teams']))
            self.assertTrue(all(parsed[kind].values()))

    def test_real_boxscore_must_match_both_calendar_final_scores(self):
        parsed = self.parse(self.content)
        away, home = list(self.case['teams'])
        game = {'away_team_name': away, 'home_team_name': home,
                'away_score': sum(row['runs'] for row in parsed['hitting'][away]),
                'home_score': sum(row['runs'] for row in parsed['hitting'][home])}
        validate_game_totals(parsed, game)
        for side in ('away', 'home'):
            with self.subTest(side=side):
                with self.assertRaises(SourceError):
                    validate_game_totals(parsed, {**game, side + '_score': game[side + '_score'] + 1})

    def test_missing_runs_column_rejects_source_instead_of_inserting_zero(self):
        soup, table = self.batting_table()
        headers = table.select('thead tr:last-child th')
        index = [cell.get_text(' ', strip=True).upper() for cell in headers].index('R')
        headers[index].decompose()
        for row in table.select('tbody tr, tfoot tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if len(cells) > index:
                cells[index].decompose()
        with self.assertRaises(SourceError):
            self.parse(str(soup))

    def test_duplicate_stat_headers_reject_ambiguous_column_mapping(self):
        soup, table = self.batting_table()
        next(cell for cell in table.select('thead tr:last-child th') if cell.get_text(strip=True) == 'R').string = 'H'
        with self.assertRaises(SourceError):
            self.parse(str(soup))

    def test_truncated_player_row_cannot_disappear_when_totals_still_match(self):
        soup, table = self.batting_table()
        # All independent totals remain unchanged. An incomplete extra row must
        # still invalidate the complete payload instead of being dropped.
        table.tbody.append(BeautifulSoup('<tr><td>OF</td><th>Missing Player</th><td>0</td></tr>', 'html.parser').tr)
        with self.assertRaises(SourceError):
            self.parse(str(soup))

    def test_blank_required_total_cannot_disable_reconciliation(self):
        soup, table = self.batting_table()
        headers = [cell.get_text(' ', strip=True).upper() for cell in table.select('thead tr:last-child th')]
        name_index = headers.index('PLAYER')
        damaged = 0
        for row in table.select('tbody tr, tfoot tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if len(cells) == len(headers) and cells[name_index].get_text(strip=True).lower().startswith('total'):
                cells[headers.index('R')].string = ''
                damaged += 1
        self.assertEqual(damaged, 1)
        with self.assertRaises(SourceError):
            self.parse(str(soup))

    def test_malformed_integer_in_real_stat_row_is_rejected(self):
        for value in ('1.0', '-1', 'NaN', '', 'True'):
            with self.subTest(value=value):
                soup, table = self.batting_table()
                table.select_one('tbody tr [data-label="AB"]').string = value
                with self.assertRaises(SourceError):
                    self.parse(str(soup))

    def test_pdf_only_source_is_an_explicit_unsupported_source(self):
        with self.assertRaisesMessage(SourceError, 'PDF'):
            self.parse(b'%PDF-1.7\nnot an HTML score')

    def test_requested_sport_must_match_real_boxscore_page(self):
        with self.assertRaises(SourceError):
            parse_boxscore(self.content, teams=self.case['teams'],
                           game_date=dt.date.fromisoformat(self.case['date']), sport='softball')

    def test_title_date_cannot_hide_conflicting_detailed_game_date(self):
        soup = BeautifulSoup(self.content, 'html.parser')
        label = next(label for label in soup.select('dt') if label.get_text(strip=True).rstrip(':').lower() == 'date')
        label.find_next_sibling('dd').string = '3/28/2026'
        with self.assertRaises(SourceError):
            self.parse(str(soup))

    def test_impossible_source_date_is_reported_as_a_source_failure(self):
        soup = BeautifulSoup(self.content, 'html.parser')
        soup.title.string = 'Baseball Box Score - 2/30/2026'
        label = next(label for label in soup.select('dt') if label.get_text(strip=True).rstrip(':').lower() == 'date')
        label.find_next_sibling('dd').string = '2/30/2026'
        with self.assertRaises(SourceError):
            self.parse(str(soup))

    def test_truncated_real_roster_row_rejects_the_whole_source(self):
        manifest = json.loads((FIXTURES / 'manifest.json').read_text(encoding='utf-8'))
        case = next(case for case in manifest['cases'] if case['kind'] == 'roster')
        content, metadata = read_capture(FIXTURES / case['capture'])
        soup = BeautifulSoup(content, 'html.parser')
        table = next(table for table in soup.select('table') if 'Name' in [cell.get_text(' ', strip=True) for cell in table.select('thead tr:last-child th')])
        row = table.select_one('tbody tr')
        for cell in row.find_all(['td', 'th'], recursive=False)[3:]:
            cell.decompose()
        with self.assertRaises(SourceError):
            parse_roster(str(soup), source_url=metadata['url'], season=2026)

    def test_recovered_school_pitching_totals_reconcile_without_dropping_the_wrapper(self):
        content, _ = read_capture(FIXTURES / 'a666dc03df0810f27bf9288717ef77396cd043169a280f29a1c9c8400fefb95e.source.json')
        parsed = parse_boxscore(content, teams={'Hobart College': ['Hobart'], 'Mount Union': ['University of Mount Union']},
                               game_date=dt.date(2026, 5, 16), sport='baseball')
        self.assertEqual({team: len(rows) for team, rows in parsed['pitching'].items()}, {'Hobart College': 2, 'Mount Union': 5})
        self.assertEqual(sum(row['outs'] for row in parsed['pitching']['Hobart College']), 27)
        self.assertEqual(sum(row['runs'] for row in parsed['hitting']['Hobart College']), 10)
        self.assertEqual(sum(row['runs'] for row in parsed['hitting']['Mount Union']), 1)

    def test_resume_pointer_cannot_replay_a_different_source_url(self):
        with tempfile.TemporaryDirectory() as directory:
            url = 'https://example.org/requested-boxscore'
            other = capture_source(b'other score', url='https://example.org/different-boxscore', directory=directory)
            pointer = Path(directory) / ('url-' + hashlib.sha256(url.encode()).hexdigest() + '.index.json')
            pointer.write_text(json.dumps({'metadata': other['sha256'] + '.source.json'}), encoding='utf-8')
            with patch('league.sources._public_url', side_effect=AssertionError('Cache validation must be offline')):
                with self.assertRaises(SourceError):
                    fetch_source(url, capture_dir=directory)


class IndependentImportIsolationTests(TestCase):
    def setUp(self):
        self.away = RealTeam.objects.create(name='Review Away College', abbreviation='RVWA')
        self.home = RealTeam.objects.create(name='Review Home College', abbreviation='RVWH')
        self.player = Player.objects.create(first_name='John', last_name='Review', position='P', real_team=self.away, season=2026)
        self.game = {'date': dt.date(2026, 3, 1), 'away_team_name': self.away.name, 'home_team_name': self.home.name,
                     'game_number': 1, 'box_score_url': 'https://example.org/review/game/1', 'away_score': 1,
                     'home_score': 0, 'sport': 'baseball'}
        self.prepared = {'hitting': [(self.player, {'ab': 1})], 'pitching': [(self.player, {'outs': 3})]}

    def test_same_url_cannot_reassign_doubleheader_game_number(self):
        store_game(self.game, self.prepared)
        with self.assertRaises(SourceError):
            store_game({**self.game, 'game_number': 2}, self.prepared, force=True)
        self.assertEqual(RealGame.objects.get().game_number, 1)
        self.assertEqual(HittingGameLog.objects.count(), 1)

    def test_failure_after_hitting_write_rolls_back_game_and_all_stats(self):
        with patch.object(PitchingGameLog.objects, 'update_or_create', side_effect=SourceError('pitching write failed')):
            with self.assertRaisesMessage(SourceError, 'pitching write failed'):
                store_game(self.game, self.prepared)
        self.assertFalse(RealGame.objects.exists())
        self.assertFalse(HittingGameLog.objects.exists())
        self.assertFalse(PitchingGameLog.objects.exists())

    def test_invalid_later_roster_row_rolls_back_earlier_player(self):
        first = {'first_name': 'Valid', 'last_name': 'Review', 'position': 'OF', 'class_year': 'JR', 'season': 2026,
                 'source_id': 'review-1', 'source_url': 'https://example.org/review/1', 'photo_url': ''}
        with self.assertRaises(ValidationError):
            store_roster(self.away, [first, {**first, 'source_id': 'review-2', 'first_name': 'Invalid', 'position': 'BAD'}])
        self.assertFalse(Player.objects.filter(source_id__startswith='review-').exists())

    def test_name_resolution_never_uses_other_team_season_or_sport(self):
        Player.objects.create(first_name='Jane', last_name='Review', position='P', real_team=self.home, season=2026)
        Player.objects.create(first_name='Jane', last_name='Review', position='P', real_team=self.away, season=2025)
        softball = RealTeam.objects.create(name=self.away.name, abbreviation=self.away.abbreviation, sport='softball')
        Player.objects.create(first_name='Jane', last_name='Review', position='P', real_team=softball, season=2026)
        parsed = {'hitting': {self.away.name: [{'first_name': 'Jane', 'last_name': 'Review', 'ab': 1}]},
                  'pitching': {self.away.name: [{'first_name': 'John', 'last_name': 'Review', 'outs': 3}]}}
        with self.assertRaisesMessage(SourceError, 'game not imported'):
            prepare_game_logs(parsed, game_date=self.game['date'], sport='baseball')
        self.assertFalse(RealGame.objects.exists())
