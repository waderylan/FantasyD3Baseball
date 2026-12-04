import datetime
import copy
import concurrent.futures
import sqlite3
import tempfile
import threading
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from league.models import Coach, Conference, ConferenceMembership, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam
from .models import (CoachLineup, CoachRosterEntry, Draft, Invitation, League, Lineup,
                     Matchup, RosterEntry, StatOverride, Team, Week, default_scoring)
from .scoring import coach_points, player_point_totals, player_points, standings, team_week_points
from .services import (add_coach, add_player, cancel_dispute, create_invitation, create_league,
                       drop_coach, drop_player, freeze_week, generate_schedule, join_league,
                       make_pick, move_player, pause_draft, propose_trade, respond_trade,
                       resume_draft, review_dispute, start_draft, submit_dispute,
                       eligible_coaches, eligible_players, update_conferences, update_excluded_dates, update_scoring, update_team_name)


class CompetitionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='commissioner', password='test-password')
        cls.friend = users.objects.create_user(username='friend', password='test-password')
        cls.outsider = users.objects.create_user(username='outsider', password='test-password')
        cls.conference = Conference.objects.create(name='Liberty', slug='liberty')
        cls.other_conference = Conference.objects.create(name='Other', slug='other')
        cls.real = RealTeam.objects.create(name='College', abbreviation='COL', conference=cls.conference)
        cls.opponent = RealTeam.objects.create(name='Visitor', abbreviation='VIS', conference=cls.other_conference)
        ConferenceMembership.objects.create(team=cls.real, conference=cls.conference, season=2026, sport='baseball')
        ConferenceMembership.objects.create(team=cls.opponent, conference=cls.other_conference, season=2026, sport='baseball')
        cls.players = [Player.objects.create(first_name=f'First{i}', last_name=f'Last{i}', position='IF' if i < 10 else 'P', season=2026, real_team=cls.real) for i in range(20)]
        cls.league = create_league(actor=cls.owner, name='Friends', season=2026, conference_ids=[cls.conference.pk], team_name='Home')
        cls.home = cls.league.teams.get(owner=cls.owner)
        cls.away = Team.objects.create(league=cls.league, owner=cls.friend, name='Away')

    def active(self):
        self.league.status = 'active'
        self.league.save(update_fields=['status'])

    def entry(self, team=None, player=None, slot_type='IF', slot_number=1, date=None):
        return RosterEntry.objects.create(league=self.league, team=team or self.home, player=player or self.players[0], slot_type=slot_type, slot_number=slot_number,
                                          acquired_at=date or timezone.make_aware(datetime.datetime(2026, 1, 1)))

    def week(self, number=1, start=datetime.date(2026, 3, 2)):
        return Week.objects.create(league=self.league, number=number, start_date=start, end_date=start + datetime.timedelta(days=6))

    def game(self, date=datetime.date(2026, 3, 3), number=1, winner=None):
        return RealGame.objects.create(date=date, home_team=self.real, away_team=self.opponent, game_number=number, winner=winner)

    def test_commissioner_has_a_playable_team(self):
        self.assertEqual(self.home.owner, self.owner)
        self.assertEqual(self.league.conferences.get(), self.conference)

    def test_league_roster_limits_and_scoring_values_validated(self):
        for size in (0, 19):
            with self.assertRaises(ValidationError):
                create_league(actor=self.owner, name='Bad', season=2026, conference_ids=[self.conference.pk], team_name='Bad', roster_size=size)
        for value in ('NaN', 'Infinity', '0.001', '1001', {}, None):
            scoring = default_scoring()
            scoring['single'] = value
            with self.assertRaises(ValidationError):
                update_scoring(self.league, scoring, actor=self.owner)

    def test_invitations_require_commissioner(self):
        with self.assertRaises(PermissionDenied):
            create_invitation(self.league, actor=self.friend)

    def test_invitation_expires_and_use_limit_enforced(self):
        invitation = create_invitation(self.league, actor=self.owner)
        join_league(invitation.token, actor=self.outsider, team_name='New')
        invitation.refresh_from_db()
        self.assertEqual(invitation.uses, 1)
        extra = get_user_model().objects.create_user(username='extra')
        with self.assertRaises(ValidationError):
            join_league(invitation.token, actor=extra, team_name='Extra')
        invitation = create_invitation(self.league, actor=self.owner)
        invitation.expires_at = timezone.now() - datetime.timedelta(seconds=1)
        invitation.save()
        with self.assertRaises(ValidationError):
            join_league(invitation.token, actor=extra, team_name='Extra')

    def test_duplicate_membership_does_not_consume_invitation(self):
        invitation = create_invitation(self.league, actor=self.owner)
        with self.assertRaises(ValidationError):
            join_league(invitation.token, actor=self.friend, team_name='Again')
        invitation.refresh_from_db()
        self.assertEqual(invitation.uses, 0)

    def test_late_join_and_conference_changes_rejected(self):
        invitation = create_invitation(self.league, actor=self.owner)
        start_draft(self.league, actor=self.owner, rounds=2)
        with self.assertRaises(ValidationError):
            join_league(invitation.token, actor=self.outsider, team_name='Late')
        with self.assertRaises(ValidationError):
            update_conferences(self.league, [self.other_conference.pk], actor=self.owner)

    def test_joining_after_schedule_cannot_create_an_unscheduled_team(self):
        invitation = create_invitation(self.league, actor=self.owner)
        generate_schedule(self.league, datetime.date(2026, 3, 2), 2, actor=self.owner)
        with self.assertRaises(ValidationError):
            join_league(invitation.token, actor=self.outsider, team_name='Unscheduled')
        with self.assertRaises(ValidationError):
            create_invitation(self.league, actor=self.owner)

    def test_same_player_available_in_two_leagues(self):
        other = create_league(actor=self.friend, name='Second', season=2026, conference_ids=[self.conference.pk], team_name='Second team')
        add_player(self.home, self.players[0], actor=self.owner)
        add_player(other.teams.get(), self.players[0], actor=self.friend)
        self.assertEqual(RosterEntry.objects.filter(player=self.players[0], released_at__isnull=True).count(), 2)

    def test_duplicate_ownership_has_database_constraint(self):
        self.entry()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.entry(team=self.away)

    def test_foreign_member_cannot_modify_roster_or_scoring(self):
        with self.assertRaises(PermissionDenied):
            add_player(self.home, self.players[0], actor=self.outsider)
        with self.assertRaises(PermissionDenied):
            add_player(self.home, self.players[0], actor=self.friend)
        with self.assertRaises(PermissionDenied):
            update_scoring(self.league, default_scoring(), actor=self.friend)

    def test_wrong_conference_and_season_rejected(self):
        outside = Player.objects.create(first_name='Wrong', last_name='Pool', position='IF', season=2026, real_team=self.opponent)
        previous = Player.objects.create(first_name='Last', last_name='Year', position='IF', season=2025, real_team=self.real)
        for player in (outside, previous):
            with self.assertRaises(ValidationError):
                add_player(self.home, player, actor=self.owner)

    def test_annual_membership_overrides_current_conference(self):
        ConferenceMembership.objects.filter(team=self.real, season=2026).update(conference=self.other_conference)
        self.assertFalse(eligible_players(self.league).filter(real_team=self.real).exists())
        self.real.conference = self.other_conference
        self.real.save()
        ConferenceMembership.objects.filter(team=self.real).update(conference=self.conference)
        self.assertTrue(eligible_players(self.league).filter(real_team=self.real).exists())

    def test_sport_separates_programs_and_draft_pools(self):
        softball_program = RealTeam.objects.create(name='College', abbreviation='COL', conference=self.conference, sport='softball')
        ConferenceMembership.objects.create(team=softball_program, conference=self.conference, season=2026, sport='softball')
        softball_player = Player.objects.create(first_name='Softball', last_name='Player', position='IF', real_team=softball_program, season=2026)
        softball_coach = Coach.objects.create(first_name='Softball', last_name='Coach', real_team=softball_program)
        softball_league = create_league(actor=self.owner, name='Softball Friends', season=2026, conference_ids=[self.conference.pk], team_name='Softball Team', sport='softball')
        self.assertFalse(eligible_players(self.league).filter(pk=softball_player.pk).exists())
        self.assertFalse(eligible_coaches(self.league).filter(pk=softball_coach.pk).exists())
        self.assertFalse(eligible_players(softball_league).filter(pk=self.players[0].pk).exists())
        with self.assertRaises(ValidationError):
            add_player(self.home, softball_player, actor=self.owner)
        add_player(softball_league.teams.get(), softball_player, actor=self.owner)

    def test_team_rename_authorizes_and_rejects_duplicate_names(self):
        with self.assertRaises(PermissionDenied):
            update_team_name(self.home, 'Forged', actor=self.friend)
        with self.assertRaises(ValidationError):
            update_team_name(self.home, self.away.name, actor=self.owner)
        update_team_name(self.home, 'Renamed', actor=self.owner)
        self.home.refresh_from_db()
        self.assertEqual(self.home.name, 'Renamed')

    def test_invalid_slot_change_preserves_complete_roster(self):
        entry = self.entry()
        self.entry(player=self.players[1], slot_number=2)
        for kind, number in [('P', 1), ('IF', 0), ('garbage', 1)]:
            with self.assertRaises(ValidationError):
                move_player(self.home, self.players[0], kind, number, actor=self.owner)
        entry.refresh_from_db()
        self.assertIsNone(entry.released_at)
        self.assertEqual(self.home.roster.filter(released_at__isnull=True).count(), 2)

    def test_swap_occupied_compatible_slots_preserves_history(self):
        first = self.entry()
        second = self.entry(player=self.players[1], slot_type='BN', slot_number=1)
        move_player(self.home, self.players[0], 'BN', 1, actor=self.owner)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertIsNotNone(first.released_at)
        self.assertEqual(first.released_at, second.released_at)
        self.assertEqual(self.home.roster.get(slot_type='BN', slot_number=1, released_at__isnull=True).player, self.players[0])
        self.assertEqual(self.home.roster.get(slot_type='IF', slot_number=1, released_at__isnull=True).player, self.players[1])

    def test_invalid_swap_preserves_both_players(self):
        first = self.entry()
        second = self.entry(player=self.players[10], slot_type='BN', slot_number=1)
        with self.assertRaises(ValidationError):
            move_player(self.home, self.players[0], 'BN', 1, actor=self.owner)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertIsNone(first.released_at)
        self.assertIsNone(second.released_at)

    def test_move_preserves_slot_history(self):
        old = self.entry()
        new = move_player(self.home, self.players[0], 'BN', 1, actor=self.owner)
        old.refresh_from_db()
        self.assertIsNotNone(old.released_at)
        self.assertEqual(new.slot_type, 'BN')
        self.assertEqual(new.acquired_at, old.released_at)

    def test_roster_capacity_enforced(self):
        self.league.roster_size = 1
        self.league.save()
        add_player(self.home, self.players[0], actor=self.owner)
        with self.assertRaises(ValidationError):
            add_player(self.home, self.players[1], actor=self.owner)

    def test_snake_order_and_automatic_completion(self):
        draft = start_draft(self.league, actor=self.owner, rounds=2)
        owners = [self.owner, self.friend, self.friend, self.owner]
        expected_teams = [self.home.pk, self.away.pk, self.away.pk, self.home.pk]
        for index, owner in enumerate(owners):
            draft.refresh_from_db()
            self.assertEqual(draft.on_clock_team_id, expected_teams[index])
            make_pick(self.league, self.players[index], actor=owner, expected_pick=index + 1)
        draft.refresh_from_db()
        self.league.refresh_from_db()
        self.assertEqual(draft.status, 'complete')
        self.assertEqual(self.league.status, 'active')
        self.assertIsNone(draft.on_clock_team_id)
        self.assertEqual(list(draft.picks.values_list('round_number', flat=True)), [1, 1, 2, 2])

    def test_snake_stale_double_submit_cannot_take_next_pick(self):
        draft = start_draft(self.league, actor=self.owner, rounds=2)
        make_pick(self.league, self.players[0], actor=self.owner, expected_pick=1)
        make_pick(self.league, self.players[1], actor=self.friend, expected_pick=2)
        with self.assertRaises(ValidationError):
            make_pick(self.league, self.players[2], actor=self.friend, expected_pick=2)
        draft.refresh_from_db()
        self.assertEqual(draft.current_pick, 3)
        self.assertEqual(draft.picks.count(), 2)

    def test_draft_owner_authorization_and_commissioner_proxy(self):
        draft = start_draft(self.league, actor=self.owner, rounds=2)
        with self.assertRaises(PermissionDenied):
            make_pick(self.league, self.players[0], actor=self.friend)
        with self.assertRaises(PermissionDenied):
            make_pick(self.league, self.players[0], actor=self.outsider)
        make_pick(self.league, self.players[0], actor=self.owner)
        make_pick(self.league, self.players[1], actor=self.owner)
        draft.refresh_from_db()
        self.assertEqual(draft.picks.get(number=2).team, self.away)

    def test_failed_duplicate_pick_and_paused_draft_are_atomic(self):
        draft = start_draft(self.league, actor=self.owner, rounds=2)
        make_pick(self.league, self.players[0], actor=self.owner)
        with self.assertRaises(ValidationError):
            make_pick(self.league, self.players[0], actor=self.friend)
        pause_draft(self.league, actor=self.owner)
        with self.assertRaises(ValidationError):
            make_pick(self.league, self.players[1], actor=self.friend)
        with self.assertRaises(PermissionDenied):
            resume_draft(self.league, actor=self.friend)
        resume_draft(self.league, actor=self.owner)
        make_pick(self.league, self.players[1], actor=self.friend)
        draft.refresh_from_db()
        self.assertEqual(draft.current_pick, 3)

    def test_custom_order_requires_exact_team_set(self):
        with self.assertRaises(ValidationError):
            start_draft(self.league, actor=self.owner, rounds=2, order=[self.home.pk, self.home.pk])
        draft = start_draft(self.league, actor=self.owner, rounds=2, order=[self.away.pk, self.home.pk])
        self.assertEqual(draft.on_clock_team_id, self.away.pk)

    def test_draft_rejects_manual_add_and_drop(self):
        start_draft(self.league, actor=self.owner, rounds=2)
        with self.assertRaises(ValidationError):
            add_player(self.home, self.players[0], actor=self.owner)
        make_pick(self.league, self.players[0], actor=self.owner)
        with self.assertRaises(ValidationError):
            drop_player(self.home, self.players[0], actor=self.owner)

    def balanced_pool(self):
        Player.objects.all().delete()
        pool = []
        for position, count in (('C', 2), ('IF', 12), ('OF', 8), ('P', 14)):
            pool.extend(Player.objects.create(first_name=f'{position}{index}', last_name='Pool', position=position, season=2026, real_team=self.real) for index in range(count))
        return pool

    def test_draft_rejects_pool_with_enough_players_but_wrong_positions(self):
        Player.objects.all().delete()
        Player.objects.bulk_create([Player(first_name=f'IF{i}', last_name='Pool', position='IF', season=2026, real_team=self.real) for i in range(36)])
        with self.assertRaisesMessage(ValidationError, 'each position'):
            start_draft(self.league, actor=self.owner, rounds=18)
        self.assertFalse(Draft.objects.exists())

    def test_draft_pick_cannot_consume_another_teams_last_required_position(self):
        pool = self.balanced_pool()
        draft = start_draft(self.league, actor=self.owner, rounds=18)
        make_pick(self.league, pool[0], actor=self.owner, expected_pick=1)
        make_pick(self.league, pool[2], actor=self.friend, expected_pick=2)
        make_pick(self.league, pool[3], actor=self.friend, expected_pick=3)
        with self.assertRaisesMessage(ValidationError, 'too few eligible'):
            make_pick(self.league, pool[1], actor=self.owner, expected_pick=4)
        draft.refresh_from_db()
        self.assertEqual(draft.current_pick, 4)
        self.assertEqual(draft.picks.count(), 3)
        self.assertFalse(RosterEntry.objects.filter(player=pool[1], released_at__isnull=True).exists())

    def test_dual_role_player_scores_both_stat_types(self):
        game = self.game()
        HittingGameLog.objects.create(player=self.players[10], game=game, ab=3, hits=1, hr=1)
        PitchingGameLog.objects.create(player=self.players[10], game=game, outs=6, so=2)
        self.assertEqual(player_points(self.players[10], self.league), Decimal('14'))

    def test_points_use_league_weights_and_all_season_games(self):
        game = self.game(date=datetime.date(2026, 2, 1))
        HittingGameLog.objects.create(player=self.players[0], game=game, ab=3, hits=1)
        self.week()
        self.assertEqual(player_points(self.players[0], self.league), Decimal('1'))
        scoring = default_scoring()
        scoring['single'] = '8'
        update_scoring(self.league, scoring, actor=self.owner)
        self.league.refresh_from_db()
        self.assertEqual(player_points(self.players[0], self.league), Decimal('8'))
        other = create_league(actor=self.owner, name='Different', season=2026, conference_ids=[self.conference.pk], team_name='Other')
        self.assertEqual(player_points(self.players[0], other), Decimal('1'))

    def test_player_page_scoring_has_constant_query_count(self):
        game = self.game()
        HittingGameLog.objects.bulk_create([HittingGameLog(player=player, game=game, ab=3, hits=1) for player in self.players])
        with self.assertNumQueries(3):
            totals = player_point_totals(self.players, self.league)
        self.assertEqual(totals, {player.pk: Decimal('1') for player in self.players})

    def test_empty_snapshot_does_not_fall_back_to_later_roster(self):
        week = self.week()
        HittingGameLog.objects.create(player=self.players[0], game=self.game(), ab=2, hits=1)
        freeze_week(week)
        self.assertEqual(Lineup.objects.filter(team=self.home, week=week).count(), 18)
        add_player(self.home, self.players[0], actor=self.owner)
        self.assertEqual(team_week_points(self.home, week), 0)

    def test_drop_and_reacquire_cannot_rewrite_past_week(self):
        self.entry()
        week = self.week()
        HittingGameLog.objects.create(player=self.players[0], game=self.game(), ab=2, hits=1)
        drop_player(self.home, self.players[0], actor=self.owner)
        add_player(self.away, self.players[0], actor=self.friend)
        self.assertEqual(team_week_points(self.home, week), 1)
        self.assertEqual(team_week_points(self.away, week), 0)

    def test_started_week_reconstructed_from_interval_history(self):
        entry = self.entry()
        week = self.week()
        game = self.game()
        HittingGameLog.objects.create(player=self.players[0], game=game, ab=2, hits=1)
        entry.released_at = timezone.make_aware(datetime.datetime(2026, 3, 4))
        entry.save()
        self.entry(team=self.away, date=timezone.make_aware(datetime.datetime(2026, 3, 5)))
        self.assertEqual(team_week_points(self.home, week), 1)
        self.assertEqual(team_week_points(self.away, week), 0)

    def test_bench_and_excluded_days_score_zero(self):
        self.entry(slot_type='BN')
        week = self.week()
        game = self.game()
        HittingGameLog.objects.create(player=self.players[0], game=game, ab=2, hits=1)
        self.assertEqual(team_week_points(self.home, week), 0)
        update_excluded_dates(week, [game.date], actor=self.owner)
        self.assertEqual(player_points(self.players[0], self.league, week.start_date, week.end_date, week.excluded_dates), 0)
        with self.assertRaises(ValidationError):
            update_excluded_dates(week, ['2026-01-01'], actor=self.owner)

    def test_coach_history_and_excluded_days_preserved(self):
        coach = Coach.objects.create(first_name='Head', last_name='Coach', real_team=self.real)
        CoachRosterEntry.objects.create(league=self.league, team=self.home, coach=coach, acquired_at=timezone.make_aware(datetime.datetime(2026, 1, 1)))
        week = self.week()
        game = self.game(winner=self.real)
        drop_coach(self.home, coach, actor=self.owner)
        add_coach(self.away, coach, actor=self.friend)
        self.assertEqual(team_week_points(self.home, week), 5)
        self.assertEqual(team_week_points(self.away, week), 0)
        update_excluded_dates(week, [game.date], actor=self.owner)
        self.assertEqual(team_week_points(self.home, week), 0)

    def test_schedule_odd_teams_get_one_game_or_bye_and_no_duplicates(self):
        Team.objects.create(league=self.league, owner=self.outsider, name='Third')
        generate_schedule(self.league, datetime.date(2026, 3, 2), 3, actor=self.owner)
        pairs = []
        for week in self.league.weeks.all():
            ids = []
            for matchup in week.matchups.all():
                ids.append(matchup.home_id)
                if matchup.away_id:
                    ids.append(matchup.away_id)
                    pairs.append(frozenset((matchup.home_id, matchup.away_id)))
            self.assertEqual(len(ids), 3)
            self.assertEqual(len(set(ids)), 3)
        self.assertEqual(len(set(pairs)), 3)
        with self.assertRaises(ValidationError):
            generate_schedule(self.league, datetime.date(2026, 3, 2), 3, actor=self.owner)

    def test_standings_ties_are_half_a_win_and_byes_not_played(self):
        week = self.week()
        Matchup.objects.create(week=week, home=self.home, away=self.away)
        next_week = self.week(number=2, start=datetime.date(2026, 3, 9))
        Matchup.objects.create(week=next_week, home=self.home)
        records = standings(self.league)
        self.assertEqual(records[0]['ties'], 1)
        self.assertEqual(records[0]['pct'], Decimal('0.5'))

    def test_cross_league_week_rejected(self):
        other = create_league(actor=self.owner, name='Other', season=2026, conference_ids=[self.conference.pk], team_name='Other')
        with self.assertRaises(ValidationError):
            team_week_points(other.teams.get(), self.week())

    def test_trade_full_rosters_preserves_history(self):
        self.active()
        self.league.roster_size = 1
        self.league.save()
        self.entry()
        self.entry(team=self.away, player=self.players[1])
        week = self.week()
        trade = propose_trade(self.home, self.away, [self.players[0].pk], [self.players[1].pk], actor=self.owner)
        respond_trade(trade, 'accept', actor=self.friend)
        self.assertEqual(self.home.roster.get(released_at__isnull=True).player, self.players[1])
        self.assertEqual(self.away.roster.get(released_at__isnull=True).player, self.players[0])
        self.assertEqual(Lineup.objects.get(team=self.home, week=week, slot_type='IF', slot_number=1).player, self.players[0])

    def test_stale_trade_rejected_without_partial_movement(self):
        self.active()
        self.entry()
        self.entry(team=self.away, player=self.players[1])
        trade = propose_trade(self.home, self.away, [self.players[0].pk], [self.players[1].pk], actor=self.owner)
        drop_player(self.home, self.players[0], actor=self.owner)
        with self.assertRaises(ValidationError):
            respond_trade(trade, 'accept', actor=self.friend)
        self.assertEqual(self.away.roster.get(released_at__isnull=True).player, self.players[1])
        trade.refresh_from_db()
        self.assertEqual(trade.status, 'pending')

    def test_cross_league_trade_and_forged_response_rejected(self):
        self.active()
        self.entry()
        self.entry(team=self.away, player=self.players[1])
        other = create_league(actor=self.outsider, name='Other', season=2026, conference_ids=[self.conference.pk], team_name='Other')
        with self.assertRaises(ValidationError):
            propose_trade(self.home, other.teams.get(), [self.players[0].pk], [self.players[1].pk], actor=self.owner)
        trade = propose_trade(self.home, self.away, [self.players[0].pk], [self.players[1].pk], actor=self.owner)
        with self.assertRaises(PermissionDenied):
            respond_trade(trade, 'accept', actor=self.owner)

    def test_dispute_approval_is_local_to_one_league(self):
        game = self.game()
        log = HittingGameLog.objects.create(player=self.players[0], game=game, ab=2, hits=1)
        data = {field: getattr(log, field) for field in ('ab', 'runs', 'hits', 'doubles', 'triples', 'hr', 'rbi', 'bb', 'so', 'sb', 'cs', 'hbp')}
        data['hits'] = 2
        dispute = submit_dispute(self.home, self.players[0], game, 'hitting', data, actor=self.owner)
        review_dispute(dispute, True, actor=self.owner)
        self.assertEqual(player_points(self.players[0], self.league), 2)
        log.refresh_from_db()
        self.assertEqual(log.hits, 1)
        other = create_league(actor=self.owner, name='Other', season=2026, conference_ids=[self.conference.pk], team_name='Other')
        self.assertEqual(player_points(self.players[0], other), 1)

    def test_missing_log_override_can_supply_stats_without_global_write(self):
        game = self.game()
        data = {key: 0 for key in ('ab', 'runs', 'hits', 'doubles', 'triples', 'hr', 'rbi', 'bb', 'so', 'sb', 'cs', 'hbp')}
        data.update(ab=2, hits=1)
        dispute = submit_dispute(self.home, self.players[0], game, 'hitting', data, actor=self.owner)
        review_dispute(dispute, True, actor=self.owner)
        self.assertFalse(HittingGameLog.objects.exists())
        self.assertEqual(player_points(self.players[0], self.league), 1)

    def test_dispute_scope_validation_and_authorization(self):
        game = self.game()
        data = {key: 0 for key in ('ab', 'runs', 'hits', 'doubles', 'triples', 'hr', 'rbi', 'bb', 'so', 'sb', 'cs', 'hbp')}
        with self.assertRaises(PermissionDenied):
            submit_dispute(self.home, self.players[0], game, 'hitting', data, actor=self.friend)
        invalid = {**data, 'hits': 5}
        with self.assertRaises(ValidationError):
            submit_dispute(self.home, self.players[0], game, 'hitting', invalid, actor=self.owner)
        dispute = submit_dispute(self.away, self.players[0], game, 'hitting', data, actor=self.friend)
        with self.assertRaises(PermissionDenied):
            review_dispute(dispute, True, actor=self.friend)
        with self.assertRaises(PermissionDenied):
            cancel_dispute(dispute, actor=self.owner)
        cancel_dispute(dispute, actor=self.friend)
        dispute.refresh_from_db()
        self.assertEqual(dispute.status, 'cancelled')


class SQLiteConcurrencyTests(TransactionTestCase):
    """Use independent file-backed SQLite connections, matching deployment locks.

    Shared-cache in-memory SQLite returns SQLITE_LOCKED rather than waiting for
    writers, so a private database snapshot is necessary for meaningful races.
    """

    def setUp(self):
        if connection.vendor != 'sqlite':
            self.skipTest('This test exercises SQLite writer serialization.')
        self.owner = get_user_model().objects.create_user(username='owner')
        self.friend = get_user_model().objects.create_user(username='friend')
        self.third = get_user_model().objects.create_user(username='third')
        conference = Conference.objects.create(name='Conference', slug='conference')
        real = RealTeam.objects.create(name='College', abbreviation='COL', conference=conference)
        ConferenceMembership.objects.create(team=real, conference=conference, season=2026, sport='baseball')
        self.players = [Player.objects.create(first_name=f'Player{i}', last_name='Test', position='IF', season=2026, real_team=real) for i in range(4)]
        self.league = create_league(actor=self.owner, name='Concurrent', season=2026, conference_ids=[conference.pk], team_name='Home')
        self.home = self.league.teams.get()
        self.away = Team.objects.create(league=self.league, owner=self.friend, name='Away')

    def race(self, operations, assertion):
        with tempfile.TemporaryDirectory(prefix='fantasy-concurrency-') as directory:
            database = directory + '/concurrency.sqlite3'
            connection.ensure_connection()
            target = sqlite3.connect(database)
            connection.connection.backup(target)
            target.close()
            config = copy.deepcopy(connection.settings_dict)
            config['NAME'] = database
            config['OPTIONS'] = {'timeout': 10, 'transaction_mode': 'IMMEDIATE'}
            barrier = threading.Barrier(len(operations))
            wrapper_class = type(connections['default'])

            def worker(operation):
                wrapper = wrapper_class(config, alias='default')
                connections['default'] = wrapper
                try:
                    barrier.wait(timeout=10)
                    try:
                        operation()
                        return 'ok'
                    except ValidationError:
                        return 'invalid'
                finally:
                    wrapper.close()

            with concurrent.futures.ThreadPoolExecutor(max_workers=len(operations)) as executor:
                results = list(executor.map(worker, operations))
            self.assertCountEqual(results, ['ok', 'invalid'])
            # Verify committed state through a third independent connection.
            verifier = sqlite3.connect(database)
            try:
                assertion(verifier)
            finally:
                verifier.close()

    def test_two_managers_cannot_acquire_the_same_player(self):
        self.race([
            lambda: add_player(self.home, self.players[0], actor=self.owner),
            lambda: add_player(self.away, self.players[0], actor=self.friend),
        ], lambda db: self.assertEqual(db.execute('SELECT COUNT(*) FROM competition_rosterentry WHERE released_at IS NULL').fetchone()[0], 1))

    def test_two_submissions_cannot_consume_the_same_draft_turn(self):
        start_draft(self.league, actor=self.owner, rounds=2)
        self.race([
            lambda: make_pick(self.league, self.players[0], actor=self.owner, expected_pick=1),
            lambda: make_pick(self.league, self.players[1], actor=self.owner, expected_pick=1),
        ], lambda db: self.assertEqual(db.execute('SELECT current_pick FROM competition_draft').fetchone()[0], 2))

    def test_two_users_cannot_consume_the_last_invitation_use(self):
        self.away.delete()
        invitation = create_invitation(self.league, actor=self.owner, max_uses=1)
        self.race([
            lambda: join_league(invitation.token, actor=self.friend, team_name='Friend'),
            lambda: join_league(invitation.token, actor=self.third, team_name='Third'),
        ], lambda db: self.assertEqual(db.execute('SELECT uses FROM competition_invitation').fetchone()[0], 1))
