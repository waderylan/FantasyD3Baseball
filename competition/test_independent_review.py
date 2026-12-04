"""Regressions from independent review of authorization and draft invariants."""
import datetime

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from league.models import Conference, ConferenceMembership, Player, RealTeam
from . import services
from .models import League, RosterEntry, Team, Week, default_scoring


class AuthorityFreshnessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='owner')
        cls.friend = users.objects.create_user(username='friend')
        cls.third = users.objects.create_user(username='third')
        conference = Conference.objects.create(name='Conference', slug='conference')
        school = RealTeam.objects.create(name='College', abbreviation='COL', conference=conference)
        ConferenceMembership.objects.create(team=school, conference=conference, season=2026, sport='baseball')
        cls.player = Player.objects.create(first_name='Test', last_name='Player', position='IF', season=2026, real_team=school)
        cls.league = services.create_league(actor=cls.owner, name='League', season=2026, conference_ids=[conference.pk], team_name='Home')
        cls.home = cls.league.teams.get()
        cls.away = Team.objects.create(league=cls.league, owner=cls.friend, name='Away')
        cls.week = Week.objects.create(league=cls.league, number=1, start_date=datetime.date(2026, 3, 2), end_date=datetime.date(2026, 3, 8))

    def test_former_commissioner_cannot_use_cached_league_or_related_objects(self):
        # These instances retain the original commissioner after a transfer.
        self.assertEqual(self.away.league.commissioner_id, self.owner.pk)
        self.assertEqual(self.week.league.commissioner_id, self.owner.pk)
        League.objects.filter(pk=self.league.pk).update(commissioner=self.friend)
        mutations = [
            lambda: services.update_scoring(self.league, default_scoring(), actor=self.owner),
            lambda: services.update_team_name(self.away, 'Hijacked', actor=self.owner),
            lambda: services.add_player(self.away, self.player, actor=self.owner),
            lambda: services.freeze_week(self.week, actor=self.owner),
            lambda: services.update_excluded_dates(self.week, [], actor=self.owner),
        ]
        for mutation in mutations:
            with self.subTest(mutation=mutation), self.assertRaises(PermissionDenied):
                mutation()
        self.assertFalse(RosterEntry.objects.exists())

    def test_former_owner_with_another_membership_cannot_use_cached_team(self):
        Team.objects.filter(pk=self.away.pk).update(owner=self.third)
        Team.objects.create(league=self.league, owner=self.friend, name='Replacement')
        with self.assertRaises(PermissionDenied):
            services.add_player(self.away, self.player, actor=self.friend)
        self.assertFalse(RosterEntry.objects.exists())

    def test_deactivated_account_cannot_mutate_with_cached_user(self):
        get_user_model().objects.filter(pk=self.owner.pk).update(is_active=False)
        with self.assertRaises(PermissionDenied):
            services.update_team_name(self.home, 'Changed', actor=self.owner)


class DraftMoveFeasibilityTests(TestCase):
    def test_lineup_move_cannot_consume_last_required_catcher_slot(self):
        users = get_user_model()
        owner = users.objects.create_user(username='owner')
        friend = users.objects.create_user(username='friend')
        conference = Conference.objects.create(name='Conference', slug='conference')
        school = RealTeam.objects.create(name='College', abbreviation='COL', conference=conference)
        ConferenceMembership.objects.create(team=school, conference=conference, season=2026, sport='baseball')
        league = services.create_league(actor=owner, name='League', season=2026, conference_ids=[conference.pk], team_name='Home')
        home = league.teams.get()
        Team.objects.create(league=league, owner=friend, name='Away')
        for position, count in [('C', 2), ('IF', 12), ('OF', 8), ('P', 14)]:
            Player.objects.bulk_create([Player(first_name=f'{position}{i}', last_name='Pool', position=position, season=2026, real_team=school) for i in range(count)])
        catcher = Player.objects.filter(position='C').first()
        draft = services.start_draft(league, actor=owner, rounds=18)
        services.make_pick(league, catcher, actor=owner, expected_pick=1)
        with self.assertRaisesMessage(ValidationError, 'lineup change'):
            services.move_player(home, catcher, 'BN', 1, actor=owner)
        self.assertEqual(home.roster.get(released_at__isnull=True).slot_type, 'C')
        draft.refresh_from_db()
        self.assertEqual(draft.current_pick, 2)

