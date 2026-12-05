"""Exact program adoption preserves source and fantasy references."""
import datetime as dt
import io
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from competition.models import CoachLineup, CoachRosterEntry, League, SiteAudit, Team, Week
from league.catalog_discovery import apply_discovery
from league.models import Coach, Conference, ConferenceMembership, HittingGameLog, Player, RealGame, RealTeam
from league.program_onboarding import apply_program_plan, build_program_plan, references, resolve_program
from league.sources import SourceError


class ProgramOnboardingTests(TestCase):
    def setUp(self):
        self.conf = Conference.objects.create(name='SCIAC', slug='sciac', website_url='https://thesciac.org')
        self.actor = get_user_model().objects.create_user('meta', is_staff=True, is_superuser=True)
        self.spec = {'name': 'California Lutheran University', 'abbreviation': 'SCICLU', 'sport': 'baseball',
            'athletics_url': 'https://clusports.com', 'conference': self.conf, 'season': 2026,
            'aliases': ['Cal Lutheran', 'California Lutheran']}

    def test_setup_adopts_exact_external_alias_without_rewriting_any_related_identity(self):
        external = RealTeam.objects.create(name='Cal Lutheran', abbreviation='XEXTERNAL')
        other = RealTeam.objects.create(name='Opponent', abbreviation='OPP')
        player = Player.objects.create(real_team=external, first_name='Existing', last_name='Athlete',
            position='IF', season=2026, source_id='existing-42')
        game = RealGame.objects.create(date=dt.date(2026, 3, 7), home_team=external, away_team=other, winner=external)
        log = HittingGameLog.objects.create(game=game, player=player, ab=2, hits=1)
        person = Coach.objects.create(real_team=external, first_name='Existing', last_name='Coach')
        league = League.objects.create(name='Historical league', commissioner=self.actor, season=2026)
        team = Team.objects.create(league=league, owner=self.actor, name='Historical team')
        entry = CoachRosterEntry.objects.create(league=league, team=team, coach=person)
        week = Week.objects.create(league=league, number=1, start_date=dt.date(2026, 3, 2), end_date=dt.date(2026, 3, 8))
        snapshot = CoachLineup.objects.create(team=team, week=week, coach=person)
        saved = {model: list(model.objects.values()) for model in [Player, RealGame, HittingGameLog, CoachRosterEntry, CoachLineup]}
        with patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected HTTP')):
            call_command('setup_catalog', season=2026, sport='baseball', conference=['sciac'], stdout=io.StringIO())
            call_command('setup_catalog', season=2026, sport='baseball', conference=['sciac'], stdout=io.StringIO())
        external.refresh_from_db()
        self.assertEqual((external.name, external.abbreviation), ('California Lutheran University', 'SCICLU'))
        self.assertIn('Cal Lutheran', external.aliases); self.assertIn('XEXTERNAL', external.aliases)
        for model, rows in saved.items():
            self.assertEqual(list(model.objects.values()), rows)
        self.assertEqual(game.pk, log.game_id)
        self.assertEqual(entry.coach_id, snapshot.coach_id)
        self.assertEqual(RealTeam.objects.filter(abbreviation='SCICLU', sport='baseball').get().pk, external.pk)
        self.assertEqual(ConferenceMembership.objects.get(team=external).season, 2026)

    def test_wrong_campus_host_and_abbreviation_collisions_never_overwrite_another_school(self):
        wrong = RealTeam.objects.create(name=self.spec['name'], abbreviation='OLD', roster_url='https://other-campus.example/roster')
        with self.assertRaisesMessage(SourceError, 'conflicting official school host'):
            resolve_program(**self.spec)
        wrong.name = 'Different college'; wrong.abbreviation = 'SCICLU'; wrong.save()
        with self.assertRaises(SourceError):
            resolve_program(**self.spec)
        wrong.refresh_from_db(); self.assertEqual(wrong.name, 'Different college')

    def test_sports_remain_separate_and_an_explicit_other_sport_id_is_rejected(self):
        softball = RealTeam.objects.create(name=self.spec['name'], abbreviation='SCICLU', sport='softball')
        self.assertIsNone(resolve_program(**self.spec).pk)
        with self.assertRaisesMessage(SourceError, 'no longer matches'):
            resolve_program(**self.spec, existing_id=softball.pk)
        self.assertEqual(RealTeam.objects.count(), 1)

    def test_unqualified_campus_alias_does_not_adopt_a_different_verified_host(self):
        other = RealTeam.objects.create(name='Wheaton College', abbreviation='WHEATONIL',
            aliases=['Wheaton'], roster_url='https://athletics.wheaton.edu/sports/baseball/roster/{season}')
        spec = {**self.spec, 'name': 'Wheaton College (Mass.)', 'abbreviation': 'WHEATONMA',
            'athletics_url': 'https://wheatoncollegelyons.com', 'aliases': ['Wheaton']}
        self.assertIsNone(resolve_program(**spec).pk)
        with self.assertRaises(SourceError):
            resolve_program(**spec, existing_id=other.pk)
        other.refresh_from_db(); self.assertEqual(other.abbreviation, 'WHEATONIL')

    def test_explicit_verified_future_realignment_retains_prior_annual_membership(self):
        old = Conference.objects.create(name='Prior conference', slug='prior')
        team = RealTeam.objects.create(name=self.spec['name'], abbreviation='XOLD', conference=old,
            roster_url='https://clusports.com/sports/baseball/roster/{season}')
        membership = ConferenceMembership.objects.create(team=team, conference=old, season=2025, sport='baseball')
        self.assertEqual(resolve_program(**self.spec, existing_id=team.pk).pk, team.pk)
        with self.assertRaisesMessage(SourceError, 'already configured'):
            resolve_program(**self.spec)
        membership.refresh_from_db(); self.assertEqual((membership.season, membership.conference_id), (2025, old.pk))

    def test_existing_matching_annual_membership_is_authoritative_over_current_label(self):
        other = Conference.objects.create(name='Other season', slug='other-season')
        team = RealTeam.objects.create(name=self.spec['name'], abbreviation='SCICLU', conference=other)
        ConferenceMembership.objects.create(team=team, conference=self.conf, season=2026, sport='baseball')
        ConferenceMembership.objects.create(team=team, conference=other, season=2027, sport='baseball')
        self.assertEqual(resolve_program(**self.spec).pk, team.pk)

    def test_polluted_stored_alias_and_multiple_exact_variants_fail_closed(self):
        first = RealTeam.objects.create(name='Other school', abbreviation='OTHER', aliases=['Cal Lutheran'])
        with self.assertRaisesMessage(SourceError, 'stored alias alone'):
            resolve_program(**self.spec)
        first.name = 'Cal Lutheran'; first.save()
        RealTeam.objects.create(name='California Lutheran', abbreviation='SECOND')
        with self.assertRaisesMessage(SourceError, 'Ambiguous verified program'):
            resolve_program(**self.spec)

    def test_conflicting_configured_membership_blocks_setup_and_rolls_back_other_programs(self):
        other = Conference.objects.create(name='Other', slug='other')
        existing = RealTeam.objects.create(name='Cal Lutheran', abbreviation='XOLD')
        ConferenceMembership.objects.create(team=existing, conference=other, season=2026, sport='baseball')
        before = list(RealTeam.objects.values())
        with self.assertRaises(CommandError):
            call_command('setup_catalog', season=2026, sport='baseball', conference=['sciac'], stdout=io.StringIO())
        self.assertEqual(list(RealTeam.objects.values()), before)
        self.assertFalse(ConferenceMembership.objects.filter(conference=self.conf).exists())

    def test_empty_duplicate_cleanup_is_audited_then_setup_preserves_the_keeper(self):
        keeper = RealTeam.objects.create(name='Claremont-Mudd-Scripps', abbreviation='XFIRST')
        removed = RealTeam.objects.create(name='Claremont-Mudd-Scripps Colleges', abbreviation='XSECOND')
        before = list(RealTeam.objects.values())
        plan = build_program_plan(season=2026, sport='baseball', conferences=['sciac'])
        self.assertEqual(len(plan['changes']), 1); self.assertFalse(plan['conflicts'])
        self.assertEqual(list(RealTeam.objects.values()), before)
        result = apply_program_plan(season=2026, sport='baseball', conferences=['sciac'], actor=self.actor)
        self.assertTrue(result['applied']); self.assertFalse(RealTeam.objects.filter(pk=removed.pk).exists())
        audit = SiteAudit.objects.get(action='catalog_program_reconciled')
        self.assertEqual(audit.after['kept_id'], keeper.pk)
        self.assertEqual({row['id'] for row in audit.before['rows']}, {keeper.pk, removed.pk})
        call_command('setup_catalog', season=2026, sport='baseball', conference=['sciac'], stdout=io.StringIO())
        self.assertEqual(RealTeam.objects.get(abbreviation='SCICMS').pk, keeper.pk)
        self.assertFalse(build_program_plan(season=2026, sport='baseball', conferences=['sciac'])['changes'])
        self.assertEqual(SiteAudit.objects.count(), 1)

    def test_unique_referenced_program_is_retained_and_never_has_references_transferred(self):
        empty = RealTeam.objects.create(name='Claremont-Mudd-Scripps', abbreviation='EMPTY')
        existing = RealTeam.objects.create(name='Claremont-Mudd-Scripps Colleges', abbreviation='USED')
        person = Coach.objects.create(real_team=existing, first_name='Named', last_name='Coach')
        self.assertTrue(references(existing))
        result = apply_program_plan(season=2026, sport='baseball', conferences=['sciac'], actor=self.actor)
        self.assertEqual(result['changes'][0]['keep_id'], existing.pk)
        self.assertFalse(RealTeam.objects.filter(pk=empty.pk).exists())
        person.refresh_from_db(); self.assertEqual(person.real_team_id, existing.pk)

    def test_two_referenced_variants_block_the_entire_cleanup(self):
        for name, abbr in [('Claremont-Mudd-Scripps', 'FIRST'), ('Claremont-Mudd-Scripps Colleges', 'SECOND')]:
            team = RealTeam.objects.create(name=name, abbreviation=abbr)
            Coach.objects.create(real_team=team, first_name='Named', last_name=abbr)
        plan = build_program_plan(season=2026, sport='baseball', conferences=['sciac'])
        self.assertEqual(len(plan['conflicts']), 1)
        with self.assertRaises(SourceError):
            apply_program_plan(season=2026, sport='baseball', conferences=['sciac'], actor=self.actor)
        self.assertEqual(RealTeam.objects.count(), 2); self.assertFalse(SiteAudit.objects.exists())

    def test_audit_failure_and_non_meta_actor_cannot_delete_any_placeholder(self):
        RealTeam.objects.create(name='Claremont-Mudd-Scripps', abbreviation='FIRST')
        RealTeam.objects.create(name='Claremont-Mudd-Scripps Colleges', abbreviation='SECOND')
        self.actor.is_staff = False; self.actor.save()
        with self.assertRaises(PermissionDenied):
            apply_program_plan(season=2026, sport='baseball', conferences=['sciac'], actor=self.actor)
        self.actor.is_staff = True; self.actor.save()
        with patch.object(SiteAudit.objects, 'create', side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError):
                apply_program_plan(season=2026, sport='baseball', conferences=['sciac'], actor=self.actor)
        self.assertEqual(RealTeam.objects.count(), 2); self.assertFalse(SiteAudit.objects.exists())

    def test_discovery_rechecks_an_external_row_instead_of_creating_a_duplicate(self):
        external = RealTeam.objects.create(name='California Lutheran', abbreviation='XOLD', sport='softball')
        record = {'first_name': 'Fixture', 'last_name': 'Athlete', 'season': 2027, 'position': 'IF',
            'class_year': 'FY', 'source_id': '42', 'source_url': 'https://clusports.com/sports/softball/roster/fixture/42', 'photo_url': ''}
        report = {'failures': 0, 'removed_team_ids': [], 'season': 2027, 'sport': 'softball',
            'standings_url': 'https://thesciac.org/standings.aspx?path=softball&year=2027',
            'members': [{'status': 'ready', 'team_id': None, 'name': 'California Lutheran University',
                'abbreviation': 'NEWCLU', 'aliases': ['California Lutheran'], 'logo_url': '',
                'roster': {'url': 'https://clusports.com/sports/softball/roster/2027', 'records': [record]}}]}
        apply_discovery(self.conf, report)
        self.assertEqual(RealTeam.objects.count(), 1)
        self.assertEqual(Player.objects.get().real_team_id, external.pk)
        self.assertEqual(ConferenceMembership.objects.get().season, 2027)
