from datetime import date, datetime, timezone

from bs4 import BeautifulSoup
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from fantasy_baseball import clock
from league.models import (Conference, ConferenceMembership, HittingGameLog,
                           PitchingGameLog, Player, RealGame, RealTeam)
from .models import League, LeaguePolicy, StatOverride


class CollegeGameTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = get_user_model().objects.create_user('source-viewer')
        cls.owner = get_user_model().objects.create_user('private-manager-secret')
        cls.real = Conference.objects.create(name='Real conference', slug='real')
        cls.sample = Conference.objects.create(name='Fictional conference', slug='sample', is_sample=True)
        cls.home = RealTeam.objects.create(name='Home College', abbreviation='HOME', sport='baseball',
            logo_url='https://college.example/home.png', conference=cls.real)
        cls.away = RealTeam.objects.create(name='Away College', abbreviation='AWAY', sport='baseball', conference=cls.real)
        cls.external = RealTeam.objects.create(name='Unlisted Opponent', abbreviation='EXT', sport='baseball')
        cls.softball = RealTeam.objects.create(name='Softball College', abbreviation='SOFT', sport='softball', conference=cls.real)
        for team in (cls.home, cls.away, cls.softball):
            ConferenceMembership.objects.create(team=team, conference=cls.real, season=2026, sport=team.sport)
        cls.ada = Player.objects.create(first_name='Ada', last_name='Home', real_team=cls.home, season=2026,
            position='IF', photo_url='https://college.example/ada.png')
        cls.boris = Player.objects.create(first_name='Boris', last_name='Home', real_team=cls.home, season=2026, position='P')
        cls.cara = Player.objects.create(first_name='Cara', last_name='Away', real_team=cls.away, season=2026, position='P')
        cls.game = RealGame.objects.create(home_team=cls.home, away_team=cls.away, date=date(2026, 2, 8),
            game_number=2, source_url='https://college.example/boxscore/2026/2/8')
        HittingGameLog.objects.create(game=cls.game, player=cls.ada, ab=4, hits=2, runs=1, doubles=1)
        HittingGameLog.objects.create(game=cls.game, player=cls.boris, ab=1, hits=1, runs=1)
        HittingGameLog.objects.create(game=cls.game, player=cls.cara, ab=3, hits=1, runs=2)
        PitchingGameLog.objects.create(game=cls.game, player=cls.ada, outs=7, er=1, win=True)
        PitchingGameLog.objects.create(game=cls.game, player=cls.boris, outs=2, save_game=True)
        PitchingGameLog.objects.create(game=cls.game, player=cls.cara, outs=9, er=2, loss=True)
        cls.private = League.objects.create(name='Private league secret', season=2026, commissioner=cls.owner)
        StatOverride.objects.create(league=cls.private, player=cls.ada, game=cls.game,
            stat_type='hitting', data={'hits': 999})

    def setUp(self):
        self.client.force_login(self.viewer)
        self.business_clock = clock.bind(datetime(2026, 2, 10, 12, tzinfo=timezone.utc))
        self.business_clock.__enter__()
        self.addCleanup(self.business_clock.__exit__, None, None, None)

    def url(self, game=None):
        return f'/college-games/{(game or self.game).pk}/'

    def test_signin_precedes_lookup_and_shared_cache_is_disabled(self):
        self.client.logout()
        with self.assertNumQueries(0):
            response = self.client.get(self.url())
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/?next=', response.url)
        self.assertNotContains(response, 'Home College', status_code=302)
        self.assertIn('no-store', response.headers['Cache-Control'])

    def test_box_score_links_real_schools_players_and_source_without_private_queries(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url())
        self.assertEqual(response.status_code, 200)
        for value in ('College box score', 'February 8, 2026', 'Game 2', 'Home College', 'Away College',
                'https://college.example/ada.png', 'https://college.example/home.png',
                'https://college.example/boxscore/2026/2/8', 'Imported row totals'):
            self.assertContains(response, value)
        for player in (self.ada, self.boris, self.cara):
            self.assertContains(response, f'href="/players/{player.pk}/"')
        for team in (self.home, self.away):
            self.assertContains(response, f'href="/schools/{team.pk}/?season=2026"')
        self.assertFalse(any('competition_' in item['sql'].lower() for item in queries))
        self.assertLessEqual(len(queries), 9)
        for secret in ('Private league secret', 'private-manager-secret', '999', 'Fantasy team'):
            self.assertNotContains(response, secret)

    def test_totals_sum_only_imported_rows_and_pitching_uses_outs_and_integer_decisions(self):
        response = self.client.get(self.url())
        away, home = response.context['sides']
        self.assertEqual((home['team'], away['team']), (self.home, self.away))
        self.assertEqual((home['hitting_totals']['ab'], home['hitting_totals']['hits'], home['hitting_totals']['runs']), (5, 3, 2))
        self.assertEqual((home['pitching_totals']['ip'], home['pitching_totals']['win'], home['pitching_totals']['save_game']), ('3.0', 1, 1))
        self.assertEqual(home['pitching'][0].ip_display, '2.1')
        self.assertNotContains(response, '<td>True</td>')
        self.assertContains(response, 'Totals may cover part of the published box score.')
        self.assertNotContains(response, 'Final score')

    def test_game_requires_one_valid_annual_membership_but_can_show_an_unlisted_opponent(self):
        outsider = Player.objects.create(first_name='Outside', last_name='Athlete', real_team=self.external,
            season=2026, position='OF')
        game = RealGame.objects.create(home_team=self.home, away_team=self.external, date=date(2026, 2, 7))
        HittingGameLog.objects.create(player=outsider, game=game, ab=4, hits=2)
        response = self.client.get(self.url(game))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Outside Athlete')
        self.assertNotContains(response, f'href="/players/{outsider.pk}/"')
        self.assertNotContains(response, f'href="/schools/{self.external.pk}/')
        self.assertContains(response, 'No pitching rows have been imported')
        empty_school = BeautifulSoup(response.content, 'html.parser').select_one(f'#school-{self.home.pk}')
        self.assertIsNone(empty_school.find('table'))
        ConferenceMembership.objects.filter(team=self.home, season=2026).delete()
        self.assertEqual(self.client.get(self.url(game)).status_code, 404)

    def test_mismatched_annual_memberships_cannot_grant_access(self):
        ConferenceMembership.objects.filter(team__in=[self.home, self.away], season=2026).update(sport='softball')
        self.assertEqual(self.client.get(self.url()).status_code, 404)

    def test_links_use_the_game_year_and_omit_ineligible_opponent_profile_links(self):
        ConferenceMembership.objects.filter(team=self.away, season=2026).update(sport='softball')
        response = self.client.get(self.url(), {'season': 2027})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Cara Away')
        self.assertNotContains(response, f'href="/players/{self.cara.pk}/"')
        self.assertNotContains(response, f'href="/schools/{self.away.pk}/')
        self.assertContains(response, f'href="/schools/{self.home.pk}/?season=2026"')
        self.assertNotContains(response, '?season=2027')

    def test_future_mixed_sport_self_games_and_unknown_ids_are_hidden(self):
        fixtures = [(self.home, self.away, date(2026, 2, 11)),
            (self.home, self.softball, date(2026, 2, 7)), (self.home, self.home, date(2026, 2, 7))]
        for home, away, day in fixtures:
            game = RealGame.objects.create(home_team=home, away_team=away, date=day)
            with self.subTest(game=game.pk):
                self.assertEqual(self.client.get(self.url(game)).status_code, 404)
        self.assertEqual(self.client.get('/college-games/9999999/').status_code, 404)
        with clock.bind(datetime(2026, 2, 7, tzinfo=timezone.utc)):
            self.assertEqual(self.client.get(self.url()).status_code, 404)

    def test_any_current_or_annual_sample_participant_hides_the_entire_game(self):
        for mode in ('current', 'annual', 'annual-wrong-sport'):
            with self.subTest(mode=mode):
                if mode == 'current':
                    self.away.conference = self.sample
                    self.away.save(update_fields=['conference'])
                else:
                    ConferenceMembership.objects.filter(team=self.away, season=2026).update(
                        conference=self.sample, sport='softball' if mode == 'annual-wrong-sport' else 'baseball')
                self.assertEqual(self.client.get(self.url()).status_code, 404)
                self.away.conference = self.real
                self.away.save(update_fields=['conference'])
                ConferenceMembership.objects.filter(team=self.away, season=2026).update(conference=self.real, sport='baseball')

    def test_other_year_team_and_sport_player_rows_are_excluded_even_if_corrupted(self):
        wrong = [Player.objects.create(first_name='Wrong', last_name='Season', real_team=self.home, season=2027, position='P'),
            Player.objects.create(first_name='Wrong', last_name='Team', real_team=self.external, season=2026, position='P'),
            Player.objects.create(first_name='Wrong', last_name='Sport', real_team=self.softball, season=2026, position='P')]
        for player in wrong:
            HittingGameLog.objects.create(player=player, game=self.game, ab=10, hits=10)
            PitchingGameLog.objects.create(player=player, game=self.game, outs=30)
        response = self.client.get(self.url())
        home = response.context['sides'][1]
        self.assertEqual(home['hitting_totals']['hits'], 3)
        self.assertEqual(home['pitching_totals']['outs'], 9)
        for value in ('Wrong Season', 'Wrong Team', 'Wrong Sport'):
            self.assertNotContains(response, value)

    def test_demo_redirects_to_fictional_players_before_game_lookup(self):
        demo = League.objects.create(name='Fictional demo', commissioner=self.viewer, season=2026)
        LeaguePolicy.objects.create(league=demo, is_demo=True)
        session = self.client.session
        session['demo_league_id'] = demo.pk
        session.save()
        response = self.client.get('/college-games/9999999/')
        self.assertRedirects(response, f'/leagues/{demo.pk}/players/', fetch_redirect_response=False)
        self.assertNotContains(response, 'Home College', status_code=302)

    def test_page_is_readonly_and_unsafe_source_links_do_not_render(self):
        before = list(HittingGameLog.objects.values())
        self.assertEqual(self.client.post(self.url(), {'hits': '999'}).status_code, 405)
        self.assertEqual(self.client.head(self.url()).status_code, 200)
        self.assertEqual(before, list(HittingGameLog.objects.values()))
        self.game.source_url = 'javascript:alert(1)'
        self.game.save(update_fields=['source_url'])
        response = self.client.get(self.url())
        self.assertNotContains(response, 'javascript:alert')
        self.assertNotContains(response, 'School box score')
