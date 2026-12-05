"""Captured official Northwest membership, roster and schedule evidence."""
import datetime as dt
import json
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.catalog_discovery import parse_standings
from league.catalog_northwest import (NORTHWEST_CONFERENCES, NORTHWEST_POSITION_CORRECTIONS,
    NORTHWEST_REDIRECT_HOSTS, NORTHWEST_TEAM_ALIASES, northwest_source_urls)
from league.roster_recovery import biography_position
from league.sources import (SourceError, calendar_api_url, canonical_url, normalize_name,
                            parse_calendar_json, parse_roster, read_capture)


DIRECTORY = Path(__file__).parent / 'source_fixtures' / 'northwest2026'
MANIFEST = json.loads((DIRECTORY / 'manifest.json').read_text(encoding='utf-8'))


def body(url):
    return read_capture(DIRECTORY / MANIFEST['captures'][canonical_url(url)]['metadata'])[0]


class NorthwestSourceTests(SimpleTestCase):
    def test_both_official_standings_independently_match_registered_programs(self):
        for sport, count in [('baseball', 9), ('softball', 8)]:
            url = f'https://nwcsports.com/standings.aspx?path={sport}'
            members = parse_standings(body(url), source_url=url, season=2026, sport=sport)
            programs = NORTHWEST_CONFERENCES['northwest']['teams' if sport == 'baseball' else 'softball_teams']
            self.assertEqual(len(members), count)
            labels = {normalize_name(row['label']) for row in members}
            matched = set()
            for name, abbreviation, _ in programs:
                aliases = {normalize_name(value) for value in [name, *NORTHWEST_TEAM_ALIASES[abbreviation]]}
                found = labels & aliases
                self.assertEqual(len(found), 1, name)
                self.assertFalse(found & matched, name)
                matched.update(found)
            self.assertEqual(labels, matched)
            self.assertEqual('whitman' in labels, sport == 'baseball')

    def test_all_17_rosters_have_exact_source_identities_positions_and_portrait_counts(self):
        players = photos = 0
        for program in MANIFEST['programs']:
            with self.subTest(school=program['abbreviation'], sport=program['sport']):
                source = program['roster']
                overrides = {key: value['position'] for key, value in NORTHWEST_POSITION_CORRECTIONS.get(
                    (program['abbreviation'], program['sport'], 2026), {}).items()}
                records = parse_roster(body(source['url']), source_url=source['url'], season=2026,
                    sport=program['sport'], position_overrides=overrides)
                self.assertEqual(len(records), source['players'])
                self.assertEqual(sum(bool(row['photo_url']) for row in records), source['photos'])
                self.assertTrue(all(row['source_id'] and row['position'] != 'UNK' for row in records))
                self.assertEqual(len({row['source_id'] for row in records}), len(records))
                players += len(records)
                photos += sum(bool(row['photo_url']) for row in records)
        self.assertEqual((players, photos), (584, 582))

    def test_willamette_presto_thumbnail_and_mobile_labels_do_not_replace_athlete_facts(self):
        urls = northwest_source_urls('NWCWIL', 'baseball')
        rows = parse_roster(body(urls['roster']), source_url=urls['roster'], season=2026, sport='baseball')
        nate = next(row for row in rows if row['source_id'] == 'hamburger_nate_wr8s')
        self.assertEqual((nate['first_name'], nate['last_name'], nate['position'], nate['class_year']),
                         ('Nate', 'Hamburger', 'OF', 'SR'))
        self.assertIn('/2025-26/photos/0001/hs_Nate_Hamburger.jpg', nate['photo_url'])
        for sport in ('baseball', 'softball'):
            url = northwest_source_urls('NWCWIL', sport)['roster']
            with self.assertRaises(SourceError):
                parse_roster(body(url), source_url=url, season=2027, sport=sport)
        with self.assertRaises(ValueError):
            northwest_source_urls('NWCWHM', 'softball')
        with self.assertRaises(ValueError):
            northwest_source_urls('NWCWIL', 'baseball', season=2027)

    def test_empty_plu_position_uses_exact_official_2026_biography(self):
        correction = NORTHWEST_POSITION_CORRECTIONS[('NWCPLU', 'softball', 2026)]['15145']
        content = body(correction['source_url'])
        proof = biography_position(content, source_url=correction['source_url'], season=2026,
            sport='softball', player_name='Aby Redwine')
        self.assertEqual((proof['role'], proof['value'], proof['position']), ('player', 'Utility', 'IF'))
        roster = northwest_source_urls('NWCPLU', 'softball')['roster']
        with self.assertRaises(SourceError):
            parse_roster(body(roster), source_url=roster, season=2026, sport='softball')
        rows = parse_roster(body(roster), source_url=roster, season=2026, sport='softball',
            position_overrides={'15145': correction['position']})
        self.assertEqual(next(row['position'] for row in rows if row['source_id'] == '15145'), 'IF')

    def test_conference_calendar_adapter_preserves_statuses_doubleheaders_and_missing_boxes(self):
        start, end = dt.date(2026, 1, 1), dt.date(2026, 12, 31)
        for calendar in MANIFEST['calendars']:
            api = calendar_api_url(body(calendar['url']), calendar_url=calendar['url'], start=start, end=end)
            self.assertEqual(canonical_url(api), canonical_url(calendar['api_url']))
            errors = []
            games = parse_calendar_json(body(api), conference_slug='northwest', source_url=calendar['url'],
                start=start, end=end, sport=calendar['sport'], errors=errors)
            self.assertEqual(errors, [])
            self.assertEqual(len(games), calendar['games'])
            self.assertEqual(len({game['source_event_id'] for game in games}), len(games))
            self.assertTrue(all(game['date'].year == 2026 for game in games))
            self.assertEqual(sum(game['game_number'] == 2 for game in games), calendar['doubleheader_second_games'])
            self.assertEqual(sum(game['status'] == 'FINAL' and bool(game['box_score_url']) for game in games),
                             calendar['final_box_urls'])
        missing = MANIFEST['calendars'][1]['final_without_box_score']
        self.assertEqual([row['id'] for row in missing], ['northwest:softball:57344'])

    def test_every_school_schedule_and_sciac_discovery_seed_identifies_the_requested_season(self):
        for program in MANIFEST['programs']:
            source = program['schedule']
            soup = BeautifulSoup(body(source['url']), 'html.parser')
            heading = soup.title.get_text(' ', strip=True)
            self.assertRegex(heading.lower(), rf'2026\s+{program["sport"]}\s+schedule')
            links = {anchor['href'] for anchor in soup.select('a[href]') if 'boxscore' in anchor['href'].lower()}
            self.assertEqual(len(links), source['box_links'])
        for seed in MANIFEST['seeds']:
            soup = BeautifulSoup(body(seed['url']), 'html.parser')
            links = {anchor.get_text(' ', strip=True): anchor['href']
                for anchor in soup.select('.sidearm-schedule-game-opponent-name a[href]')}
            for name, url in seed['opponents'].items():
                self.assertEqual(links[name], url)
        self.assertEqual(set(MANIFEST['seeds'][0]['opponents']), {'George Fox University', 'Whitworth (at APU)'})
        self.assertIn('Willamette University', MANIFEST['seeds'][1]['opponents'])

    def test_redirect_evidence_remains_limited_to_the_same_official_school(self):
        for redirect in MANIFEST['redirects']:
            _, metadata = read_capture(DIRECTORY / redirect['metadata'])
            pair = {urlsplit(redirect['requested_url']).hostname, urlsplit(metadata['url']).hostname}
            self.assertIn(pair, NORTHWEST_REDIRECT_HOSTS)
            self.assertEqual(redirect['sha256'], metadata['sha256'])
