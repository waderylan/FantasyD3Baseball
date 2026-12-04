"""Exact player aliases require captured official season and source-ID evidence."""
import datetime as dt
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from django.test import SimpleTestCase, TestCase

from league.catalog_sources import PLAYER_NAME_ALIASES
from league.ingestion import prepare_game_logs
from league.models import Player, RealTeam
from league.published_totals import published_totals
from league.sources import SourceError, canonical_url, normalize_name, read_capture


DIRECTORY = Path(__file__).parent / 'source_fixtures' / 'player_aliases2026'
MANIFEST = json.loads((DIRECTORY / 'manifest.json').read_text(encoding='utf-8'))


class OfficialPlayerAliasEvidenceTests(SimpleTestCase):
    def batting_signatures(self, soup, *, name=None, source_id=None):
        labels = ('AB', 'R', 'H', 'RBI', 'BB', 'SO')
        found = set()
        for row in soup.select('tr'):
            values = {cell.get('data-label', '').upper(): cell.get_text(' ', strip=True)
                      for cell in row.select('[data-label]')}
            if not set(labels) <= set(values):
                continue
            cells = row.find_all(['td', 'th'], recursive=False)
            if name and not any(normalize_name(cell.get_text(' ', strip=True)).endswith(normalize_name(name)) for cell in cells):
                continue
            if source_id and not any(urlsplit(a['href']).path.rstrip('/').split('/')[-1] == source_id for a in row.select('a[href]')):
                continue
            self.assertTrue(all(re.fullmatch(r'\d+', values[label]) for label in labels))
            found.add((normalize_name(cells[0].get_text(' ', strip=True)), *(int(values[label]) for label in labels)))
        self.assertEqual(len(found), 1)
        return found

    def test_each_alias_has_official_2026_text_and_a_link_to_its_exact_source_id(self):
        for case in MANIFEST['cases']:
            with self.subTest(team=case['team'], source_id=case['source_id']):
                sport = case.get('sport', 'baseball')
                texts = []
                headings = []
                links = []
                linked_image = False
                high_stat_rows = []
                for url in case['proof_urls']:
                    pointer = MANIFEST['captures'][canonical_url(url)]
                    content, _ = read_capture(DIRECTORY / pointer['metadata'])
                    soup = BeautifulSoup(content, 'html.parser')
                    for tag in soup(['script', 'style']):
                        tag.decompose()
                    texts.append(soup.get_text(' ', strip=True))
                    texts.extend(image.get('alt', '') for image in soup.select('img[alt]'))
                    headings.extend(tag.get_text(' ', strip=True) for tag in soup.select('title,h1,h2'))
                    links.extend(a['href'] for a in soup.select('a[href]'))
                    high_stat_rows.extend(row.get_text(' ', strip=True) for row in soup.select('tr'))
                    if case.get('proof_image_name'):
                        linked_image |= any(any('/' + case['source_id'] in a['href'] for a in row.select('a[href]'))
                                            and any(case['proof_image_name'] in image.get('alt', '') for image in row.select('img[alt]'))
                                            for row in soup.select('tr'))
                combined = ' '.join(texts)
                self.assertTrue(any('2026' in heading and sport in heading.lower() for heading in headings))
                for text in case['proof_text']:
                    self.assertIn(text, combined)
                self.assertTrue(any('/' + case['source_id'] in link and '/roster/' in link for link in links), case['source_url'])
                if case.get('proof_image_name'):
                    self.assertTrue(linked_image, case['proof_image_name'])
                if high := case.get('proof_high_stat'):
                    self.assertTrue(any(row.startswith(high['label'] + ' ' + high['value'] + ' ')
                                        and high['name'] in row for row in high_stat_rows), high)
                if pair := case.get('paired_game_proof'):
                    sources = {}
                    for role in ('raw', 'linked'):
                        url = pair[role + '_url']
                        content, _ = read_capture(DIRECTORY / MANIFEST['captures'][canonical_url(url)]['metadata'])
                        soup = BeautifulSoup(content, 'html.parser')
                        date = re.search(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', soup.title.get_text(' ', strip=True))
                        self.assertIsNotNone(date)
                        self.assertEqual(dt.date(int(date[3]), int(date[1]), int(date[2])).isoformat(), pair['date'])
                        self.assertEqual(sorted(row['runs'] for row in published_totals(content)['hitting']), pair['runs'])
                        sources[role] = soup
                    self.assertEqual(self.batting_signatures(sources['raw'], name=pair['raw_name']),
                                     self.batting_signatures(sources['linked'], source_id=case['source_id']))
                for alias in case['aliases']:
                    key = normalize_name(alias['first_name'] + ' ' + alias['last_name'])
                    registered = PLAYER_NAME_ALIASES[(case['team'], sport, 2026)][key]
                    self.assertEqual(registered['source_id'], case['source_id'])
                    self.assertEqual(registered['source_url'], case['source_url'])


class ExactPlayerAliasScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.targets = {}
        for case in MANIFEST['cases']:
            team, _ = RealTeam.objects.get_or_create(abbreviation=case['team'], sport=case.get('sport', 'baseball'), defaults={'name': case['team']})
            player = Player.objects.create(real_team=team, first_name=case['first_name'], last_name=case['last_name'],
                                           source_id=case['source_id'], source_url=case['source_url'], season=2026, position='P')
            cls.targets[(case['team'], case['source_id'])] = player

    def parsed(self, team, alias):
        return {'hitting': {team.name: [{**alias, 'ab': 1}]}, 'pitching': {team.name: [{**alias, 'outs': 3}]}}

    def test_observed_aliases_resolve_to_the_exact_official_player(self):
        for case in MANIFEST['cases']:
            player = self.targets[(case['team'], case['source_id'])]
            for alias in case['aliases']:
                with self.subTest(team=case['team'], alias=alias):
                    prepared = prepare_game_logs(self.parsed(player.real_team, alias), game_date=dt.date(2026, 3, 1), sport=case.get('sport', 'baseball'))
                    for kind in ('hitting', 'pitching'):
                        self.assertEqual([target.pk for target, _ in prepared[kind]], [player.pk])

    def test_aliases_do_not_apply_to_another_team_sport_or_season(self):
        for index, case in enumerate(MANIFEST['cases']):
            alias = case['aliases'][0]
            source_sport = case.get('sport', 'baseball')
            other_sport = 'softball' if source_sport == 'baseball' else 'baseball'
            with self.subTest(team=case['team']):
                for sport, abbreviation, season in [(source_sport, 'OTHER' + str(index), 2026),
                                                     (other_sport, case['team'], 2026),
                                                     (source_sport, case['team'], 2027)]:
                    team, _ = RealTeam.objects.get_or_create(abbreviation=abbreviation, sport=sport, defaults={'name': abbreviation})
                    Player.objects.create(real_team=team, first_name=case['first_name'], last_name=case['last_name'],
                                          source_id=case['source_id'], source_url=case['source_url'], season=season, position='P')
                    with self.assertRaises(SourceError):
                        prepare_game_logs(self.parsed(team, alias), game_date=dt.date(season, 3, 1), sport=sport)
