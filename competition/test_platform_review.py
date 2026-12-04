"""Independent regressions for privileged tools and immutable league history."""
import datetime

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from league.models import Conference, ConferenceMembership, Player, RealTeam
from . import draft_tools, operations, services
from .models import Activity, League, LeaguePolicy, Lineup, RosterEntry, SiteAudit, Team, Week


@override_settings(ALLOWED_HOSTS=['testserver'])
class PlatformReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='platform-owner')
        cls.friend = users.objects.create_user(username='platform-friend')
        cls.staff = users.objects.create_user(username='platform-staff', is_staff=True)
        cls.site_admin = users.objects.create_superuser(username='platform-admin')
        cls.staff.user_permissions.set(Permission.objects.filter(content_type__app_label='competition'))
        conference = Conference.objects.create(name='Review Conference', slug='review')
        school = RealTeam.objects.create(name='Review School', abbreviation='REV', conference=conference)
        ConferenceMembership.objects.create(team=school, conference=conference, season=2026, sport='baseball')
        cls.players = [Player.objects.create(first_name=f'Player{i}', last_name='Review', position='IF', season=2026, real_team=school) for i in range(4)]
        cls.league = services.create_league(actor=cls.owner, name='Review League', season=2026, conference_ids=[conference.pk], team_name='Home')
        cls.home = cls.league.teams.get()
        cls.away = Team.objects.create(league=cls.league, owner=cls.friend, name='Away')

    def week(self, *, started=True):
        start = timezone.localdate() - datetime.timedelta(days=7) if started else timezone.localdate() + datetime.timedelta(days=7)
        return Week.objects.create(league=self.league, number=1, start_date=start, end_date=start + datetime.timedelta(days=6))

    def draft_one_player(self):
        draft = services.start_draft(self.league, actor=self.owner, rounds=1)
        services.make_pick(self.league, self.players[0], actor=self.owner, expected_pick=1)
        return draft

    def test_staff_permissions_cannot_inspect_or_write_fantasy_admin(self):
        request = RequestFactory().get('/admin/')
        request.user = self.staff
        for model, model_admin in admin.site._registry.items():
            if model._meta.app_label != 'competition':
                continue
            with self.subTest(model=model.__name__):
                self.assertFalse(model_admin.has_view_permission(request))
                self.assertFalse(model_admin.has_add_permission(request))
                self.assertFalse(model_admin.has_change_permission(request))
                self.assertFalse(model_admin.has_delete_permission(request))

    def test_site_admin_inspection_cannot_bypass_audited_operations(self):
        request = RequestFactory().post('/admin/')
        request.user = self.site_admin
        for model, model_admin in admin.site._registry.items():
            if model._meta.app_label != 'competition':
                continue
            with self.subTest(model=model.__name__):
                self.assertTrue(model_admin.has_view_permission(request))
                self.assertFalse(model_admin.has_add_permission(request))
                self.assertFalse(model_admin.has_change_permission(request))
                self.assertFalse(model_admin.has_delete_permission(request))
        self.client.force_login(self.site_admin)
        self.assertEqual(self.client.post(reverse('admin:competition_team_change', args=[self.home.pk]), {'name': 'Bypassed'}).status_code, 403)

    def test_draft_undo_rejects_started_week_before_first_score_view(self):
        self.draft_one_player()
        week = self.week()
        with self.assertRaises(ValidationError):
            operations.undo_pick(self.league, actor=self.owner, expected_pick=2, reason='Incorrect pick')
        self.assertIsNone(week.locked_at)
        self.assertTrue(RosterEntry.objects.filter(team=self.home, player=self.players[0], released_at__isnull=True).exists())

    def test_draft_undo_rejects_non_integer_pick_number(self):
        self.draft_one_player()
        with self.assertRaises(ValidationError):
            operations.undo_pick(self.league, actor=self.owner, expected_pick=2.0, reason='Incorrect pick')

    def test_cached_week_does_not_erase_another_teams_lineup_correction(self):
        week = self.week()
        stale_week = Week.objects.get(pk=week.pk)
        operations.correct_lineup(self.away, week, [{'slot_type': 'IF', 'slot_number': 1, 'player_id': self.players[0].pk}], actor=self.owner, reason='Restore missed starter')
        operations.correct_lineup(self.home, stale_week, [], actor=self.owner, reason='Clear incorrect lineup')
        self.assertTrue(Lineup.objects.filter(team=self.away, week=week, player=self.players[0]).exists())

    def test_lineup_correction_rejects_malformed_assignment_values(self):
        week = self.week()
        invalid = [None, [], {'slot_type': [], 'slot_number': 1, 'player_id': None},
                   {'slot_type': 'IF', 'slot_number': 1, 'player_id': True},
                   {'slot_type': 'IF', 'slot_number': 1, 'player_id': str(self.players[0].pk)}]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                operations.correct_lineup(self.home, week, [value], actor=self.owner, reason='Bad input')
        self.assertFalse(Lineup.objects.exists())

    def test_read_private_preparation_in_archived_and_suspended_leagues(self):
        draft_tools.watch_player(self.league, self.players[0], actor=self.owner)
        self.client.force_login(self.owner)
        for field in ('archived_at', 'suspended_at'):
            policy, _ = LeaguePolicy.objects.get_or_create(league=self.league)
            setattr(policy, field, timezone.now())
            policy.save()
            with self.subTest(field=field):
                response = self.client.get(reverse('competition:preparation', args=[self.league.pk]))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, self.players[0].first_name)
                with self.assertRaises(ValidationError):
                    draft_tools.watch_player(self.league, self.players[1], actor=self.owner)
            setattr(policy, field, None)
            policy.save()

    def test_reassign_team_rejects_account_deactivated_after_lookup(self):
        user = get_user_model().objects.create_user(username='deactivated-target')
        get_user_model().objects.filter(pk=user.pk).update(is_active=False)
        with self.assertRaises(ValidationError):
            operations.reassign_team(self.away, user, actor=self.owner, reason='Replace manager')

    def test_archive_requires_boolean(self):
        with self.assertRaises(ValidationError):
            operations.archive_league(self.league, 'false', actor=self.owner, reason='Keep open')

    def test_missing_reason_rolls_back_reset_and_retains_audit(self):
        self.draft_one_player()
        operations.rename_league(self.league, 'Renamed', actor=self.owner, reason='Correct league name')
        self.league.refresh_from_db()
        with self.assertRaises(ValidationError):
            operations.reset_competition(self.league, actor=self.owner, confirmation=self.league.name, reason='')
        self.assertTrue(self.league.draft.picks.exists())
        self.assertEqual(SiteAudit.objects.count(), 1)

    def test_audit_content_cannot_be_rewritten_or_deleted(self):
        operations.rename_league(self.league, 'Renamed', actor=self.owner, reason='Correct name')
        audit = SiteAudit.objects.get()
        attempts = [lambda: SiteAudit.objects.filter(pk=audit.pk).update(reason='Hidden'),
                    lambda: SiteAudit.objects.filter(pk=audit.pk).delete(),
                    lambda: audit.delete()]
        for attempt in attempts:
            with self.subTest(attempt=attempt), self.assertRaises(ValidationError):
                attempt()
        audit.refresh_from_db()
        self.assertEqual(audit.reason, 'Correct name')

    def test_deleting_actor_and_league_preserves_audit_content(self):
        actor = get_user_model().objects.create_user(username='removed-site-admin')
        league = League.objects.create(name='Removed league', season=2026, commissioner=self.owner)
        audit = SiteAudit.objects.create(actor=actor, league=league, action='site_suspend', reason='Durable reason', before={'name': league.name})
        actor.delete()
        league.delete()
        audit.refresh_from_db()
        self.assertIsNone(audit.actor_id)
        self.assertIsNone(audit.league_id)
        self.assertEqual(audit.reason, 'Durable reason')
        self.assertEqual(audit.before, {'name': 'Removed league'})

    def test_commissioner_can_manage_rosters_after_reassigning_own_team(self):
        replacement = get_user_model().objects.create_user(username='replacement-manager')
        operations.reassign_team(self.home, replacement, actor=self.owner, reason='Commissioner manages without a team')
        services.add_player(self.away, self.players[0], actor=self.owner)
        self.assertTrue(self.away.roster.filter(player=self.players[0], released_at__isnull=True).exists())

    def test_successful_reset_keeps_history_and_changes_only_its_league(self):
        self.draft_one_player()
        week = self.week(started=False)
        services.freeze_week(week, actor=self.owner)
        other = League.objects.create(name='Other league', season=2026, commissioner=self.friend)
        other_team = Team.objects.create(league=other, owner=self.friend, name='Other team')
        other_entry = RosterEntry.objects.create(league=other, team=other_team, player=self.players[0], slot_type='IF', slot_number=1)
        operations.rename_league(self.league, 'Reset league', actor=self.owner, reason='Prepare reset')
        self.league.refresh_from_db()
        operations.reset_competition(self.league, actor=self.owner, confirmation='Reset league', reason='New draft')
        self.league.refresh_from_db()
        self.assertEqual(self.league.status, 'setup')
        self.assertEqual(self.league.teams.count(), 2)
        self.assertFalse(self.league.weeks.exists())
        self.assertFalse(hasattr(self.league, 'draft'))
        self.assertFalse(self.league.roster_entries.filter(released_at__isnull=True).exists())
        self.assertTrue(self.league.roster_entries.filter(released_at__isnull=False).exists())
        self.assertEqual(SiteAudit.objects.filter(league=self.league).count(), 2)
        self.assertTrue(Activity.objects.filter(league=self.league, kind='league_reset').exists())
        other_entry.refresh_from_db()
        self.assertIsNone(other_entry.released_at)

    def trade(self):
        services.add_player(self.home, self.players[0], actor=self.owner)
        services.add_player(self.away, self.players[1], actor=self.friend)
        League.objects.filter(pk=self.league.pk).update(status='active')
        return services.propose_trade(self.home, self.away, [self.players[0].pk], [self.players[1].pk], actor=self.owner)

    def test_commissioner_trade_acceptance_is_audited_and_preserves_history(self):
        trade = self.trade()
        with self.assertRaises(PermissionDenied):
            services.respond_trade(trade, 'accept', actor=self.owner)
        result = operations.resolve_trade(trade, 'accept', actor=self.owner, reason='Both managers approved the correction')
        self.assertEqual(result.status, 'accepted')
        self.assertTrue(self.home.roster.filter(player=self.players[1], released_at__isnull=True).exists())
        self.assertTrue(self.away.roster.filter(player=self.players[0], released_at__isnull=True).exists())
        self.assertEqual(self.league.roster_entries.filter(released_at__isnull=False).count(), 2)
        audit = SiteAudit.objects.get(action='commissioner_trade')
        self.assertEqual(audit.before['status'], 'pending')
        self.assertEqual(audit.after, {'trade_id': trade.pk, 'status': 'accepted'})
        self.assertEqual(audit.reason, 'Both managers approved the correction')

    def test_commissioner_trade_resolution_requires_authority_and_reason(self):
        trade = self.trade()
        for actor in (self.friend, self.site_admin):
            with self.subTest(actor=actor), self.assertRaises(PermissionDenied):
                operations.resolve_trade(trade, 'accept', actor=actor, reason='Override')
        with self.assertRaises(ValidationError):
            operations.resolve_trade(trade, 'accept', actor=self.owner, reason='')
        trade.refresh_from_db()
        self.assertEqual(trade.status, 'pending')
        self.assertFalse(SiteAudit.objects.exists())

    def test_commissioner_can_deny_or_cancel_trade_with_disabled_trading(self):
        for action, status in [('deny', 'denied'), ('cancel', 'cancelled')]:
            with self.subTest(action=action):
                trade = self.trade() if action == 'deny' else services.propose_trade(self.home, self.away, [self.players[0].pk], [self.players[1].pk], actor=self.owner)
                policy, _ = LeaguePolicy.objects.get_or_create(league=self.league)
                policy.features = {**policy.features, 'trades': False}
                policy.save()
                self.assertEqual(operations.resolve_trade(trade, action, actor=self.owner, reason='Remove obsolete offer').status, status)
                policy.features['trades'] = True
                policy.save()

    def test_commissioner_trade_override_obeys_policy_and_rolls_back_invalid_response(self):
        trade = self.trade()
        policy, _ = LeaguePolicy.objects.get_or_create(league=self.league)
        policy.features = {**policy.features, 'trades': False}
        policy.save()
        with self.assertRaises(ValidationError):
            operations.resolve_trade(trade, 'accept', actor=self.owner, reason='Feature disabled')
        policy.features['trades'] = True
        policy.suspended_at = timezone.now()
        policy.save()
        with self.assertRaises(ValidationError):
            operations.resolve_trade(trade, 'cancel', actor=self.owner, reason='Suspended')
        policy.suspended_at = None
        policy.save()
        with self.assertRaises(ValidationError):
            operations.resolve_trade(trade, 'invalid', actor=self.owner, reason='Invalid action')
        trade.refresh_from_db()
        self.assertEqual(trade.status, 'pending')
        self.assertFalse(SiteAudit.objects.exists())
        self.assertEqual(self.league.roster_entries.filter(released_at__isnull=True).count(), 2)
