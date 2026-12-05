"""Public catalog metrics, privacy boundaries, and remote-media rendering."""
import datetime

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import include, path, reverse

from league.models import Conference, ConferenceMembership, HittingGameLog, Player, PitchingGameLog, RealGame, RealTeam
from . import views
from .landing_urls import urlpatterns as landing_patterns
from .templatetags.identity_media import safe_image_url
from .urls import urlpatterns as member_patterns


urlpatterns = [path('', include((landing_patterns + [path('leagues/', views.leagues, name='leagues')] +
                                [pattern for pattern in member_patterns if pattern.name != 'leagues'], 'competition')))]


@override_settings(ROOT_URLCONF=__name__, ALLOWED_HOSTS=['testserver'], DEBUG=True)
class PublicLandingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.liberty = Conference.objects.create(name='Liberty League', slug='liberty')
        cls.previous = Conference.objects.create(name='Previous Conference', slug='previous')
        cls.other = Conference.objects.create(name='Other Conference', slug='other')
        cls.home = RealTeam.objects.create(name='Home College', abbreviation='HOME', conference=cls.other)
        cls.away = RealTeam.objects.create(name='Away College', abbreviation='AWAY')
        cls.empty = RealTeam.objects.create(name='No Roster College', abbreviation='EMPTY')
        cls.softball = RealTeam.objects.create(name='Home College', abbreviation='HOME', sport='softball')
        cls.unlisted = RealTeam.objects.create(name='Unlisted College', abbreviation='UNLIST')
        for school, conference, season, sport in [
            (cls.home, cls.liberty, 2026, 'baseball'), (cls.home, cls.previous, 2025, 'baseball'),
            (cls.away, cls.other, 2026, 'baseball'), (cls.empty, cls.liberty, 2026, 'baseball'),
            (cls.softball, cls.liberty, 2026, 'softball'),
        ]:
            ConferenceMembership.objects.create(team=school, conference=conference, season=season, sport=sport)
        cls.hitter = Player.objects.create(first_name='Avery', last_name='Hitter', position='IF', real_team=cls.home, season=2026)
        cls.pitcher = Player.objects.create(first_name='Casey', last_name='Pitcher', position='P', real_team=cls.away, season=2026)
        Player.objects.create(first_name='Past', last_name='Player', position='IF', real_team=cls.home, season=2025)
        Player.objects.create(first_name='Softball', last_name='Player', position='IF', real_team=cls.softball, season=2026)
        Player.objects.create(first_name='Unlisted', last_name='Player', position='IF', real_team=cls.unlisted, season=2026)
        cls.game = RealGame.objects.create(home_team=cls.home, away_team=cls.away, date=datetime.date(2026, 3, 20))
        HittingGameLog.objects.create(player=cls.hitter, game=cls.game, ab=4, hits=1)
        PitchingGameLog.objects.create(player=cls.pitcher, game=cls.game, outs=3)
        # A newer empty game shell must not alter the latest available statistics.
        RealGame.objects.create(home_team=cls.home, away_team=cls.away, date=datetime.date(2026, 4, 20))
        cls.user = get_user_model().objects.create_user(username='manager')

    def test_anonymous_landing_has_brand_and_working_account_links(self):
        response = self.client.get(reverse('competition:landing'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Fantasy D3 Baseball/Softball')
        self.assertContains(response, reverse('competition:register'))
        self.assertContains(response, 'href="/demo/"')
        self.assertContains(response, 'Check your conference')

    def test_authenticated_landing_redirects_to_member_leagues(self):
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse('competition:landing')), reverse('competition:leagues'))

    def test_coverage_is_public_for_anonymous_and_authenticated_visitors(self):
        self.assertEqual(self.client.get(reverse('competition:coverage')).status_code, 200)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('competition:coverage')).status_code, 200)

    def test_coverage_counts_imported_rosters_and_stat_games_once(self):
        response = self.client.get(reverse('competition:coverage'), {'sport': 'baseball', 'season': '2026'})
        self.assertEqual(response.context['catalog'], {
            'pending_positions': 0,
            'conferences': 2, 'teams': 3, 'roster_teams': 2, 'players': 2, 'games': 1,
            'latest_game': datetime.date(2026, 3, 20),
        })
        rows = response.context['coverage_rows']
        self.assertEqual([row['games'] for row in rows], [1, 1])
        self.assertEqual(rows[0]['teams'], 2)
        self.assertEqual(rows[0]['roster_teams'], 1)
        self.assertContains(response, 'Mar 20, 2026')
        self.assertNotContains(response, 'Apr 20, 2026')

    def test_filter_respects_historical_conference_and_player_season(self):
        response = self.client.get(reverse('competition:coverage'), {'sport': 'baseball', 'season': '2025'})
        self.assertEqual(response.context['coverage_rows'][0]['name'], 'Previous Conference')
        self.assertEqual(response.context['catalog']['players'], 1)
        self.assertEqual(response.context['catalog']['games'], 0)
        self.assertEqual(response.context['catalog']['conferences'], 1)

    def test_softball_catalog_does_not_include_baseball(self):
        response = self.client.get(reverse('competition:coverage'), {'sport': 'softball', 'season': '2026'})
        self.assertEqual(response.context['catalog']['players'], 1)
        self.assertEqual(response.context['catalog']['teams'], 1)
        self.assertEqual(response.context['catalog']['games'], 0)

    def test_conference_filter_keeps_games_against_other_conferences(self):
        response = self.client.get(reverse('competition:coverage'), {'sport': 'baseball', 'season': '2026', 'conference': 'liberty'})
        self.assertEqual(response.context['catalog']['players'], 1)
        self.assertEqual(response.context['catalog']['games'], 1)
        self.assertEqual(len(response.context['coverage_rows']), 1)

    def test_empty_filter_is_explicit_and_does_not_fall_back_to_another_season(self):
        response = self.client.get(reverse('competition:coverage'), {'season': '2024'})
        self.assertContains(response, 'No catalog data matches these filters.')
        self.assertEqual(response.context['catalog']['players'], 0)
        self.assertEqual(response.context['season'], 2024)

    def test_unknown_conference_returns_empty_results(self):
        response = self.client.get(reverse('competition:coverage'), {'conference': '<script>unknown</script>'})
        self.assertContains(response, 'No catalog data matches these filters.')
        self.assertNotContains(response, '<script>unknown</script>')

    def test_invalid_filters_are_safe(self):
        for season in ['9' * 1000, '２０２６', '-1', 'not-a-year']:
            with self.subTest(season=season):
                response = self.client.get(reverse('competition:coverage'), {'season': season, 'sport': '<script>'})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['sport'], 'baseball')
                self.assertEqual(response.context['season'], 2026)

    def test_public_views_do_not_query_private_competitions(self):
        with self.assertNumQueries(5) as captured:
            self.client.get(reverse('competition:coverage'), {'season': '2026'})
        self.assertFalse(any('competition_' in query['sql'] for query in captured.captured_queries))

    def test_public_pages_are_read_only(self):
        self.assertEqual(self.client.post(reverse('competition:coverage')).status_code, 405)
        self.assertEqual(self.client.post(reverse('competition:landing')).status_code, 405)


class IdentityMediaTests(SimpleTestCase):
    def test_only_safe_public_http_images_render(self):
        self.assertEqual(safe_image_url('https://athletics.example.edu/images/player.jpg'),
                         'https://athletics.example.edu/images/player.jpg')
        for url in ['', 'javascript:alert(1)', 'data:image/png;base64,123', '//example.edu/a.png',
                    'file:///tmp/a.png', 'https://localhost/a.png', 'http://127.0.0.1/a.png',
                    'https://169.254.169.254/a.png', 'https://10.0.0.1/a.png', 'https://[::1]/a.png',
                    'https://user:password@example.edu/a.png', 'https://example.edu:1234/a.png',
                    'https://example.edu/a\n.png', 'https://example.edu/a\\b.png']:
            with self.subTest(url=url):
                self.assertEqual(safe_image_url(url), '')

    def test_missing_and_unsafe_images_keep_readable_names_and_initials(self):
        school = RealTeam(name='Example College', abbreviation='INTERNAL-EXBASE')
        player = Player(first_name='Avery', last_name='Hitter', real_team=school, photo_url='javascript:alert(1)')
        html = render_to_string('competition/partials/player_identity.html', {'player': player, 'show_school': True})
        self.assertIn('Avery Hitter', html)
        self.assertIn('Example College', html)
        self.assertIn('>AH</span>', html)
        self.assertNotIn('<img', html)
        school_html = render_to_string('competition/partials/team_identity.html', {'team': school})
        self.assertIn('>EC</span>', school_html)
        self.assertNotIn('INTERNAL-EXBASE', school_html)
        self.assertIn('Example College', school_html)

    def test_remote_image_has_fixed_dimensions_lazy_loading_and_name_link(self):
        player = Player(first_name='Avery', last_name='Hitter', photo_url='https://athletics.example.edu/a.jpg')
        html = render_to_string('competition/partials/player_identity.html', {'player': player, 'player_url': '/leagues/1/players/2/'})
        self.assertIn('width="40" height="40" loading="lazy"', html)
        self.assertIn('referrerpolicy="no-referrer"', html)
        self.assertIn('>AH</span>', html)
        self.assertIn('href="/leagues/1/players/2/"', html)
        self.assertNotIn('onerror=', html)
