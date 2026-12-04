"""Independent staff-win arithmetic and bounded reads across program pools."""
import datetime as dt
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from league.models import Coach, Conference, RealGame, RealTeam
from .models import League
from .scoring import coach_point_totals, coach_points


class CoachingPointsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        conference = Conference.objects.create(name='Scoring conference', slug='coach-scoring')
        cls.school = RealTeam.objects.create(name='School', abbreviation='CS1', conference=conference)
        cls.opponent = RealTeam.objects.create(name='Opponent', abbreviation='CS2', conference=conference)
        softball = RealTeam.objects.create(name='Softball', abbreviation='CS3', sport='softball', conference=conference)
        softball_opponent = RealTeam.objects.create(name='Softball opponent', abbreviation='CS4', sport='softball', conference=conference)
        cls.person = Coach.objects.create(first_name='Named', last_name='Coach', real_team=cls.school)
        cls.program = Coach.objects.create(kind='program', real_team=cls.school)
        cls.other = Coach.objects.create(kind='program', real_team=cls.opponent)
        cls.wrong_sport = Coach.objects.create(kind='program', real_team=softball)
        cls.league = League.objects.create(name='Scoring', season=2026,
            commissioner=get_user_model().objects.create_user(username='coach-scorer'), scoring={'coach_win': '1.25'})
        for day, winner in [(1, cls.school), (2, cls.school), (3, cls.opponent), (4, None)]:
            RealGame.objects.create(date=dt.date(2026, 3, day), home_team=cls.school,
                away_team=cls.opponent, winner=winner)
        RealGame.objects.create(date=dt.date(2025, 3, 1), home_team=cls.school,
            away_team=cls.opponent, winner=cls.school)
        RealGame.objects.create(date=dt.date(2026, 3, 1), home_team=softball,
            away_team=softball_opponent, winner=softball)

    def test_school_wins_share_decimal_points_without_other_seasons_sports_or_ties(self):
        staff = [self.person, self.program, self.other, self.wrong_sport]
        with self.assertNumQueries(1):
            actual = coach_point_totals(staff, self.league)
        self.assertEqual(actual, {self.person.pk: Decimal('2.50'), self.program.pk: Decimal('2.50'),
            self.other.pk: Decimal('1.25'), self.wrong_sport.pk: Decimal('0')})
        self.assertEqual(coach_points(self.person, self.league), Decimal('2.50'))
        with self.assertNumQueries(1):
            actual = coach_point_totals(staff, self.league, dt.date(2025, 1, 1), dt.date(2026, 3, 2),
                excluded_dates=[dt.date(2026, 3, 1)])
        self.assertEqual(actual[self.program.pk], Decimal('1.25'))
        self.assertEqual(actual[self.other.pk], Decimal('0'))

    def test_many_staff_records_still_use_one_aggregate_query(self):
        records = [self.program, self.other]
        for number in range(25):
            school = RealTeam.objects.create(name=f'Extra {number}', abbreviation=f'CSE{number}')
            records.append(Coach.objects.create(kind='program', real_team=school))
        with self.assertNumQueries(1):
            points = coach_point_totals(records, self.league)
        self.assertEqual(sum(points.values()), Decimal('3.75'))
        self.assertTrue(all(points[row.pk] == 0 for row in records[2:]))

    def test_empty_or_reversed_period_has_no_game_reads(self):
        with self.assertNumQueries(0):
            self.assertEqual(coach_point_totals([], self.league), {})
            self.assertEqual(coach_point_totals([self.program], self.league,
                dt.date(2027, 1, 1), dt.date(2027, 2, 1)), {self.program.pk: Decimal('0')})
