import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from league.models import Conference, ConferenceMembership, Player, RealGame, RealTeam, ScheduledGame
from .models import League, Team


class CollegeScheduleTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='schedule-owner')
        self.conference = Conference.objects.create(slug='schedule-source', name='Schedule source')
        self.league = League.objects.create(name='Baseball', season=2026, sport='baseball', commissioner=self.user)
        self.league.conferences.add(self.conference)
        Team.objects.create(league=self.league, name='Owner', owner=self.user)
        self.url = reverse('competition:games', args=[self.league.pk])
        self.client.force_login(self.user)

    def fixture(self, key, **values):
        return ScheduledGame.objects.create(conference=self.conference, sport='baseball',
            date=values.pop('date', datetime.date(2026, 3, 2)), source_event_id=key,
            home_team_name=key, away_team_name='Opponent', **values)

    def test_schedule_is_paginated_past_one_hundred_and_stays_in_sport_year_and_conference(self):
        for number in range(125):
            self.fixture(f'baseball-{number}')
        softball = self.fixture('SOFTBALL_ONLY')
        softball.sport = 'softball'
        softball.save(update_fields=['sport'])
        other = self.fixture('OTHER_CONFERENCE')
        other.conference = Conference.objects.create(slug='other', name='Other')
        other.save(update_fields=['conference'])
        self.fixture('OTHER_YEAR', date=datetime.date(2027, 3, 2))
        response = self.client.get(self.url, {'schedule_page': 3})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['schedule_page'].paginator.count, 125)
        self.assertEqual(len(response.context['schedule_page']), 25)
        self.assertContains(response, 'baseball-124')
        for marker in ('SOFTBALL_ONLY', 'OTHER_CONFERENCE', 'OTHER_YEAR'):
            self.assertNotContains(response, marker)

    def test_date_status_and_removed_event_filters(self):
        school = RealTeam.objects.create(name='Selected school', abbreviation='SEL', conference=self.conference)
        other = RealTeam.objects.create(name='Opponent school', abbreviation='OPP')
        ConferenceMembership.objects.create(team=school, conference=self.conference, season=2026, sport='baseball')
        Player.objects.create(real_team=school, first_name='Real', last_name='Player', season=2026, position='IF')
        RealGame.objects.create(home_team=school, away_team=other, date=datetime.date(2026, 4, 3))
        self.fixture('old-final', status='FINAL', away_score=1, home_score=2)
        self.fixture('postponed', status='POSTPONED', date=datetime.date(2026, 4, 3))
        self.fixture('removed', status='REMOVED', date=datetime.date(2026, 4, 3))
        response = self.client.get(self.url)
        self.assertEqual(response.context['schedule_page'].paginator.count, 2)
        self.assertEqual(response.context['page'].paginator.count, 1)
        response = self.client.get(self.url, {'date_from': '2026-04-01', 'date_to': '2026-04-30', 'status': 'POSTPONED'})
        self.assertEqual([game.home_team_name for game in response.context['schedule_page']], ['postponed'])
        self.assertEqual(response.context['page'].paginator.count, 0)

    def test_invalid_date_range_is_reported_without_showing_unfiltered_games(self):
        self.fixture('should-not-appear')
        for query in ({'date_from': 'not-a-date'}, {'date_from': '2026-05-01', 'date_to': '2026-03-01'}):
            response = self.client.get(self.url, query)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context['filter_form'].errors)
            self.assertEqual(response.context['schedule_page'].paginator.count, 0)

    def test_shared_conference_games_deduplicate_before_pagination_without_merging_doubleheaders(self):
        other = Conference.objects.create(slug='second-source', name='Second source')
        self.league.conferences.add(other)
        for conference, prefix in [(self.conference, 'first'), (other, 'second')]:
            for number in range(60):
                ScheduledGame.objects.create(conference=conference, sport='baseball', date=datetime.date(2026, 3, 2),
                    source_event_id=f'{prefix}-{number}', home_team_name=f'Home {number}', away_team_name='Away',
                    status='FINAL', home_score=3, away_score=1,
                    start_time_utc=datetime.datetime(2026, 3, 2, 18, tzinfo=datetime.timezone.utc),
                    source_details={'display_fixture_key': f'v1:{number:064x}'})
        self.fixture('DH-second', game_number=2, status='FINAL', home_score=3, away_score=1,
                     start_time_utc=datetime.datetime(2026, 3, 2, 20, tzinfo=datetime.timezone.utc),
                     source_details={'display_fixture_key': 'v1:' + 'f' * 64})
        self.fixture('unknown-identity-one')
        self.fixture('unknown-identity-two')
        response = self.client.get(self.url, {'schedule_page': 2})
        self.assertEqual(response.context['schedule_page'].paginator.count, 63)
        self.assertEqual(len(response.context['schedule_page']), 13)
        self.assertEqual(ScheduledGame.objects.count(), 123)
