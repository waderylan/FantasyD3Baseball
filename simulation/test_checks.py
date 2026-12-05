"""Expected numbers and corruption probes independent of application scoring."""
import datetime as dt
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from competition.models import (CoachLineup, League, Lineup, Matchup, RosterEntry,
    StatOverride, Team, Week, default_scoring)
from league.models import (Coach, Conference, ConferenceMembership, HittingGameLog,
    PitchingGameLog, Player, RealGame, RealTeam)
from simulation.checks import _league_records, check_run
from simulation.models import Run


class IndependentCheckTests(TestCase):
    def setUp(self):
        self.date = dt.date(2026, 2, 9)
        self.owner = get_user_model().objects.create_user(username='one')
        self.friend = get_user_model().objects.create_user(username='two')
        self.conference = Conference.objects.create(name='Official', slug='official')
        self.school = RealTeam.objects.create(name='School', abbreviation='SCH', conference=self.conference)
        self.opponent = RealTeam.objects.create(name='Opponent', abbreviation='OPP')
        ConferenceMembership.objects.create(team=self.school, conference=self.conference, season=2026, sport='baseball')
        self.player = Player.objects.create(first_name='Two', last_name='Way', real_team=self.school, season=2026, position='P')
        self.bench = Player.objects.create(first_name='Bench', last_name='Only', real_team=self.school, season=2026, position='IF')
        weights = default_scoring()
        weights.update(single='1.25', coach_win='2.75')
        self.league = League.objects.create(name='Private', commissioner=self.owner, season=2026, scoring=weights)
        self.league.conferences.add(self.conference)
        self.home = Team.objects.create(league=self.league, owner=self.owner, name='Home')
        self.away = Team.objects.create(league=self.league, owner=self.friend, name='Away')
        self.week = Week.objects.create(league=self.league, number=1, start_date=dt.date(2026, 2, 2),
            end_date=dt.date(2026, 2, 8), locked_at=dt.datetime(2026, 2, 2, tzinfo=dt.timezone.utc),
            excluded_dates=['2026-02-04'])
        Matchup.objects.create(week=self.week, home=self.home, away=self.away)
        Lineup.objects.create(week=self.week, team=self.home, player=self.player, slot_type='P', slot_number=1)
        Lineup.objects.create(week=self.week, team=self.home, player=self.bench, slot_type='BN', slot_number=1)
        coach = Coach.objects.create(real_team=self.school, kind='program')
        CoachLineup.objects.create(week=self.week, team=self.home, coach=coach)
        self.game = RealGame.objects.create(date=dt.date(2026, 2, 3), home_team=self.school, away_team=self.opponent,
            winner=self.school, source_url='https://official.example/box/1')
        HittingGameLog.objects.create(player=self.player, game=self.game, ab=5, hits=4, doubles=1, triples=1,
            hr=1, runs=2, rbi=3, bb=1, so=2, sb=1, cs=1, hbp=1)
        PitchingGameLog.objects.create(player=self.player, game=self.game, outs=7, hits=3, er=2, bb=1, so=4, win=True)
        HittingGameLog.objects.create(player=self.bench, game=self.game, ab=1, hits=1, hr=1)
        excluded = RealGame.objects.create(date=dt.date(2026, 2, 4), home_team=self.school, away_team=self.opponent, winner=self.school)
        HittingGameLog.objects.create(player=self.player, game=excluded, ab=1, hits=1, hr=1)
        self.run = Run.objects.create(name='check', season=2026, start_date=dt.date(2026, 1, 1), end_date=self.date,
            current_at=dt.datetime(2026, 2, 9, 23, 59, tzinfo=dt.timezone.utc),
            config={'conferences': ['official'], 'sports': ['baseball']},
            manager_summary={'actors': [{'id': self.owner.pk}, {'id': self.friend.pk}], 'leagues': [{'id': self.league.pk}]})

    def test_two_way_decimal_outs_coach_exclusion_and_bench_expected_math(self):
        # Hitting 17.25 + pitching 16.0 + coaching 2.75 = 36.00.
        expected = _league_records(self.league, self.date)
        home = next(row for row in expected if row['team_id'] == self.home.pk)
        self.assertEqual(home['points_for'], Decimal('36.00'))
        self.assertEqual((home['wins'], home['losses'], home['pct']), (1, 0, Decimal(1)))
        result = check_run(self.run, self.date)
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['counts']['hitting_lines'], 3)

    def test_ties_byes_and_production_error_detected(self):
        Lineup.objects.filter(player=self.player).delete()
        CoachLineup.objects.all().delete()
        rows = _league_records(self.league, self.date)
        self.assertTrue(all(row['ties'] == 1 and row['pct'] == Decimal('.5') for row in rows))
        Matchup.objects.filter(week=self.week).update(away=None)
        self.assertTrue(all(row['ties'] == 0 and row['points_against'] == 0 for row in _league_records(self.league, self.date)))
        with patch('competition.scoring.standings', return_value=[]):
            result = check_run(self.run, self.date)
        self.assertIn('standings_raw_log_mismatch', {item['code'] for item in result['failures']})

    def test_frozen_snapshot_change_future_rows_override_and_scope_fail(self):
        original = check_run(self.run, self.date)
        self.run.check_summary = original
        Lineup.objects.filter(player=self.player).update(slot_type='BN', slot_number=2)
        RealGame.objects.create(date=self.date + dt.timedelta(days=1), home_team=self.school, away_team=self.opponent)
        StatOverride.objects.create(league=self.league, player=self.player, game=self.game, stat_type='hitting', data={})
        result = check_run(self.run, self.date)
        codes = {item['code'] for item in result['failures']}
        self.assertTrue({'historical_snapshot_changed', 'future_game_rows', 'manufactured_stat_override'} <= codes)

    def test_source_partial_is_visible_without_invariant_failure(self):
        self.run.source_summary = {'partial': True, 'errors': [{'url': 'https://official.example/unavailable'}]}
        result = check_run(self.run, self.date)
        self.assertTrue(result['ok'], result)
        self.assertEqual(len(result['source_gaps']), 1)

    def test_source_application_errors_and_failed_status_block(self):
        for source in ({'status': 'failed', 'errors': []},
                       {'status': 'partial', 'errors': [{'kind': 'application', 'error': 'Unexpected exception'}]},
                       {'status': 'partial', 'errors': [{'kind': 'invariant', 'error': 'Future source row'}]}):
            with self.subTest(source=source):
                self.run.source_summary = source
                result = check_run(self.run, self.date)
                self.assertFalse(result['ok'])
                self.assertIn('source_application_or_invariant_failure', {item['code'] for item in result['failures']})

    def test_missing_due_lock_does_not_write_and_foreign_roster_fails(self):
        self.week.locked_at = None
        self.week.save(update_fields=['locked_at'])
        other = League.objects.create(name='Other', commissioner=self.owner, season=2026)
        foreign = Team.objects.create(league=other, owner=self.owner, name='Other')
        RosterEntry.objects.create(league=self.league, team=foreign, player=self.player, slot_type='P')
        result = check_run(self.run, self.date)
        self.assertTrue({'due_week_not_locked', 'roster_league_boundary'} <= {item['code'] for item in result['failures']})
        self.week.refresh_from_db()
        self.assertIsNone(self.week.locked_at)
