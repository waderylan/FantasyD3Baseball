"""Real 2026 school titles retain verified institution names across abbreviations."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .opponent_discovery import _crawl_school
from .sources import read_capture


class ScheduleHeadingAliasTests(SimpleTestCase):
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
