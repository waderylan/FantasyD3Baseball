import datetime as dt
from decimal import Decimal

from django.test import TestCase

from fantasy_baseball import clock
from .models import Conference, ConferenceMembership, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam
from .player_statistics import player_totals, rolling_series, summarize


class PlayerStatisticsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.conference = Conference.objects.create(name='Annual conference', slug='annual')
        cls.school = RealTeam.objects.create(name='School', abbreviation='SCH', sport='baseball')
        cls.other = RealTeam.objects.create(name='Opponent', abbreviation='OPP', sport='baseball')
        for team in (cls.school, cls.other):
            ConferenceMembership.objects.create(team=team, conference=cls.conference, season=2026)
        cls.player = Player.objects.create(real_team=cls.school, season=2026, first_name='One', last_name='Player', position='IF')
        for number, values in enumerate(((4, 1, 0), (2, 2, 1)), 1):
            game = RealGame.objects.create(date=dt.date(2026, 3, number), home_team=cls.school, away_team=cls.other)
            HittingGameLog.objects.create(player=cls.player, game=game, ab=values[0], hits=values[1],
                hr=values[2], bb=1, sac_flies=0)
            PitchingGameLog.objects.create(player=cls.player, game=game, outs=number * 3 + 1,
                hits=number, er=1, so=number * 2, bb=1, batters_faced=number * 6)

    def setUp(self):
        binding = clock.bind(dt.datetime(2026, 4, 1, 12, tzinfo=dt.timezone.utc))
        binding.__enter__()
        self.addCleanup(binding.__exit__, None, None, None)

    def test_arithmetic_uses_combined_denominators_and_counts_both_sides(self):
        totals = player_totals([self.player])[self.player.pk]
        self.assertEqual(totals['hitting']['average'], Decimal('0.5'))
        self.assertEqual(totals['hitting']['slugging'], Decimal('1'))
        self.assertEqual(totals['hitting']['iso'], Decimal('0.5'))
        self.assertEqual(totals['hitting']['obp'], Decimal(5) / 8)
        self.assertEqual(totals['pitching']['ip'], '3.2')
        self.assertEqual(totals['pitching']['era'], Decimal(54) / 11)
        self.assertEqual(totals['pitching']['whip'], Decimal(15) / 11)
        self.assertEqual(totals['pitching']['k_pct'], Decimal(100) / 3)

    def test_optional_fields_require_every_appearance_and_zero_is_known(self):
        HittingGameLog.objects.filter(game__date=dt.date(2026, 3, 2)).update(sac_flies=None)
        totals = player_totals([self.player])[self.player.pk]['hitting']
        self.assertIsNone(totals['obp'])
        self.assertIsNone(totals['ops'])
        self.assertEqual(totals['known_games']['sac_flies'], 1)
        self.assertIsNone(totals['plate_appearances'])
        self.assertIsNone(totals['bb_pct'])

    def test_clock_dates_splits_and_missing_memberships(self):
        totals = player_totals([self.player], end_date=dt.date(2026, 3, 1))[self.player.pk]
        self.assertEqual(totals['hitting']['games'], 1)
        self.assertEqual(player_totals([self.player], split='away')[self.player.pk]['hitting']['games'], 0)
        self.assertEqual(player_totals([self.player], split='conference')[self.player.pk]['hitting']['games'], 2)
        ConferenceMembership.objects.filter(team=self.school).delete()
        self.assertEqual(player_totals([self.player])[self.player.pk]['hitting']['games'], 0)

    def test_malformed_game_scope_and_sample_opponents_never_contribute(self):
        sample = Conference.objects.create(name='Sample', slug='sample', is_sample=True)
        fake = RealTeam.objects.create(name='Sample school', abbreviation='FAKE', conference=sample)
        invalid = RealGame.objects.create(date=dt.date(2026, 3, 3), home_team=fake, away_team=self.other)
        HittingGameLog.objects.create(player=self.player, game=invalid, ab=100, hits=100)
        invalid = RealGame.objects.create(date=dt.date(2026, 3, 4), home_team=self.school, away_team=fake)
        HittingGameLog.objects.create(player=self.player, game=invalid, ab=100, hits=100)
        self.assertEqual(player_totals([self.player])[self.player.pk]['hitting']['hits'], 3)

    def test_rolling_windows_are_weighted_and_game_linked(self):
        points = rolling_series(self.player, window=2)
        self.assertEqual([point['value'] for point in points], [Decimal('0.25'), Decimal('0.5')])
        self.assertEqual(points[-1]['ab'], 6)
        self.assertIsInstance(points[-1]['game_id'], int)

    def test_softball_era_and_empty_samples(self):
        self.assertEqual(summarize([{'outs': 21, 'er': 2}], 'pitching', sport='softball')['era'], Decimal(2))
        self.assertIsNone(summarize([], 'pitching')['era'])
        self.assertIsNone(summarize([], 'hitting')['average'])
