"""Live simulation source policy cannot reuse prior captures through recovery."""
import hashlib
import io
import os
import tempfile
import urllib.error
from unittest.mock import patch

from django.test import SimpleTestCase

from league.source_session import current_source_session, live_sources
from league.sources import SourceError, fetch_source


class Response(io.BytesIO):
    status = 200
    headers = {'Content-Type': 'text/html'}

    def geturl(self):
        return 'https://example.edu/roster/2026'


class LiveSourceSessionTests(SimpleTestCase):
    def test_live_context_ignores_valid_capture_even_when_nested_call_requests_cache(self):
        events = []
        url = 'https://example.edu/roster/2026'
        with tempfile.TemporaryDirectory() as directory:
            with patch('league.sources._public_url'), patch('league.sources.time.sleep'), \
                    patch('league.sources.urllib.request.build_opener') as opener:
                opener.return_value.open.side_effect = [Response(b'old roster'), Response(b'fresh roster')]
                self.assertEqual(fetch_source(url, capture_dir=directory), b'old roster')
                with live_sources(events.append, capture_dir=directory):
                    self.assertEqual(fetch_source(url, refresh=False), b'fresh roster')
                self.assertEqual(opener.return_value.open.call_count, 2)
                self.assertEqual(fetch_source(url, capture_dir=directory), b'fresh roster')
                self.assertEqual(opener.return_value.open.call_count, 2)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event['sha256'], hashlib.sha256(b'fresh roster').hexdigest())
        self.assertEqual(event['http_status'], 200)
        self.assertTrue(event['http_attempted'])
        self.assertFalse(event['cache_read'])
        self.assertIn('started_at', event)
        self.assertIn('elapsed_ms', event)
        self.assertIsNone(current_source_session())

    def test_live_context_does_not_fall_back_to_capture_after_http_failure(self):
        events = []
        url = 'https://example.edu/roster/2026'
        with patch('league.sources._public_url'), patch('league.sources.time.sleep'), \
                patch('league.sources.urllib.request.build_opener') as opener:
            opener.return_value.open.side_effect = urllib.error.HTTPError(url, 503, 'Unavailable', {}, None)
            with live_sources(events.append):
                with self.assertRaises(SourceError):
                    fetch_source(url)
        self.assertEqual(events[0]['status'], 'error')
        self.assertEqual(events[0]['http_status'], 503)
        self.assertNotIn('sha256', events[0])
        self.assertIsNone(current_source_session())

    def test_live_context_respects_explicit_offline_guard_instead_of_reading_cache(self):
        events = []
        with patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}):
            with live_sources(events.append):
                with self.assertRaisesRegex(SourceError, 'offline source mode'):
                    fetch_source('https://example.edu/roster/2026')
        self.assertFalse(events[0]['http_attempted'])

    def test_nested_session_restores_outer_observer_after_an_error(self):
        outer, inner = [], []
        with live_sources(outer.append):
            active = current_source_session()
            with self.assertRaisesRegex(ValueError, 'test failure'):
                with live_sources(inner.append):
                    raise ValueError('test failure')
            self.assertIs(current_source_session(), active)
        self.assertIsNone(current_source_session())
