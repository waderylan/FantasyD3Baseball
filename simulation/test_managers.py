"""Synthetic fixtures test real HTTP manager actions; live runs use real sources."""
import datetime as dt
import json
from unittest.mock import patch

from django.test import TestCase, override_settings

from fantasy_baseball import clock
from league.models import Coach, Conference, ConferenceMembership, Player, RealTeam
from competition.models import Draft, DraftPick, League, RosterEntry, SLOT_LIMITS
from simulation import managers
from simulation.models import ActionEvent, Run


@override_settings(ALLOWED_HOSTS=['127.0.0.1'], SIMULATION_MODE=False)
class ManagerHTTPTests(TestCase):
    def setUp(self):
        managers._CLIENTS.clear()
        self.guard = patch('simulation.events.require_simulation_instance')
        self.guard.start()
        self.addCleanup(self.guard.stop)
        conference = Conference.objects.create(name='Verified', slug='verified')
        for sport in ('baseball', 'softball'):
            for number in range(3):
                school = RealTeam.objects.create(name=f'{sport} School {number}', abbreviation=f'{sport[:2]}{number}',
                    sport=sport, conference=conference)
                ConferenceMembership.objects.create(team=school, conference=conference, season=2026, sport=sport)
                Coach.objects.create(real_team=school, kind='program')
                for index in range(12):
                    Player.objects.create(real_team=school, season=2026, first_name='Test', last_name=f'{number}-{index}',
                        position=('C', 'IF', 'OF', 'P')[index % 4])
        self.run = Run.objects.create(name='http-proof', season=2026, start_date=dt.date(2026, 1, 1),
            end_date=dt.date(2026, 6, 1), current_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
            config={'conferences': ['verified'], 'sports': ['baseball', 'softball'], 'seed': 42,
                    'teams_per_league': 2, 'roster_size': 4, 'regular_weeks': 3})

    def bootstrap(self):
        with clock.bind(self.run.current_at):
            self.run.manager_summary = managers.bootstrap_managers(self.run)
        self.run.save(update_fields=['manager_summary'])

    def test_bootstrap_real_csrf_forms_both_sports_private_public_and_retry(self):
        self.bootstrap()
        self.assertEqual(League.objects.count(), 4)
        self.assertEqual(len(self.run.manager_summary['actors']), 3)
        self.assertEqual({league.visibility for league in League.objects.all()}, {'private', 'public'})
        self.assertTrue(all(league.teams.count() == 2 and league.roster_size == 4 for league in League.objects.all()))
        count = ActionEvent.objects.count()
        self.bootstrap()
        self.assertEqual(ActionEvent.objects.count(), count)
        serialized = json.dumps(list(ActionEvent.objects.values('payload', 'result')))
        for secret in ('password', 'csrfmiddlewaretoken', 'sessionid', 'invitation_token'):
            self.assertNotIn(secret, serialized.lower())
        self.assertEqual({client.defaults['REMOTE_ADDR'] for client in managers._CLIENTS.values()},
                         {'127.0.0.2', '127.0.0.3'})

    def test_draft_before_retry_makes_one_pick_then_after_completes_and_checks_denials(self):
        self.bootstrap()
        with clock.bind(self.run.current_at):
            first = managers.before_day(self.run, self.run.start_date)
            count = DraftPick.objects.count()
            self.assertEqual(count, 4)
            managers.before_day(self.run, self.run.start_date)
            self.assertEqual(DraftPick.objects.count(), count)
        from django.core.management import call_command
        from io import StringIO
        self.run.current_at += dt.timedelta(seconds=16)
        with clock.bind(self.run.current_at):
            output = StringIO()
            call_command('run_league_jobs', iterations=1, interval=1, stdout=output)
            self.assertIn('4 timer picks', output.getvalue())
            self.assertEqual(DraftPick.objects.count(), 8)
            # A resumed morning phase must not pick again after timer advancement.
            managers.before_day(self.run, self.run.start_date)
            self.assertEqual(DraftPick.objects.count(), 8)
            managers.after_day(self.run, self.run.start_date)
            events = ActionEvent.objects.count()
            managers.after_day(self.run, self.run.start_date)
        self.assertEqual(ActionEvent.objects.count(), events)
        self.assertEqual(Draft.objects.filter(status='complete').count(), 4)
        self.assertEqual(RosterEntry.objects.filter(released_at__isnull=True).count(), 32)
        self.assertEqual(ActionEvent.objects.filter(kind='expected_denials', result__expected_denial=True).count(), 4)
        from competition.playoff_models import PlayoffConfig
        self.assertEqual(PlayoffConfig.objects.filter(size=2).count(), 4)
        for event in ActionEvent.objects.filter(kind='draft_pick'):
            if event.result.get('team_id') and event.payload['pick'] % 3:
                self.assertEqual(event.actor_id, RosterEntry.objects.get(team_id=event.result['team_id'],
                    player_id=event.result['player_id'], released_at__isnull=True).team.owner_id)

    def test_daily_waiver_trade_move_and_announcement_paths(self):
        self.bootstrap()
        with clock.bind(self.run.current_at):
            managers.before_day(self.run, self.run.start_date)
            managers.after_day(self.run, self.run.start_date)
        for offset in range(1, 7):
            date = self.run.start_date + dt.timedelta(days=offset)
            self.run.current_at = dt.datetime.combine(date, dt.time(8), tzinfo=dt.timezone.utc)
            with clock.bind(self.run.current_at):
                managers.before_day(self.run, date)
            self.run.current_at = dt.datetime.combine(date, dt.time(23, 59), tzinfo=dt.timezone.utc)
            with clock.bind(self.run.current_at):
                from competition.waivers import process_due_round
                from competition.waiver_models import WaiverRound
                for pending in WaiverRound.objects.filter(processed_at__isnull=True):
                    process_due_round(pending.pk)
                managers.after_day(self.run, date)
        kinds = set(ActionEvent.objects.values_list('kind', flat=True))
        self.assertTrue({'waiver_claim', 'trade', 'roster_move', 'trade_block', 'announcement',
                         'free_agent_pickup', 'commissioner_roster_lock'} <= kinds)

    def test_full_roster_claim_uses_compatible_drop_despite_newest_other_position(self):
        self.run.config.update(roster_size=18, sports=['baseball'])
        self.run.save(update_fields=['config'])
        self.bootstrap()
        league = League.objects.order_by('pk').first()
        league.status = 'active'
        league.save(update_fields=['status'])
        school = RealTeam.objects.filter(sport='baseball').first()
        # Fixture only: two complete 18-slot rosters, with a newest catcher.
        pools = {position: [Player.objects.create(real_team=school, season=2026, position=position,
            first_name='Full', last_name=f'{position}{i}') for i in range(25)] for position in ('C', 'IF', 'OF', 'P')}
        for team in league.teams.order_by('pk'):
            for slot, limit in SLOT_LIMITS.items():
                for number in range(1, limit + 1):
                    position = 'IF' if slot == 'DH' else 'C' if slot == 'BN' else slot
                    RosterEntry.objects.create(league=league, team=team, player=pools[position].pop(),
                                              slot_type=slot, slot_number=number)
        date = self.run.start_date + dt.timedelta(days=1)
        with clock.bind(dt.datetime.combine(date, dt.time(8), tzinfo=dt.timezone.utc)):
            managers._active_day(self.run, league, managers._users(self.run), date, 'before')
        from competition.waiver_models import WaiverClaim
        claims = list(WaiverClaim.objects.select_related('player', 'drop_player'))
        self.assertEqual(len(claims), 2)
        self.assertTrue(all(claim.player.position == claim.drop_player.position for claim in claims))
        self.assertEqual(claims[0].player_id, claims[1].player_id)

    def test_late_season_claim_respects_exhausted_faab_budget(self):
        self.bootstrap()
        with clock.bind(self.run.current_at):
            managers.before_day(self.run, self.run.start_date)
            managers.after_day(self.run, self.run.start_date)
        from django.core.management import call_command
        from django.utils import timezone
        from io import StringIO
        from competition.waiver_models import WaiverAccount, WaiverClaim
        first = self.run.start_date + dt.timedelta(days=1)
        with clock.bind(timezone.make_aware(dt.datetime.combine(first, dt.time(9)))):
            managers.before_day(self.run, first)
        with clock.bind(timezone.make_aware(dt.datetime.combine(first, dt.time(23, 59)))):
            call_command('run_league_jobs', iterations=1, interval=1, stdout=StringIO())
        # Test fixture models the balances after a season of successful bids.
        # The live manager must read balances and never reset or modify them.
        WaiverAccount.objects.update(remaining=0)
        later = first + dt.timedelta(days=7)
        with clock.bind(timezone.make_aware(dt.datetime.combine(later, dt.time(9)))):
            managers.before_day(self.run, later)
        newest = WaiverClaim.objects.filter(round__created_at__date=later)
        self.assertEqual(newest.count(), 8)
        self.assertEqual(set(newest.values_list('bid', flat=True)), {0})
        self.assertEqual(set(WaiverAccount.objects.values_list('remaining', flat=True)), {0})

    def test_postseason_creates_before_evening_lock_and_does_not_resolve_tied_scores(self):
        self.bootstrap()
        with clock.bind(self.run.current_at):
            managers.before_day(self.run, self.run.start_date)
            managers.after_day(self.run, self.run.start_date)
        from competition.playoff_models import PlayoffConfig, PlayoffMatch, PlayoffTournament
        from league.models import HittingGameLog, RealGame
        config = PlayoffConfig.objects.order_by('pk').first()
        league = config.league
        team = league.teams.order_by('pk').first()
        player = team.roster.filter(released_at__isnull=True).exclude(slot_type='BN').first().player
        other_school = RealTeam.objects.filter(sport=league.sport).exclude(pk=player.real_team_id).first()
        # Test-only raw source fixture breaks the regular-season seeding tie.
        game = RealGame.objects.create(date=config.regular_end.start_date, home_team=player.real_team,
                                       away_team=other_school)
        HittingGameLog.objects.create(player=player, game=game, ab=1, hits=1, hr=1)
        date = config.regular_end.end_date + dt.timedelta(days=1)
        from django.utils import timezone
        self.run.current_at = timezone.make_aware(dt.datetime.combine(date, dt.time(0)))
        with clock.bind(self.run.current_at):
            managers._active_day(self.run, league, managers._users(self.run), date, 'before')
        tournament = PlayoffTournament.objects.get(league=league)
        self.assertFalse(tournament.rounds.first().week.locked_at)
        from competition.services import freeze_week
        due = tournament.rounds.first().week
        self.run.current_at = dt.datetime.combine(due.end_date + dt.timedelta(days=1), dt.time(23), tzinfo=dt.timezone.utc)
        with clock.bind(self.run.current_at):
            freeze_week(due)
            managers._active_day(self.run, league, managers._users(self.run), self.run.current_at.date(), 'after')
        match = PlayoffMatch.objects.get(round__tournament=tournament)
        self.assertEqual(match.state, 'tied')
        self.assertIsNone(match.winner_id)
        tournament.refresh_from_db()
        self.assertIsNone(tournament.champion_id)

