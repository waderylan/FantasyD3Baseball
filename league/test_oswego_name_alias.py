"""Exact official-source proof for Oswego's 2026 Harrington name alias."""
import datetime as dt
import json
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from django.test import SimpleTestCase, TestCase

from league.catalog_sources import PLAYER_NAME_ALIASES
from league.ingestion import prepare_game_logs, store_game
from league.management.commands.sync_rosters import store_roster
from league.models import HittingGameLog, Player, RealTeam
from league.sources import SourceError, match_name, parse_boxscore, parse_roster, read_capture


FIXTURES = Path(__file__).parent / 'source_fixtures'
ROOT = FIXTURES / 'oswego_name2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text())
BIO = 'https://oswegolakers.com/sports/baseball/roster/thomas-j-harrington/22156'
STATS = 'https://oswegolakers.com/sports/baseball/stats/2026'
PUBLISHER = 'https://sunyacsports.com/sports/bsb/2025-26/players/thomasharrington3xr0'


def soup(url):
    return BeautifulSoup(read_capture(ROOT / MANIFEST['captures'][url]['metadata'])[0], 'html.parser')


def text(node):
    return ' '.join(node.get_text(' ', strip=True).split())


def roster_source():
    directory = FIXTURES / 'sunyac2026'
    manifest = json.loads((directory / 'manifest.json').read_text())
    source = next(row for row in manifest['rosters'] if row['abbreviation'] == 'SUNOSW' and row['sport'] == 'baseball')
    content = read_capture(directory / source['capture'])[0]
    return source, content, parse_roster(content, source_url=source['url'], season=2026, sport='baseball')


def game_cases():
    directory = FIXTURES / 'presto_box2026'
    manifest = json.loads((directory / 'manifest.json').read_text())
    cases = [case for case in manifest['cases'] if any(key in case['url'] for key in ['20260220_7ri3.xml', '20260220_1sem.xml'])]
    return [(case, read_capture(directory / case['capture'])[0]) for case in cases]


class OswegoAliasEvidenceTests(SimpleTestCase):
    def test_roster_bio_and_school_statistics_bind_same_source_id_and_jersey(self):
        source, content, records = roster_source()
        athlete = next(row for row in records if row['source_id'] == '22156')
        self.assertEqual((athlete['first_name'], athlete['last_name']), ('Thomas J.', 'Harrington'))
        roster = BeautifulSoup(content, 'html.parser')
        card = roster.select_one('.sidearm-roster-player[data-player-id="22156"]')
        self.assertEqual(text(card.select_one('.sidearm-roster-player-jersey-number')), '5')
        self.assertEqual(urljoin(source['url'], card.select_one('a[href]')['href']), BIO)
        biography = soup(BIO)
        self.assertIn('2026 Baseball Roster', text(biography))
        self.assertEqual(text(biography.select_one('.sidearm-roster-player-jersey-number')), '5')
        stats = soup(STATS)
        self.assertIn('2026 Baseball Cumulative Statistics', stats.title.get_text())
        row = stats.select_one('a[data-player-id="22156"]').find_parent('tr')
        self.assertEqual(text(row.find_all(['th', 'td'], recursive=False)[0]), '5')
        self.assertEqual(text(row.select_one('a[data-player-id="22156"]')), 'Harrington, Thomas J.')
        self.assertEqual(urljoin(STATS, row.select_one('a[href]')['href']), BIO)
        published = {cell['data-label']: text(cell) for cell in row.select('[data-label]')}
        self.assertEqual({key: published[key] for key in ['GP-GS', 'AB', 'H', 'RBI', 'R', 'SB', 'AVG']},
                         {'GP-GS': '32-26', 'AB': '93', 'H': '21', 'RBI': '12', 'R': '13', 'SB': '8-10', 'AVG': '.226'})

    def test_conference_identity_matches_jersey_season_totals_and_both_game_lines(self):
        profile = soup(PUBLISHER)
        self.assertEqual(profile.select_one('link[rel="canonical"]')['href'], PUBLISHER)
        self.assertEqual(text(profile.h1), 'Thomas Harrington')
        self.assertEqual(text(profile.select_one('span.number')), '5')
        self.assertEqual(text(profile.select_one('a[aria-label="Team Stats - Oswego"]')), 'Oswego')
        table = next(table for table in profile.select('table') if 'At Bats' in text(table))
        totals = {}
        for row in table.select('tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if len(cells) >= 2:
                totals[text(cells[0])] = text(cells[1])
        self.assertEqual({key: totals[key] for key in ['Games', 'At Bats', 'Hits', 'Runs Batted In', 'Runs', 'Stolen Bases']},
                         {'Games': '32', 'At Bats': '93', 'Hits': '21', 'Runs Batted In': '12', 'Runs': '13', 'Stolen Bases': '8'})
        cases = game_cases()
        self.assertEqual(len(cases), 2)
        for case, content in cases:
            box = BeautifulSoup(content, 'html.parser')
            link = next(link for link in box.select('a.player-name[href]') if text(link) == 'Thomas Harrington')
            self.assertEqual(urljoin(case['url'], link['href']), PUBLISHER)
            log = next(link for link in profile.select('a[href]') if urljoin(PUBLISHER, link['href']) == case['url']
                       and link.find_parent('table') is not None
                       and {'ab', 'h'} <= {text(header).lower() for header in link.find_parent('table').select('thead th')})
            # This published profile leaves the date TD open; the remaining
            # cells are nested inside it while retaining their source order.
            cells = log.find_parent('tr').find_all(['td', 'th'])
            expected = ('4', '0') if '7ri3' in case['url'] else ('2', '1')
            self.assertEqual((text(cells[4]), text(cells[5])), expected)

    def test_registry_alias_is_exact_and_does_not_change_general_name_matching(self):
        alias = PLAYER_NAME_ALIASES[('SUNOSW', 'baseball', 2026)]['thomasharrington']
        self.assertEqual(alias, {'source_id': '22156', 'source_url': BIO})
        self.assertIsNone(match_name('Thomas', 'Harrington', [{'first_name': 'Thomas J.', 'last_name': 'Harrington'}]))


class OswegoAliasPersistenceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        source, _, records = roster_source()
        cls.team = RealTeam.objects.create(name='SUNY Oswego', abbreviation='SUNOSW', sport='baseball',
            roster_url=source['url'], aliases=['Oswego', 'Oswego State'])
        store_roster(cls.team, records)
        cls.cases = []
        for case, content in game_cases():
            game = {**case['expected'], 'date': dt.date.fromisoformat(case['expected']['date'])}
            parsed = parse_boxscore(content, teams=case['teams'], game_date=game['date'], sport='baseball')
            cls.cases.append((game, parsed))

    def test_both_actual_doubleheader_rows_persist_to_one_existing_player(self):
        player = Player.objects.get(real_team=self.team, source_id='22156', season=2026)
        original_pk = player.pk
        player_count = Player.objects.count()
        for game, parsed in self.cases:
            prepared = prepare_game_logs(parsed, game_date=game['date'], sport='baseball', imported_teams={self.team.pk})
            matched = [(athlete, stats) for athlete, stats in prepared['hitting'] if athlete.source_id == '22156']
            self.assertEqual(len(matched), 1)
            self.assertEqual(matched[0][0].pk, original_pk)
            store_game(game, prepared)
        self.assertEqual(Player.objects.count(), player_count)
        self.assertEqual(list(HittingGameLog.objects.filter(player_id=original_pk).order_by('game__game_number').values_list('ab', 'hits')), [(4, 0), (2, 1)])
        player.refresh_from_db()
        self.assertEqual((player.pk, player.first_name, player.last_name), (original_pk, 'Thomas J.', 'Harrington'))

    def test_alias_does_not_apply_to_another_school_sport_or_season(self):
        game, parsed = self.cases[0]
        record = next(row for row in parsed['hitting']['Oswego'] if row['first_name'] == 'Thomas' and row['last_name'] == 'Harrington')
        pitcher = parsed['pitching']['Oswego'][0]
        for abbreviation, sport, year in [('OTHOSW', 'baseball', 2026), ('SUNOSW', 'softball', 2026), ('SUNOSW', 'baseball', 2027)]:
            with self.subTest(abbreviation=abbreviation, sport=sport, year=year):
                team = self.team if year == 2027 else RealTeam.objects.create(name='Other Oswego' if abbreviation == 'OTHOSW' else 'SUNY Oswego', abbreviation=abbreviation, sport=sport)
                Player.objects.create(real_team=team, season=year, first_name='Thomas J.', last_name='Harrington', source_id='22156', position='IF')
                Player.objects.create(real_team=team, season=year, first_name=pitcher['first_name'], last_name=pitcher['last_name'], source_id='pitcher', position='P')
                payload = {'hitting': {team.name: [record]}, 'pitching': {team.name: [pitcher]}}
                with self.assertRaisesMessage(SourceError, 'Unmatched players'):
                    prepare_game_logs(payload, game_date=dt.date(year, 2, 20), sport=sport, imported_teams={team.pk})

    def test_alias_refuses_a_missing_official_source_identity(self):
        Player.objects.filter(real_team=self.team, source_id='22156').update(source_id='wrong-source-id')
        game, parsed = self.cases[0]
        with self.assertRaisesMessage(SourceError, 'no unique official roster identity'):
            prepare_game_logs(parsed, game_date=game['date'], sport='baseball', imported_teams={self.team.pk})
