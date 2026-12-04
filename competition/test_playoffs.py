import datetime as dt
import io
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase
from django.urls import reverse

from league.models import HittingGameLog, Player, RealGame, RealTeam
from . import playoffs, scoring
from .models import League, LeaguePolicy, Matchup, RosterEntry, SiteAudit, Team, Week, default_scoring
from .operations_models import default_features
from .playoff_models import PlayoffConfig, PlayoffMatch, PlayoffTournament


class PlayoffServiceTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user('commissioner')
        self.league = League.objects.create(name='Postseason', commissioner=self.owner, season=2026, status='active')
        LeaguePolicy.objects.create(league=self.league, features={**default_features(), 'playoffs': True})
        self.teams = []
        self.players = []
        self.school = RealTeam.objects.create(name='School', abbreviation='SCH')
        self.opponent = RealTeam.objects.create(name='Opponent', abbreviation='OPP')
        for number in range(8):
            owner = self.owner if number == 0 else get_user_model().objects.create_user(f'owner{number}')
            team = Team.objects.create(league=self.league, owner=owner, name=f'Team {number + 1}')
            player = Player.objects.create(real_team=self.school, first_name=f'Player{number}', last_name='Hitter',
                                           season=2026, source_id=str(number), position='IF')
            RosterEntry.objects.create(league=self.league, team=team, player=player, slot_type='IF',
                                       acquired_at=dt.datetime(2026, 5, 1, tzinfo=dt.timezone.utc))
            self.teams.append(team); self.players.append(player)
        self.regular = Week.objects.create(league=self.league, number=1, start_date=dt.date(2026, 5, 4), end_date=dt.date(2026, 5, 10))
        for index in range(0, 8, 2):
            Matchup.objects.create(week=self.regular, home=self.teams[index], away=self.teams[index + 1])
        self.regular_logs = self.logs(self.regular, [8, 7, 6, 5, 4, 3, 2, 1])
        self.clock = patch('competition.playoffs.timezone.localdate', return_value=dt.date(2026, 5, 11))
        self.today = self.clock.start(); self.addCleanup(self.clock.stop)

    def logs(self, week, singles, extra=None):
        game = RealGame.objects.create(date=week.start_date, home_team=self.school, away_team=self.opponent)
        rows = []
        for index, amount in enumerate(singles):
            values = dict((extra or {}).get(index, {}))
            if values.get('hr'):
                values.setdefault('rbi', values['hr'])
            rows.append(HittingGameLog.objects.create(game=game, player=self.players[index], ab=100,
                hits=amount + values.get('hr', 0), **values))
        return rows

    def configure(self, size=6, **changes):
        return playoffs.configure_playoffs(self.league, actor=self.owner, size=size, regular_end=self.regular,
            start_date=dt.date(2026, 5, 18), tiebreakers=changes.get('tiebreakers', ['points_for']), reason='Set postseason rules.')

    def generate(self, size=6, **kwargs):
        self.configure(size)
        return playoffs.generate_bracket(self.league, actor=self.owner, reason='Freeze regular-season seeds.', **kwargs)

    def test_six_team_expected_seeds_and_byes(self):
        tournament = self.generate()
        expected = [self.teams[i].pk for i in (0, 2, 4, 6, 1, 3)]
        self.assertEqual([row['team_id'] for row in tournament.seeding], expected)
        first = list(tournament.rounds.get(number=1).matches.all())
        self.assertEqual([(m.home_id, m.away_id, m.winner_id, m.state) for m in first], [
            (self.teams[0].pk, None, self.teams[0].pk, 'bye'),
            (self.teams[6].pk, self.teams[1].pk, None, 'pending'),
            (self.teams[2].pk, None, self.teams[2].pk, 'bye'),
            (self.teams[4].pk, self.teams[3].pk, None, 'pending')])
        semifinal = list(tournament.rounds.get(number=2).matches.all())
        self.assertEqual([(m.home_id, m.away_id) for m in semifinal], [(self.teams[0].pk, None), (self.teams[2].pk, None)])
        self.assertEqual(Matchup.objects.count(), 4)
        self.assertEqual(tournament.rounds.count(), 3)

    def test_two_team_bracket(self):
        tournament = self.generate(2)
        match = tournament.rounds.get().matches.get()
        self.assertEqual((match.home_id, match.away_id), (self.teams[0].pk, self.teams[2].pk))

    def test_four_team_bracket(self):
        tournament = self.generate(4)
        self.assertEqual([(m.home_id, m.away_id) for m in tournament.rounds.get(number=1).matches.all()],
                         [(self.teams[0].pk, self.teams[6].pk), (self.teams[2].pk, self.teams[4].pk)])

    def test_eight_team_bracket(self):
        tournament = self.generate(8)
        self.assertEqual(tournament.rounds.get(number=1).matches.count(), 4)
        self.assertFalse(PlayoffMatch.objects.filter(state='bye').exists())

    def test_head_to_head_precedes_points_only_for_a_balanced_tied_group(self):
        Team.objects.filter(pk__in=[team.pk for team in self.teams[4:]]).delete()
        second = Week.objects.create(league=self.league, number=2, start_date=dt.date(2026, 5, 11), end_date=dt.date(2026, 5, 17))
        Matchup.objects.create(week=second, home=self.teams[0], away=self.teams[2])
        Matchup.objects.create(week=second, home=self.teams[1], away=self.teams[3])
        self.logs(second, [0, 3, 4, 0, 0, 0, 0, 0]); self.today.return_value = dt.date(2026, 5, 18)
        playoffs.configure_playoffs(self.league, actor=self.owner, size=4, regular_end=second,
            start_date=dt.date(2026, 5, 25), tiebreakers=['head_to_head', 'points_for'], reason='Head-to-head before points.')
        tournament = playoffs.generate_bracket(self.league, actor=self.owner, reason='Seed completed regular season.')
        self.assertEqual([r['team_id'] for r in tournament.seeding], [self.teams[i].pk for i in (2, 0, 1, 3)])

    def test_unbalanced_head_to_head_falls_through_to_next_configured_rule(self):
        self.configure(4, tiebreakers=['head_to_head', 'points_for'])
        tournament = playoffs.generate_bracket(self.league, actor=self.owner, reason='Apply the configured rules.')
        self.assertEqual([r['team_id'] for r in tournament.seeding], [self.teams[i].pk for i in (0, 2, 4, 6)])

    def test_live_scores_and_unfrozen_ties_never_advance(self):
        tournament = self.generate(2)
        match = tournament.rounds.get().matches.get()
        self.logs(match.round.week, [0] * 8)
        self.today.return_value = dt.date(2026, 5, 20)
        self.assertEqual(playoffs.process_playoffs(self.league, actor=self.owner, reason='Review current week.'), 0)
        match.refresh_from_db(); self.assertIsNone(match.frozen_at); self.assertIsNone(match.winner_id)
        with self.assertRaises(ValidationError):
            playoffs.resolve_playoff_tie(self.league, match, self.teams[0], actor=self.owner, reason='Too early.')

    def test_actual_points_frozen_tie_resolution_advancement_and_regular_history(self):
        before = [(r['team'].pk, r['wins'], r['losses'], r['points_for']) for r in scoring.standings(self.league)]
        tournament = self.generate()
        self.assertEqual(len(tournament.standings_snapshot), 8)
        first, second, final = list(tournament.rounds.select_related('week'))
        first_logs = self.logs(first.week, [0, 0, 0, 4, 3, 0, 2, 0], {1: {'hr': 2}, 4: {'rbi': 2}, 6: {'hr': 1}})
        self.today.return_value = dt.date(2026, 5, 25)
        playoffs.process_playoffs(self.league, actor=self.owner, reason='Finalize first-round results.')
        match = first.matches.get(position=2)
        self.assertEqual((match.home_points, match.away_points, match.winner_id), (Decimal('7'), Decimal('10'), self.teams[1].pk))
        self.assertEqual(first.matches.get(position=4).winner_id, self.teams[4].pk)
        self.logs(second.week, [5, 6, 7, 0, 2, 0, 0, 0], {4: {'hr': 1}})
        changed = default_scoring(); changed['hr'] = '400'; self.league.scoring = changed; self.league.save(update_fields=['scoring'])
        first_logs[1].hr = 9; first_logs[1].hits = 9; first_logs[1].rbi = 9; first_logs[1].save()
        self.today.return_value = dt.date(2026, 6, 1)
        playoffs.process_playoffs(self.league, actor=self.owner, reason='Finalize semifinal scores.')
        tied = second.matches.get(position=2)
        self.assertEqual((tied.state, tied.home_points, tied.away_points, tied.winner_id), ('tied', Decimal('7'), Decimal('7'), None))
        final_match = final.matches.get(); self.assertIsNone(final_match.away_id)
        match.refresh_from_db(); self.assertEqual(match.away_points, Decimal('10'))
        playoffs.resolve_playoff_tie(self.league, tied, self.teams[4], actor=self.owner, reason='Commissioner resolved equal posted points.')
        final_match.refresh_from_db(); self.assertEqual(final_match.away_id, self.teams[4].pk)
        self.logs(final.week, [0, 9, 0, 0, 3, 0, 0, 0])
        self.today.return_value = dt.date(2026, 6, 8)
        playoffs.process_playoffs(self.league, actor=self.owner, reason='Finalize the championship.')
        tournament.refresh_from_db(); self.assertEqual(tournament.champion_id, self.teams[1].pk)
        count = SiteAudit.objects.count()
        self.assertEqual(playoffs.process_playoffs(self.league, actor=self.owner, reason='Repeat completed processing.'), 0)
        self.assertEqual(SiteAudit.objects.count(), count)
        after = [(r['team'].pk, r['wins'], r['losses'], r['points_for']) for r in scoring.standings(self.league)]
        self.assertEqual(before, after)

    def test_seed_ties_require_explicit_current_league_order_and_reason(self):
        HittingGameLog.objects.all().update(hits=0)
        self.configure(4)
        with self.assertRaises(ValidationError):
            playoffs.generate_bracket(self.league, actor=self.owner, reason='No arbitrary tied seeding.')
        self.assertFalse(PlayoffTournament.objects.exists())
        picks = [self.teams[i].pk for i in (5, 3, 1, 0)]
        tournament = playoffs.generate_bracket(self.league, actor=self.owner, reason='Resolve the qualifying seed tie.', seed_order=picks)
        self.assertEqual([row['team_id'] for row in tournament.seeding], picks)
        self.assertEqual(SiteAudit.objects.filter(action='playoff_generated').get().reason, 'Resolve the qualifying seed tie.')

    def test_manual_seeding_cannot_override_a_resolved_rank(self):
        self.configure(4)
        with self.assertRaises(ValidationError):
            playoffs.generate_bracket(self.league, actor=self.owner, reason='Invalid reorder.',
                                      seed_order=[self.teams[i].pk for i in (2, 0, 4, 6)])

    def test_existing_bracket_and_results_cannot_be_regenerated(self):
        tournament = self.generate(2)
        count = Week.objects.count()
        repeated = playoffs.generate_bracket(self.league, actor=self.owner, reason='Repeat generation.')
        self.assertEqual(repeated.pk, tournament.pk); self.assertEqual(Week.objects.count(), count)
        with self.assertRaises(ValidationError):self.configure(8)

    def test_current_league_permissions_demo_and_feature_guards(self):
        with self.assertRaises(PermissionDenied):
            playoffs.configure_playoffs(self.league, actor=self.teams[1].owner, size=2, regular_end=self.regular,
                start_date=dt.date(2026, 5, 18), tiebreakers=[], reason='Not commissioner.')
        policy = self.league.policy; policy.is_demo = True; policy.save()
        with self.assertRaises(PermissionDenied):self.configure()
        policy.is_demo = False; policy.features['playoffs'] = False; policy.save()
        with self.assertRaises(ValidationError):self.configure()
        self.assertFalse(PlayoffConfig.objects.exists())

    def test_cross_league_week_and_tie_winner_rejected(self):
        other = League.objects.create(name='Other', commissioner=self.owner, season=2026)
        foreign_week = Week.objects.create(league=other, number=1, start_date=dt.date(2026, 5, 4), end_date=dt.date(2026, 5, 10))
        with self.assertRaises(ValidationError):
            playoffs.configure_playoffs(self.league, actor=self.owner, size=2, regular_end=foreign_week,
                start_date=dt.date(2026, 5, 18), tiebreakers=[], reason='Invalid foreign week.')
        tournament = self.generate(2); match = tournament.rounds.get().matches.get()
        foreign_team = Team.objects.create(league=other, owner=self.owner, name='Foreign')
        with self.assertRaises(ValidationError):
            playoffs.resolve_playoff_tie(self.league, match, foreign_team, actor=self.owner, reason='Invalid foreign winner.')
        match.home = foreign_team
        with self.assertRaises(ValidationError):match.full_clean()

    def test_invalid_configuration_and_live_regular_season_seeding_rejected(self):
        with self.assertRaises(ValidationError):self.configure(3)
        with self.assertRaises(ValidationError):self.configure(tiebreakers=['points_for', 'points_for'])
        self.configure(2); self.today.return_value = dt.date(2026, 5, 10)
        with self.assertRaises(ValidationError):
            playoffs.generate_bracket(self.league, actor=self.owner, reason='Regular season is still live.')

    def test_member_read_commissioner_write_and_csrf(self):
        url = reverse('competition:playoffs', args=[self.league.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.teams[1].owner)
        self.assertContains(self.client.get(url), 'Playoffs')
        self.assertEqual(self.client.post(url, {'action': 'generate'}).status_code, 403)
        outsider = get_user_model().objects.create_user('outsider')
        self.client.force_login(outsider); self.assertEqual(self.client.get(url).status_code, 404)
        protected = Client(enforce_csrf_checks=True); protected.force_login(self.owner)
        self.assertEqual(protected.post(url, {'action': 'generate'}).status_code, 403)

    def test_config_form_rejects_foreign_week_without_writes(self):
        foreign = League.objects.create(name='Foreign config', commissioner=self.owner, season=2026)
        week = Week.objects.create(league=foreign, number=1, start_date=dt.date(2026, 5, 4), end_date=dt.date(2026, 5, 10))
        self.client.force_login(self.owner)
        response = self.client.post(reverse('competition:playoffs', args=[self.league.pk]), {'action': 'configure',
            'config-size': '4', 'config-regular_end': week.pk, 'config-start_date': '2026-05-18',
            'config-tiebreaker_1': 'points_for', 'config-reason': 'Foreign week must fail.'})
        self.assertEqual(response.status_code, 200); self.assertFalse(PlayoffConfig.objects.exists())

    def test_completed_tie_http_resolution_and_cross_league_paths(self):
        tournament = self.generate(2); match = tournament.rounds.get().matches.get()
        self.logs(match.round.week, [0] * 8); self.today.return_value = dt.date(2026, 5, 25)
        playoffs.process_playoffs(self.league, actor=self.owner, reason='Freeze equal actual scores.')
        self.client.force_login(self.owner)
        page = self.client.get(reverse('competition:playoffs', args=[self.league.pk]))
        self.assertContains(page, 'decision required')
        other = League.objects.create(name='Other route', commissioner=self.owner, season=2026)
        LeaguePolicy.objects.create(league=other, features={**default_features(), 'playoffs': True})
        foreign = Team.objects.create(league=other, owner=self.owner, name='Foreign winner')
        url = reverse('competition:playoff_resolve', args=[self.league.pk, match.pk])
        self.client.post(url, {f'resolve-{match.pk}-winner': foreign.pk, f'resolve-{match.pk}-reason': 'Invalid foreign winner.'})
        match.refresh_from_db(); self.assertIsNone(match.winner_id)
        self.assertEqual(self.client.post(reverse('competition:playoff_resolve', args=[other.pk, match.pk]), {}).status_code, 404)
        response = self.client.post(url, {f'resolve-{match.pk}-winner': self.teams[0].pk,
            f'resolve-{match.pk}-reason': 'Reviewed the completed tied result.'}, follow=True)
        self.assertEqual(response.status_code, 200)
        match.refresh_from_db(); self.assertEqual(match.winner_id, self.teams[0].pk)

    def test_processing_command_is_idempotent_and_checks_current_commissioner(self):
        tournament = self.generate(2); week = tournament.rounds.get().week
        self.logs(week, [3, 0, 1, 0, 0, 0, 0, 0]); self.today.return_value = dt.date(2026, 5, 25)
        output = io.StringIO()
        args = ['--league', str(self.league.pk), '--actor', str(self.owner.pk), '--reason', 'Finalize verified points.']
        call_command('process_playoffs', *args, stdout=output)
        before = SiteAudit.objects.count()
        call_command('process_playoffs', *args, stdout=output)
        self.assertEqual(SiteAudit.objects.count(), before)
        self.assertIn('0 playoff changes', output.getvalue())
        tournament.refresh_from_db(); self.assertEqual(tournament.champion_id, self.teams[0].pk)
        with self.assertRaises(CommandError):
            call_command('process_playoffs', '--league', str(self.league.pk), '--actor', str(self.teams[1].owner_id),
                         '--reason', 'Not the commissioner.', stdout=io.StringIO())

    def test_stale_commissioner_identity_cannot_configure_playoffs(self):
        League.objects.filter(pk=self.league.pk).update(commissioner=self.teams[1].owner)
        with self.assertRaises(PermissionDenied):self.configure()

    def test_reset_hook_clears_protected_postseason_weeks_and_retains_audit_snapshot(self):
        tournament = self.generate()
        other = League.objects.create(name='Retained league', commissioner=self.owner, season=2026)
        foreign = Week.objects.create(league=other, number=1, start_date=dt.date(2026, 5, 4), end_date=dt.date(2026, 5, 10))
        snapshot = playoffs.clear_playoffs_for_reset(self.league)
        self.assertEqual(snapshot['tournaments'][0]['id'], tournament.pk)
        self.assertEqual(len(snapshot['matches']), 7)
        self.assertEqual(list(self.league.weeks.values_list('pk', flat=True)), [self.regular.pk])
        self.assertTrue(Week.objects.filter(pk=foreign.pk).exists())
        self.assertFalse(PlayoffConfig.objects.filter(league=self.league).exists())
        self.league.weeks.all().delete()

    def test_explicit_sample_bracket_is_idempotent_and_publicly_read_only(self):
        from .playoff_demo import seed_sample_playoffs
        from .models import Lineup
        with self.assertRaises(ValidationError):seed_sample_playoffs(self.league)
        call_command('seed_demo', stdout=io.StringIO())
        demo = League.objects.get(sport='baseball', policy__is_demo=True)
        policy = demo.policy; policy.features['playoffs'] = True; policy.save()
        tournament = seed_sample_playoffs(demo)
        self.assertEqual(seed_sample_playoffs(demo).pk, tournament.pk)
        self.assertEqual(tournament.rounds.count(), 2)
        before = (PlayoffMatch.objects.count(), Week.objects.count(), Lineup.objects.count())
        url = reverse('competition:playoffs', args=[demo.pk])
        self.assertContains(self.client.get(url), 'Seeds')
        self.assertEqual(self.client.post(url, {'action': 'process'}).status_code, 403)
        self.assertEqual(before, (PlayoffMatch.objects.count(), Week.objects.count(), Lineup.objects.count()))

    def test_sample_bracket_rejects_a_real_catalog_coach(self):
        from league.models import Coach
        from .models import CoachRosterEntry
        from .playoff_demo import seed_sample_playoffs
        call_command('seed_demo', stdout=io.StringIO())
        demo = League.objects.get(sport='baseball', policy__is_demo=True)
        before = list(PlayoffTournament.objects.filter(league=demo).values())
        CoachRosterEntry.objects.filter(league=demo).delete()
        coach = Coach.objects.create(real_team=self.school, first_name='Real', last_name='Coach')
        CoachRosterEntry.objects.create(league=demo, team=demo.teams.first(), coach=coach)
        with self.assertRaises(ValidationError):seed_sample_playoffs(demo)
        self.assertEqual(list(PlayoffTournament.objects.filter(league=demo).values()), before)
