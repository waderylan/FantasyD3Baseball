from datetime import date, datetime, timezone
from decimal import Decimal

from django.test import TestCase

from fantasy_baseball import clock
from league.models import ConferenceMembership, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam
from .models import StatOverride
from .test_college_teams import CollegeTeamTests


class CollegeTeamStatisticsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        CollegeTeamTests.setUpTestData.__func__(cls)
        cls.teammate = Player.objects.create(real_team=cls.baseball, season=2026, first_name='Second', last_name='Batter', position='OF')
        cls.game_one = RealGame.objects.create(date=date(2026, 3, 1), home_team=cls.baseball, away_team=cls.opponent)
        cls.game_two = RealGame.objects.create(date=date(2026, 3, 2), home_team=cls.baseball, away_team=cls.opponent)
        HittingGameLog.objects.create(player=cls.nadia, game=cls.game_one, ab=4, hits=2, doubles=1, runs=1)
        HittingGameLog.objects.create(player=cls.teammate, game=cls.game_one, ab=2, hits=1, rbi=1)
        HittingGameLog.objects.create(player=cls.nadia, game=cls.game_two, ab=2, hits=2, hr=1, runs=1)
        PitchingGameLog.objects.create(player=cls.nadia, game=cls.game_one, outs=11, er=2, so=6, win=True)
        PitchingGameLog.objects.create(player=cls.nadia, game=cls.game_two, outs=10, er=1, so=4, win=True)
        StatOverride.objects.create(league=cls.private, player=cls.nadia, game=cls.game_one, stat_type='hitting', data={'hits': 999})

    def setUp(self):
        self.client.force_login(self.viewer)
        self.business_clock = clock.bind(datetime(2026, 12, 4, tzinfo=timezone.utc))
        self.business_clock.__enter__()
        self.addCleanup(self.business_clock.__exit__, None, None, None)

    def url(self, team=None):
        return f'/schools/{(team or self.baseball).pk}/?season=2026'

    def test_totals_count_distinct_games_and_use_shared_unmodified_statistics(self):
        response = self.client.get(self.url())
        stats = response.context['statistics']
        self.assertEqual(stats['games'], 2)
        self.assertEqual(stats['batting']['games'], 2)
        self.assertEqual(stats['batting']['ab'], 8)
        self.assertEqual(stats['batting']['hits'], 5)
        self.assertEqual(stats['batting']['average'], Decimal('0.625'))
        self.assertEqual(stats['batters'][self.nadia.pk]['games'], 2)
        self.assertEqual(stats['batters'][self.teammate.pk]['games'], 1)
        self.assertEqual(stats['pitching']['outs'], 21)
        self.assertEqual(stats['pitching']['ip'], '7.0')
        self.assertEqual(stats['pitching']['era'], Decimal(27) / 7)
        self.assertEqual(stats['pitching']['win'], 2)
        self.assertContains(response, '2 distinct games')
        self.assertContains(response, 'may be incomplete')
        self.assertNotContains(response, '999')
        self.assertNotContains(response, '<td>True</td>')

    def test_stat_totals_exclude_other_year_team_sport_player_season_and_future(self):
        third = RealTeam.objects.create(name='Other opponent', abbreviation='THIRD', sport='baseball')
        cases = [(date(2025, 3, 1), self.baseball, self.opponent, self.nadia),
                 (date(2026, 3, 6), self.baseball, self.baseball, self.nadia),
                 (date(2026, 3, 3), self.opponent, third, self.nadia),
                 (date(2026, 3, 4), self.baseball, self.softball, self.nadia),
                 (date(2026, 3, 5), self.baseball, self.opponent, self.future),
                 (date(2026, 12, 20), self.baseball, self.opponent, self.nadia)]
        for day, home, away, player in cases:
            game = RealGame.objects.create(date=day, home_team=home, away_team=away)
            HittingGameLog.objects.create(player=player, game=game, ab=4, hits=4)
            PitchingGameLog.objects.create(player=player, game=game, outs=3, er=3)
        response = self.client.get(self.url())
        self.assertEqual(response.context['statistics']['games'], 2)
        self.assertEqual(response.context['statistics']['batting']['hits'], 5)
        self.assertEqual(response.context['statistics']['pitching']['outs'], 21)
        with clock.bind(datetime(2026, 3, 2, 12, tzinfo=timezone.utc)):
            response = self.client.get(self.url())
        self.assertEqual(response.context['statistics']['games'], 2)
        with clock.bind(datetime(2026, 3, 1, 12, tzinfo=timezone.utc)):
            response = self.client.get(self.url())
        self.assertEqual(response.context['statistics']['games'], 1)

    def test_school_game_count_unions_hitting_and_pitching_coverage(self):
        game = RealGame.objects.create(date=date(2026, 3, 3), home_team=self.baseball, away_team=self.opponent)
        PitchingGameLog.objects.create(player=self.teammate, game=game, outs=3)
        response = self.client.get(self.url())
        self.assertEqual(response.context['statistics']['games'], 3)
        self.assertEqual(response.context['statistics']['batting']['games'], 2)
        self.assertEqual(response.context['statistics']['pitching']['games'], 3)

    def test_softball_era_and_zero_denominators_are_displayed_without_fake_rates(self):
        opponent = RealTeam.objects.create(name='Softball Opponent', abbreviation='SOFTOP', sport='softball')
        game = RealGame.objects.create(date=date(2026, 3, 1), home_team=self.softball, away_team=opponent)
        PitchingGameLog.objects.create(player=self.alice, game=game, outs=21, er=2)
        HittingGameLog.objects.create(player=self.alice, game=game, ab=0)
        response = self.client.get(self.url(self.softball))
        stats = response.context['statistics']
        self.assertEqual(stats['pitching']['era'], 2)
        self.assertIsNone(stats['batting']['average'])
        self.assertContains(response, 'seven innings')
        PitchingGameLog.objects.filter(player=self.alice).update(outs=0)
        response = self.client.get(self.url(self.softball))
        self.assertIsNone(response.context['statistics']['pitching']['era'])
        self.assertIsNone(response.context['statistics']['pitchers'][self.alice.pk]['era'])

    def test_current_and_annual_sample_opponents_never_enter_games_or_totals(self):
        current_sample = RealTeam.objects.get(abbreviation='FAKE')
        annual_sample = RealTeam.objects.create(name='Annual sample program', abbreviation='ASAMPLE', sport='baseball', conference=self.a)
        ConferenceMembership.objects.create(team=annual_sample, conference=self.sample, season=2026, sport='baseball')
        mismatched_sample = RealTeam.objects.create(name='Mismatched sample program', abbreviation='MSAMPLE', sport='baseball', conference=self.a)
        ConferenceMembership.objects.create(team=mismatched_sample, conference=self.sample, season=2026, sport='softball')
        for offset, opponent in enumerate((current_sample, annual_sample, mismatched_sample), 10):
            game = RealGame.objects.create(date=date(2026, 3, offset), home_team=self.baseball, away_team=opponent)
            HittingGameLog.objects.create(player=self.nadia, game=game, ab=4, hits=4)
            PitchingGameLog.objects.create(player=self.nadia, game=game, outs=3, er=3)
            CollegeTeamTests.scheduled(self, f'sample-{offset}', date=date(2026, 3, offset), away_team_name=opponent.name)
        future = RealGame.objects.create(date=date(2026, 12, 25), home_team=self.baseball, away_team=self.opponent)
        CollegeTeamTests.scheduled(self, 'future-source', date=date(2026, 12, 25))
        response = self.client.get(self.url())
        self.assertEqual(response.context['statistics']['games'], 2)
        self.assertEqual(response.context['statistics']['batting']['hits'], 5)
        self.assertEqual(response.context['statistics']['pitching']['outs'], 21)
        self.assertEqual(response.context['schedule_page'].paginator.count, 1)
        self.assertEqual(response.context['schedule_page'][0]['date'], date(2026, 12, 25))
        self.assertNotIn(future.pk, [game.pk for game in response.context['imported_page']])
        self.assertEqual(response.context['imported_page'].paginator.count, 2)
        self.assertNotContains(response, 'Annual sample program')
        self.assertNotContains(response, 'Fictional School')
        self.assertNotContains(response, 'Mismatched sample program')
