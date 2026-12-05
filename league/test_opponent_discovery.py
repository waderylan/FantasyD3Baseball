import tempfile
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from league.models import Conference, ConferenceMembership, RealTeam
from league.opponent_discovery import _candidates, cached_fetch, discover_schedule_opponents, opponent_label, parse_school_schedule, schedule_urls
from league.sources import SourceError


HTML = b'''<title>2026 Baseball Schedule - Example University Athletics</title>
<li class="sidearm-schedule-game" data-game-id="1"><div class="sidearm-schedule-game-opponent-name"><a href="https://other.edu/">Other</a></div><div class="sidearm-schedule-game-opponent-date">Mar 1</div><div class="sidearm-schedule-game-links-boxscore"><a href="/boxscore/1">Box Score</a></div></li>
<li class="sidearm-schedule-game" data-game-id="2"><div class="sidearm-schedule-game-opponent-name"><a href="https://other.edu/">Other</a></div></li>'''


class ScheduleOpponentParserTests(SimpleTestCase):
    def parse(self, content=HTML, **kwargs):
        return parse_school_schedule(content, source_url='https://example.edu/sports/baseball/schedule/2026', season=2026, sport='baseball', school_names=['Example University'], **kwargs)

    def test_sidearm_opponents_links_and_doubleheaders(self):
        rows = self.parse()['opponents']
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['athletics_url'], 'https://other.edu/')
        self.assertEqual(rows[0]['box_score_url'], 'https://example.edu/boxscore/1')

    def test_wrong_year_sport_and_school_rejected(self):
        for original, replacement in [(b'2026', b'2027'), (b'Baseball Schedule', b'Softball Schedule'), (b'Example University', b'Different University')]:
            with self.subTest(replacement=replacement), self.assertRaises(SourceError):
                self.parse(HTML.replace(original, replacement))

    def test_unsupported_empty_schedule_is_error(self):
        with self.assertRaisesMessage(SourceError, 'No supported opponent'):
            self.parse(b'<title>2026 Baseball Schedule - Example University</title>')

    def test_presto_schedule_and_internal_links(self):
        body = b'<title>2026 Baseball Schedule - Example University</title><table class="schedule"><tbody><tr><td class="date">March 1</td><td class="opponent"><a href="/teams/other">at Other</a></td><td><a href="/boxscores/1.htm">Box Score</a></td></tr></tbody></table>'
        row = self.parse(body)['opponents'][0]
        self.assertEqual(row['label'], 'Other')
        self.assertEqual(row['athletics_url'], '')
        self.assertEqual(row['box_score_url'], 'https://example.edu/boxscores/1.htm')

    def test_offline_missing_capture_never_calls_transport(self):
        with tempfile.TemporaryDirectory() as directory, patch('league.opponent_discovery.fetch_source') as fetch:
            with self.assertRaisesMessage(SourceError, 'offline mode blocks'):
                cached_fetch('https://example.edu/', capture_dir=directory, offline=True)
            fetch.assert_not_called()

    def test_season_urls_use_requested_year_for_both_publishers(self):
        team = SimpleNamespace(roster_url='https://example.edu/sports/baseball/roster/2025', sport='baseball')
        self.assertEqual(schedule_urls(team, 2026)[0], 'https://example.edu/sports/baseball/schedule/2026')
        team.roster_url = 'https://example.edu/sports/bsb/2024-25/roster'
        self.assertEqual(schedule_urls(team, 2026)[0], 'https://example.edu/sports/bsb/2025-26/schedule')

    def test_identity_alias_host_conflict_and_cross_sport(self):
        teams = [SimpleNamespace(pk=1, sport='baseball', name='Other University', abbreviation='OU', aliases=['Other'], roster_url='https://other.edu/roster'),
                 SimpleNamespace(pk=2, sport='baseball', name='Third', abbreviation='TU', aliases=[], roster_url='https://third.edu/roster')]
        sources = [{'sport': 'baseball', 'conference': 'one', 'team_id': 5, 'source_url': 'https://example.edu/', 'opponents': [
            {'label': 'Other', 'athletics_url': 'https://other.edu/'},
            {'label': 'Other University', 'athletics_url': ''},
            {'label': 'Other', 'athletics_url': 'https://third.edu/'},
            {'label': 'New opponent', 'athletics_url': ''}]}]
        rows = _candidates(sources, teams, {1})
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]['team_id'], 1)
        self.assertEqual(rows[0]['appearances'], 2)
        self.assertEqual({row['status'] for row in rows}, {'annual_program', 'ambiguous', 'unverified_candidate'})

    def test_rank_doubleheader_and_game_decorations_preserve_geography(self):
        for raw, expected in [('#4 Chapman (Game 2)', 'Chapman'), ('No. 18 Colby (DH)', 'Colby'),
                              ('RV Ithaca (Game 1)', 'Ithaca'), ('#4/6 Trinity (Conn.)', 'Trinity (Conn.)'),
                              ('Washington (Md.)', 'Washington (Md.)'), ('No. 1 St. John Fisher vs. No. 3 Alfred', 'St. John Fisher vs. No. 3 Alfred')]:
            with self.subTest(raw=raw):
                self.assertEqual(opponent_label(raw), expected)

    def test_ranked_annual_programs_merge_but_tournament_matchups_remain_ambiguous(self):
        team = SimpleNamespace(pk=1, sport='baseball', name='Ithaca College', abbreviation='IC', aliases=['Ithaca'], roster_url='https://ithaca.edu/roster')
        source = {'sport': 'baseball', 'conference': 'one', 'team_id': 5, 'source_url': 'https://example.edu/', 'opponents': [
            {'label': '#4 Ithaca (Game 1)', 'athletics_url': ''},
            {'label': 'RV Ithaca (DH)', 'athletics_url': ''},
            {'label': 'No. 1 St. John Fisher vs. No. 3 Alfred', 'athletics_url': 'https://ithaca.edu/'},
        ]}
        rows = _candidates([source], [team], {1})
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['status'], 'annual_program')
        self.assertEqual(rows[0]['appearances'], 2)
        self.assertEqual(rows[1]['status'], 'ambiguous')
        self.assertIsNone(rows[1]['team_id'])

    def test_verified_school_redirect_host_aliases_resolve_existing_program(self):
        team = SimpleNamespace(pk=1, sport='softball', name='Fisher', abbreviation='FISHER', aliases=[], roster_url='https://athletics.sjfc.edu/sports/softball/roster/2026')
        source = {'sport': 'softball', 'conference': 'one', 'opponents': [{'label': 'Different athletics label', 'athletics_url': 'https://sjfathletics.com/'}]}
        rows = _candidates([source], [team], {1})
        self.assertEqual(rows[0]['status'], 'annual_program')
        self.assertEqual(rows[0]['team_id'], 1)


class ScheduleOpponentCommandTests(TestCase):
    def setUp(self):
        self.conference = Conference.objects.create(name='One', slug='one')
        self.team = RealTeam.objects.create(name='Example University', abbreviation='EXAMPLE', sport='baseball', conference=self.conference, roster_url='https://example.edu/sports/baseball/roster/2026')
        ConferenceMembership.objects.create(team=self.team, conference=self.conference, season=2026, sport='baseball')

    def test_native_presto_conference_uses_the_requested_academic_year_and_cached_parser(self):
        from .sources import read_capture
        root = Path(__file__).parent/'source_fixtures/sunyac2026'
        manifest = json.loads((root/'manifest.json').read_text(encoding='utf-8'))
        source = manifest['evidence']['baseball_calendar']
        content, _ = read_capture(root/source['capture'])
        self.conference.adapter = 'presto'
        self.conference.calendar_url = 'https://sunyacsports.com/sports/bsb/{academic_season}/schedule'
        self.conference.save()
        def fetch(url, **kwargs):
            return content if 'sunyacsports.com' in url else HTML
        with tempfile.TemporaryDirectory() as directory, patch('league.opponent_discovery.cached_fetch', side_effect=fetch) as transport:
            report = discover_schedule_opponents(season=2026, sport='baseball', capture_dir=directory, offline=True, workers=1)
        conference = next(row for row in report['sources'] if row['kind'] == 'conference')
        self.assertEqual(conference['status'], 'ok')
        self.assertEqual(len(conference['opponents']), 456)
        self.assertEqual(conference['source_url'], source['url'])
        self.assertTrue(all(':presto:' in row['source_event_id'] for row in conference['opponents']))
        self.assertTrue(all(call.kwargs['offline'] for call in transport.call_args_list))

    @patch('league.opponent_discovery.cached_fetch', return_value=HTML)
    def test_annual_scope_read_only_and_explicit_source_failure(self, fetch):
        before = (RealTeam.objects.count(), ConferenceMembership.objects.count())
        with tempfile.TemporaryDirectory() as directory:
            report = discover_schedule_opponents(season=2026, capture_dir=directory, workers=1)
        self.assertEqual(report['selected_programs'], 1)
        self.assertEqual(report['summary']['sources'], {'ok': 1, 'error': 1})
        self.assertEqual(report['summary']['candidates'], {'unverified_candidate': 1})
        self.assertEqual(before, (RealTeam.objects.count(), ConferenceMembership.objects.count()))

    @patch('league.opponent_discovery.cached_fetch', return_value=HTML)
    def test_samples_and_wrong_annual_sport_are_excluded(self, fetch):
        sample = Conference.objects.create(name='Sample', slug='sample', is_sample=True)
        self.conference.memberships.update(conference=sample)
        with self.assertRaisesMessage(SourceError, 'No verified annual'):
            discover_schedule_opponents(season=2026, capture_dir=Path('.'), include_conferences=False)
        fetch.assert_not_called()

    def test_worker_and_offline_options_validate_before_network(self):
        for kwargs in [{'workers': 5}, {'limit': 0}, {'offline': True, 'refresh': True}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(SourceError):
                discover_schedule_opponents(season=2026, capture_dir=Path('.'), **kwargs)
