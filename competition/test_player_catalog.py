from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from league.models import Conference, ConferenceMembership, Player, RealTeam
from .models import League, LeaguePolicy, RosterEntry, Team
from .services import eligible_players


class SignedInPlayerCatalogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = get_user_model().objects.create_user('catalog-viewer')
        cls.owner = get_user_model().objects.create_user('private-manager-secret')
        cls.a = Conference.objects.create(name='Conference A', slug='conf-a')
        cls.b = Conference.objects.create(name='Conference B', slug='conf-b')
        cls.sample = Conference.objects.create(name='Demo source', slug='sample', is_sample=True)
        cls.baseball = RealTeam.objects.create(name='Transferred College', abbreviation='TRANS', sport='baseball', conference=cls.a,
            logo_url='https://school.example/logo.png')
        cls.softball = RealTeam.objects.create(name='Softball College', abbreviation='SOFT', sport='softball', conference=cls.b)
        ConferenceMembership.objects.create(team=cls.baseball, conference=cls.b, season=2026, sport='baseball')
        ConferenceMembership.objects.create(team=cls.baseball, conference=cls.a, season=2027, sport='baseball')
        ConferenceMembership.objects.create(team=cls.softball, conference=cls.a, season=2026, sport='softball')
        cls.nadia = Player.objects.create(real_team=cls.baseball, season=2026, first_name='Nadia', last_name='Collins',
            position='UNK', source_id='8448', photo_url='https://school.example/nadia.jpg')
        cls.alice = Player.objects.create(real_team=cls.softball, season=2026, first_name='Alice', last_name='Smith', position='P')
        cls.future = Player.objects.create(real_team=cls.baseball, season=2027, first_name='Future', last_name='Athlete', position='OF')
        missing = RealTeam.objects.create(name='No Annual Membership', abbreviation='NONE', conference=cls.a)
        Player.objects.create(real_team=missing, season=2026, first_name='Missing', last_name='Membership', position='P')
        fake = RealTeam.objects.create(name='Fictional School', abbreviation='FAKE', conference=cls.sample)
        ConferenceMembership.objects.create(team=fake, conference=cls.a, season=2026, sport='baseball')
        Player.objects.create(real_team=fake, season=2026, first_name='Fictional', last_name='Athlete', position='P')
        bad = RealTeam.objects.create(name='Wrong Sport Membership', abbreviation='BAD', sport='baseball', conference=cls.a)
        ConferenceMembership.objects.create(team=bad, conference=cls.a, season=2026, sport='softball')
        Player.objects.create(real_team=bad, season=2026, first_name='Wrong', last_name='Sport', position='P')
        cls.private = League.objects.create(name='Private league secret', commissioner=cls.owner, season=2026, sport='softball')
        cls.private.conferences.add(cls.a)
        team = Team.objects.create(league=cls.private, owner=cls.owner, name='Private roster secret')
        RosterEntry.objects.create(league=cls.private, team=team, player=cls.alice, slot_type='P', slot_number=1)

    def setUp(self):
        self.year = patch('competition.catalog_views.clock.current_year', return_value=2026)
        self.year.start()
        self.addCleanup(self.year.stop)

    def signin(self):
        self.client.force_login(self.viewer)

    def ids(self, response):
        return {player.pk for player in response.context['page']}

    def test_anonymous_redirect_retains_search_and_reveals_no_rosters(self):
        with self.assertNumQueries(0):
            response = self.client.get('/players/?q=Nadia&season=2026')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response.url).path, '/login/')
        self.assertEqual(parse_qs(urlsplit(response.url).query)['next'], ['/players/?q=Nadia&season=2026'])
        self.assertNotContains(response, 'Nadia', status_code=302)
        self.assertIn('no-store', response.headers['Cache-Control'])
        landing = self.client.get('/')
        self.assertNotContains(landing, 'href="/players/"')

    def test_signed_in_search_needs_no_fantasy_membership_and_hides_private_state(self):
        self.signin()
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get('/players/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.ids(response), {self.nadia.pk, self.alice.pk})
        self.assertContains(response, 'Position pending')
        self.assertContains(response, 'https://school.example/nadia.jpg')
        self.assertContains(response, 'https://school.example/logo.png')
        for secret in ('private-manager-secret', 'Private league secret', 'Private roster secret', 'Fantasy team', 'Season pts'):
            self.assertNotContains(response, secret)
        self.assertFalse(any('competition_rosterentry' in query['sql'].lower() for query in queries))
        self.assertContains(response, 'href="/players/"')

    def test_multiword_search_position_and_sport(self):
        self.signin()
        self.assertEqual(self.ids(self.client.get('/players/', {'q': 'collins NADIA'})), {self.nadia.pk})
        self.assertEqual(self.ids(self.client.get('/players/', {'position': 'UNK'})), {self.nadia.pk})
        self.assertEqual(self.ids(self.client.get('/players/', {'sport': 'softball', 'position': 'P'})), {self.alice.pk})
        self.assertFalse(eligible_players(self.private).filter(pk=self.nadia.pk).exists())

    def test_conference_comes_from_matching_annual_membership(self):
        self.signin()
        response = self.client.get('/players/', {'conference': 'conf-b', 'season': 2026})
        self.assertEqual(self.ids(response), {self.nadia.pk})
        self.assertEqual(list(response.context['page'])[0].catalog_conference, 'Conference B')
        response = self.client.get('/players/', {'conference': 'conf-a', 'season': 2026})
        self.assertEqual(self.ids(response), {self.alice.pk})
        response = self.client.get('/players/', {'conference': 'conf-a', 'season': 2027})
        self.assertEqual(self.ids(response), {self.future.pk})
        self.assertEqual(self.ids(self.client.get('/players/', {'season': 2028})), set())

    def test_school_choices_and_results_obey_sport_and_conference(self):
        self.signin()
        response = self.client.get('/players/', {'sport': 'baseball', 'conference': 'conf-b', 'school': self.baseball.pk})
        self.assertEqual(self.ids(response), {self.nadia.pk})
        response = self.client.get('/players/', {'sport': 'softball', 'school': self.baseball.pk})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.ids(response), set())

    def test_invalid_filters_cannot_widen_scope_or_render_markup(self):
        self.signin()
        for values in ({'season': 'x'}, {'season': '9' * 80}, {'sport': 'hockey'},
                       {'conference': 'sample'}, {'school': '9' * 80}, {'position': 'coach'}, {'q': 'x' * 101}):
            with self.subTest(values=values):
                response = self.client.get('/players/', values)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(self.ids(response), set())
        response = self.client.get('/players/', {'q': '<script>alert(1)</script>'})
        self.assertNotContains(response, '<script>alert(1)</script>')

    def test_pagination_is_bounded_and_keeps_filters(self):
        self.signin()
        Player.objects.bulk_create([Player(real_team=self.baseball, season=2026, first_name='Search', last_name=f'Player{i:02}', position='OF') for i in range(45)])
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get('/players/', {'sport': 'baseball', 'q': 'Search', 'page': 2})
        self.assertEqual(response.context['page'].paginator.count, 45)
        self.assertEqual(len(response.context['page']), 5)
        self.assertContains(response, 'sport=baseball&amp;q=Search')
        self.assertLessEqual(len(queries), 12)

    def test_directory_is_read_only(self):
        self.signin()
        before = list(Player.objects.order_by('pk').values())
        self.assertEqual(self.client.post('/players/', {'first_name': 'Changed'}).status_code, 405)
        self.assertEqual(before, list(Player.objects.order_by('pk').values()))

    def test_extreme_numeric_input_returns_validation_or_safe_pagination(self):
        self.signin()
        for field in ('school', 'season'):
            with self.subTest(field=field):
                response = self.client.get('/players/', {field: '9' * 5000})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(self.ids(response), set())
        response = self.client.get('/players/', {'page': '9' * 5000})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.ids(response), {self.nadia.pk, self.alice.pk})

    def test_selected_demo_redirects_to_its_own_player_universe(self):
        self.signin()
        demo = League.objects.create(name='Fictional demo', commissioner=self.viewer, season=2026)
        LeaguePolicy.objects.create(league=demo, is_demo=True)
        session = self.client.session
        session['demo_league_id'] = demo.pk
        session.save()
        response = self.client.get('/players/')
        self.assertRedirects(response, f'/leagues/{demo.pk}/players/', fetch_redirect_response=False)
        self.assertNotContains(response, 'Nadia', status_code=302)
