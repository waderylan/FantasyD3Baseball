"""Verified annual summaries never relabel rosters or reveal future seasons."""
import datetime as dt
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.utils import timezone

from fantasy_baseball import clock
from .careers import career_statistics, link_career_players, previous_season_statistics
from .models import Conference, Player, PlayerCareerLink, PlayerCareerSeason, RealTeam


class CareerSummaryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = RealTeam.objects.create(name='Published School', abbreviation='PUB', sport='baseball',
            roster_url='https://school.example/sports/baseball/roster/{season}')
        cls.player = Player.objects.create(first_name='Caleb', last_name='Miller', real_team=cls.school,
            season=2026, position='C', source_id='18733', source_url='https://school.example/sports/baseball/roster/caleb/18733')

    def snapshot(self, season=2025):
        return PlayerCareerSeason.objects.create(player=self.player, season=season, source_player_id='18090',
            publisher='sidearm', school_name=self.school.name,
            hitting={'games': 40, 'ab': 149, 'hits': 43, 'doubles': 6, 'triples': 3, 'hr': 7,
                'runs': 38, 'rbi': 27, 'bb': 20, 'so': 31, 'hbp': 11, 'sb': 23, 'cs': 2,
                'sac_flies': 2, 'sac_bunts': 0, 'plate_appearances': 182},
            source_url='https://school.example/services/career', bio_source_url=self.player.source_url,
            source_sha256='a' * 64, bio_sha256='b' * 64, retrieved_at=timezone.now())

    def test_previous_year_summary_does_not_require_a_fabricated_player_or_membership(self):
        self.snapshot()
        with clock.bind(timezone.make_aware(dt.datetime(2026, 2, 1))):
            row = previous_season_statistics([self.player])[self.player.pk]
        self.assertIsNone(row['player'])
        self.assertTrue(row['summary_only'])
        self.assertEqual(row['hitting']['games'], 40)
        self.assertEqual(row['hitting']['average'], Decimal(43) / 149)
        self.assertEqual(Player.objects.count(), 1)

    def test_current_and_future_summary_totals_are_never_revealed_in_a_simulated_year(self):
        self.snapshot(2025)
        self.snapshot(2026)
        with clock.bind(timezone.make_aware(dt.datetime(2025, 4, 1))):
            self.assertEqual(previous_season_statistics([self.player])[self.player.pk]['hitting'], {})
            self.assertEqual(career_statistics(self.player), [])
        with clock.bind(timezone.make_aware(dt.datetime(2026, 4, 1))):
            self.assertEqual([row['season'] for row in career_statistics(self.player)], [2025])

    def test_explicit_transfer_link_preserves_ids_and_is_audited(self):
        other_school = RealTeam.objects.create(name='Prior School', abbreviation='OLD', sport='baseball',
            roster_url='https://prior.example/roster')
        old = Player.objects.create(first_name='Published', last_name='Nickname', real_team=other_school,
            season=2025, source_id='official-old', position='C')
        link = link_career_players(self.player, old, source_url=self.player.source_url,
            source_sha256='c' * 64, evidence='The captured official biography explicitly identifies the prior roster record.')
        self.assertEqual({link.player_id, link.other_player_id}, {self.player.pk, old.pk})
        from competition.models import SiteAudit
        self.assertEqual(SiteAudit.objects.get(action='career_identity_link').after['source_sha256'], 'c' * 64)
        stranger = get_user_model().objects.create_user('league-manager')
        with self.assertRaises(PermissionDenied):
            link_career_players(self.player, old, source_url=self.player.source_url, source_sha256='c' * 64,
                evidence='Same evidence cannot grant a league manager source editing rights.', actor=stranger)
        duplicate_year = Player.objects.create(first_name='Other', last_name='Athlete', real_team=other_school,
            season=2025, source_id='different-old', position='C')
        with self.assertRaises(ValidationError):
            link_career_players(self.player, duplicate_year, source_url=self.player.source_url,
                source_sha256='d' * 64, evidence='A second identity in the same season must be rejected.')

    def test_source_school_label_does_not_invent_a_school_link_or_accept_nonfinite_rates(self):
        snapshot = self.snapshot()
        snapshot.school_name = 'Another institution published in the source'
        snapshot.hitting['sac_flies'] = None
        snapshot.hitting['published_rates'] = {'obp': 'NaN'}
        snapshot.save()
        row = career_statistics(self.player)[0]
        self.assertIsNone(row['school'])
        self.assertIsNone(row['hitting']['obp'])

    def test_sample_players_cannot_join_real_identity_groups(self):
        sample = Conference.objects.create(name='Fictional sample', slug='sample', is_sample=True)
        school = RealTeam.objects.create(name='Fictional', abbreviation='FAKE', sport='baseball', conference=sample)
        other = Player.objects.create(first_name='Caleb', last_name='Miller', real_team=school, season=2025, position='C')
        with self.assertRaises(ValidationError):
            link_career_players(self.player, other, source_url=self.player.source_url,
                source_sha256='c' * 64, evidence='A shared name cannot allow sample athletes into real careers.')

    def test_conflicting_linked_anchor_summaries_remain_visible_without_a_chosen_score(self):
        self.snapshot()
        prior = Player.objects.create(first_name='Caleb', last_name='Miller', real_team=self.school,
            season=2024, source_id='17208', position='C')
        link_career_players(self.player, prior, source_url=self.player.source_url,
            source_sha256='c' * 64, evidence='Official historical roster controls explicitly link these source identities.')
        PlayerCareerSeason.objects.create(player=prior, season=2025, publisher='sidearm', school_name=self.school.name,
            hitting={'games': 40, 'ab': 149, 'hits': 44}, source_url='https://school.example/other-source',
            bio_source_url=self.player.source_url, source_sha256='e' * 64, bio_sha256='f' * 64, retrieved_at=timezone.now())
        row = previous_season_statistics([self.player])[self.player.pk]
        self.assertTrue(row['source_conflict'])
        self.assertEqual(row['hitting'], {})

    def test_previous_season_read_count_does_not_grow_with_linked_draft_players(self):
        people = []
        for index in range(25):
            current = Player.objects.create(first_name=f'Current{index}', last_name='Athlete', real_team=self.school,
                season=2026, source_id=f'current-{index}', position='IF')
            prior = Player.objects.create(first_name=f'Prior{index}', last_name='Athlete', real_team=self.school,
                season=2025, source_id=f'prior-{index}', position='IF')
            first, second = sorted([current.pk, prior.pk])
            PlayerCareerLink.objects.create(player_id=first, other_player_id=second,
                source_url=self.player.source_url, source_sha256='a' * 64, evidence='Synthetic verified identity fixture for bounded-query testing.')
            people.append(current)
        with CaptureQueriesContext(connection) as one:
            previous_season_statistics(people[:1])
        with CaptureQueriesContext(connection) as many:
            previous_season_statistics(people)
        self.assertLessEqual(len(many), len(one) + 1)
