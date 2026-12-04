import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from league.models import Coach, Conference, ConferenceMembership, RealGame, RealTeam
from . import operations, scoring, services
from .models import CoachRosterEntry, Week
from .operations_models import default_features


class CoachFlagTests(TestCase):
    @patch('django.utils.timezone.now')
    def test_disabling_coaches_preserves_locked_week_and_removes_future_coach(self, now):
        now.return_value = timezone.make_aware(datetime.datetime(2026, 12, 4, 12))
        owner = get_user_model().objects.create_user(username='coach-control')
        conference = Conference.objects.create(name='Source Conference', slug='coach-source')
        home = RealTeam.objects.create(name='Home School', abbreviation='HOM', conference=conference)
        ConferenceMembership.objects.create(team=home, conference=conference, season=2026, sport='baseball')
        away = RealTeam.objects.create(name='Away School', abbreviation='AWA')
        league = services.create_league(actor=owner, name='Friends', season=2026,
                                       conference_ids=[conference.pk], team_name='Team')
        team = league.teams.get()
        coach = Coach.objects.create(real_team=home, first_name='Pat', last_name='Coach')
        entry = CoachRosterEntry.objects.create(league=league, team=team, coach=coach,
            acquired_at=timezone.make_aware(datetime.datetime(2026, 2, 1)))
        past = Week.objects.create(league=league, number=1, start_date=datetime.date(2026, 3, 2), end_date=datetime.date(2026, 3, 8))
        future = Week.objects.create(league=league, number=2, start_date=datetime.date(2026, 12, 7), end_date=datetime.date(2026, 12, 13))
        RealGame.objects.create(date=datetime.date(2026, 3, 3), home_team=home, away_team=away, winner=home)
        RealGame.objects.create(date=datetime.date(2026, 12, 8), home_team=home, away_team=away, winner=home)
        flags = default_features()
        flags['coaches'] = False
        operations.update_policy(league, actor=owner, roster_locked=False, features=flags, reason='Play without coaches next week')
        entry.refresh_from_db()
        past.refresh_from_db()
        self.assertIsNotNone(entry.released_at)
        self.assertIsNotNone(past.locked_at)
        self.assertEqual(scoring.team_week_points(team, past), 5)
        self.assertEqual(scoring.team_week_points(team, future), 0)
        with self.assertRaises(ValidationError):
            services.add_coach(team, coach, actor=owner)
