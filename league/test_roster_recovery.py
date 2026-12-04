"""Season and identity validation for automatic official roster recovery."""
import os
from unittest.mock import patch

from django.test import SimpleTestCase

from league.roster_recovery import biography_position, fetch_rendered_roster, parse_roster_with_biographies, recover_roster
from league.sources import SourceError


ROSTER = """<h1>2026 Softball Roster</h1><table><thead><tr>
<th>Name</th><th>Pos.</th><th>Cl.</th></tr></thead><tbody>
<tr><td><a href="/sports/softball/roster/jane-player/42">Jane Player</a></td><td>{position}</td><td>So.</td></tr>
<tr><td><a href="/sports/softball/roster/amy-player/43">Amy Player</a></td><td>OF</td><td>Fr.</td></tr>
</tbody></table>"""
BIO = """<title>Jane Player - Softball</title><h2>2027 Softball Roster</h2>
<h2 class="sidearm-roster-player-heading"><span class="sidearm-roster-player-name">Jane Player</span></h2>
<div class="sidearm-roster-player-fields"><span class="sidearm-roster-player-field-label">Position</span><span>Pitcher</span></div>
<section class="sidearm-roster-player-historical"><ul>
<li class="sidearm-list-card-item"><span class="sidearm-roster-player-first-name">2025</span><div class="sidearm-roster-player-position-short">Pitcher</div></li>
<li class="sidearm-list-card-item"><span class="sidearm-roster-player-first-name">2026</span><div class="sidearm-roster-player-position-short">{position}</div></li>
</ul></section>"""
URL = 'https://example.edu/sports/softball/roster/2026'
BIO_URL = 'https://example.edu/sports/softball/roster/jane-player/42'


class RosterRecoveryTests(SimpleTestCase):
    def test_offline_rendering_stops_before_dns_and_browser_start(self):
        for value in ('1', 'TRUE', 'yes'):
            with self.subTest(value=value), patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': value}), \
                    patch('league.roster_recovery._public_url', side_effect=AssertionError('Offline DNS lookup')), \
                    patch.dict('sys.modules', {'playwright.sync_api': None}):
                with self.assertRaisesMessage(SourceError, 'offline source mode'):
                    fetch_rendered_roster(URL, season=2026, sport='softball')

    def test_cached_challenge_cannot_escape_offline_mode_through_browser_recovery(self):
        with patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}), \
                patch('league.roster_recovery.fetch_source', return_value=b'JavaScript is disabled'), \
                patch('league.roster_recovery._public_url', side_effect=AssertionError('Offline DNS lookup')), \
                patch.dict('sys.modules', {'playwright.sync_api': None}):
            with self.assertRaisesMessage(SourceError, 'offline source mode'):
                recover_roster(athletics_url='https://example.edu', season=2026, sport='softball')

    def test_uses_exact_season_historical_position_after_current_year_redirect(self):
        proof = biography_position(BIO.format(position='Catcher'), source_url=BIO_URL,
                                   season=2026, sport='softball', player_name='Jane Player')
        self.assertEqual(proof['position'], 'C')
        self.assertEqual(proof['season'], 2026)

    def test_rejects_wrong_identity_sport_season_and_conflicting_history(self):
        for content, name, sport, season in [
            (BIO.format(position='Catcher'), 'Other Athlete', 'softball', 2026),
            (BIO.format(position='Catcher'), 'Jane Player', 'baseball', 2026),
            (BIO.format(position='Catcher'), 'Jane Player', 'softball', 2024),
            (BIO.format(position='Catcher').replace('2025', '2026'), 'Jane Player', 'softball', 2026),
        ]:
            with self.subTest(name=name, sport=sport, season=season), self.assertRaises(SourceError):
                biography_position(content, source_url=BIO_URL, season=season, sport=sport, player_name=name)

    def test_recovers_blank_position_from_linked_school_bio(self):
        evidence = []
        with patch('league.roster_recovery.fetch_source', return_value=BIO.format(position='Catcher')) as fetch:
            players = parse_roster_with_biographies(ROSTER.format(position=''), source_url=URL,
                        season=2026, sport='softball', provenance=evidence)
        self.assertEqual([(p['source_id'], p['position']) for p in players], [('42', 'C'), ('43', 'OF')])
        self.assertEqual(evidence[0]['roster_value'], '')
        self.assertEqual(fetch.call_args.args[0], BIO_URL)

    def test_excludes_assistant_only_after_requested_season_role_is_proven(self):
        with patch('league.roster_recovery.fetch_source', return_value=BIO.format(position='Student Assistant')):
            players = parse_roster_with_biographies(ROSTER.format(position='Asst.'), source_url=URL,
                                                   season=2026, sport='softball')
        self.assertEqual([p['source_id'] for p in players], ['43'])
        with patch('league.roster_recovery.fetch_source', side_effect=SourceError('Unavailable')):
            with self.assertRaisesRegex(SourceError, 'Jane Player'):
                parse_roster_with_biographies(ROSTER.format(position='Asst.'), source_url=URL,
                                             season=2026, sport='softball')

    def test_rejects_incomplete_positions_and_cross_school_bio_without_partial_roster(self):
        for html in [ROSTER.format(position=''), ROSTER.format(position='').replace(BIO_URL.removeprefix('https://example.edu'), 'https://other.edu/player/42')]:
            with patch('league.roster_recovery.fetch_source', side_effect=SourceError('Unavailable')):
                with self.assertRaisesRegex(SourceError, 'Unresolved official roster positions'):
                    parse_roster_with_biographies(html, source_url=URL, season=2026, sport='softball')

    def test_unknown_position_requires_explicit_flag_and_failed_official_bio(self):
        with patch('league.roster_recovery.fetch_source', side_effect=SourceError('Position unpublished')):
            proof = []
            players = parse_roster_with_biographies(ROSTER.format(position=''), source_url=URL,
                season=2026, sport='softball', allow_unknown_positions=True, provenance=proof)
        self.assertEqual(players[0]['position'], 'UNK')
        self.assertEqual(proof[0]['player'], 'Jane Player')
        self.assertIn('Position unpublished', proof[0]['error'])
        with patch('league.roster_recovery.fetch_source', side_effect=SourceError('Unavailable')):
            with self.assertRaises(SourceError):
                parse_roster_with_biographies(ROSTER.format(position='Asst.'), source_url=URL,
                    season=2026, sport='softball', allow_unknown_positions=True)

    def test_preserves_strict_season_and_duplicate_validation(self):
        for html in [ROSTER.format(position='').replace('2026', '2025'),
                     ROSTER.format(position='C').replace('amy-player/43', 'jane-player/42')]:
            with patch('league.roster_recovery.fetch_source') as fetch, self.assertRaises(SourceError):
                parse_roster_with_biographies(html, source_url=URL, season=2026, sport='softball')
            fetch.assert_not_called()

    def test_browser_recovery_is_limited_to_javascript_challenge(self):
        with patch('league.roster_recovery.fetch_source', return_value=b'Gameday'), patch('league.roster_recovery.fetch_rendered_roster') as render:
            with self.assertRaises(SourceError):
                recover_roster(athletics_url='https://example.edu', season=2026, sport='softball')
        render.assert_not_called()


class CapturedRosterAuditTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        import json
        from pathlib import Path
        super().setUpClass()
        cls.root = Path(__file__).parent / 'source_fixtures' / 'roster_audit2026'
        cls.manifest = json.loads((cls.root / 'manifest.json').read_text(encoding='utf-8'))

    def captured_fetch(self, url, **kwargs):
        from league.sources import canonical_url, read_capture
        captures = {canonical_url(key): value for key, value in self.manifest['captures'].items()}
        entry = captures.get(canonical_url(url))
        if entry is None:
            raise SourceError('No captured official response; network disabled during replay.')
        return read_capture(self.root / entry['metadata'])[0]

    def test_all_captures_preserve_response_digests_and_redirect_destinations(self):
        from league.sources import canonical_url, read_capture
        for url, entry in self.manifest['captures'].items():
            with self.subTest(url=url):
                content, metadata = read_capture(self.root / entry['metadata'])
                self.assertTrue(content)
                self.assertEqual(canonical_url(metadata['url']), canonical_url(entry['final_url']))

    def test_every_membership_replays_from_its_official_sport_and_season_standings(self):
        from league.catalog_discovery import parse_standings
        audit = self.manifest['audit']
        self.assertEqual(len(audit['memberships']), 20)
        self.assertEqual(sum(len(case['members']) for case in audit['memberships']), 193)
        for case in audit['memberships']:
            with self.subTest(conference=case['conference'], sport=case['sport']):
                self.assertEqual(case['status'], 'verified')
                members = parse_standings(self.captured_fetch(case['url']), source_url=case['url'],
                                          season=2026, sport=case['sport'])
                self.assertEqual([member['label'] for member in members], case['members'])

    def test_all_published_rosters_replay_with_exact_identity_counts_and_pending_positions(self):
        from league.catalog_sources import ROSTER_POSITION_CORRECTIONS
        audit = self.manifest['audit']
        self.assertEqual(len(audit['sources']), 193)
        self.assertEqual(audit['summary'], {'memberships_verified': 193, 'rosters_verified': 187,
                         'rosters_with_pending_positions': 4, 'rosters_blocked': 2})
        pending = []
        with patch('league.roster_recovery.fetch_source', side_effect=self.captured_fetch):
            for source in audit['sources']:
                with self.subTest(team=source['team'], sport=source['sport']):
                    if source['status'] == 'blocked':
                        self.assertEqual(source['team'], 'NJANJCU')
                        self.assertIn('2026', source['error'])
                        continue
                    corrections = ROSTER_POSITION_CORRECTIONS.get((source['team'], source['sport'], 2026), {})
                    records = parse_roster_with_biographies(self.captured_fetch(source['url']),
                        source_url=source['url'], season=2026, sport=source['sport'],
                        position_overrides={key: value['position'] for key, value in corrections.items()},
                        allow_unknown_positions=True)
                    self.assertEqual(len(records), source['players'])
                    actual = [record['source_id'] for record in records if record['position'] == 'UNK']
                    self.assertEqual(actual, [record['source_id'] for record in source['pending_positions']])
                    pending.extend((source['team'], source['sport'], value) for value in actual)
        self.assertEqual(len(pending), 6)
        self.assertEqual({value[2] for value in pending}, {'12068', '17479', '17401', '17403', '17410', '17004'})
