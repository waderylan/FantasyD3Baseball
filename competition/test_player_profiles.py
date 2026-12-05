from datetime import date, datetime, timezone
from decimal import Decimal

from bs4 import BeautifulSoup
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from fantasy_baseball import clock
from league.models import ConferenceMembership, HittingGameLog, PitchingGameLog, Player, PlayerProfile, RealGame, RealTeam
from .models import League, LeaguePolicy, StatOverride
from .test_player_catalog import SignedInPlayerCatalogTests


class PlayerProfileTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        SignedInPlayerCatalogTests.setUpTestData.__func__(cls)
        cls.profile = PlayerProfile.objects.create(player=cls.nadia, height_inches=Decimal('70.50'), weight_lbs=160,
            hometown='Pasadena, California', roster_position='RHP / 1B', bio='School biography.\nSecond paragraph.',
            source_url='https://school.example/2026/roster/nadia/8448')
        cls.nadia.class_year = 'SO'
        cls.nadia.save(update_fields=['class_year'])
        cls.other = RealTeam.objects.create(name='Opponent College', abbreviation='OPP', sport='baseball')
        cls.game = RealGame.objects.create(date=date(2026, 2, 8), home_team=cls.baseball, away_team=cls.other)
        HittingGameLog.objects.create(player=cls.nadia, game=cls.game, ab=4, hits=2, doubles=1, rbi=3, runs=1)
        PitchingGameLog.objects.create(player=cls.nadia, game=cls.game, outs=11, er=2, hits=3, so=6, win=True)
        StatOverride.objects.create(league=cls.private, player=cls.nadia, game=cls.game, stat_type='hitting',
            data={'hits': 999})

    def setUp(self):
        self.client.force_login(self.viewer)
        self.business_clock = clock.bind(datetime(2026, 12, 4, tzinfo=timezone.utc))
        self.business_clock.__enter__()
        self.addCleanup(self.business_clock.__exit__, None, None, None)

    def url(self, player=None):
        return f'/players/{(player or self.nadia).pk}/'

    def test_profile_discovery_links_keep_the_source_season_and_sport(self):
        self.profile.high_school = 'Central & North / Academy'
        self.profile.save(update_fields=['high_school'])
        PlayerProfile.objects.create(player=self.alice, hometown=self.profile.hometown,
                                     high_school=self.profile.high_school)
        PlayerProfile.objects.create(player=self.future, hometown=self.profile.hometown,
                                     high_school=self.profile.high_school)
        soup = BeautifulSoup(self.client.get(self.url()).content, 'html.parser')
        for label, value in [('Hometown', self.profile.hometown), ('High school', self.profile.high_school)]:
            heading = next(node for node in soup.select('.profile-facts dt') if node.get_text() == label)
            link = heading.find_next_sibling('dd').find('a')
            self.assertEqual(link.get_text(), value)
            response = self.client.get(link['href'])
            self.assertEqual(response.status_code, 200)
            self.assertEqual([player.pk for player in response.context['page']], [self.nadia.pk])
        conference = next(link for link in soup.select('.profile-heading-copy a')
                          if link.get_text(strip=True) == self.b.name)
        response = self.client.get(conference['href'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['conference'], self.b)
        self.assertEqual([member.team_id for member in response.context['page']], [self.baseball.pk])
        response = self.client.get(response.context['players_url'])
        self.assertEqual([player.pk for player in response.context['page']], [self.nadia.pk])

    def test_game_buttons_exclude_sample_and_invalid_participant_games(self):
        sample_opponent = RealTeam.objects.create(name='Sample opponent', abbreviation='DEMO-OPP',
            sport='baseball', conference=self.sample)
        annual_sample = RealTeam.objects.create(name='Annual sample', abbreviation='ANNUAL-SAMPLE', sport='baseball')
        ConferenceMembership.objects.create(team=annual_sample, season=2026, sport='softball', conference=self.sample)
        for day, opponent in enumerate((sample_opponent, annual_sample, self.baseball), start=9):
            game = RealGame.objects.create(date=date(2026, 2, day), home_team=self.baseball, away_team=opponent)
            HittingGameLog.objects.create(player=self.nadia, game=game, ab=4, hits=4)
        response = self.client.get(self.url())
        self.assertEqual(response.context['batting_totals']['hits'], 2)
        self.assertEqual([row.game_id for row in response.context['hitting_page']], [self.game.pk])
        soup = BeautifulSoup(response.content, 'html.parser')
        link = soup.select_one('.profile-stats tbody th a')
        self.assertEqual(link['href'], f'/college-games/{self.game.pk}/')
        self.assertEqual(self.client.get(link['href']).status_code, 200)

    def test_profile_requires_signin_and_has_no_shared_cache(self):
        self.client.logout()
        with self.assertNumQueries(0):
            response = self.client.get(self.url())
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/?next=', response.url)
        self.assertNotContains(response, 'Nadia', status_code=302)
        self.assertIn('no-store', response.headers['Cache-Control'])

    def test_profile_renders_roster_metadata_and_portrait(self):
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 200)
        for text in ('Nadia Collins', 'Pasadena, California', 'RHP / 1B', 'School biography.', 'Sophomore',
                     '160 lb', 'Conference B', 'https://school.example/nadia.jpg', 'https://school.example/logo.png'):
            self.assertContains(response, text)
        self.assertContains(response, '5′ 10.5″')
        self.assertNotContains(response, 'Conference A</p>')
        self.assertContains(response, 'School roster source')
        self.assertContains(response, 'aria-current="page"')

    def test_catalog_links_whole_player_identity_to_stable_url(self):
        response = self.client.get('/players/?season=2026&q=Nadia')
        self.assertContains(response, f'<a href="{self.url()}" class="identity">', html=False)
        self.nadia.first_name = 'Updated'
        self.nadia.save(update_fields=['first_name'])
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Updated Collins')

    def test_profile_stats_are_raw_game_totals_without_league_state(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url())
        self.assertEqual(response.context['batting_totals']['hits'], 2)
        self.assertEqual(response.context['batting_totals']['average'], Decimal('0.5'))
        self.assertEqual(response.context['pitching_totals']['ip'], '3.2')
        self.assertEqual(response.context['pitching_totals']['win'], 1)
        self.assertEqual(response.context['pitching_totals']['era'], Decimal(54) / 11)
        self.assertContains(response, '0.500')
        self.assertContains(response, 'may be incomplete')
        for secret in ('Private league secret', 'Private correction secret', 'Private roster secret', '999', 'Fantasy team', 'Season points'):
            self.assertNotContains(response, secret)
        self.assertFalse(any('competition_statoverride' in query['sql'].lower() for query in queries))
        self.assertLessEqual(len(queries), 11)

    def test_statistics_reject_other_year_team_sport_and_future_simulation_days(self):
        fixtures = [
            (date(2025, 2, 9), self.baseball, self.other),
            (date(2026, 2, 9), self.other, RealTeam.objects.create(name='Unrelated', abbreviation='UNREL')),
            (date(2026, 2, 10), self.baseball, self.softball),
            (date(2026, 12, 20), self.baseball, self.other),
        ]
        for day, home, away in fixtures:
            game = RealGame.objects.create(date=day, home_team=home, away_team=away)
            HittingGameLog.objects.create(player=self.nadia, game=game, ab=4, hits=4)
            PitchingGameLog.objects.create(player=self.nadia, game=game, outs=3, er=1)
        response = self.client.get(self.url())
        self.assertEqual(response.context['batting_totals']['games'], 1)
        self.assertEqual(response.context['pitching_totals']['games'], 1)
        with clock.bind(datetime(2026, 2, 7, tzinfo=timezone.utc)):
            response = self.client.get(self.url())
        self.assertEqual(response.context['batting_totals']['games'], 0)

    def test_softball_era_uses_seven_innings_and_zero_ab_has_no_average(self):
        opponent = RealTeam.objects.create(name='Softball Opponent', abbreviation='SOFTOP', sport='softball')
        game = RealGame.objects.create(date=date(2026, 2, 8), home_team=self.softball, away_team=opponent)
        PitchingGameLog.objects.create(player=self.alice, game=game, outs=21, er=2)
        HittingGameLog.objects.create(player=self.alice, game=game, ab=0)
        response = self.client.get(self.url(self.alice))
        self.assertEqual(response.context['pitching_totals']['era'], 2)
        self.assertIsNone(response.context['batting_totals']['average'])
        self.assertContains(response, 'seven innings')

    def test_multiple_pitching_decisions_render_as_integer_counts(self):
        game = RealGame.objects.create(date=date(2026, 2, 9), home_team=self.baseball, away_team=self.other)
        PitchingGameLog.objects.create(player=self.nadia, game=game, outs=3, win=True, save_game=True)
        response = self.client.get(self.url())
        self.assertEqual(response.context['pitching_totals']['win'], 2)
        self.assertEqual(response.context['pitching_totals']['save_game'], 1)
        self.assertNotContains(response, '<td>True</td>')

    def test_unknown_metadata_and_stats_have_honest_empty_states(self):
        response = self.client.get(self.url(self.alice))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Not published')
        self.assertContains(response, 'No biography has been imported')
        self.assertContains(response, 'No hitting game logs have been imported')
        self.assertContains(response, 'No pitching game logs have been imported')
        self.assertNotContains(response, '0 lb')

    def test_long_biography_uses_closed_native_disclosure_without_losing_text(self):
        biography = 'Published school biography. ' * 30 + '<script>example</script>'
        self.profile.bio = biography
        self.profile.save(update_fields=['bio'])
        response = self.client.get(self.url())
        document = BeautifulSoup(response.content, 'html.parser')
        disclosure = document.select_one('details.profile-bio-disclosure')
        self.assertIsNotNone(disclosure)
        self.assertFalse(disclosure.has_attr('open'))
        self.assertEqual(disclosure.summary.get_text(strip=True), 'Biography')
        self.assertEqual(disclosure.p.get_text(), biography)
        self.assertIsNone(disclosure.find('script'))
        self.assertIsNone(document.select_one('.profile-stats').find_parent('details'))
        self.assertContains(response, 'Imported game stats')

    def test_short_biography_remains_visible_without_disclosure(self):
        self.profile.bio = 'A' * 600
        self.profile.save(update_fields=['bio'])
        response = self.client.get(self.url())
        document = BeautifulSoup(response.content, 'html.parser')
        self.assertIsNone(document.select_one('details.profile-bio-disclosure'))
        section = document.select_one('section.profile-bio')
        self.assertEqual(section.h2.get_text(), 'Biography')
        self.assertEqual(section.p.get_text(), self.profile.bio)

    def test_profile_requires_valid_annual_non_sample_membership(self):
        hidden = Player.objects.exclude(pk__in=[self.nadia.pk, self.alice.pk, self.future.pk])
        for player in hidden:
            with self.subTest(player=player):
                self.assertEqual(self.client.get(self.url(player)).status_code, 404)
        ConferenceMembership.objects.filter(team=self.baseball, season=2026).delete()
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertEqual(self.client.get('/players/999999999/').status_code, 404)

    def test_profile_is_readonly_and_escapes_biography(self):
        self.profile.bio = '<script>alert(1)</script>School bio'
        self.profile.source_url = 'javascript:alert(1)'
        self.profile.save()
        response = self.client.get(self.url())
        self.assertNotContains(response, '<script>alert(1)</script>')
        self.assertContains(response, '&lt;script&gt;alert(1)&lt;/script&gt;School bio')
        self.assertNotContains(response, 'javascript:alert')
        self.assertEqual(self.client.post(self.url(), {'bio': 'Changed'}).status_code, 405)
        self.profile.refresh_from_db()
        self.assertIn('<script>', self.profile.bio)
        self.assertEqual(self.client.head(self.url()).status_code, 200)

    def test_demo_session_cannot_browse_real_profile(self):
        demo = League.objects.create(name='Fictional demo', commissioner=self.viewer, season=2026)
        LeaguePolicy.objects.create(league=demo, is_demo=True)
        session = self.client.session
        session['demo_league_id'] = demo.pk
        session.save()
        response = self.client.get(self.url())
        self.assertRedirects(response, f'/leagues/{demo.pk}/players/', fetch_redirect_response=False)
        self.assertNotContains(response, 'Nadia', status_code=302)

    def test_profile_log_pagination_is_bounded(self):
        games = [RealGame(date=date(2026, 3, day), home_team=self.baseball, away_team=self.other, game_number=number)
                 for day in range(1, 23) for number in (1, 2)]
        RealGame.objects.bulk_create(games)
        HittingGameLog.objects.bulk_create([HittingGameLog(player=self.nadia, game=game, ab=2, hits=1) for game in games])
        response = self.client.get(self.url(), {'hpage': 2, 'ppage': '9' * 5000})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['hitting_page'].paginator.count, 45)
        self.assertEqual(len(response.context['hitting_page']), 5)
        self.assertEqual(response.context['batting_totals']['hits'], 46)


class PlayerProfileFilterTests(SignedInPlayerCatalogTests):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        PlayerProfile.objects.create(player=cls.nadia, height_inches=70.5, weight_lbs=160, hometown='Pasadena, California')
        PlayerProfile.objects.create(player=cls.alice, height_inches=64, hometown='Boston, Massachusetts')

    def test_class_and_biography_filters_combine_with_name_and_school(self):
        self.signin()
        self.nadia.class_year = 'SO'
        self.nadia.save(update_fields=['class_year'])
        PlayerProfile.objects.filter(player=self.nadia).update(bio='A chemistry major and volunteer coach.')
        response = self.client.get('/players/', {'q': 'Nadia', 'class_year': 'SO', 'biography': 'CHEMISTRY',
                                                 'school': self.baseball.pk, 'hometown': 'Pasadena'})
        self.assertEqual(self.ids(response), {self.nadia.pk})
        self.assertContains(response, '<details class="catalog-advanced" open>', html=False)
        self.assertIn('biography=CHEMISTRY', response.context['query'])
        self.assertIn('class_year=SO', response.context['query'])
        self.assertEqual(self.ids(self.client.get('/players/', {'class_year': 'JR', 'biography': 'chemistry'})), set())
        self.assertEqual(self.ids(self.client.get('/players/', {'q': 'chemistry'})), set())

    def test_biography_filter_escapes_markup_and_rejects_invalid_class_or_length(self):
        self.signin()
        query = '<script>alert(1)</script>'
        PlayerProfile.objects.filter(player=self.nadia).update(bio=query)
        response = self.client.get('/players/', {'biography': query})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.ids(response), {self.nadia.pk})
        self.assertNotContains(response, query)
        self.assertContains(response, '&lt;script&gt;alert(1)&lt;/script&gt;')
        for params in ({'biography': 'x' * 101}, {'class_year': 'Freshman'}, {'class_year': 'x' * 5000}):
            with self.subTest(params=params):
                response = self.client.get('/players/', params)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(self.ids(response), set())

    def test_profile_filters_use_published_values_and_preserve_query(self):
        self.signin()
        for params, ids in [({'hometown': 'PASADENA'}, {self.nadia.pk}), ({'min_height': '70.50'}, {self.nadia.pk}),
                            ({'max_height': '64'}, {self.alice.pk}), ({'min_weight': '160', 'max_weight': '160'}, {self.nadia.pk}),
                            ({'max_weight': '159'}, set()), ({'hometown': 'Boston', 'min_height': '65'}, set())]:
            with self.subTest(params=params):
                response = self.client.get('/players/', params)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.ids(response), ids)
                self.assertContains(response, '<details class="catalog-advanced" open>', html=False)

    def test_profile_filter_validation_is_bounded(self):
        self.signin()
        for params in ({'min_height': '70', 'max_height': '60'}, {'min_weight': '180', 'max_weight': '160'},
                       {'min_height': '-1'}, {'max_weight': '601'}, {'max_height': 'NaN'}, {'min_weight': 'Infinity'},
                       {'min_height': '9' * 5000}, {'min_weight': '9' * 5000}, {'hometown': 'x' * 101}):
            with self.subTest(params=params):
                response = self.client.get('/players/', params)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(self.ids(response), set())
