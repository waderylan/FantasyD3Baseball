"""Real 2026 school titles retain verified institution names across abbreviations."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .opponent_discovery import _crawl_school, parse_school_schedule
from .sources import SourceError, canonical_url, read_capture


class ScheduleHeadingAliasTests(SimpleTestCase):
    def test_presto_school_cards_keep_opponents_native_ids_and_box_urls(self):
        root = Path(__file__).parent/'source_fixtures/northwest2026'
        manifest = json.loads((root/'manifest.json').read_text(encoding='utf-8'))
        for sport, label, native, box in [('baseball', 'MSOE', 'gl5f2u9wtf5q0yfi', '20260221_gl5f.xml'),
                                          ('softball', 'Bushnell', 'twy5ev1ly6loeu5k', '20260207_twy5.xml')]:
            url = 'https://wubearcats.com/sports/'+('bsb' if sport == 'baseball' else 'sball')+'/2025-26/schedule'
            content, _ = read_capture(root/manifest['captures'][canonical_url(url)]['metadata'])
            result = parse_school_schedule(content, source_url=url, season=2026, sport=sport, school_names=['Willamette'])
            self.assertGreater(len(result['opponents']), 20)
            row = next(row for row in result['opponents'] if row['source_event_id'] == native)
            self.assertEqual(row['label'], label)
            self.assertTrue(row['box_score_url'].endswith(box))

    def test_school_season_headers_reject_conflicts_and_accept_spring_academic_year(self):
        content = b'<title>2025-26 Baseball Schedule - Example College</title><div class="event-row" data-event-id="native-1"><span class="event-opponent-name">Other College</span></div>'
        result = parse_school_schedule(content, source_url='https://example.edu/schedule', season=2026,
            sport='baseball', school_names=['Example College'])
        self.assertEqual(result['opponents'][0]['label'], 'Other College')
        with self.assertRaises(SourceError):
            parse_school_schedule(content+b'<h1>2026-27 Baseball Schedule</h1>', source_url='https://example.edu/schedule',
                season=2026, sport='baseball', school_names=['Example College'])

    def test_official_full_names_match_their_configured_abbreviated_programs(self):
        root = Path(__file__).parent/'source_fixtures/school_schedule_names2026'
        manifest = json.loads((root/'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(len(manifest['cases']), 12)
        for case in manifest['cases']:
            with self.subTest(school=case['school'], sport=case['sport']):
                content, metadata = read_capture(root/case['capture'])
                team = SimpleNamespace(pk=1, name=case['school'], abbreviation='LOCAL-ABBR', aliases=[],
                    sport=case['sport'], roster_url=case['url'].replace('/schedule/', '/roster/'))
                with patch('league.opponent_discovery.cached_fetch', return_value=content):
                    result = _crawl_school((team, 'test'), season=2026, capture_dir=root, offline=True, refresh=False)
                self.assertEqual(result['status'], 'ok')
                self.assertEqual(result['heading'], case['heading'])
                self.assertEqual(len(result['opponents']), case['opponents'])
                self.assertEqual(result['sha256'], metadata['sha256'])
