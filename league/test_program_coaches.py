"""Program-based coaching coverage, annual pools, and preserved named history."""
import datetime as dt
import io
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from competition import league_export, scoring, services
from competition.models import CoachLineup, CoachRosterEntry, League, Team, Week
from league.catalog_discovery import apply_discovery
from league.models import Coach, Conference, ConferenceMembership, Player, RealGame, RealTeam
from league.program_coaches import sync_program_coaches


class ProgramCoachingSlotsTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username='staff-owner')
        self.friend = get_user_model().objects.create_user(username='staff-friend')
        self.conference = Conference.objects.create(name='Verified conference', slug='staff-verified')
        self.program = RealTeam.objects.create(name='Verified school', abbreviation='STAFF', conference=self.conference)
        ConferenceMembership.objects.create(team=self.program, conference=self.conference, sport='baseball', season=2026)
        self.league = League.objects.create(name='Coaching league', commissioner=self.owner, season=2026, status='active')
        self.league.conferences.add(self.conference)
        self.home = Team.objects.create(league=self.league, owner=self.owner, name='Home')
        self.away = Team.objects.create(league=self.league, owner=self.friend, name='Away')

    def test_program_identity_has_no_invented_person_and_is_unique(self):
        sync_program_coaches(season=2026)
        coach = Coach.objects.get(kind='program')
        self.assertEqual((coach.first_name, coach.last_name, coach.display_name), ('', '', 'Coaching staff'))
        self.assertEqual(str(coach), 'Coaching staff (Verified school)')
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                Coach.objects.create(kind='program', real_team=self.program)
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                Coach.objects.create(kind='program', real_team=self.program, first_name='Invented', last_name='Person')
        with self.assertRaises(ValidationError):
            Coach(kind='person', real_team=self.program).full_clean()

    def test_setup_populates_verified_baseball_and_softball_programs_without_http(self):
        # The explicit local fixture conference is outside the bundled setup scope.
        ConferenceMembership.objects.filter(conference=self.conference).delete()
        with patch('league.sources._public_url', side_effect=AssertionError('Unexpected HTTP')):
            call_command('setup_catalog', season=2026, sport='all', stdout=io.StringIO())
            ids = set(Coach.objects.filter(kind='program').values_list('pk', flat=True))
            self.assertEqual(len(ids), 265)
            self.assertEqual(Coach.objects.filter(kind='program', real_team__sport='baseball').count(), 131)
            self.assertEqual(Coach.objects.filter(kind='program', real_team__sport='softball').count(), 134)
            from .catalog_sunyac import SUNYAC_PROGRAM_URL
            self.assertEqual(set(ConferenceMembership.objects.filter(conference__slug='sunyac', sport='softball').values_list('source_url', flat=True)),
                             {SUNYAC_PROGRAM_URL})
            call_command('setup_catalog', season=2026, sport='all', stdout=io.StringIO())
            call_command('sync_program_coaches', season=2026, sport='all', stdout=io.StringIO())
        self.assertEqual(set(Coach.objects.filter(kind='program').values_list('pk', flat=True)), ids)
        self.assertFalse(Coach.objects.filter(kind='program').exclude(first_name='', last_name='').exists())
        self.assertFalse(Coach.objects.filter(real_team=self.program).exists())

    def test_annual_scope_does_not_grant_future_or_other_sport_eligibility(self):
        named = Coach.objects.create(real_team=self.program, first_name='Named', last_name='Coach')
        self.assertEqual(list(services.eligible_coaches(self.league)), [named])
        sync_program_coaches(season=2026)
        program = Coach.objects.get(kind='program')
        self.assertEqual(list(services.eligible_coaches(self.league)), [program])
        self.league.season = 2027; self.league.save(update_fields=['season'])
        self.assertFalse(services.eligible_coaches(self.league).exists())
        with self.assertRaisesMessage(CommandError, 'No verified program memberships'):
            call_command('sync_program_coaches', season=2027, conference=[self.conference.slug], stdout=io.StringIO())
        ConferenceMembership.objects.create(team=self.program, conference=self.conference, sport='baseball', season=2027)
        self.assertEqual(sync_program_coaches(season=2027)['created'], 0)
        self.assertEqual(list(services.eligible_coaches(self.league)), [program])
        self.league.sport = 'softball'; self.league.save(update_fields=['sport'])
        self.assertFalse(services.eligible_coaches(self.league).exists())
        self.assertTrue(Coach.objects.filter(pk=named.pk, kind='person', first_name='Named').exists())

    def test_unconfigured_program_needs_annual_membership_for_eligibility(self):
        ConferenceMembership.objects.all().delete()
        legacy = Coach.objects.create(real_team=self.program, first_name='Existing', last_name='Coach')
        self.assertEqual(sync_program_coaches(season=2026)['created'], 0)
        self.assertFalse(services.eligible_coaches(self.league).exists())
        self.assertTrue(Coach.objects.filter(pk=legacy.pk).exists())
        ConferenceMembership.objects.create(team=self.program, conference=self.conference, sport='baseball', season=2025)
        self.assertFalse(services.eligible_coaches(self.league).exists())

    def test_removing_the_last_membership_cannot_restore_legacy_pool_fallback(self):
        Player.objects.create(real_team=self.program, first_name='Fixture', last_name='Player', position='IF', season=2026)
        sync_program_coaches(season=2026)
        self.assertEqual(services.eligible_players(self.league).count(), 1)
        self.assertEqual(services.eligible_coaches(self.league).count(), 1)
        ConferenceMembership.objects.filter(team=self.program).delete()
        self.assertFalse(services.eligible_players(self.league).exists())
        self.assertFalse(services.eligible_coaches(self.league).exists())
        self.assertTrue(Coach.objects.filter(real_team=self.program, kind='program').exists())

    def test_samples_unknown_teams_and_mismatched_memberships_are_not_seeded(self):
        sample = Conference.objects.create(name='Sample', slug='staff-sample', is_sample=True)
        for number, current, annual, sport in [(1, sample, self.conference, 'baseball'),
                (2, self.conference, sample, 'baseball'), (3, self.conference, self.conference, 'softball')]:
            team = RealTeam.objects.create(name=f'Excluded{number}', abbreviation=f'EX{number}', conference=current)
            ConferenceMembership.objects.create(team=team, conference=annual, sport=sport, season=2026)
        RealTeam.objects.create(name='Unknown', abbreviation='UNKNOWN', conference=self.conference)
        result = sync_program_coaches(season=2026)
        self.assertEqual(result['programs'], 1)
        self.assertEqual(Coach.objects.get(kind='program').real_team, self.program)
        with self.assertRaises(CommandError):
            call_command('sync_program_coaches', season=2026, conference=[sample.slug], stdout=io.StringIO())

    def test_existing_person_ownership_scores_display_drop_and_history_survive(self):
        named = Coach.objects.create(real_team=self.program, first_name='Original', last_name='Coach')
        entry = CoachRosterEntry.objects.create(league=self.league, team=self.home, coach=named,
            acquired_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))
        week = Week.objects.create(league=self.league, number=1, start_date=dt.date(2026, 3, 2), end_date=dt.date(2026, 3, 8))
        opponent = RealTeam.objects.create(name='Opponent', abbreviation='OPP')
        RealGame.objects.create(date=dt.date(2026, 3, 3), home_team=self.program, away_team=opponent, winner=self.program)
        services.freeze_week(week, actor=self.owner)
        snapshot = CoachLineup.objects.get(team=self.home, week=week)
        before = scoring.team_week_points(self.home, week)
        self.assertEqual(before, Decimal('5'))
        sync_program_coaches(season=2026)
        canonical = Coach.objects.get(kind='program')
        self.client.force_login(self.owner)
        response = self.client.get(reverse('competition:coaches', args=[self.league.pk]))
        self.assertEqual(len(response.context['rows']), 1)
        self.assertEqual(response.context['rows'][0]['coach'].pk, named.pk)
        self.assertContains(response, 'Original Coach')
        self.assertContains(response, reverse('competition:coach_action', args=[self.league.pk, named.pk, 'drop']))
        self.assertNotContains(response, reverse('competition:coach_action', args=[self.league.pk, canonical.pk, 'drop']))
        with self.assertRaises(ValidationError):
            services.add_coach(self.away, canonical, actor=self.friend)
        exported = league_export.feature_state(self.league, actor=self.owner)
        self.assertEqual((exported['coaches'][0]['coach_id'], exported['coaches'][0]['coach_kind'], exported['coaches'][0]['coach_display_name']),
            (named.pk, 'person', 'Original Coach'))
        self.assertEqual(next(row for row in exported['coach_lineups'] if row['team_id'] == self.home.pk)['coach_kind'], 'person')
        response = self.client.post(reverse('competition:coach_action', args=[self.league.pk, named.pk, 'drop']))
        self.assertEqual(response.status_code, 302)
        entry.refresh_from_db(); snapshot.refresh_from_db()
        self.assertIsNotNone(entry.released_at)
        self.assertEqual(snapshot.coach_id, named.pk)
        self.assertEqual(scoring.team_week_points(self.home, week), before)
        services.add_coach(self.away, canonical, actor=self.friend)
        with self.assertRaises(ValidationError):
            services.add_coach(self.home, canonical, actor=self.owner)
        other = League.objects.create(name='Independent league', commissioner=self.owner, season=2026, status='active')
        other.conferences.add(self.conference)
        independent = Team.objects.create(league=other, owner=self.owner, name='Independent')
        services.add_coach(independent, canonical, actor=self.owner)
        self.assertEqual(scoring.coach_points(canonical, other), Decimal('5'))
        self.assertEqual(league_export.feature_state(other, actor=self.owner)['coaches'][0]['coach_kind'], 'program')

    def test_owned_named_coach_can_be_dropped_even_after_pool_membership_is_removed(self):
        named = Coach.objects.create(real_team=self.program, first_name='Original', last_name='Coach')
        entry = CoachRosterEntry.objects.create(league=self.league, team=self.home, coach=named)
        sync_program_coaches(season=2026)
        ConferenceMembership.objects.filter(team=self.program).update(season=2025)
        self.client.force_login(self.owner)
        response = self.client.get(reverse('competition:coaches', args=[self.league.pk]))
        self.assertContains(response, 'Outside current pool')
        self.assertEqual(response.context['rows'][0]['owned_coach'].pk, named.pk)
        self.assertEqual(self.client.post(reverse('competition:coach_action', args=[self.league.pk, named.pk, 'drop'])).status_code, 302)
        entry.refresh_from_db(); self.assertIsNotNone(entry.released_at)

    def test_verified_future_discovery_creates_its_program_slot_atomically(self):
        record = {'first_name': 'Fixture', 'last_name': 'Athlete', 'season': 2027, 'position': 'IF', 'class_year': 'FY',
            'source_id': '42', 'source_url': 'https://school.example/sports/softball/roster/fixture-athlete/42', 'photo_url': ''}
        report = {'season': 2027, 'sport': 'softball', 'failures': 0, 'removed_team_ids': [],
            'standings_url': 'https://league.example/2027/softball/standings', 'members': [{'status': 'ready', 'team_id': None,
                'name': 'Future school', 'abbreviation': 'FUTURE', 'aliases': [], 'logo_url': '',
                'roster': {'url': 'https://school.example/sports/softball/roster/2027', 'records': [record]}}]}
        with patch('league.sources._public_url', side_effect=AssertionError('Unexpected HTTP')):
            apply_discovery(self.conference, report)
            program = RealTeam.objects.get(name='Future school')
            coach = Coach.objects.get(real_team=program, kind='program')
            report['members'][0]['team_id'] = program.pk
            apply_discovery(self.conference, report)
        self.assertEqual(Coach.objects.get(real_team=program, kind='program').pk, coach.pk)
        self.assertEqual(ConferenceMembership.objects.get(team=program).season, 2027)

    def test_commissioner_can_assign_and_drop_another_team_staff_with_tenant_guards(self):
        sync_program_coaches(season=2026)
        coach = Coach.objects.get(kind='program')
        add = reverse('competition:coach_action', args=[self.league.pk, coach.pk, 'add'])
        drop = reverse('competition:coach_action', args=[self.league.pk, coach.pk, 'drop'])
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(add, {'team_id': self.away.pk}).status_code, 302)
        self.assertEqual(CoachRosterEntry.objects.get(released_at__isnull=True).team, self.away)
        self.assertEqual(self.client.post(drop, {'team_id': self.away.pk}).status_code, 302)
        self.assertFalse(CoachRosterEntry.objects.filter(released_at__isnull=True).exists())
        other = League.objects.create(name='Other league', commissioner=self.owner, season=2026, status='active')
        foreign = Team.objects.create(league=other, owner=self.owner, name='Foreign team')
        self.assertEqual(self.client.post(add, {'team_id': foreign.pk}).status_code, 403)
        self.client.force_login(self.friend)
        self.assertEqual(self.client.post(add, {'team_id': self.home.pk}).status_code, 403)
        self.assertEqual(self.client.post(add, {'team_id': foreign.pk}).status_code, 403)
        self.assertFalse(CoachRosterEntry.objects.filter(released_at__isnull=True).exists())

    def test_sample_current_program_cannot_enter_real_pools_through_bad_annual_membership(self):
        player = Player.objects.create(real_team=self.program, first_name='Fixture', last_name='Player', position='IF', season=2026)
        named = Coach.objects.create(real_team=self.program, first_name='Fixture', last_name='Coach')
        sample = Conference.objects.create(name='Demo catalog', slug='staff-demo', is_sample=True)
        self.program.conference = sample; self.program.save(update_fields=['conference'])
        self.assertEqual(sync_program_coaches(season=2026)['created'], 0)
        self.assertFalse(services.eligible_players(self.league).exists())
        self.assertFalse(services.eligible_coaches(self.league).exists())
        program_coach = Coach.objects.create(real_team=self.program, kind='program')
        self.assertFalse(services.eligible_coaches(self.league).exists())
        demo = League.objects.create(name='Demo fixture', commissioner=self.owner, season=2026)
        demo.conferences.add(sample)
        ConferenceMembership.objects.filter(team=self.program, season=2026).update(conference=sample)
        self.assertEqual(list(services.eligible_players(demo)), [player])
        self.assertEqual(list(services.eligible_coaches(demo)), [program_coach])
        self.assertTrue(Coach.objects.filter(pk=named.pk, kind='person').exists())
