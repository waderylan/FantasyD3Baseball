"""Public demo isolation, immutable browsing, and deterministic sample data."""
import io

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase
from django.urls import reverse

from league.models import HittingGameLog, Player
from . import scoring, services
from .demo import SESSION_LEAGUE, SESSION_TEAM
from .models import League, LeaguePolicy, Lineup, RosterEntry, Team


class PublicDemoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=io.StringIO())
        cls.baseball = League.objects.get(sport='baseball', policy__is_demo=True)
        cls.softball = League.objects.get(sport='softball', policy__is_demo=True)
        cls.team = cls.baseball.teams.order_by('pk').first()
        cls.other_team = cls.baseball.teams.exclude(pk=cls.team.pk).first()
        cls.visitor = get_user_model().objects.create_user(username='PRIVATE-VISITOR-IDENTITY', password='example')
        cls.private = League.objects.create(name='PRIVATE-LEAGUE-SECRET', commissioner=cls.visitor, season=2026)
        cls.private_team = Team.objects.create(league=cls.private, owner=cls.visitor, name='PRIVATE-TEAM-SECRET')

    def url(self, page, **kwargs):
        return reverse(f'competition:{page}', kwargs={'league_id': self.baseball.pk, **kwargs})

    def enter(self, client=None, league=None, team=None):
        return (client or self.client).post(reverse('demo:switch'), {
            'league_id': (league or self.baseball).pk, 'team_id': (team or self.team).pk,
        })

    def test_public_landing_and_switch_do_not_authenticate_or_create_membership(self):
        self.assertContains(self.client.get(reverse('demo:landing')), 'Baseball demo')
        self.assertContains(self.client.get(reverse('demo:landing')), 'Softball demo')
        before = Team.objects.count()
        self.assertEqual(self.enter().status_code, 302)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(Team.objects.count(), before)
        response = self.client.get(self.url('overview'))
        self.assertContains(response, 'Read-only demo')
        self.assertEqual(response.context['my_team'].pk, self.team.pk)

    def test_all_member_read_pages_are_public_and_hide_login_names(self):
        paths = [self.url(page) for page in ('overview', 'players', 'draft', 'schedule', 'standings',
                 'games', 'activity', 'coaches', 'trades', 'disputes', 'team_settings')]
        paths.extend([self.url('roster', team_id=self.team.pk),
                      self.url('player_detail', player_id=self.team.roster.first().player_id),
                      self.url('matchup', matchup_id=self.baseball.weeks.first().matchups.first().pk)])
        before = (Lineup.objects.count(), RosterEntry.objects.count(), HittingGameLog.objects.count())
        for authenticated in (False, True):
            if authenticated:
                self.client.force_login(self.visitor)
            for path in paths:
                with self.subTest(authenticated=authenticated, path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 200)
                    self.assertNotContains(response, '__demo_')
                    self.assertNotContains(response, 'PRIVATE-VISITOR-IDENTITY')
                    self.assertNotContains(response, 'PRIVATE-TEAM-SECRET')
        self.assertEqual(before, (Lineup.objects.count(), RosterEntry.objects.count(), HittingGameLog.objects.count()))

    def test_demo_roster_hides_mutation_controls(self):
        response = self.client.get(self.url('roster', team_id=self.team.pk))
        self.assertNotContains(response, '/drop/')
        self.assertNotContains(response, '/move/')
        self.assertNotContains(response, 'nav-logout')

    def test_sample_inbox_trade_block_and_waivers_are_scoped_and_read_only(self):
        from .community_models import Notification, TradeListing
        from .waiver_models import WaiverClaim
        before = (Notification.objects.count(), TradeListing.objects.count(), WaiverClaim.objects.count())
        response = self.client.get(self.url('inbox'))
        self.assertContains(response, 'Sample notifications')
        self.assertNotContains(response, 'Mark all read')
        self.assertEqual({item.recipient_id for item in response.context['page']}, {self.team.owner_id})
        response = self.client.get(self.url('trade_block'))
        self.assertContains(response, 'Open to an offer')
        self.assertNotContains(response, 'List player')
        response = self.client.get(self.url('waivers'))
        self.assertEqual({item.team_id for item in response.context['page']}, {self.team.pk})
        self.assertNotContains(response, '__demo_')
        for route in ('inbox', 'read_notifications', 'trade_block', 'waiver_open', 'waiver_submit'):
            self.assertEqual(self.client.post(self.url(route), {}).status_code, 403)
        self.assertEqual(before, (Notification.objects.count(), TradeListing.objects.count(), WaiverClaim.objects.count()))

    def test_other_unsafe_methods_are_blocked(self):
        self.enter()
        for method in ('put', 'patch', 'delete'):
            self.assertEqual(getattr(self.client, method)(self.url('team_settings'), '{}', content_type='application/json').status_code, 403)

    def test_team_and_sport_switch_preserve_real_login(self):
        self.client.force_login(self.visitor)
        self.enter(team=self.other_team)
        self.assertEqual(self.client.session['_auth_user_id'], str(self.visitor.pk))
        self.assertEqual(self.client.get(self.url('roster', team_id=self.other_team.pk)).context['my_team'].pk, self.other_team.pk)
        softball_team = self.softball.teams.first()
        self.enter(league=self.softball, team=softball_team)
        self.assertEqual(self.client.session[SESSION_LEAGUE], self.softball.pk)
        self.assertEqual(self.client.session[SESSION_TEAM], softball_team.pk)
        self.assertEqual(self.client.post(reverse('demo:exit')).status_code, 302)
        self.assertNotIn(SESSION_LEAGUE, self.client.session)
        self.assertEqual(self.client.session['_auth_user_id'], str(self.visitor.pk))

    def test_private_league_and_cross_sport_team_cannot_be_selected(self):
        for league, team in ((self.private, self.private_team), (self.baseball, self.private_team),
                             (self.baseball, self.softball.teams.first())):
            with self.subTest(league=league.pk, team=team.pk):
                self.assertEqual(self.enter(league=league, team=team).status_code, 404)
        self.enter()
        response = self.client.get(reverse('competition:overview', args=[self.private.pk]))
        self.assertIn(response.status_code, (302, 404))
        self.assertNotContains(response, 'PRIVATE-LEAGUE-SECRET', status_code=response.status_code)

    def test_tampered_session_never_grants_membership(self):
        for league_id, team_id in ((self.private.pk, self.private_team.pk), (self.baseball.pk, self.private_team.pk),
                                  (True, self.team.pk), (str(self.baseball.pk), self.team.pk)):
            session = self.client.session
            session[SESSION_LEAGUE], session[SESSION_TEAM] = league_id, team_id
            session.save()
            self.assertEqual(self.client.get(self.url('overview')).status_code, 404)
            # Exit remains available to recover a corrupt or stale selection.
            self.assertEqual(self.client.post(reverse('demo:exit')).status_code, 302)

    def test_all_mutation_routes_reject_demo_owners_and_administrators(self):
        player_id = self.team.roster.first().player_id
        paths = [self.url(page) for page in ('settings', 'team_settings', 'trades', 'disputes')]
        paths += [self.url('player_action', player_id=player_id, action=action) for action in ('add', 'drop', 'move')]
        paths += [self.url('draft_action', action=action) for action in ('start', 'pick', 'pause', 'resume')]
        paths += [self.url('coach_action', coach_id=self.team.coach_roster.get().coach_id, action='drop'),
                  self.url('trade_action', trade_id=self.baseball.trades.first().pk, action='accept')]
        admin = get_user_model().objects.create_superuser(username='demo-test-admin', password='example')
        for actor in (None, self.team.owner, self.baseball.commissioner, admin):
            self.client.logout()
            if actor:
                self.client.force_login(actor)
            for path in paths:
                with self.subTest(actor=actor.pk if actor else None, path=path):
                    self.assertEqual(self.client.post(path, {'name': 'Changed'}).status_code, 403)
        self.team.refresh_from_db()
        self.assertEqual(self.team.name, 'Harbor Hawks')
        self.assertEqual(self.team.roster.filter(released_at__isnull=True).count(), 18)

    def test_session_blocks_other_writes_and_switch_exit_require_csrf(self):
        self.client.force_login(self.visitor)
        self.enter()
        self.assertEqual(self.client.post(reverse('competition:league_create'), {}).status_code, 403)
        csrf_client = Client(enforce_csrf_checks=True)
        self.assertEqual(self.enter(client=csrf_client).status_code, 403)
        self.assertEqual(csrf_client.post(reverse('demo:exit')).status_code, 403)
        self.assertEqual(self.client.get(reverse('demo:switch')).status_code, 405)
        self.assertEqual(self.client.get(reverse('demo:exit')).status_code, 405)

    def test_seed_is_idempotent_reset_preserves_private_data_and_populates_scoring(self):
        before = (League.objects.count(), Player.objects.count(), HittingGameLog.objects.count())
        call_command('seed_demo', stdout=io.StringIO())
        self.assertEqual(before, (League.objects.count(), Player.objects.count(), HittingGameLog.objects.count()))
        for league in (self.baseball, self.softball):
            self.assertEqual(league.teams.count(), 4)
            self.assertEqual(league.roster_entries.filter(released_at__isnull=True).count(), 72)
            self.assertEqual(league.weeks.filter(matchups__isnull=False).distinct().count(), 3)
            self.assertEqual(league.playoff_tournaments.get().rounds.count(), 2)
            self.assertEqual(league.draft.picks.count(), 72)
            self.assertEqual(set(league.draft.picks.values_list('team_id', 'player_id')),
                             set(league.roster_entries.values_list('team_id', 'player_id')))
            for entry in league.roster_entries.all():
                entry.full_clean()
            self.assertGreater(scoring.team_week_points(league.teams.first(), league.weeks.first()), 0)
            self.assertTrue(all(not team.owner.is_active and not team.owner.has_usable_password() for team in league.teams.select_related('owner')))
        old_draft = [(pick.team.name, pick.player.real_team.name, pick.player.source_id)
                     for pick in self.baseball.draft.picks.select_related('team', 'player__real_team')]
        call_command('seed_demo', reset=True, league_ids=[self.baseball.pk, self.softball.pk], stdout=io.StringIO())
        rebuilt = League.objects.get(sport='baseball', policy__is_demo=True)
        self.assertEqual(old_draft, [(pick.team.name, pick.player.real_team.name, pick.player.source_id)
                                    for pick in rebuilt.draft.picks.select_related('team', 'player__real_team')])
        self.private.refresh_from_db()
        self.private_team.refresh_from_db()
        self.assertEqual(self.private.name, 'PRIVATE-LEAGUE-SECRET')
        self.assertEqual(self.private_team.name, 'PRIVATE-TEAM-SECRET')
        self.assertEqual(before, (League.objects.count(), Player.objects.count(), HittingGameLog.objects.count()))

    def test_seed_refuses_non_demo_name_collision_and_rolls_back_all_changes(self):
        LeaguePolicy.objects.filter(league=self.softball).delete()
        before = list(League.objects.values_list('pk', 'name'))
        with self.assertRaises(CommandError):
            call_command('seed_demo', reset=True, league_ids=[self.baseball.pk, self.softball.pk], stdout=io.StringIO())
        self.assertEqual(before, list(League.objects.values_list('pk', 'name')))

    def test_reset_requires_demo_ids_and_refuses_private_ids(self):
        for ids in (None, [self.private.pk]):
            with self.assertRaises(CommandError):
                call_command('seed_demo', reset=True, league_ids=ids, stdout=io.StringIO())
        self.private.refresh_from_db()
        self.assertEqual(self.private.name, 'PRIVATE-LEAGUE-SECRET')

    def test_services_also_reject_demo_mutations_without_http(self):
        # Keep actor authorization valid so this verifies the demo policy gate.
        owner = self.team.owner
        owner.is_active = True
        owner.save(update_fields=['is_active'])
        with self.assertRaises(PermissionDenied):
            services.update_team_name(self.team, actor=owner, name='Changed')
        self.team.refresh_from_db()
        self.assertEqual(self.team.name, 'Harbor Hawks')
