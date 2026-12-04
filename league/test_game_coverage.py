"""Replay the bounded 2026 sample against independent published table totals."""
import datetime as dt
import json
import re
from pathlib import Path

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.published_totals import published_totals
from league.ingestion import validate_game_totals
from league.sources import SourceError, parse_boxscore, parse_calendar_json, read_capture


FIXTURES = Path(__file__).parent / 'source_fixtures' / 'game_coverage2026'


class ConferenceGameCoverageTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manifest = json.loads((FIXTURES / 'manifest.json').read_text(encoding='utf-8'))

    def parse(self, case, content=None, **changes):
        if content is None:
            content, _ = read_capture(FIXTURES / case['capture'])
        options = {'teams': case['teams'], 'game_date': dt.date.fromisoformat(case['date']), 'sport': case['sport']}
        return parse_boxscore(content, **{**options, **changes})

    def test_sample_checks_five_finished_games_from_each_of_twenty_feeds(self):
        counts = {}
        for case in self.manifest['cases']:
            key = case['conference'], case['sport']
            counts[key] = counts.get(key, 0) + 1
            self.assertTrue(case['capture'], case['event'])
        self.assertEqual(len(counts), 20)
        self.assertEqual(set(counts.values()), {5})
        self.assertEqual(len(self.manifest['discovery']), 20)

    def test_all_twenty_discovery_feeds_include_verified_page_and_api_inputs(self):
        captures = self.manifest['captures']
        for feed in self.manifest['discovery']:
            with self.subTest(conference=feed['conference'], sport=feed['sport']):
                page, _ = read_capture(FIXTURES / captures[feed['calendar_url']]['metadata'])
                self.assertIn(b'/services/responsive-calendar.ashx', page)
                payload, _ = read_capture(FIXTURES / captures[feed['calendar_api_url']]['metadata'])
                events = json.loads(payload)
                self.assertIsInstance(events, list)
                self.assertGreater(len(events), 0)

    def test_nine_real_calendar_failures_remain_explicit(self):
        expected = {'littleeast': {61615}, 'newmac': {75111}, 'odac': {161303, 161304, 161323, 164339, 164344}}
        reviewed_aliases = {('littleeast', 'baseball'): {'littleeast:baseball:62275'},
            ('littleeast', 'softball'): {'littleeast:softball:62320', 'littleeast:softball:62325'},
            ('newmac', 'baseball'): {'newmac:baseball:76719'}}
        captures = self.manifest['captures']
        for feed in self.manifest['discovery']:
            with self.subTest(conference=feed['conference'], sport=feed['sport']):
                content, _ = read_capture(FIXTURES / captures[feed['calendar_api_url']]['metadata'])
                options = {'conference_slug': feed['conference'], 'source_url': feed['calendar_url'],
                           'sport': feed['sport'], 'start': dt.date(2026, 1, 1), 'end': dt.date(2026, 12, 31)}
                errors = []
                games = parse_calendar_json(content, **options, errors=errors)
                missing = expected.get(feed['conference'], set()) if feed['sport'] == 'softball' else set()
                missing_scores = {88185, 88186} if (feed['conference'], feed['sport']) == ('cciw', 'softball') else set()
                self.assertEqual({error['source_id'] for error in errors}, missing | missing_scores)
                reviewed = reviewed_aliases.get((feed['conference'], feed['sport']), set())
                retained_aliases = {event for game in games for event in game.get('duplicate_source_event_ids', [])}
                self.assertTrue(reviewed <= retained_aliases)
                self.assertFalse(reviewed & {game['source_event_id'] for game in games})
                duplicates = feed.get('duplicate_events', 0) + len(reviewed)
                self.assertEqual(sum(len(game.get('duplicate_source_event_ids', [])) for game in games), duplicates)
                self.assertEqual(len(games), feed['scheduled'] - len(missing) - len(missing_scores) - duplicates)
                self.assertEqual(sum(game['status'] == 'FINAL' for game in games), feed['finished'] - len(missing) - duplicates)
                for game in games:
                    self.assertTrue(game['away_team_name'])
                    self.assertTrue(game['home_team_name'])
                if missing or missing_scores:
                    with self.assertRaises(SourceError):
                        parse_calendar_json(content, **options)

    def test_all_sampled_boxes_replay_the_observed_parser_outcome(self):
        for case in self.manifest['cases']:
            with self.subTest(event=case['event']):
                if case['parser_status'] == 'error':
                    with self.assertRaisesMessage(SourceError, case['parser_error']):
                        self.parse(case)
                else:
                    parsed = self.parse(case)
                    self.assertEqual(set(parsed['hitting']), set(case['teams']))
                    self.assertEqual(set(parsed['pitching']), set(case['teams']))

    def test_player_aggregates_equal_independently_read_publisher_totals(self):
        for case in self.manifest['cases']:
            if case['parser_status'] != 'ok':
                continue
            with self.subTest(event=case['event']):
                content, _ = read_capture(FIXTURES / case['capture'])
                parsed = self.parse(case, content)
                oracle = published_totals(content)
                for kind in ('hitting', 'pitching'):
                    self.assertEqual(len(oracle[kind]), 2)
                    expected = []
                    actual = []
                    # Headers can differ by side (for example, pitching HR).
                    for team, records in parsed[kind].items():
                        matches = [totals for totals in oracle[kind]
                                   if all(sum(row[field] for row in records) == value for field, value in totals.items())]
                        self.assertTrue(matches, (case['event'], kind, team, oracle[kind]))
                        chosen = matches[0]
                        expected.append(tuple(sorted(chosen.items())))
                        actual.append(tuple(sorted((field, sum(row[field] for row in records)) for field in chosen)))
                        oracle[kind].remove(chosen)
                    self.assertCountEqual(actual, expected)
                    self.assertEqual(oracle[kind], [])

    def test_validated_boxes_match_both_independent_calendar_scores(self):
        for case in self.manifest['cases']:
            if case['status'] != 'ok':
                continue
            with self.subTest(event=case['event']):
                away, home = case['teams']
                game = {'away_team_name': away, 'home_team_name': home,
                        'away_score': case['away_score'], 'home_score': case['home_score']}
                validate_game_totals(self.parse(case), game)

    def test_real_captures_reject_a_different_date_or_opponent(self):
        for sport in ('baseball', 'softball'):
            case = next(case for case in self.manifest['cases'] if case['sport'] == sport and case['parser_status'] == 'ok')
            with self.subTest(sport=sport):
                with self.assertRaises(SourceError):
                    self.parse(case, game_date=dt.date.fromisoformat(case['date']) + dt.timedelta(days=1))
                away, home = case['teams']
                with self.assertRaises(SourceError):
                    self.parse(case, teams={away: case['teams'][away], 'Unrelated College': []})

    def test_liberty_wrong_opponent_link_remains_rejected_after_school_alias_fixes(self):
        case = next(case for case in self.manifest['cases'] if case['event'] == 'liberty:softball:68669')
        self.assertEqual(case['status'], 'error')
        self.assertEqual(case['parser_status'], 'error')
        self.assertNotIn('John Jay', case['teams'])
        with self.assertRaisesMessage(SourceError, "Cannot identify stat table team 'John Jay 0'"):
            self.parse(case)
