"""Annual program history must not become unverified future eligibility."""
import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from league.models import Coach, Conference, ConferenceMembership, Player, RealTeam
from competition.models import League
from competition.services import eligible_coaches, eligible_players


class SeasonPoolBoundaryTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user('pool-owner')
        self.first = Conference.objects.create(name='First conference', slug='first')
        self.second = Conference.objects.create(name='Second conference', slug='second')
        self.program = RealTeam.objects.create(name='Program', abbreviation='PROGRAM', sport='baseball', conference=self.first)
        self.old = Player.objects.create(real_team=self.program, first_name='Old', last_name='Player', season=2026, position='IF')
        self.future = Player.objects.create(real_team=self.program, first_name='Future', last_name='Player', season=2027, position='IF')
        self.coach = Coach.objects.create(real_team=self.program, first_name='Program', last_name='Coach')

    def league(self, season, conference=None, sport='baseball'):
        league = League.objects.create(name=f'{season} {sport} pool', commissioner=self.owner, season=season, sport=sport)
        league.conferences.add(conference or self.first)
        return league

    def assert_pool(self, league, players, coaches):
        self.assertEqual(set(eligible_players(league).values_list('pk', flat=True)), {p.pk for p in players})
        self.assertEqual(set(eligible_coaches(league).values_list('pk', flat=True)), {c.pk for c in coaches})

    def test_2026_membership_does_not_supply_unverified_2027_players_or_coaches(self):
        ConferenceMembership.objects.create(team=self.program, conference=self.first, season=2026, sport='baseball')
        self.assert_pool(self.league(2026), [self.old], [self.coach])
        self.assert_pool(self.league(2027), [], [])

    def test_explicit_realignment_overrides_the_single_conference_field(self):
        ConferenceMembership.objects.create(team=self.program, conference=self.first, season=2026, sport='baseball')
        ConferenceMembership.objects.create(team=self.program, conference=self.second, season=2027, sport='baseball')
        self.assert_pool(self.league(2027, self.first), [], [])
        self.assert_pool(self.league(2027, self.second), [self.future], [self.coach])
        self.assert_pool(self.league(2026, self.first), [self.old], [self.coach])

    def test_any_annual_history_disables_legacy_fallback_even_when_sport_is_inconsistent(self):
        ConferenceMembership.objects.create(team=self.program, conference=self.first, season=2026, sport='softball')
        self.assert_pool(self.league(2026), [], [])
        self.assert_pool(self.league(2027), [], [])

    def test_unconfigured_programs_require_an_explicit_annual_membership(self):
        self.assert_pool(self.league(2027), [], [])
        ConferenceMembership.objects.create(team=self.program, conference=self.second, season=2028, sport='baseball')
        self.assert_pool(self.league(2027), [], [])
        ConferenceMembership.objects.create(team=self.program, conference=self.first, season=2027, sport='baseball')
        self.assert_pool(self.league(2027), [self.future], [self.coach])

    def test_sport_and_pending_position_boundaries_remain_in_force(self):
        softball = RealTeam.objects.create(name='Program', abbreviation='PROGRAM', sport='softball', conference=self.first)
        batter = Player.objects.create(real_team=softball, first_name='Softball', last_name='Player', season=2026, position='IF')
        coach = Coach.objects.create(real_team=softball, first_name='Softball', last_name='Coach')
        for team, sport in [(self.program, 'baseball'), (softball, 'softball')]:
            ConferenceMembership.objects.create(team=team, conference=self.first, season=2026, sport=sport)
        self.assert_pool(self.league(2026), [self.old], [self.coach])
        self.assert_pool(self.league(2026, sport='softball'), [batter], [coach])
        self.old.position = 'UNK'; self.old.save(update_fields=['position'])
        self.assert_pool(self.league(2026), [], [self.coach])


class VerifiedProgramPoolTests(TestCase):
    def test_all_210_verified_2026_programs_keep_their_pool_without_becoming_2027_members(self):
        call_command('setup_catalog', season=2026, sport='all', stdout=io.StringIO())
        programs = list(RealTeam.objects.filter(conference_memberships__season=2026).distinct())
        self.assertEqual(len(programs), 210)
        owner = get_user_model().objects.create_user('verified-pools')
        for program in programs:
            for season in (2026, 2027):
                Player.objects.create(real_team=program, first_name='Fixture', last_name=str(season),
                                      season=season, source_id=f'fixture-{season}', position='IF')
            Coach.objects.create(real_team=program, first_name='Fixture', last_name='Coach')
        for sport, expected in [('baseball', 105), ('softball', 105)]:
            for season in (2026, 2027):
                league = League.objects.create(name=f'{season} {sport}', commissioner=owner, season=season, sport=sport)
                league.conferences.set(Conference.objects.filter(is_sample=False))
                self.assertEqual(eligible_players(league).count(), expected if season == 2026 else 0)
                self.assertEqual(eligible_coaches(league).count(), expected if season == 2026 else 0)
