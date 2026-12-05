"""SUNYAC operator replay uses the real shared HTTP cache, without transport mocks."""
import datetime as dt
import hashlib
import io
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase

from league.catalog_discovery import discover_roster_source, standings_for_season
from league.catalog_sunyac import SUNYAC_CONFERENCES
from league.ingestion import discover_games
from league.sources import canonical_url, fetch_source, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'sunyac2026'


class SUNYACRestoredCacheTests(SimpleTestCase):
    def test_operator_restore_replays_membership_rosters_and_both_calendars_offline(self):
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        self.assertEqual(len(manifest['captures']), 23)
        row = SUNYAC_CONFERENCES['sunyac']
        conference = SimpleNamespace(slug='sunyac', adapter='presto', **{key: row[key] for key in ('calendar_url', 'softball_calendar_url')})
        with tempfile.TemporaryDirectory() as cache, patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}), \
                patch('league.sources._public_url', side_effect=AssertionError('Offline replay attempted HTTP transport.')):
            output = io.StringIO()
            call_command('restore_source_cache', manifest=str(ROOT / 'manifest.json'), cache_dir=cache, stdout=output)
            self.assertIn('23 source responses restored', output.getvalue())
            for requested_url, pointer in manifest['captures'].items():
                content, original = read_capture(ROOT / pointer['metadata'])
                self.assertEqual(fetch_source(requested_url, capture_dir=cache), content)
                index = Path(cache) / ('url-' + hashlib.sha256(canonical_url(requested_url).encode()).hexdigest() + '.index.json')
                restored = json.loads(index.read_text())
                self.assertEqual(restored['requested_url'], canonical_url(requested_url))
                self.assertEqual(restored['final_url'], pointer['final_url'])
                _, metadata = read_capture(Path(cache) / restored['metadata'])
                self.assertEqual(metadata['fetched_at'], original['fetched_at'])
            for sport, members_count, fixtures_count in [('baseball', 7, 228), ('softball', 10, 318)]:
                _, members = standings_for_season(conference, season=2026, sport=sport, capture_dir=cache, refresh=False)
                self.assertEqual(len(members), members_count)
                errors = []
                games = discover_games(conference, sport=sport, start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31),
                                       capture_dir=cache, refresh=False, source_errors=errors)
                self.assertEqual(errors, [])
                self.assertEqual(len(games), fixtures_count)
            players = 0
            for source in manifest['rosters']:
                roster = discover_roster_source(athletics_url=f'https://{source["host"]}/', existing_url=source['url'],
                    season=2026, sport=source['sport'], capture_dir=cache, refresh=False, include_records=True)
                self.assertEqual(roster['players'], source['players'])
                players += roster['players']
            self.assertEqual(players, 491)
