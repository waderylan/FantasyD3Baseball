"""Scored native school cards authorize only the fixture they actually publish."""
import copy
import datetime as dt
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.source_recovery import iter_boxscore_recoveries, parse_school_schedule
from league.management.commands.restore_source_cache import restore_cache
from league.sources import SourceError, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'scored_school_recovery2026'
CMS_BASEBALL = 'https://cmsathletics.org/sports/baseball/schedule/2026'
CMS_SOFTBALL = 'https://cmsathletics.org/sports/softball/schedule/2026'
POMONA = 'https://sagehens.com/sports/baseball/schedule/2026'


class ScoredSchoolRecoveryTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manifest = json.loads((ROOT / 'manifest.json').read_text())
        cls.bodies = {url: read_capture(ROOT / value['metadata'])[0]
                      for url, value in cls.manifest['captures'].items()}

    def game(self, event):
        value = copy.deepcopy(next(case['game'] for case in self.manifest['cases'] if case['event'] == event))
        value['date'] = dt.date.fromisoformat(value['date'])
        return value

    def recover(self, game, overrides=None):
        bodies = {**self.bodies, **(overrides or {})}

        def school_urls(context, side):
            name = context[side + '_team_name']
            host = ('cmsathletics.org' if 'Claremont' in name else 'sagehens.com' if 'Pomona' in name
                    else 'goredlands.com' if 'Redlands' in name else 'wcpoets.com' if 'Whittier' in name else '')
            return [url for url in bodies if host and host in url and '/' + context['sport'] + '/' in url]

        with patch('league.source_recovery._school_urls', side_effect=school_urls), \
                patch('league.source_recovery.fetch_source', side_effect=lambda url, **kwargs: bodies[url]):
            return list(iter_boxscore_recoveries(game))

    def test_real_scored_cards_authorize_four_missing_links_and_canonical_pomona_game(self):
        expected = {'sciac:baseball:61762': '/10073', 'sciac:baseball:61772': '/9393',
                    'sciac:baseball:61764': '/10075', 'sciac:softball:61781': '/10072',
                    'sciac:baseball:61923': '/10172'}
        for event, suffix in expected.items():
            with self.subTest(event=event):
                recovered = self.recover(self.game(event))
                self.assertEqual(len(recovered), 1)
                self.assertTrue(recovered[0]['box_score_url'].endswith(suffix))
                proof = recovered[0]['provenance'][0]
                self.assertEqual(proof['date'], self.game(event)['date'].isoformat())
                self.assertEqual(proof['game_number'], self.game(event)['game_number'])

    def test_native_card_route_recovers_offline_without_fabricating_a_grid_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            restore_cache(ROOT / 'manifest.json', directory)
            with patch.dict('os.environ', FANTASY_SOURCE_OFFLINE='1'), \
                    patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected DNS')):
                recovered = list(iter_boxscore_recoveries(self.game('sciac:baseball:61762'), capture_dir=directory))
            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0]['provenance'][0]['schedule_url'], CMS_BASEBALL)
            self.assertTrue(recovered[0]['box_score_url'].endswith('/10073'))

    def test_four_real_source_gaps_remain_unresolved(self):
        for event in ('sciac:baseball:60371', 'sciac:baseball:61763',
                      'sciac:baseball:61765', 'sciac:baseball:61931'):
            with self.subTest(event=event):
                self.assertEqual(self.recover(self.game(event)), [])

    def test_both_pomona_and_cms_publish_one_matching_fixture(self):
        values = []
        for url, opponent, scores, suffix in ((CMS_BASEBALL, 'Pomona-Pitzer', (8, 10), '/10172'),
                (POMONA, 'Claremont-Mudd-Scripps Colleges', (10, 8), '/8353')):
            rows = parse_school_schedule(self.bodies[url], source_url=url, season=2026, sport='baseball')
            matches = [row for row in rows if row['date'] == dt.date(2026, 5, 9) and row['opponent'] == opponent]
            self.assertEqual(len(matches), 1)
            row = matches[0]
            self.assertEqual((row['school_score'], row['opponent_score']), scores)
            self.assertTrue(row['box_score_url'].endswith(suffix))
            values.append(row)
        self.assertNotEqual(values[0]['box_score_url'], values[1]['box_score_url'])

    def test_card_recovery_keeps_date_opponent_scores_and_doubleheader_guards(self):
        game = self.game('sciac:softball:61781')
        for changes in ({'date': dt.date(2026, 3, 17)}, {'home_team_name': 'Lewis & Clark', 'home_source': {'aliases': []}},
                        {'home_score': 10}, {'away_score': None}, {'game_number': 1}):
            with self.subTest(changes=changes):
                self.assertEqual(self.recover({**game, **changes}), [])
        soup = BeautifulSoup(self.bodies[CMS_SOFTBALL], 'html.parser')
        for identity in ('9958', '10072'):
            cell = soup.select_one(f'li[data-game-id="{identity}"] .sidearm-schedule-game-opponent-date')
            cell.find_all('span', recursive=False)[1].string = 'TBA'
        self.assertEqual(self.recover(game, {CMS_SOFTBALL: str(soup)}), [])

    def test_wrong_heading_year_sport_weekday_and_malformed_card_facts_are_rejected(self):
        cases = ('year', 'sport', 'weekday', 'decision', 'score', 'location', 'opponent', 'native_id', 'conflicting_url')
        for mutation in cases:
            soup = BeautifulSoup(self.bodies[CMS_BASEBALL], 'html.parser')
            row = soup.select_one('li[data-game-id="10073"]')
            if mutation == 'year':
                soup.title.string = '2027 Baseball Schedule'
            elif mutation == 'sport':
                soup.title.string = '2026 Softball Schedule'
            elif mutation == 'weekday':
                row.select_one('.sidearm-schedule-game-opponent-date span').string = 'Mar 14 (Fri)'
            elif mutation == 'decision':
                row.select_one('.sidearm-schedule-game-result').string = 'L, 19-7'
            elif mutation == 'score':
                row.select_one('.sidearm-schedule-game-result').string = 'W, nineteen-7'
            elif mutation == 'location':
                row['class'].append('sidearm-schedule-home-game')
            elif mutation == 'opponent':
                row.select_one('.sidearm-schedule-game-opponent-name').string = 'TBA'
            elif mutation == 'native_id':
                del row['data-game-id']
            else:
                row.select('.sidearm-schedule-game-links-boxscore a')[1]['href'] = '/sports/baseball/other/boxscore/99999'
            with self.subTest(mutation=mutation), self.assertRaises(SourceError):
                parse_school_schedule(str(soup), source_url=CMS_BASEBALL, season=2026, sport='baseball')

    def test_identical_responsive_cards_deduplicate_but_conflicting_native_ids_fail(self):
        soup = BeautifulSoup(self.bodies[CMS_BASEBALL], 'html.parser')
        original = soup.select_one('li[data-game-id="10073"]')
        duplicate = copy.copy(original)
        original.insert_after(duplicate)
        rows = parse_school_schedule(str(soup), source_url=CMS_BASEBALL, season=2026, sport='baseball')
        self.assertEqual(sum(row['box_score_url'].endswith('/10073') for row in rows), 1)
        duplicate.select_one('.sidearm-schedule-game-result').string = 'W, 20-7'
        with self.assertRaisesMessage(SourceError, 'native game ID'):
            parse_school_schedule(str(soup), source_url=CMS_BASEBALL, season=2026, sport='baseball')

    def test_foreign_host_box_link_does_not_authorize_recovery(self):
        soup = BeautifulSoup(self.bodies[CMS_BASEBALL], 'html.parser')
        for link in soup.select('li[data-game-id="10073"] .sidearm-schedule-game-links-boxscore a'):
            link['href'] = 'https://foreign.example.edu/boxscore/10073'
        self.assertEqual(self.recover(self.game('sciac:baseball:61762'), {CMS_BASEBALL: str(soup)}), [])

    def test_actual_missing_times_and_published_innings_suffixes_preserve_raw_scores(self):
        cases = (
            ('https://letsgopioneers.com/sports/baseball/schedule/2026', '8020', 11, 1),
            ('https://athletics.millikin.edu/sports/baseball/schedule/2026', '7252', 18, 5),
            ('https://athletics.carthage.edu/sports/baseball/schedule/2026', '12147', 1, 13),
            ('https://hopkinssports.com/sports/baseball/schedule/2026', '24927', 6, 9),
            ('https://bridgewatereagles.com/sports/softball/schedule/2026', '10536', 0, 11),
        )
        for url, identity, school_score, opponent_score in cases:
            sport = 'softball' if '/softball/' in url else 'baseball'
            with self.subTest(url=url):
                rows = parse_school_schedule(self.bodies[url], source_url=url, season=2026, sport=sport)
                row = next(row for row in rows if row['source_event_id'] == identity)
                self.assertEqual((row['school_score'], row['opponent_score']), (school_score, opponent_score))
                if 'carthage' in url or 'hopkins' in url:
                    self.assertEqual(row['time'], '')

    def test_single_game_can_recover_without_a_time_but_doubleheader_cannot(self):
        url = 'https://athletics.carthage.edu/sports/baseball/schedule/2026'
        with patch('league.source_recovery._school_urls', side_effect=lambda game, side: [url] if side == 'away' else []), \
                patch('league.source_recovery.fetch_source', return_value=self.bodies[url]):
            recovered = list(iter_boxscore_recoveries(self.game('sciac:baseball:61764')))
        self.assertEqual(len(recovered), 1)
        self.assertTrue(recovered[0]['box_score_url'].endswith('/12147'))
        soup = BeautifulSoup(self.bodies[CMS_SOFTBALL], 'html.parser')
        for identity in ('9958', '10072'):
            cell = soup.select_one(f'li[data-game-id="{identity}"] .sidearm-schedule-game-opponent-date')
            cell.find_all('span', recursive=False)[1].decompose()
        self.assertEqual(self.recover(self.game('sciac:softball:61781'), {CMS_SOFTBALL: str(soup)}), [])

    def test_explicit_month_and_day_with_verified_season_do_not_require_a_weekday(self):
        soup = BeautifulSoup(self.bodies[CMS_BASEBALL], 'html.parser')
        cell = soup.select_one('li[data-game-id="10073"] .sidearm-schedule-game-opponent-date span')
        cell.string = 'Mar 14'
        recovered = self.recover(self.game('sciac:baseball:61762'), {CMS_BASEBALL: str(soup)})
        self.assertEqual(len(recovered), 1)
        self.assertTrue(recovered[0]['box_score_url'].endswith('/10073'))

    def test_actual_contradictory_school_decisions_remain_rejected(self):
        url = 'https://godiplomats.com/sports/softball/schedule/2026'
        with self.assertRaisesMessage(SourceError, 'decision conflicts'):
            parse_school_schedule(self.bodies[url], source_url=url, season=2026, sport='softball')
