"""School source redirects cannot import another institution's valid roster."""
import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from league.sources import (SourceError, _PublicRedirect, canonical_url, capture_source,
                            fetch_source, parse_roster, read_capture, require_source_host, school_source_hosts)


ROOT = Path(__file__).parent / 'source_fixtures' / 'roster_audit2026'
NJCU = 'https://www.njcugothicknights.com/sports/baseball/roster/2026'
FOREIGN = b'''<title>2026 Baseball Roster</title><h1>2026 Baseball Roster</h1>
<table><thead><tr><th>Full Name</th><th>Pos.</th></tr></thead><tbody><tr>
<td><a href="/sports/baseball/roster/another-player/1">Another Player</a></td><td>P</td>
</tr></tbody></table>'''


class SchoolSourceHostTests(SimpleTestCase):
    def cache(self, directory, requested, final, body):
        metadata = capture_source(body, url=final, directory=directory)
        index = Path(directory) / ('url-' + hashlib.sha256(canonical_url(requested).encode()).hexdigest() + '.index.json')
        index.write_text(json.dumps({'metadata': metadata['metadata_file'], 'requested_url': canonical_url(requested),
                                     'final_url': canonical_url(final)}))

    def test_actual_njcu_redirect_and_valid_year_foreign_page_are_both_rejected(self):
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        actual, metadata = read_capture(ROOT / manifest['captures'][NJCU]['metadata'])
        self.assertEqual(metadata['url'], 'https://keanathletics.com/')
        # Schema validation alone cannot establish which school owns a body.
        self.assertEqual(len(parse_roster(FOREIGN, source_url=NJCU, season=2026)), 1)
        for body in (actual, FOREIGN):
            with self.subTest(body_sha=hashlib.sha256(body).hexdigest()), tempfile.TemporaryDirectory() as directory:
                self.cache(directory, NJCU, metadata['url'], body)
                with self.assertRaisesMessage(SourceError, 'outside verified institution hosts'):
                    fetch_source(NJCU, capture_dir=directory, expected_hosts=school_source_hosts(NJCU))
                self.assertEqual(fetch_source(NJCU, capture_dir=directory), body)

    def test_live_final_response_and_redirect_hop_fail_before_foreign_body_read(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = 'https://keanathletics.com/sports/baseball/roster/2026'
        response.read.side_effect = AssertionError('Foreign body must not be read')
        opener = MagicMock()
        opener.open.return_value = response
        with patch('league.sources._public_url'), patch('league.sources.time.sleep'), \
                patch('league.sources.urllib.request.build_opener', return_value=opener):
            with self.assertRaisesMessage(SourceError, 'outside verified institution hosts'):
                fetch_source(NJCU, expected_hosts=school_source_hosts(NJCU))
        response.read.assert_not_called()
        with patch('league.sources._public_url') as public:
            with self.assertRaises(SourceError):
                _PublicRedirect(school_source_hosts(NJCU)).redirect_request(None, None, 302, '', {}, 'https://keanathletics.com/')
            public.assert_not_called()

    def test_all_191_verified_rosters_keep_explicit_same_institution_redirects(self):
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        checked = 0
        for source in manifest['audit']['sources']:
            if source['status'] == 'blocked':
                continue
            pointer = manifest['captures'][source['url']]
            metadata = json.loads((ROOT / pointer['metadata']).read_text())
            require_source_host(metadata['url'], school_source_hosts(source['url']))
            checked += 1
        self.assertEqual(checked, 191)
        require_source_host('https://www.sjfathletics.com/sports/baseball/roster/2026', school_source_hosts('http://athletics.sjfc.edu'))
        require_source_host('https://uticapioneers.com', school_source_hosts('https://www.ucpioneers.com'))
        require_source_host('https://gosmithbears.com', school_source_hosts('https://smithpioneers.com'))

    def test_malformed_host_ports_are_source_failures(self):
        for url in ('https://example.edu:bad/roster', 'https://example.edu:99999/roster', 'https://[broken/roster'):
            with self.subTest(url=url), self.assertRaises(SourceError):
                canonical_url(url)
