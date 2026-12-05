"""Independent calendar year and native-identity consistency regressions."""
import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.presto_calendar import parse_presto_calendar, sunyac_members
from league.ingestion import discover_games
from league.source_session import live_sources
from league.sources import SourceError, read_capture


DIRECTORY = Path(__file__).parent / 'source_fixtures' / 'sunyac2026'


class PrestoCalendarReviewTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        manifest = json.loads((DIRECTORY / 'manifest.json').read_text())
        cls.content = read_capture(DIRECTORY / manifest['evidence']['baseball_calendar']['capture'])[0]
        cls.standings = read_capture(DIRECTORY / manifest['evidence']['baseball_standings']['capture'])[0]
        cls.url = manifest['evidence']['baseball_calendar']['url']

    def parse(self, content, **kwargs):
        return parse_presto_calendar(content, conference_slug='sunyac', source_url=self.url,
            sport='baseball', start=kwargs.pop('start', dt.date(2026, 1, 1)),
            end=kwargs.pop('end', dt.date(2026, 12, 31)), **kwargs)

    def test_conflicting_main_heading_cannot_borrow_another_2026_heading(self):
        for selector, label in [('title', '2027 Baseball Schedule'), ('h1', '2027 Baseball Schedule'),
                ('h1', '2026 Softball Schedule')]:
            soup = BeautifulSoup(self.content, 'html.parser')
            tag = soup.select_one(selector)
            if tag is None:
                tag = soup.new_tag(selector)
                soup.body.insert(0, tag)
            tag.string = label
            with self.subTest(selector=selector, label=label), self.assertRaises(SourceError):
                self.parse(str(soup).encode())
        soup = BeautifulSoup(self.standings, 'html.parser')
        soup.title.string = '2027 Baseball Standings'
        with self.assertRaises(SourceError):
            sunyac_members(str(soup).encode(), season=2026, sport='baseball')

    def test_academic_years_end_in_the_requested_spring_season(self):
        for label, valid in [('2025-26', True), ('2025-2026', True), ('2026-27', False)]:
            soup = BeautifulSoup(self.content, 'html.parser')
            for tag in soup.select('title,h1,h2'):
                text = tag.get_text(' ', strip=True)
                if '2026' in text and 'Baseball' in text:
                    tag.string = text.replace('2026', label)
            with self.subTest(label=label):
                if valid:
                    self.assertEqual(len(self.parse(str(soup).encode())), 228)
                else:
                    with self.assertRaises(SourceError):
                        self.parse(str(soup).encode())

    def test_conflicting_native_id_outside_requested_day_quarantines_both_copies(self):
        for position in ('before', 'after'):
            soup = BeautifulSoup(self.content, 'html.parser')
            first = soup.select_one('tr.event-row')
            identity = first['data-event-id']
            original = next(game for game in self.parse(self.content) if game['source_details']['event_id'] == identity)
            other_day = dt.date(2026, 4, 1)
            if original['date'] == other_day:
                other_day += dt.timedelta(days=1)
            month = soup.new_tag('section', attrs={'class': f'section-event-month {other_day.strftime("%B")}'})
            date = soup.new_tag('div', attrs={'class': 'section-event-date',
                'data-date': other_day.strftime('%a. %d')})
            table = soup.new_tag('table')
            duplicate = BeautifulSoup(str(first), 'html.parser').select_one('tr.event-row')
            table.append(duplicate)
            date.append(table)
            month.append(date)
            if position == 'before':
                soup.body.insert(0, month)
            else:
                soup.body.append(month)
            errors = []
            games = self.parse(str(soup).encode(), start=original['date'], end=original['date'], errors=errors)
            with self.subTest(position=position):
                self.assertFalse(any(game['source_details']['event_id'] == identity for game in games))
                self.assertTrue(any('Conflicting copies' in error['error'] for error in errors))

    def test_daily_live_path_keeps_fresh_source_policy_and_explicit_unknown_timezone(self):
        conference = SimpleNamespace(adapter='presto', slug='sunyac',
            calendar_url='https://sunyacsports.com/sports/bsb/{academic_season}/schedule')
        observed = []
        day = dt.date(2026, 4, 18)
        with live_sources(observed.append, capture_dir='captured-live-proof'), \
                patch('league.sources._fetch_source', return_value=self.content) as fetch:
            games = discover_games(conference, sport='baseball', start=day, end=day, refresh=False)
        self.assertEqual(fetch.call_args.args[0], self.url)
        self.assertTrue(fetch.call_args.kwargs['refresh'])
        self.assertEqual(fetch.call_args.kwargs['capture_dir'], 'captured-live-proof')
        self.assertEqual(len(observed), 1)
        self.assertEqual(len(games), 5)
        self.assertTrue(all(game['date'] == day and game['source_timezone'] == ''
            and game['start_time_utc'] is None for game in games))
