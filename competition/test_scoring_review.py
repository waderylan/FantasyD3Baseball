"""Scoring review: arithmetic oracles, historical ownership, and query budgets."""
import datetime
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from league.models import Coach, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam
from .models import (CoachLineup, CoachRosterEntry, League, LeaguePolicy, Lineup,
                     Matchup, RosterEntry, StatOverride, Team, Week, default_scoring)
from .operations_models import default_features
from .scoring import coach_points, player_points, standings, team_week_points


def hitting_data(**changes):
    return {**dict(ab=4, runs=0, hits=0, doubles=0, triples=0, hr=0, rbi=0,
                   bb=0, so=0, sb=0, cs=0, hbp=0), **changes}


def pitching_data(**changes):
    return {**dict(outs=0, hits=0, runs=0, er=0, bb=0, so=0, hr=0,
                   win=False, loss=False, save_game=False), **changes}


class StandingsScoringReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = [get_user_model().objects.create_user(username=f'review-{i}') for i in range(10)]
        scoring = {**default_scoring(), 'single': '1.25', 'ip_out': '0.5', 'coach_win': '2.75'}
        cls.league = League.objects.create(name='Review', commissioner=users[0], season=2026, scoring=scoring)
        cls.teams = [Team.objects.create(league=cls.league, owner=user, name=f'Team {i}') for i, user in enumerate(users)]
        cls.real = [RealTeam.objects.create(name=f'College {i}', abbreviation=f'R{i}') for i in range(10)]
        cls.hitters = [Player.objects.create(first_name=f'H{i}', last_name='Hitter', position='IF', season=2026, real_team=real) for i, real in enumerate(cls.real)]
        cls.pitchers = [Player.objects.create(first_name=f'P{i}', last_name='Pitcher', position='P', season=2026, real_team=real) for i, real in enumerate(cls.real)]
        cls.bench = [Player.objects.create(first_name=f'B{i}', last_name='Bench', position='IF', season=2026, real_team=real) for i, real in enumerate(cls.real)]
        cls.coaches = [Coach.objects.create(first_name=f'C{i}', last_name='Coach', real_team=real) for i, real in enumerate(cls.real)]
        cls.weeks = []
        cls.games = {}
        lineups, coach_lineups, hitting, pitching, matchups = [], [], [], [], []
        for number in range(1, 13):
            start = datetime.date(2026, 2, 2) + datetime.timedelta(weeks=number - 1)
            excluded = start + datetime.timedelta(days=2)
            week = Week.objects.create(league=cls.league, number=number, start_date=start,
                                       end_date=start + datetime.timedelta(days=6),
                                       excluded_dates=[excluded.isoformat()], locked_at=timezone.now())
            cls.weeks.append(week)
            for i, team in enumerate(cls.teams):
                lineups.extend([
                    Lineup(team=team, week=week, player=cls.hitters[i], slot_type='IF', slot_number=1),
                    Lineup(team=team, week=week, player=cls.pitchers[i], slot_type='P', slot_number=1),
                    Lineup(team=team, week=week, player=cls.bench[i], slot_type='BN', slot_number=1),
                ])
                coach_lineups.append(CoachLineup(team=team, week=week, coach=cls.coaches[i]))
                for day in (1, 2, 3):
                    game = RealGame.objects.create(date=start + datetime.timedelta(days=day), home_team=cls.real[i],
                                                   away_team=cls.real[(i + 1) % 10], winner=cls.real[i] if day < 3 else None)
                    cls.games[number, i, day] = game
                    if day == 1:
                        # Hitting: 1.25 + 2 + 1 + i + 1 - .5 = 4.75 + i.
                        hitting.append(HittingGameLog(player=cls.hitters[i], game=game,
                                                       **hitting_data(hits=2, doubles=1, rbi=1, runs=i, bb=1, so=1)))
                        # Pitching: 2 + 4 - 1 - 1 - .5 + 5 = 8.5; dual role adds .5.
                        pitching.append(PitchingGameLog(player=cls.pitchers[i], game=game,
                                                         **pitching_data(outs=4, so=2, er=1, hits=2, bb=1, win=True)))
                        pitching.append(PitchingGameLog(player=cls.hitters[i], game=game, outs=1))
                        hitting.append(HittingGameLog(player=cls.bench[i], game=game, ab=10, hits=10, hr=10))
                    elif day == 2:
                        hitting.append(HittingGameLog(player=cls.hitters[i], game=game, ab=10, hits=10, hr=10))
                        pitching.append(PitchingGameLog(player=cls.pitchers[i], game=game, outs=27, so=20))
            for i in range(0, 10, 2):
                if number == 12 and i == 8:
                    matchups.extend([Matchup(week=week, home=cls.teams[8]), Matchup(week=week, home=cls.teams[9])])
                else:
                    matchups.append(Matchup(week=week, home=cls.teams[i], away=cls.teams[i + 1]))
        Lineup.objects.bulk_create(lineups)
        CoachLineup.objects.bulk_create(coach_lineups)
        Matchup.objects.bulk_create(matchups)
        HittingGameLog.objects.bulk_create(hitting)
        PitchingGameLog.objects.bulk_create(pitching)
        StatOverride.objects.bulk_create([
            # Replacement: 9 points instead of 4.75; changes week one's winner.
            StatOverride(league=cls.league, player=cls.hitters[0], game=cls.games[1, 0, 1], stat_type='hitting', data=hitting_data(hits=1, hr=1, rbi=2, runs=3)),
            # Both kinds of override-only logs must score.
            StatOverride(league=cls.league, player=cls.hitters[0], game=cls.games[2, 0, 3], stat_type='hitting', data=hitting_data(hits=1, triples=1, runs=1)),
            StatOverride(league=cls.league, player=cls.pitchers[1], game=cls.games[2, 1, 3], stat_type='pitching', data=pitching_data(outs=3, save_game=True)),
            # One extra run ties week three.
            StatOverride(league=cls.league, player=cls.hitters[0], game=cls.games[3, 0, 1], stat_type='hitting', data=hitting_data(hits=2, doubles=1, rbi=1, runs=1, bb=1, so=1)),
            # A correction on an excluded date is still excluded.
            StatOverride(league=cls.league, player=cls.hitters[0], game=cls.games[1, 0, 2], stat_type='hitting', data=hitting_data(ab=10, hits=10, hr=10)),
        ])
        other = League.objects.create(name='Other weights', commissioner=users[0], season=2026,
                                      scoring={**default_scoring(), 'hr': '999'})
        StatOverride.objects.create(league=other, player=cls.hitters[0], game=cls.games[1, 0, 1],
                                    stat_type='hitting', data=hitting_data(ab=10, hits=10, hr=10))
        # Later ownership disagrees with the snapshots, including coaches.
        acquired = timezone.make_aware(datetime.datetime(2026, 7, 1))
        RosterEntry.objects.create(league=cls.league, team=cls.teams[9], player=cls.hitters[0],
                                   slot_type='IF', acquired_at=acquired)
        CoachRosterEntry.objects.create(league=cls.league, team=cls.teams[9], coach=cls.coaches[0], acquired_at=acquired)

    def assert_season_oracle(self, rows):
        records = {row['team'].pk: row for row in rows}
        # Base weekly totals are 16.5 + team index, including the 2.75 coach win.
        expected = [
            (1, 10, 1, '207.25', '216.5', '.125'),
            (10, 1, 1, '216.5', '207.25', '.875'),
            (0, 12, 0, '222', '234', '0'),
            (12, 0, 0, '234', '222', '1'),
            (0, 12, 0, '246', '258', '0'),
            (12, 0, 0, '258', '246', '1'),
            (0, 12, 0, '270', '282', '0'),
            (12, 0, 0, '282', '270', '1'),
            (0, 11, 0, '294', '280.5', '0'),
            (11, 0, 0, '306', '269.5', '1'),
        ]
        for team, values in zip(self.teams, expected):
            with self.subTest(team=team.name):
                row = records[team.pk]
                self.assertEqual(tuple(row[key] for key in ('wins', 'losses', 'ties', 'points_for', 'points_against', 'pct')),
                                 (*values[:3], *(Decimal(value) for value in values[3:])))
        self.assertEqual([row['team'].pk for row in rows], [self.teams[i].pk for i in (9, 7, 5, 3, 1, 0, 8, 6, 4, 2)])

    def test_completed_season_matches_hand_computed_oracle(self):
        self.assert_season_oracle(standings(self.league))
        self.assertEqual(team_week_points(self.teams[0], self.weeks[0]), Decimal('20.75'))
        self.assertEqual(team_week_points(self.teams[0], self.weeks[1]), Decimal('20.5'))
        self.assertEqual(team_week_points(self.teams[1], self.weeks[1]), Decimal('24'))

    def test_completed_season_query_budget_is_independent_of_team_week_count(self):
        with CaptureQueriesContext(connection) as queries:
            rows = standings(self.league)
        self.assert_season_oracle(rows)
        self.assertEqual(len(queries), 9, f'10 teams / 12 frozen weeks used {len(queries)} queries')
        with patch('competition.scoring.timezone.localdate', return_value=datetime.date(2026, 2, 9)):
            with CaptureQueriesContext(connection) as one_week_queries:
                first_week = standings(self.league)
        self.assertEqual(len(one_week_queries), len(queries))
        first = {row['team'].pk: row for row in first_week}
        self.assertEqual(first[self.teams[0].pk]['points_for'], Decimal('20.75'))
        self.assertEqual(first[self.teams[0].pk]['wins'], 1)

    def test_future_week_preview_uses_live_roster_without_freezing(self):
        week = self.weeks[0]
        week.locked_at = None
        week.save(update_fields=['locked_at'])
        with patch('competition.scoring.timezone.localdate', return_value=datetime.date(2026, 2, 1)):
            self.assertEqual(team_week_points(self.teams[9], week), Decimal('12.25'))
            self.assertEqual(team_week_points(self.teams[0], week), Decimal('0'))
            self.assertTrue(all(row['points_for'] == 0 for row in standings(self.league)))
        week.refresh_from_db()
        self.assertIsNone(week.locked_at)

    def test_disabled_coaches_preserve_existing_historical_scores(self):
        LeaguePolicy.objects.create(league=self.league, features={**default_features(), 'coaches': False})
        # Feature availability currently controls transactions/UI, not score history.
        self.assert_season_oracle(standings(self.league))

    def test_frozen_empty_lineup_does_not_use_later_player_or_coach(self):
        week = self.weeks[0]
        Lineup.objects.filter(week=week, team=self.teams[9]).update(player=None)
        CoachLineup.objects.filter(week=week, team=self.teams[9]).update(coach=None)
        self.assertEqual(team_week_points(self.teams[9], week), Decimal('0'))
        rows = {row['team'].pk: row for row in standings(self.league)}
        self.assertEqual(rows[self.teams[9].pk]['points_for'], Decimal('280.5'))

    def test_unlocked_completed_week_reconstructs_ownership_at_start(self):
        week = self.weeks[0]
        week.locked_at = None
        week.save(update_fields=['locked_at'])
        acquired = timezone.make_aware(datetime.datetime(2026, 1, 1))
        released = timezone.make_aware(datetime.datetime(2026, 2, 4))
        RosterEntry.objects.create(league=self.league, team=self.teams[0], player=self.hitters[0],
                                   slot_type='IF', acquired_at=acquired, released_at=released)
        CoachRosterEntry.objects.create(league=self.league, team=self.teams[0], coach=self.coaches[0],
                                        acquired_at=acquired, released_at=released)
        rows = {row['team'].pk: row for row in standings(self.league)}
        week.refresh_from_db()
        self.assertIsNotNone(week.locked_at)
        self.assertEqual(Lineup.objects.get(week=week, team=self.teams[0], slot_type='IF', slot_number=1).player, self.hitters[0])
        # Hitter 9 + dual-role .5 + coach 2.75, without a pitcher at week start.
        self.assertEqual(rows[self.teams[0].pk]['points_for'], Decimal('198.75'))
        self.assertEqual(rows[self.teams[9].pk]['points_for'], Decimal('280.5'))


class ScoringSportBoundaryReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        owner = get_user_model().objects.create_user(username='sport-review')
        cls.league = League.objects.create(name='Baseball only', commissioner=owner, season=2026)
        cls.team = Team.objects.create(league=cls.league, owner=owner, name='Home')
        cls.softball = RealTeam.objects.create(name='Softball college', abbreviation='SB', sport='softball')
        cls.opponent = RealTeam.objects.create(name='Softball opponent', abbreviation='SO', sport='softball')
        cls.player = Player.objects.create(first_name='Softball', last_name='Player', position='IF', real_team=cls.softball, season=2026)
        cls.coach = Coach.objects.create(first_name='Softball', last_name='Coach', real_team=cls.softball)
        cls.game = RealGame.objects.create(date=datetime.date(2026, 3, 3), home_team=cls.softball, away_team=cls.opponent, winner=cls.softball)
        HittingGameLog.objects.create(player=cls.player, game=cls.game, hits=1)
        PitchingGameLog.objects.create(player=cls.player, game=cls.game, outs=1)

    def test_other_sport_player_and_coach_cannot_score(self):
        self.assertEqual(player_points(self.player, self.league), Decimal('0'))
        self.assertEqual(coach_points(self.coach, self.league), Decimal('0'))

    def test_matching_softball_league_scores_both_stat_types_and_coach(self):
        self.league.sport = 'softball'
        self.assertEqual(player_points(self.player, self.league), Decimal('2'))
        self.assertEqual(coach_points(self.coach, self.league), Decimal('5'))

    def test_other_sport_override_cannot_score(self):
        StatOverride.objects.create(league=self.league, player=self.player, game=self.game, stat_type='hitting', data=hitting_data(hits=1, hr=1))
        self.assertEqual(player_points(self.player, self.league), Decimal('0'))

    def test_wrong_season_and_out_of_season_games_do_not_score(self):
        self.league.sport = 'softball'
        self.league.season = 2025
        self.assertEqual(player_points(self.player, self.league), Decimal('0'))
        self.assertEqual(coach_points(self.coach, self.league), Decimal('0'))

    def test_week_crossing_new_year_scores_only_the_league_season(self):
        self.league.sport = 'softball'
        self.league.save(update_fields=['sport'])
        week = Week.objects.create(league=self.league, number=1, start_date=datetime.date(2025, 12, 29),
                                   end_date=datetime.date(2026, 1, 4), locked_at=timezone.now())
        Lineup.objects.create(team=self.team, week=week, player=self.player, slot_type='IF', slot_number=1)
        CoachLineup.objects.create(team=self.team, week=week, coach=self.coach)
        Matchup.objects.create(week=week, home=self.team)
        for date in (datetime.date(2025, 12, 30), datetime.date(2026, 1, 3)):
            game = RealGame.objects.create(date=date, home_team=self.softball, away_team=self.opponent, winner=self.softball)
            HittingGameLog.objects.create(player=self.player, game=game, hits=1)
            if date.year == 2025:
                StatOverride.objects.create(league=self.league, player=self.player, game=game,
                                            stat_type='hitting', data=hitting_data(ab=10, hits=10, hr=10))
        self.assertEqual(team_week_points(self.team, week), Decimal('6'))
        self.assertEqual(standings(self.league)[0]['points_for'], Decimal('6'))
        # The unrelated March game remains in season totals, but outside this week.
        self.assertEqual(player_points(self.player, self.league), Decimal('3'))

    def test_other_sport_frozen_lineup_cannot_score_in_standings(self):
        week = Week.objects.create(league=self.league, number=1, start_date=datetime.date(2026, 3, 2),
                                   end_date=datetime.date(2026, 3, 8), locked_at=timezone.now())
        Lineup.objects.create(team=self.team, week=week, player=self.player, slot_type='IF', slot_number=1)
        CoachLineup.objects.create(team=self.team, week=week, coach=self.coach)
        Matchup.objects.create(week=week, home=self.team)
        self.assertEqual(standings(self.league)[0]['points_for'], Decimal('0'))
