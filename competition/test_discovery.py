"""Membership capacity, public discovery, and invitation regressions."""
import datetime

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from league.models import Conference
from . import operations, services, tests as core_tests
from .models import Activity, Draft, Invitation, League, LeaguePolicy, SiteAudit, Team, Week


class DiscoveryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='discovery-owner')
        cls.friend = users.objects.create_user(username='discovery-friend')
        cls.other = users.objects.create_user(username='discovery-other')
        cls.third = users.objects.create_user(username='discovery-third')
        cls.conference = Conference.objects.create(name='Source Conference', slug='discovery-source')
        cls.league = services.create_league(actor=cls.owner, name='Open Friends', season=2026,
            conference_ids=[cls.conference.pk], team_name='Home', visibility='public', max_teams=3)

    def test_defaults_keep_existing_creation_private(self):
        league = services.create_league(actor=self.owner, name='Private', season=2026,
            conference_ids=[self.conference.pk], team_name='Home')
        self.assertEqual(league.visibility, 'private')
        self.assertEqual(league.max_teams, 12)
        self.assertFalse(services.public_leagues().filter(pk=league.pk).exists())

    def test_public_listing_reports_all_rostered_teams_and_capacity(self):
        Team.objects.create(league=self.league, owner=self.friend, name='Friend')
        get_user_model().objects.filter(pk=self.friend.pk).update(is_active=False)
        listing = services.public_leagues().get(pk=self.league.pk)
        self.assertEqual(listing.team_count, 2)
        self.assertEqual(listing.open_spots, 1)
        services.public_join_league(self.league, actor=self.other, team_name='Last place')
        self.assertFalse(services.public_leagues().filter(pk=self.league.pk).exists())

    def test_public_join_does_not_consume_an_invitation(self):
        invitation = services.create_invitation(self.league, actor=self.owner)
        team = services.public_join_league(self.league, actor=self.friend, team_name='Friend')
        self.assertEqual(team.owner, self.friend)
        invitation.refresh_from_db()
        self.assertEqual(invitation.uses, 0)
        self.assertEqual(Activity.objects.filter(league=self.league, kind='team_joined').count(), 1)

    def test_unique_links_are_single_use_and_distinct(self):
        one = services.create_invitation(self.league, actor=self.owner)
        two = services.create_invitation(self.league, actor=self.owner)
        self.assertNotEqual(one.token, two.token)
        self.assertEqual(one.max_uses, 1)
        services.join_league(one.token, actor=self.friend, team_name='Friend')
        with self.assertRaises(ValidationError):
            services.join_league(one.token, actor=self.other, team_name='Other')
        services.join_league(two.token, actor=self.other, team_name='Other')

    def test_shared_link_stops_at_capacity_without_losing_use(self):
        invitation = services.create_invitation(self.league, actor=self.owner, max_uses=None)
        services.join_league(invitation.token, actor=self.friend, team_name='Friend')
        services.join_league(invitation.token, actor=self.other, team_name='Other')
        with self.assertRaisesMessage(ValidationError, 'full'):
            services.join_league(invitation.token, actor=self.third, team_name='Too late')
        invitation.refresh_from_db()
        self.assertIsNone(invitation.max_uses)
        self.assertEqual(invitation.uses, 2)
        self.assertTrue(invitation.is_valid)
        operations.configure_discovery(self.league, actor=self.owner, visibility='public', max_teams=4)
        services.join_league(invitation.token, actor=self.third, team_name='New place')
        invitation.refresh_from_db()
        self.assertEqual(invitation.uses, 3)

    def test_limited_shared_link_preserves_its_own_use_limit(self):
        invitation = services.create_invitation(self.league, actor=self.owner, max_uses=2)
        operations.configure_discovery(self.league, actor=self.owner, visibility='public', max_teams=4)
        services.join_league(invitation.token, actor=self.friend, team_name='Friend')
        services.join_league(invitation.token, actor=self.other, team_name='Other')
        with self.assertRaises(ValidationError):
            services.join_league(invitation.token, actor=self.third, team_name='Beyond uses')
        self.assertEqual(services.public_leagues().get(pk=self.league.pk).open_spots, 1)

    def test_private_league_invitation_still_works(self):
        operations.configure_discovery(self.league, actor=self.owner, visibility='private', max_teams=3)
        invitation = services.create_invitation(self.league, actor=self.owner, max_uses=None)
        self.assertFalse(services.public_leagues().filter(pk=self.league.pk).exists())
        with self.assertRaises(ValidationError):
            services.public_join_league(self.league, actor=self.friend, team_name='Public attempt')
        services.join_league(invitation.token, actor=self.friend, team_name='Invited')

    def test_shared_links_still_expire_and_revoke(self):
        invitation = services.create_invitation(self.league, actor=self.owner, max_uses=None)
        invitation.expires_at = timezone.now() - datetime.timedelta(seconds=1)
        invitation.save(update_fields=['expires_at'])
        self.assertFalse(invitation.is_valid)
        with self.assertRaises(ValidationError):
            services.join_league(invitation.token, actor=self.friend, team_name='Expired')
        invitation = services.create_invitation(self.league, actor=self.owner, max_uses=None)
        services.revoke_invitation(invitation, actor=self.owner)
        with self.assertRaises(ValidationError):
            services.join_league(invitation.token, actor=self.friend, team_name='Revoked')

    def test_duplicate_membership_and_name_do_not_consume_invitation(self):
        invitation = services.create_invitation(self.league, actor=self.owner, max_uses=None)
        with self.assertRaisesMessage(ValidationError, 'already have a team'):
            services.join_league(invitation.token, actor=self.owner, team_name='Duplicate')
        with self.assertRaisesMessage(ValidationError, 'already in use'):
            services.join_league(invitation.token, actor=self.friend, team_name='Home')
        invitation.refresh_from_db()
        self.assertEqual(invitation.uses, 0)
        self.assertEqual(self.league.teams.count(), 1)

    def test_public_duplicate_membership_has_existing_error(self):
        with self.assertRaisesMessage(ValidationError, 'already have a team'):
            services.public_join_league(self.league, actor=self.owner, team_name='Duplicate')

    def test_cached_league_cannot_bypass_private_or_full_state(self):
        stale = League.objects.get(pk=self.league.pk)
        operations.configure_discovery(self.league, actor=self.owner, visibility='private', max_teams=2)
        with self.assertRaises(ValidationError):
            services.public_join_league(stale, actor=self.friend, team_name='Hidden now')
        operations.configure_discovery(self.league, actor=self.owner, visibility='public', max_teams=2)
        services.public_join_league(stale, actor=self.friend, team_name='Last')
        with self.assertRaisesMessage(ValidationError, 'full'):
            services.public_join_league(stale, actor=self.other, team_name='Full now')

    def assert_closed_to_both_entry_points(self):
        # Create the link directly because issuer admission is also closed.
        invitation = Invitation.objects.create(league=self.league, created_by=self.owner, max_uses=None,
            expires_at=timezone.now() + datetime.timedelta(days=1))
        self.assertFalse(services.public_leagues().filter(pk=self.league.pk).exists())
        for join in (
            lambda: services.public_join_league(self.league, actor=self.friend, team_name='Blocked'),
            lambda: services.join_league(invitation.token, actor=self.friend, team_name='Blocked'),
            lambda: services.create_invitation(self.league, actor=self.owner),
        ):
            with self.assertRaises((PermissionDenied, ValidationError)):
                join()
        invitation.refresh_from_db()
        self.assertEqual(invitation.uses, 0)
        self.assertEqual(self.league.teams.count(), 1)

    def test_pending_draft_closes_discovery_even_if_league_status_is_setup(self):
        Draft.objects.create(league=self.league, status='pending')
        self.assert_closed_to_both_entry_points()

    def test_inactive_commissioner_closes_discovery_and_both_join_flows(self):
        get_user_model().objects.filter(pk=self.owner.pk).update(is_active=False)
        self.assert_closed_to_both_entry_points()

    def test_scoring_week_closes_discovery(self):
        Week.objects.create(league=self.league, number=1, start_date=datetime.date(2026, 3, 2), end_date=datetime.date(2026, 3, 8))
        self.assert_closed_to_both_entry_points()

    def test_non_setup_status_closes_discovery(self):
        for status in ('drafting', 'active'):
            with self.subTest(status=status):
                League.objects.filter(pk=self.league.pk).update(status=status)
                self.assert_closed_to_both_entry_points()

    def test_demo_archived_and_suspended_leagues_are_never_joinable(self):
        for field, value in [('is_demo', True), ('archived_at', timezone.now()), ('suspended_at', timezone.now())]:
            with self.subTest(field=field):
                LeaguePolicy.objects.filter(league=self.league).delete()
                LeaguePolicy.objects.create(league=self.league, **{field: value})
                self.assert_closed_to_both_entry_points()

    def test_sample_catalog_is_never_publicly_joinable(self):
        self.conference.is_sample = True
        self.conference.save(update_fields=['is_sample'])
        self.assert_closed_to_both_entry_points()

    def test_inactive_and_anonymous_accounts_cannot_join(self):
        get_user_model().objects.filter(pk=self.friend.pk).update(is_active=False)
        invitation = services.create_invitation(self.league, actor=self.owner, max_uses=None)
        for actor in (self.friend, AnonymousUser()):
            for join in (
                lambda: services.public_join_league(self.league, actor=actor, team_name='Blocked'),
                lambda: services.join_league(invitation.token, actor=actor, team_name='Blocked'),
            ):
                with self.assertRaises(PermissionDenied):
                    join()

    def test_only_current_commissioner_can_configure_discovery(self):
        for actor in (self.friend, self.other):
            with self.assertRaises(PermissionDenied):
                operations.configure_discovery(self.league, actor=actor, visibility='private', max_teams=4)
        League.objects.filter(pk=self.league.pk).update(commissioner=self.friend)
        with self.assertRaises(PermissionDenied):
            operations.configure_discovery(self.league, actor=self.owner, visibility='private', max_teams=4)

    def test_configuration_cannot_shrink_below_inactive_members(self):
        Team.objects.create(league=self.league, owner=self.friend, name='Friend')
        Team.objects.create(league=self.league, owner=self.other, name='Other')
        get_user_model().objects.filter(pk=self.other.pk).update(is_active=False)
        with self.assertRaisesMessage(ValidationError, 'current number'):
            operations.configure_discovery(self.league, actor=self.owner, visibility='public', max_teams=2)

    def test_configuration_is_audited(self):
        services.configure_discovery(self.league, actor=self.owner, visibility='private', max_teams=8, reason='Keep places for invited friends')
        audit = SiteAudit.objects.get(league=self.league, action='league_discovery')
        self.assertEqual(audit.before, {'visibility': 'public', 'max_teams': 3})
        self.assertEqual(audit.after, {'visibility': 'private', 'max_teams': 8})
        self.assertEqual(audit.reason, 'Keep places for invited friends')

    def test_invalid_discovery_configuration_does_not_mutate(self):
        for visibility, limit in [('friends', 3), ('public', 1), ('public', 33), ('public', 2.5), ('public', True), ({}, 3)]:
            with self.subTest(visibility=visibility, limit=limit):
                with self.assertRaises(ValidationError):
                    operations.configure_discovery(self.league, actor=self.owner, visibility=visibility, max_teams=limit)
                with self.assertRaises(ValidationError):
                    services.create_league(actor=self.owner, name='Invalid', season=2026, conference_ids=[self.conference.pk], team_name='Invalid', visibility=visibility, max_teams=limit)
        self.league.refresh_from_db()
        self.assertEqual((self.league.visibility, self.league.max_teams), ('public', 3))

    def test_database_rejects_invalid_visibility_and_capacity(self):
        for values in ({'visibility': 'friends'}, {'max_teams': 1}, {'max_teams': 33}):
            with self.subTest(values=values), self.assertRaises(IntegrityError), transaction.atomic():
                League.objects.filter(pk=self.league.pk).update(**values)


class CapacityConcurrencyTests(TransactionTestCase):
    race = core_tests.SQLiteConcurrencyTests.race

    def setUp(self):
        core_tests.SQLiteConcurrencyTests.setUp(self)
        self.away.delete()
        League.objects.filter(pk=self.league.pk).update(visibility='public', max_teams=2)

    def verify_last_slot(self, db):
        self.assertEqual(db.execute('SELECT COUNT(*) FROM competition_team').fetchone()[0], 2)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM competition_activity WHERE kind='team_joined'").fetchone()[0], 1)

    def test_two_public_joiners_cannot_overfill_last_place(self):
        self.race([
            lambda: services.public_join_league(self.league, actor=self.friend, team_name='Friend'),
            lambda: services.public_join_league(self.league, actor=self.third, team_name='Third'),
        ], self.verify_last_slot)

    def test_two_shared_invite_joiners_cannot_overfill_last_place(self):
        invitation = services.create_invitation(self.league, actor=self.owner, max_uses=None)

        def verify(db):
            self.verify_last_slot(db)
            self.assertEqual(db.execute('SELECT uses FROM competition_invitation').fetchone()[0], 1)

        self.race([
            lambda: services.join_league(invitation.token, actor=self.friend, team_name='Friend'),
            lambda: services.join_league(invitation.token, actor=self.third, team_name='Third'),
        ], verify)

    def test_public_and_invite_join_share_the_last_slot_lock(self):
        invitation = services.create_invitation(self.league, actor=self.owner, max_uses=None)

        def verify(db):
            self.verify_last_slot(db)
            winner = db.execute("SELECT name FROM competition_team WHERE name <> 'Home'").fetchone()[0]
            uses = db.execute('SELECT uses FROM competition_invitation').fetchone()[0]
            self.assertEqual(uses, int(winner == 'Invited'))

        self.race([
            lambda: services.public_join_league(self.league, actor=self.friend, team_name='Public'),
            lambda: services.join_league(invitation.token, actor=self.third, team_name='Invited'),
        ], verify)
