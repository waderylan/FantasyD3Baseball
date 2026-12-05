from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from league.models import ConferenceMembership, Player, RealTeam
from . import test_player_catalog
from .models import League, LeaguePolicy


class ExploreDirectoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        test_player_catalog.SignedInPlayerCatalogTests.setUpTestData.__func__(cls)

    def setUp(self):
        self.client.force_login(self.viewer)
        self.year = patch('competition.explore_views.clock.current_year', return_value=2026)
        self.year.start()
        self.addCleanup(self.year.stop)

    def test_signin_precedes_source_lookup_and_disables_shared_cache(self):
        self.client.logout()
        for path in ('/explore/teams/', '/explore/conferences/', '/explore/conferences/conf-b/'):
            with self.subTest(path=path), self.assertNumQueries(0):
                response = self.client.get(path)
            self.assertEqual(response.status_code, 302)
            self.assertIn('/login/?next=', response.url)
            self.assertIn('no-store', response.headers['Cache-Control'])
            self.assertNotContains(response, self.baseball.name, status_code=302)

    def test_team_directory_uses_annual_source_scope_and_links_rosters(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get('/explore/teams/')
        self.assertEqual(response.status_code, 200)
        members = list(response.context['page'])
        self.assertEqual({member.team_id for member in members}, {self.baseball.pk, self.softball.pk})
        base = next(member for member in members if member.team_id == self.baseball.pk)
        self.assertEqual(base.conference_id, self.b.pk)
        self.assertEqual(base.roster_count, 1)
        self.assertContains(response, f'href="/schools/{self.baseball.pk}/?season=2026"')
        self.assertContains(response, '/explore/conferences/conf-b/?season=2026&amp;sport=baseball')
        self.assertLessEqual(len(queries), 8)
        self.assertFalse(any('competition_' in item['sql'].lower() for item in queries))
        for secret in ('Private league secret', 'Private roster secret', 'private-manager-secret', 'Fictional School'):
            self.assertNotContains(response, secret)

    def test_team_filters_select_the_sport_and_annual_conference(self):
        response = self.client.get('/explore/teams/', {'season': 2026, 'sport': 'softball'})
        self.assertEqual([member.team_id for member in response.context['page']], [self.softball.pk])
        response = self.client.get('/explore/teams/', {'season': 2026, 'q': 'Conference B'})
        self.assertEqual([member.team_id for member in response.context['page']], [self.baseball.pk])
        response = self.client.get('/explore/teams/', {'season': 2027, 'sport': 'baseball', 'q': 'TRANS'})
        member = response.context['page'][0]
        self.assertEqual((member.team_id, member.conference_id, member.roster_count), (self.baseball.pk, self.a.pk, 1))
        self.assertContains(response, f'/schools/{self.baseball.pk}/?season=2027')

    def test_empty_rosters_remain_real_programs_with_zero_imported_players(self):
        team = RealTeam.objects.create(name='Empty program', abbreviation='EMPTY', sport='baseball')
        ConferenceMembership.objects.create(team=team, conference=self.b, season=2026, sport='baseball')
        response = self.client.get('/explore/teams/', {'season': 2026, 'q': 'Empty program'})
        self.assertEqual([(member.team_id, member.roster_count) for member in response.context['page']], [(team.pk, 0)])

    def test_clear_filters_keeps_valid_source_context_and_recovers_invalid_selections(self):
        for path in ('/players/', '/explore/teams/', '/explore/conferences/'):
            with self.subTest(path=path):
                response = self.client.get(path, {'season': '2026', 'sport': 'softball', 'q': 'no matching name'})
                soup = BeautifulSoup(response.content, 'html.parser')
                clear = next(link for link in soup.select('a[href]') if link.get_text(strip=True) == 'Clear filters')
                self.assertEqual(parse_qs(urlsplit(clear['href']).query), {'season': ['2026'], 'sport': ['softball']})
                response = self.client.get(path, {'season': 'invalid', 'sport': 'invalid'})
                self.assertEqual(response.status_code, 400)
                soup = BeautifulSoup(response.content, 'html.parser')
                clear = next(link for link in soup.select('a[href]') if link.get_text(strip=True) == 'Clear filters')
                self.assertEqual(self.client.get(path + clear['href']).status_code, 200)

    def test_invalid_advanced_filter_has_a_linked_summary_near_search(self):
        response = self.client.get('/players/', {'season': 2026, 'min_height': 80, 'max_height': 70})
        self.assertEqual(response.status_code, 400)
        soup = BeautifulSoup(response.content, 'html.parser')
        summary = soup.select_one('[data-error-summary]')
        self.assertEqual(summary['role'], 'alert')
        self.assertEqual(summary['tabindex'], '-1')
        self.assertTrue(summary.select_one('a[href="#id_max_height"]'))
        self.assertTrue(soup.select_one('details.catalog-advanced[open]'))

    def test_conference_directory_counts_programs_and_season_players(self):
        response = self.client.get('/explore/conferences/?season=2026')
        rows = {row['conference'].pk: row for row in response.context['page']}
        self.assertEqual(set(rows), {self.a.pk, self.b.pk})
        self.assertEqual((rows[self.b.pk]['programs'], rows[self.b.pk]['players'], rows[self.b.pk]['baseball'],
                          rows[self.b.pk]['softball']), (1, 1, 1, 0))
        self.assertEqual((rows[self.a.pk]['programs'], rows[self.a.pk]['players'], rows[self.a.pk]['softball']), (1, 1, 1))
        response = self.client.get('/explore/conferences/', {'season': 2026, 'sport': 'baseball', 'q': 'conf-b'})
        self.assertEqual([row['conference'].pk for row in response.context['page']], [self.b.pk])

    def test_conference_page_connects_annual_teams_and_players(self):
        response = self.client.get('/explore/conferences/conf-b/?season=2026')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['coverage'], {'programs': 1, 'players': 1})
        self.assertEqual([member.team_id for member in response.context['page']], [self.baseball.pk])
        link = response.context['players_url']
        players = self.client.get(link)
        self.assertEqual([player.pk for player in players.context['page']], [self.nadia.pk])
        self.assertEqual(self.client.get('/explore/conferences/conf-b/?season=2027').status_code, 404)
        self.assertEqual(self.client.get('/explore/conferences/sample/?season=2026').status_code, 404)
        self.assertEqual(self.client.get('/explore/conferences/unknown/?season=2026').status_code, 404)

    def test_conference_sport_toggle_can_show_no_programs_without_a_dead_end(self):
        response = self.client.get('/explore/conferences/conf-b/?season=2026&sport=softball')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['coverage'], {'programs': 0, 'players': 0})
        self.assertContains(response, 'No teams match these filters')

    def test_invalid_filters_are_bounded_and_empty_searches_have_an_empty_state(self):
        for path in ('/explore/teams/', '/explore/conferences/', '/explore/conferences/conf-b/'):
            for data in ({'season': '9' * 5000}, {'season': 1999}, {'season': 2101},
                         {'sport': 'cricket'}, {'q': 'x' * 101}):
                with self.subTest(path=path, data=str(data)[:40]):
                    response = self.client.get(path, data)
                    self.assertEqual(response.status_code, 400)
                    self.assertNotContains(response, self.baseball.name, status_code=400)
        response = self.client.get('/explore/teams/', {'q': '<script>alert(1)</script>'})
        self.assertContains(response, 'No teams match these filters')
        self.assertNotContains(response, '<script>alert(1)</script>')
        response = self.client.get('/explore/conferences/', {'q': 'No such conference'})
        self.assertContains(response, 'No conferences match these filters')

    def test_mode_and_sport_navigation_preserve_filters_and_reset_page(self):
        params = {'season': 2026, 'sport': 'baseball', 'q': 'Transferred', 'position': 'P',
                  'high_school': 'Central & North', 'page': 2}
        response = self.client.get('/explore/teams/', params)
        soup = BeautifulSoup(response.content, 'html.parser')
        mode = soup.select_one('.explore-sections a[aria-current="page"]')
        self.assertEqual(mode.get_text(), 'Teams')
        for link in soup.select('.explore-sections a,.explore-sports input'):
            query = parse_qs(urlsplit(link.get('href') or link['data-sport-url']).query, keep_blank_values=True)
            self.assertEqual(query['season'], ['2026'])
            self.assertEqual(query['q'], ['Transferred'])
            self.assertEqual(query['high_school'], ['Central & North'])
            self.assertEqual(query['position'], ['P'])
            self.assertNotIn('page', query)
        hidden = soup.select_one('input[type="hidden"][name="high_school"]')
        self.assertEqual(hidden['value'], 'Central & North')
        self.assertEqual(soup.select_one('.explore-sports input[checked]')['value'], 'baseball')

    def test_sport_changes_drop_only_incompatible_dependent_source_filters(self):
        params = {'season': 2026, 'sport': 'baseball', 'school': self.baseball.pk,
                  'conference': self.b.slug, 'position': 'P', 'high_school': 'Central'}
        response = self.client.get('/explore/teams/', params)
        soup = BeautifulSoup(response.content, 'html.parser')
        links = {label.span.get_text(): label.input['data-sport-url'] for label in soup.select('.sport-mode__option')}
        softball = parse_qs(urlsplit(links['Softball']).query)
        self.assertNotIn('school', softball)
        self.assertNotIn('conference', softball)
        self.assertEqual(softball['position'], ['P'])
        self.assertEqual(softball['high_school'], ['Central'])
        self.assertEqual(self.client.get('/players/?' + urlsplit(links['Softball']).query).status_code, 200)
        all_sports = parse_qs(urlsplit(links['All sports']).query)
        self.assertEqual(all_sports['school'], [str(self.baseball.pk)])
        self.assertEqual(all_sports['conference'], [self.b.slug])
        self.assertEqual(self.client.get('/players/', {**params, 'sport': 'softball'}).status_code, 400)
        ConferenceMembership.objects.create(team=self.opponent_team(), conference=self.b, season=2026, sport='softball')
        response = self.client.get('/explore/teams/', params)
        soup = BeautifulSoup(response.content, 'html.parser')
        link = soup.select_one('.explore-sports input[value="softball"]')['data-sport-url']
        query = parse_qs(urlsplit(link).query)
        self.assertEqual(query['conference'], [self.b.slug])
        self.assertNotIn('school', query)

    def opponent_team(self):
        return RealTeam.objects.create(name='Other softball college', abbreviation='SOFTOPP', sport='softball')

    def test_team_pagination_is_bounded_and_preserves_source_scope(self):
        teams = [RealTeam(name=f'Team {index:02}', abbreviation=f'X{index}', sport='baseball') for index in range(45)]
        RealTeam.objects.bulk_create(teams)
        ConferenceMembership.objects.bulk_create([ConferenceMembership(team=team, conference=self.b,
            season=2026, sport='baseball') for team in teams])
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get('/explore/teams/?season=2026&sport=baseball&page=2')
        self.assertEqual(response.context['page'].paginator.count, 46)
        self.assertEqual(len(response.context['page']), 6)
        self.assertContains(response, 'season=2026&amp;sport=baseball&amp;page=1')
        self.assertLessEqual(len(queries), 8)
        self.assertEqual(self.client.get('/explore/teams/', {'page': '9' * 5000}).status_code, 200)

    def test_get_and_head_are_readonly_and_post_is_rejected(self):
        before = list(Player.objects.values())
        for path in ('/explore/teams/', '/explore/conferences/', '/explore/conferences/conf-b/'):
            self.assertEqual(self.client.head(path).status_code, 200)
            self.assertEqual(self.client.post(path, {'q': 'Injected'}).status_code, 405)
        self.assertEqual(before, list(Player.objects.values()))

    def test_demo_sessions_stay_in_their_fictional_player_catalog(self):
        league = League.objects.create(name='Demo only', commissioner=self.viewer, season=2026)
        LeaguePolicy.objects.create(league=league, is_demo=True)
        session = self.client.session
        session['demo_league_id'] = league.pk
        session.save()
        for path in ('/explore/teams/', '/explore/conferences/', '/explore/conferences/conf-b/'):
            response = self.client.get(path)
            self.assertRedirects(response, f'/leagues/{league.pk}/players/', fetch_redirect_response=False)
