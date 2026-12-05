"""Credited team totals, immutable browsing, league boundaries and season clocks."""
import datetime as dt
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from fantasy_baseball import clock
from league.models import Coach, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam
from .models import (CoachLineup, CoachRosterEntry, League, Lineup,
                     Matchup, RosterEntry, StatOverride, Team, Week)
from .playoff_models import PlayoffRound, PlayoffTournament
from .team_statistics import league_summary
from . import test_scoring_review as scoring_review
from .test_scoring_review import hitting_data


def instant(month, day, hour=12):
    return timezone.make_aware(dt.datetime(2026, month, day, hour))


class TeamStatisticsTests(TestCase):
    def setUp(self):
        users = [get_user_model().objects.create_user(username=name) for name in ['manager-a', 'manager-b', 'manager-empty', 'private-owner']]
        self.league = League.objects.create(name='Home league', commissioner=users[0], season=2026)
        self.a, self.b, self.empty = [Team.objects.create(league=self.league, name=name, owner=user)
            for name, user in zip(['Alpha', 'Beta', 'Zero team'], users)]
        self.private = League.objects.create(name='PRIVATE LEAGUE', commissioner=users[3], season=2026)
        self.private_team = Team.objects.create(league=self.private, owner=users[3], name='PRIVATE TEAM')
        self.school = RealTeam.objects.create(name='School', abbreviation='SCHOOL', sport='baseball')
        self.opponent = RealTeam.objects.create(name='Opponent', abbreviation='OPP', sport='baseball')
        self.player = Player.objects.create(first_name='Dual', last_name='Athlete', real_team=self.school, season=2026, position='IF')
        self.bench = Player.objects.create(first_name='Bench', last_name='Athlete', real_team=self.school, season=2026, position='IF')
        self.coach = Coach.objects.create(kind='program', real_team=self.school)
        self.week = Week.objects.create(league=self.league, number=1, start_date=dt.date(2026, 3, 2), end_date=dt.date(2026, 3, 8),
            excluded_dates=['2026-03-04'], locked_at=instant(3, 2))
        Matchup.objects.create(week=self.week, home=self.a, away=self.b)
        Lineup.objects.create(week=self.week, team=self.a, player=self.player, slot_type='IF', slot_number=1)
        Lineup.objects.create(week=self.week, team=self.a, player=self.bench, slot_type='BN', slot_number=1)
        CoachLineup.objects.create(week=self.week, team=self.a, coach=self.coach)
        self.game = RealGame.objects.create(date=dt.date(2026, 3, 3), home_team=self.school, away_team=self.opponent, winner=self.school)
        HittingGameLog.objects.create(player=self.player, game=self.game, ab=4, hits=2, doubles=1, runs=1, rbi=2)
        PitchingGameLog.objects.create(player=self.player, game=self.game, outs=5, so=2, er=1, hits=1, bb=1)
        HittingGameLog.objects.create(player=self.bench, game=self.game, ab=10, hits=10, hr=10)

    def summary(self, date=instant(3, 9)):
        with clock.bind(date):
            result = league_summary(self.league)
        return result, {row['team'].pk: row for row in result['rows']}

    def test_raw_totals_and_points_credit_both_roles_coach_and_empty_teams(self):
        result, rows = self.summary()
        a = rows[self.a.pk]
        # Batting 1 + 2 + run + two RBI = 6; pitching 5 + 4 - 1 - .5 - .5 = 7.
        self.assertEqual((a['hitting_points'], a['pitching_points'], a['coach_points'], a['points']),
                         (Decimal('6'), Decimal('7'), Decimal('5'), Decimal('18')))
        self.assertEqual((a['hitting']['ab'], a['hitting']['hits'], a['pitching']['outs']), (4, 2, 5))
        self.assertEqual(a['pitching']['innings'], '1.2')
        self.assertEqual(a['hitting']['average'], Decimal('.5'))
        self.assertEqual(a['pitching']['era'], Decimal('5.4'))
        self.assertEqual(a['coach_wins'], 1)
        self.assertEqual((a['wins'], a['points_for']), (1, Decimal('18')))
        self.assertEqual(result['credited_games'], 1)
        self.assertEqual(rows[self.empty.pk]['points'], Decimal('0'))
        self.assertEqual(rows[self.empty.pk]['pitching']['innings'], '0.0')
        self.assertNotIn(self.private_team.pk, rows)

    def test_active_week_cutoff_excluded_dates_and_other_league_overrides(self):
        for day in [4, 6]:
            game = RealGame.objects.create(date=dt.date(2026, 3, day), home_team=self.school, away_team=self.opponent, winner=self.school)
            HittingGameLog.objects.create(player=self.player, game=game, ab=10, hits=10, hr=10)
        StatOverride.objects.create(league=self.private, player=self.player, game=self.game, stat_type='hitting', data=hitting_data(ab=10, hits=10, hr=10))
        result, rows = self.summary(instant(3, 5))
        self.assertEqual(rows[self.a.pk]['points'], Decimal('18'))
        self.assertEqual(rows[self.a.pk]['points_for'], Decimal('0'))
        self.assertEqual(rows[self.a.pk]['wins'], 0)
        self.assertEqual(result['credited_games'], 1)

    def test_override_replaces_raw_stats_and_override_only_games_count_once(self):
        StatOverride.objects.create(league=self.league, player=self.player, game=self.game, stat_type='hitting', data=hitting_data(ab=4, hits=1, hr=1))
        other = RealGame.objects.create(date=self.game.date, game_number=2, home_team=self.school, away_team=self.opponent)
        StatOverride.objects.create(league=self.league, player=self.player, game=other, stat_type='hitting', data=hitting_data(ab=3, hits=1, triples=1))
        result, rows = self.summary()
        a = rows[self.a.pk]
        self.assertEqual((a['hitting']['ab'], a['hitting']['hits'], a['hitting']['hr'], a['hitting']['triples']), (7, 2, 1, 1))
        self.assertEqual(a['hitting_points'], Decimal('7'))
        self.assertEqual(result['credited_games'], 2)

    def test_unlocked_history_uses_start_boundary_never_current_roster_and_writes_nothing(self):
        self.week.locked_at = None
        self.week.save(update_fields=['locked_at'])
        RosterEntry.objects.create(league=self.league, team=self.b, player=self.player, slot_type='IF',
            acquired_at=instant(3, 1), released_at=instant(3, 4))
        RosterEntry.objects.create(league=self.league, team=self.a, player=self.player, slot_type='IF', acquired_at=instant(3, 5))
        CoachRosterEntry.objects.create(league=self.league, team=self.b, coach=self.coach, acquired_at=instant(3, 1), released_at=instant(3, 4))
        before = list(Lineup.objects.values())
        _, rows = self.summary()
        self.assertEqual(rows[self.a.pk]['points'], Decimal('0'))
        self.assertEqual(rows[self.b.pk]['points'], Decimal('18'))
        self.assertEqual(list(Lineup.objects.values()), before)
        self.week.refresh_from_db()
        self.assertIsNone(self.week.locked_at)

    def test_frozen_empty_snapshot_cannot_fall_back_to_live_ownership(self):
        Lineup.objects.filter(week=self.week).delete()
        CoachLineup.objects.filter(week=self.week).delete()
        RosterEntry.objects.create(league=self.league, team=self.a, player=self.player, slot_type='IF', acquired_at=instant(3, 1))
        _, rows = self.summary()
        self.assertEqual(rows[self.a.pk]['points'], Decimal('0'))

    def test_wrong_sport_and_player_season_never_contribute(self):
        softball = RealTeam.objects.create(name='Softball school', abbreviation='SOFT', sport='softball')
        wrong_sport = Player.objects.create(first_name='Softball', last_name='Athlete', real_team=softball, season=2026, position='IF')
        wrong_year = Player.objects.create(first_name='Future', last_name='Athlete', real_team=self.school, season=2027, position='IF')
        for number, player in enumerate([wrong_sport, wrong_year], start=1):
            Lineup.objects.create(week=self.week, team=self.b, player=player, slot_type='IF', slot_number=number)
            HittingGameLog.objects.create(player=player, game=self.game, ab=10, hits=10, hr=10)
        _, rows = self.summary()
        self.assertEqual(rows[self.b.pk]['points'], Decimal('0'))
        self.assertEqual(rows[self.b.pk]['hitting']['ab'], 0)

    def test_completed_december_week_counts_next_year_without_importing_next_year_games(self):
        end = Week.objects.create(league=self.league, number=2, start_date=dt.date(2026, 12, 25), end_date=dt.date(2026, 12, 31), locked_at=instant(12, 25))
        Lineup.objects.create(week=end, team=self.a, player=self.player, slot_type='IF', slot_number=1)
        Matchup.objects.create(week=end, home=self.a)
        game = RealGame.objects.create(date=dt.date(2026, 12, 31), home_team=self.school, away_team=self.opponent)
        HittingGameLog.objects.create(player=self.player, game=game, ab=1, hits=1)
        future = RealGame.objects.create(date=dt.date(2027, 1, 1), home_team=self.school, away_team=self.opponent)
        HittingGameLog.objects.create(player=self.player, game=future, ab=10, hits=10, hr=10)
        with clock.bind(timezone.make_aware(dt.datetime(2027, 1, 1, 12))):
            result = league_summary(self.league)
        row = next(row for row in result['rows'] if row['team'].pk == self.a.pk)
        self.assertEqual(result['completed_weeks'], 2)
        self.assertEqual((row['points_for'], row['points'], row['wins']), (Decimal('19'), Decimal('19'), 1))
        self.assertEqual(result['as_of'], dt.date(2026, 12, 31))

    def test_playoff_weeks_do_not_change_regular_season_totals(self):
        post = Week.objects.create(league=self.league, number=2, start_date=dt.date(2026, 3, 9), end_date=dt.date(2026, 3, 15), locked_at=instant(3, 9))
        tournament = PlayoffTournament.objects.create(league=self.league, season=2026, size=2)
        PlayoffRound.objects.create(tournament=tournament, number=1, week=post)
        Lineup.objects.create(week=post, team=self.a, player=self.player, slot_type='IF', slot_number=1)
        game = RealGame.objects.create(date=dt.date(2026, 3, 10), home_team=self.school, away_team=self.opponent)
        HittingGameLog.objects.create(player=self.player, game=game, ab=10, hits=10, hr=10)
        result, rows = self.summary(instant(3, 16))
        self.assertEqual(rows[self.a.pk]['points'], Decimal('18'))
        self.assertEqual(result['started_weeks'], 1)

    def test_league_pages_show_all_teams_without_writes_or_private_league_disclosure(self):
        self.week.locked_at = None
        self.week.save(update_fields=['locked_at'])
        RosterEntry.objects.create(league=self.league, team=self.a, player=self.player, slot_type='IF', acquired_at=instant(3, 1))
        self.client.force_login(self.a.owner)
        before = list(Lineup.objects.values())
        for name in ['overview', 'standings']:
            with self.subTest(name=name), clock.bind(instant(3, 9)), CaptureQueriesContext(connection) as queries:
                response = self.client.get(reverse(f'competition:{name}', kwargs={'league_id': self.league.pk}))
            self.assertContains(response, 'Regular-season team totals')
            self.assertContains(response, self.empty.name)
            self.assertNotContains(response, self.private_team.name)
            self.assertNotContains(response, self.private.name)
            self.assertFalse(any(query['sql'].lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for query in queries))
        self.assertEqual(list(Lineup.objects.values()), before)
        self.week.refresh_from_db()
        self.assertIsNone(self.week.locked_at)
        self.client.force_login(self.private_team.owner)
        self.assertEqual(self.client.get(reverse('competition:standings', kwargs={'league_id': self.league.pk})).status_code, 404)


class TeamStatisticsSeasonOracleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Reuse independently hand-scored ten-team/twelve-week source evidence.
        scoring_review.StandingsScoringReviewTests.setUpTestData.__func__(cls)

    def test_full_season_matches_independent_standings_and_raw_stat_oracles_with_bounded_reads(self):
        with clock.bind(instant(7, 1)), CaptureQueriesContext(connection) as queries:
            summary = league_summary(self.league)
        scoring_review.StandingsScoringReviewTests.assert_season_oracle(self, summary['rows'])
        row = next(row for row in summary['rows'] if row['team'].pk == self.teams[0].pk)
        self.assertEqual((row['hitting']['ab'], row['hitting']['hits'], row['hitting']['doubles'], row['hitting']['triples'], row['hitting']['hr']), (52, 24, 11, 1, 1))
        self.assertEqual((row['hitting_points'], row['pitching_points'], row['coach_points']), (Decimal('66.25'), Decimal('108'), Decimal('33')))
        self.assertEqual((row['pitching']['outs'], row['pitching']['so'], row['coach_wins']), (60, 24, 12))
        self.assertEqual(len(queries), 9)
        with clock.bind(instant(2, 9)), CaptureQueriesContext(connection) as early_queries:
            early = league_summary(self.league)
        self.assertEqual(len(early_queries), 9)
        self.assertTrue(all(row['points'] >= row['points_for'] for row in early['rows']))

    def test_many_weeks_with_unfrozen_history_stay_bounded_and_do_not_fall_back_to_current_owners(self):
        self.weeks[0].locked_at = None
        self.weeks[0].save(update_fields=['locked_at'])
        RosterEntry.objects.create(league=self.league, team=self.teams[0], player=self.hitters[0], slot_type='IF',
            acquired_at=instant(1, 1), released_at=instant(2, 4))
        CoachRosterEntry.objects.create(league=self.league, team=self.teams[0], coach=self.coaches[0],
            acquired_at=instant(1, 1), released_at=instant(2, 4))
        with clock.bind(instant(7, 1)), CaptureQueriesContext(connection) as queries:
            result = league_summary(self.league)
        rows = {row['team'].pk: row for row in result['rows']}
        self.assertEqual(rows[self.teams[0].pk]['points_for'], Decimal('198.75'))
        self.assertEqual(rows[self.teams[9].pk]['points_for'], Decimal('280.5'))
        self.assertEqual(len(queries), 11)
        self.assertFalse(any(query['sql'].lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for query in queries))
