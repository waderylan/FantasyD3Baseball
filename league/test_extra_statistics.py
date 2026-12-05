"""Optional source data must retain identity, coverage and atomic import rules."""
import copy
import datetime as dt
import json
from pathlib import Path

from bs4 import BeautifulSoup
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from . import api_views
from .extra_statistics import validate_optional_statistics
from .management.commands.export_stats import game_payload
from .ingestion import store_game
from .models import HittingGameLog, PitchingGameLog, RealGame
from .sources import SourceError, parse_boxscore, read_capture
from . import test_ingest as ingest_helpers


ROOT = Path(__file__).parent / 'source_fixtures'


def fixture(name, index=0):
    root = ROOT / name
    case = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))['cases'][index]
    raw, _ = read_capture(root / case['capture'])
    return case, raw


def parse(case, raw):
    return parse_boxscore(raw, teams=case['teams'], sport=case['sport'],
        game_date=dt.date.fromisoformat(case.get('date') or case['expected']['date']))


class ExtraPublishedStatsTests(SimpleTestCase):
    def test_composite_columns_merge_into_existing_players_with_real_nonzero_values(self):
        case, raw = fixture('game_coverage2026')
        result = parse(case, raw)
        hitters = [row for rows in result['hitting'].values() for row in rows]
        pitchers = [row for rows in result['pitching'].values() for row in rows]
        self.assertGreater(sum(row['putouts'] for row in hitters), 0)
        self.assertGreater(sum(row['strikeouts_looking'] for row in hitters), 0)
        self.assertGreater(sum(row['batters_faced'] for row in pitchers), 0)
        self.assertGreater(sum(row['hit_batters'] for row in pitchers), 0)
        self.assertTrue(all('plate_appearances' not in row for row in hitters))
        self.assertEqual(len(hitters), len({(team, row['first_name'], row['last_name'])
            for team, rows in result['hitting'].items() for row in rows}))

    def test_rich_table_cannot_change_the_basic_line_or_publish_malformed_counts(self):
        case, raw = fixture('game_coverage2026')
        soup = BeautifulSoup(raw, 'html.parser')
        for table in soup.select('table'):
            headers = [cell.get_text(' ', strip=True).upper() for cell in table.select('thead tr:last-child th')]
            if 'SF' in headers and 'AB' in headers:
                cells = table.select_one('tbody tr').find_all(['td', 'th'], recursive=False)
                cells[headers.index('AB')].string = '999'
                break
        with self.assertRaisesMessage(SourceError, 'Composite hitting ab'):
            parse(case, str(soup))
        soup = BeautifulSoup(raw, 'html.parser')
        for table in soup.select('table'):
            headers = [cell.get_text(' ', strip=True).upper() for cell in table.select('thead tr:last-child th')]
            if 'BF' in headers and 'IP' in headers:
                cells = table.select_one('tbody tr').find_all(['td', 'th'], recursive=False)
                cells[headers.index('BF')].string = 'not recorded'
                break
        with self.assertRaises(SourceError):
            parse(case, str(soup))

    def test_native_notes_retain_sacrifices_pitcher_hbp_and_strikes(self):
        case, raw = fixture('presto_box2026', 1)
        result = parse(case, raw)
        pitchers = [row for rows in result['pitching'].values() for row in rows]
        shearer = next(row for row in pitchers if row['last_name'] == 'Shearer')
        self.assertEqual((shearer['pitches'], shearer['strikes']), (62, 38))
        self.assertTrue(any(row.get('hit_batters', 0) for row in pitchers))
        self.assertTrue(any(row.get('sac_bunts', 0) for rows in result['hitting'].values() for row in rows))

    def test_unpublished_optional_fields_stay_unknown_and_pitch_placeholders_are_reported(self):
        case, raw = fixture('presto_box2026', 0)
        result = parse(case, raw)
        self.assertTrue(result['extra_stat_warnings'])
        pitchers = [row for rows in result['pitching'].values() for row in rows]
        self.assertTrue(any(row.get('pitches') is None and row['outs'] for row in pitchers))
        self.assertTrue(all(row.get('plate_appearances') is None
            for rows in result['hitting'].values() for row in rows))

    def test_partial_plate_appearance_components_are_not_a_published_total(self):
        self.assertEqual(validate_optional_statistics({'ab': 4, 'bb': 1, 'hbp': 0, 'sac_flies': 0}), {'sac_flies': 0})
        with self.assertRaises(ValueError):
            validate_optional_statistics({'ab': 4, 'bb': 1, 'hbp': 0, 'plate_appearances': 4})
        for value in (-1, True, '3', 1.2):
            with self.assertRaises(ValueError):
                validate_optional_statistics({'sac_flies': value})

    def test_nonplaceholder_pitch_total_conflict_quarantines_optional_tracking(self):
        case, raw = fixture('presto_box2026', 1)
        soup = BeautifulSoup(raw, 'html.parser')
        for table in soup.select('table'):
            headers = [cell.get_text(' ', strip=True).upper() for cell in table.select('thead tr:last-child th')]
            if 'NP' in headers and 'IP' in headers:
                total = next((row for row in table.select('tbody tr, tfoot tr')
                    if row.get_text(' ', strip=True).lower().startswith('totals')), None)
                if total:
                    cells = total.find_all(['td', 'th'], recursive=False)
                    cells[headers.index('NP')].string = '1'
                    break
        result = parse(case, str(soup))
        warnings = [item for item in result['extra_stat_warnings'] if item.get('published_total') == 1]
        self.assertTrue(warnings)
        self.assertTrue(all(row.get('pitches') is None and row.get('strikes') is None
            for row in result['pitching'][warnings[0]['team']]))


@override_settings(INGEST_SECRET='integration-secret')
class ExtraStatsIngestTests(TestCase):
    setUpTestData = classmethod(ingest_helpers.IngestTests.setUpTestData.__func__)
    log = ingest_helpers.IngestTests.log
    payload = ingest_helpers.IngestTests.payload
    post = ingest_helpers.IngestTests.post

    def setUp(self):
        self.factory = RequestFactory()

    def test_optional_fields_round_trip_and_legacy_payloads_remain_valid(self):
        payload = self.payload()
        batting = payload['games'][0]['hitting_logs'][0]
        batting.update(sac_flies=1, sac_bunts=0, plate_appearances=1, assists=None)
        payload['games'][0]['pitching_logs'][0].update(batters_faced=0, hit_batters=0, pitches=None)
        self.assertEqual(self.post(payload).status_code, 200)
        game = RealGame.objects.get()
        exported = game_payload(game)
        self.assertEqual(exported['hitting_logs'][0]['sac_flies'], 1)
        self.assertIsNone(exported['hitting_logs'][0]['assists'])
        self.assertIsNone(exported['pitching_logs'][0]['pitches'])
        self.assertEqual(self.post({'games': [exported]}).status_code, 200)
        self.assertEqual(HittingGameLog.objects.count(), 1)
        self.assertEqual(self.post(self.payload()).status_code, 200)
        self.assertEqual(HittingGameLog.objects.get().sac_flies, 1)

    def test_malformed_optional_stat_in_later_game_rolls_back_complete_request(self):
        payload = self.payload()
        second = copy.deepcopy(payload['games'][0])
        second.update(game_number=2, source_url='https://example.org/second-game')
        second['pitching_logs'][0]['batters_faced'] = 'oops'
        payload['games'].append(second)
        self.assertEqual(self.post(payload).status_code, 400)
        self.assertFalse(RealGame.objects.exists())
        self.assertFalse(HittingGameLog.objects.exists())
        self.assertFalse(PitchingGameLog.objects.exists())

    def test_parser_refresh_enriches_null_extras_without_force_and_preserves_known_values(self):
        self.assertEqual(self.post(self.payload()).status_code, 200)
        batting = dict.fromkeys(api_views.HITTING_FIELDS, 0)
        pitching = {**dict.fromkeys(api_views.PITCHING_FIELDS, 0), **dict.fromkeys(api_views.DECISION_FIELDS, False)}
        prepared = {'hitting': [(self.player, {**batting, 'sac_flies': 1})], 'pitching': [(self.pitcher, pitching)]}
        game = {'date': dt.date(2026, 3, 20), 'sport': 'baseball', 'game_number': 1,
            'away_team_name': 'Away', 'home_team_name': 'Home', 'away_score': 0, 'home_score': 0,
            'box_score_url': self.payload()['games'][0]['source_url']}
        self.assertEqual(store_game(game, prepared)['skipped'], 0)
        self.assertEqual(HittingGameLog.objects.get().sac_flies, 1)
        self.assertEqual(store_game(game, prepared)['skipped'], 1)
        prepared['hitting'] = [(self.player, batting)]
        self.assertEqual(store_game(game, prepared)['skipped'], 1)
        self.assertEqual(HittingGameLog.objects.get().sac_flies, 1)
