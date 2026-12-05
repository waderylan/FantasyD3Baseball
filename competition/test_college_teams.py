from datetime import date, datetime, timezone
from unittest.mock import patch

from django.db import connection
from django.template import Context, Template
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext

from league.models import ConferenceMembership, Player, PlayerProfile, RealGame, RealTeam, ScheduledGame
from .models import League, LeaguePolicy
from .test_player_catalog import SignedInPlayerCatalogTests


class CollegeTeamTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        SignedInPlayerCatalogTests.setUpTestData.__func__(cls)
        cls.baseball.aliases = ['Transferred', 'T College']
        cls.baseball.save(update_fields=['aliases'])
        cls.opponent = RealTeam.objects.create(name='Opponent College', abbreviation='OPP', sport='baseball')
        cls.nadia.class_year = 'SO'
        cls.nadia.save(update_fields=['class_year'])
        PlayerProfile.objects.create(player=cls.nadia, height_inches='70.50', weight_lbs=160, hometown='Pasadena',
                                     high_school='Pasadena High School', roster_position='RHP / 1B')

    def setUp(self):
        self.client.force_login(self.viewer)
        self.year = patch('competition.catalog_views.clock.current_year', return_value=2026)
        self.year.start()
        self.addCleanup(self.year.stop)

    def url(self, team=None, season=2026):
        return f'/schools/{(team or self.baseball).pk}/?season={season}'

    def scheduled(self, event='fixture', **kwargs):
        values = dict(source_event_id=event, conference=self.b, sport='baseball', date=date(2026, 3, 1),
                      away_team_name='Opponent College', home_team_name='Transferred', game_number=1,
                      game_time='1:00 PM', status='UPCOMING')
        values.update(kwargs)
        return ScheduledGame.objects.create(**values)

    def test_school_page_requires_signin_without_queries_and_disables_shared_cache(self):
        self.client.logout()
        with self.assertNumQueries(0):
            response = self.client.get(self.url())
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/?next=', response.url)
        self.assertIn('no-store', response.headers['Cache-Control'])
        self.assertNotContains(response, self.baseball.name, status_code=302)

    def test_schedule_needs_source_attribution_and_retains_unmatched_imported_games(self):
        source = 'https://school.example/box/1'
        self.scheduled('unattributed', conference=None, source_url='', box_score_url=source)
        imported = RealGame.objects.create(date=date(2026, 3, 1), home_team=self.baseball,
                                          away_team=self.opponent, source_url=source)
        self.scheduled('conference', date=date(2026, 3, 2))
        self.scheduled('school-source', conference=None, date=date(2026, 3, 3),
                       source_url='https://school.example/schedule/2026')
        response = self.client.get(self.url())
        self.assertEqual([row['date'] for row in response.context['schedule_page']],
                         [date(2026, 3, 2), date(2026, 3, 3)])
        self.assertEqual([game.pk for game in response.context['imported_page']], [imported.pk])

    def test_roster_uses_source_team_season_and_preserves_player_links(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url())
        self.assertEqual(response.status_code, 200)
        self.assertEqual([player.pk for player in response.context['page']], [self.nadia.pk])
        for value in ('Transferred College', 'Conference B', 'Sophomore', 'RHP / 1B', '160 lb', 'Pasadena',
                      'Pasadena High School', '5′ 10.5″', f'href="/players/{self.nadia.pk}/"', '#school-schedule'):
            self.assertContains(response, value)
        self.assertLessEqual(len(queries), 15)
        self.assertFalse(any('competition_rosterentry' in item['sql'].lower() for item in queries))
        for secret in ('Private league secret', 'Private roster secret', 'private-manager-secret'):
            self.assertNotContains(response, secret)
        self.baseball.name = 'Updated college name'
        self.baseball.save(update_fields=['name'])
        self.assertContains(self.client.get(self.url()), 'Updated college name')

    def test_annual_conference_and_roster_do_not_follow_current_conference(self):
        response = self.client.get(self.url(season=2027))
        self.assertContains(response, 'Conference A')
        self.assertEqual([player.pk for player in response.context['page']], [self.future.pk])
        self.assertNotContains(response, 'Nadia Collins')
        self.assertEqual(self.client.get(self.url(season=2028)).status_code, 404)
        self.assertEqual(self.client.get(f'/schools/{self.baseball.pk}/').status_code, 200)

    def test_unverified_sample_and_mismatched_sport_memberships_are_hidden(self):
        for team in RealTeam.objects.exclude(pk__in=[self.baseball.pk, self.softball.pk, self.opponent.pk]):
            with self.subTest(team=team.name):
                self.assertEqual(self.client.get(self.url(team)).status_code, 404)
        self.assertEqual(self.client.get(self.url(self.opponent)).status_code, 404)
        self.assertEqual(self.client.get('/schools/99999999/?season=2026').status_code, 404)
        ConferenceMembership.objects.filter(team=self.softball, season=2026).update(conference=self.sample)
        self.assertEqual(self.client.get(self.url(self.softball)).status_code, 404)

    def test_invalid_seasons_are_bounded_and_do_not_expose_a_school(self):
        for season in ('x', '1999', '2101', '9' * 5000, '<script>alert(1)</script>'):
            with self.subTest(season=season[:20]):
                response = self.client.get(f'/schools/{self.baseball.pk}/', {'season': season})
                self.assertEqual(response.status_code, 400)
                self.assertNotContains(response, 'Transferred College', status_code=400)
                self.assertNotContains(response, '<script>alert(1)</script>', status_code=400)
        self.assertEqual(self.client.post(self.url()).status_code, 405)
        self.assertEqual(self.client.head(self.url()).status_code, 200)

    def test_school_roster_pagination_is_bounded_and_keeps_season(self):
        Player.objects.bulk_create([Player(real_team=self.baseball, season=2026, first_name='Roster',
            last_name=f'Player{i:02}', position='P') for i in range(45)])
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url() + '&page=2')
        self.assertEqual(response.context['page'].paginator.count, 46)
        self.assertEqual(len(response.context['page']), 6)
        self.assertContains(response, 'season=2026&amp;page=1')
        self.assertLessEqual(len(queries), 15)
        response = self.client.get(self.url() + '&page=' + '9' * 5000 + '&schedule_page=' + '9' * 5000)
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(response.context['page']), 40)

    def test_profile_catalog_and_league_school_identities_link_matching_real_season(self):
        profile = self.client.get(f'/players/{self.nadia.pk}/')
        self.assertContains(profile, f'href="{self.url()}" class="identity identity--school"')
        catalog = self.client.get('/players/?season=2026')
        self.assertContains(catalog, f'href="{self.url()}" class="identity identity--school"')
        future = self.client.get(f'/players/{self.future.pk}/')
        self.assertContains(future, f'href="{self.url(season=2027)}"')
        self.client.force_login(self.owner)
        league_player = self.client.get(f'/leagues/{self.private.pk}/players/{self.alice.pk}/')
        self.assertContains(league_player, f'href="{self.url(self.softball)}"')
        league_players = self.client.get(f'/leagues/{self.private.pk}/players/')
        self.assertContains(league_players, f'/leagues/{self.private.pk}/rosters/{self.private.teams.first().pk}/')

    def test_membership_aware_identity_tag_does_not_link_fantasy_or_stale_school(self):
        request = RequestFactory().get('/')
        request.user = self.viewer
        template = Template('{% load college_rosters %}{% college_roster_url team season %}')
        self.assertEqual(template.render(Context({'request': request, 'team': self.private.teams.first(), 'season': 2026})), '')
        self.assertEqual(template.render(Context({'request': request, 'team': self.baseball, 'season': 2028})), '')
        self.assertEqual(template.render(Context({'request': request, 'team': self.baseball, 'season': '9' * 5000})), '')
        with self.assertNumQueries(1):
            for _ in range(40):
                self.assertEqual(template.render(Context({'request': request, 'team': self.baseball, 'season': 2026})), self.url())

    def test_demo_session_redirects_and_suppresses_real_school_links(self):
        demo = League.objects.create(name='Fictional demo', commissioner=self.viewer, season=2026)
        LeaguePolicy.objects.create(league=demo, is_demo=True)
        session = self.client.session
        session['demo_league_id'] = demo.pk
        session.save()
        response = self.client.get(self.url())
        self.assertRedirects(response, f'/leagues/{demo.pk}/players/', fetch_redirect_response=False)
        request = RequestFactory().get('/')
        request.user = self.viewer
        request.demo_mode = True
        template = Template('{% load college_rosters %}{% college_roster_url team season %}')
        with self.assertNumQueries(0):
            self.assertEqual(template.render(Context({'request': request, 'team': self.baseball, 'season': 2026})), '')

    def test_schedule_uses_exact_school_identity_sport_year_and_published_status(self):
        self.scheduled('postponed', status='POSTPONED', game_time='TBA')
        self.scheduled('future', date=date(2026, 12, 25), game_time='2:00 PM')
        self.scheduled('wrong-year', date=date(2025, 3, 1))
        self.scheduled('wrong-sport', sport='softball')
        self.scheduled('unrelated', home_team_name='Some other college')
        self.scheduled('removed', status='REMOVED')
        self.scheduled('quarantine', source_details={'identity_quarantine': {'error': 'Wrong school'}})
        self.scheduled('self', away_team_name='Transferred College')
        self.scheduled('sample', conference=self.sample)
        response = self.client.get(self.url())
        rows = response.context['schedule_page']
        self.assertEqual(rows.paginator.count, 2)
        self.assertEqual({row['status'] for row in rows}, {'Postponed', 'Upcoming'})
        self.assertContains(response, 'Dec 25, 2026')
        self.assertContains(response, 'TBA')
        self.assertNotContains(response, 'None')

    def test_schedule_matches_exact_imported_box_score_and_does_not_invent_scores(self):
        box = 'https://school.example/boxscore/1'
        self.scheduled('final', status='FINAL', home_score=8, away_score=3, box_score_url=box)
        imported = RealGame.objects.create(date=date(2026, 3, 1), home_team=self.baseball, away_team=self.opponent,
            source_url=box + '?utm_source=test', winner=self.baseball)
        orphan = RealGame.objects.create(date=date(2026, 3, 2), home_team=self.baseball, away_team=self.opponent,
            source_url='https://school.example/boxscore/2', winner=None)
        RealGame.objects.create(date=date(2025, 3, 3), home_team=self.baseball, away_team=self.opponent)
        RealGame.objects.create(date=date(2026, 3, 3), home_team=self.baseball, away_team=self.softball)
        response = self.client.get(self.url())
        self.assertTrue(response.context['schedule_page'][0]['imported'])
        self.assertEqual([game.pk for game in response.context['imported_page']], [orphan.pk])
        self.assertNotIn(imported.pk, [game.pk for game in response.context['imported_page']])
        self.assertContains(response, 'W 8–3')
        self.assertContains(response, 'Not published')

    def test_verified_cross_publisher_mirrors_combine_but_doubleheader_games_remain(self):
        evidence = {'display_fixture_key': 'v1:' + 'a' * 64}
        start = datetime(2026, 3, 1, 18, tzinfo=timezone.utc)
        self.scheduled('first-publisher', status='FINAL', home_score=8, away_score=3, start_time_utc=start, source_details=evidence)
        self.scheduled('mirror-publisher', conference=self.a, home_team_name='T College', status='FINAL',
            home_score=8, away_score=3, start_time_utc=start, source_details=evidence)
        self.scheduled('game-two', game_number=2, status='FINAL', home_score=8, away_score=3,
            start_time_utc=start, source_details=evidence)
        response = self.client.get(self.url())
        self.assertEqual(response.context['schedule_page'].paginator.count, 2)
        self.assertEqual([row['game_number'] for row in response.context['schedule_page']], [1, 2])

    def test_same_box_score_sparse_and_rich_rows_choose_published_metadata_in_either_order(self):
        imported = RealGame.objects.create(date=date(2026, 3, 1), home_team=self.baseball,
            away_team=self.opponent, source_url='https://school.example/boxscore?id=game%2Fone')
        for rich_first in (False, True):
            with self.subTest(rich_first=rich_first):
                from league.models import ScheduledGame
                ScheduledGame.objects.all().delete()
                values = {'status': 'FINAL', 'home_score': 8, 'away_score': 3}
                sparse = {'conference': None, 'box_score_url': 'https://school.example/boxscore?id=game%2fone',
                          'game_time': '', 'source_details': {}}
                rich = {'box_score_url': 'https://school.example/boxscore?id=game%2Fone',
                        'game_time': '1:00 PM', 'source_timezone': 'America/New_York',
                        'start_time_utc': datetime(2026, 3, 1, 18, tzinfo=timezone.utc),
                        'source_url': 'https://conference.example/calendar/2026',
                        'source_details': {'display_fixture_key': 'v1:' + 'b' * 64}}
                variants = (rich, sparse) if rich_first else (sparse, rich)
                for index, variant in enumerate(variants):
                    self.scheduled(f'publisher-{index}', **values, **variant)
                response = self.client.get(self.url())
                rows = list(response.context['schedule_page'])
                self.assertEqual(len(rows), 1)
                self.assertEqual((rows[0]['game_time'], rows[0]['timezone']), ('1:00 PM', 'America/New_York'))
                self.assertEqual(rows[0]['imported_game'].pk, imported.pk)
                self.assertEqual(response.context['imported_page'].paginator.count, 0)

    def test_shared_box_score_keeps_conflicting_scores_status_and_doubleheader_ordinals(self):
        box = 'https://school.example/boxscore/one'
        self.scheduled('final-one', box_score_url=box, status='FINAL', home_score=8, away_score=3)
        self.scheduled('conflicting-score', box_score_url=box, status='FINAL', home_score=8, away_score=4)
        self.scheduled('conflicting-status', box_score_url=box, status='POSTPONED', home_score=8, away_score=3)
        self.scheduled('game-two', box_score_url=box, game_number=2, status='FINAL', home_score=8, away_score=3)
        RealTeam.objects.create(name='Different opponent', abbreviation='OTHER-OPP', sport='baseball')
        self.scheduled('different-opponent', away_team_name='Different opponent', box_score_url=box,
                       status='FINAL', home_score=8, away_score=3)
        response = self.client.get(self.url())
        rows = list(response.context['schedule_page'])
        self.assertEqual(len(rows), 5)
        self.assertEqual([row['game_number'] for row in rows], [1, 1, 1, 1, 2])

    def test_ambiguous_alias_cannot_attach_another_schools_schedule(self):
        self.baseball.aliases.append('Ambiguous College')
        self.baseball.save(update_fields=['aliases'])
        self.opponent.aliases = ['Ambiguous College', 'Transferred College']
        self.opponent.save(update_fields=['aliases'])
        self.scheduled('ambiguous', home_team_name='Ambiguous College')
        self.scheduled('canonical', home_team_name='Transferred College')
        response = self.client.get(self.url())
        self.assertEqual(response.context['schedule_page'].paginator.count, 1)

    def test_high_school_filter_and_profile_use_published_text(self):
        response = self.client.get('/players/', {'season': 2026, 'high_school': 'PASADENA HIGH'})
        self.assertEqual([player.pk for player in response.context['page']], [self.nadia.pk])
        self.assertContains(response, '<details class="catalog-advanced" open>')
        response = self.client.get(f'/players/{self.nadia.pk}/')
        self.assertContains(response, 'Pasadena High School')
        self.assertEqual(self.client.get('/players/', {'high_school': 'x' * 101}).status_code, 400)
