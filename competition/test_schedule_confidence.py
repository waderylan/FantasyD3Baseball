"""Schedule deduplication requires current, complete fixture evidence."""
import datetime as dt
import json

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from league.api_views import ingest_schedule
from league.ingestion import store_schedule
from league.models import Conference, ScheduledGame
from .models import League, Team


@override_settings(INGEST_SECRET='schedule-confidence-secret')
class ScheduleConfidenceTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username='schedule-confidence')
        self.first = Conference.objects.create(name='First', slug='first')
        self.second = Conference.objects.create(name='Second', slug='second')
        self.league = League.objects.create(name='Review', season=2026, commissioner=self.owner)
        self.league.conferences.set([self.first, self.second])
        Team.objects.create(league=self.league, owner=self.owner, name='Owner')
        self.client.force_login(self.owner)
        self.url = reverse('competition:games', args=[self.league.pk])

    def row(self, *, conference=None, **changes):
        conference = conference or self.first
        values = {'conference': conference, 'source_event_id': f'{conference.slug}:baseball:1', 'sport': 'baseball',
            'date': dt.date(2026, 3, 2), 'home_team_name': 'Home', 'away_team_name': 'Away', 'game_time': '1:00 PM',
            'status': 'FINAL', 'home_score': 3, 'away_score': 1,
            'start_time_utc': dt.datetime(2026, 3, 2, 18, tzinfo=dt.timezone.utc),
            'source_details': {'display_fixture_key': 'v1:' + 'a' * 64, 'event_id': 'retained-source-id'}}
        return ScheduledGame.objects.create(**{**values, **changes})

    def count(self, **query):
        response = self.client.get(self.url, query)
        self.assertEqual(response.status_code, 200)
        return response.context['schedule_page'].paginator.count

    def payload(self, row, **changes):
        return {**{field: getattr(row, field) for field in ('source_event_id', 'sport', 'home_team_name', 'away_team_name',
            'status', 'home_score', 'away_score', 'game_time', 'game_number')}, 'conference': row.conference.slug,
            'date': row.date.isoformat(), **changes}

    def post(self, payload):
        request = RequestFactory().post('/api/ingest/schedule/', data=json.dumps({'schedule': [payload]}),
            content_type='application/json', HTTP_AUTHORIZATION='Bearer schedule-confidence-secret')
        return ingest_schedule(request)

    def test_verified_reversed_home_away_presentation_still_deduplicates(self):
        self.row()
        self.row(conference=self.second, home_team_name='Away', away_team_name='Home', home_score=1, away_score=3)
        self.assertEqual(self.count(), 1)
        self.assertEqual(ScheduledGame.objects.count(), 2)

    def test_stale_key_cannot_hide_conflicting_current_fixture_facts(self):
        for changes in ({'home_score': 5}, {'date': dt.date(2026, 3, 3)}, {'game_number': 2},
                {'start_time_utc': dt.datetime(2026, 3, 2, 20, tzinfo=dt.timezone.utc)}):
            with self.subTest(changes=changes):
                ScheduledGame.objects.all().delete()
                self.row()
                self.row(conference=self.second, **changes)
                self.assertEqual(self.count(), 2)

    def test_unverified_or_incomplete_keys_do_not_merge_rows(self):
        for changes in ({'source_details': {'display_fixture_key': 'invented-key'}}, {'start_time_utc': None},
                {'home_score': None}, {'status': 'UPCOMING'}, {'source_details': {'display_fixture_key': {'not': 'a key'}}}):
            with self.subTest(changes=changes):
                ScheduledGame.objects.all().delete()
                self.row(**changes)
                self.row(conference=self.second, **changes)
                self.assertEqual(self.count(), 2)

    def test_removed_source_rows_remain_individually_visible_when_requested(self):
        self.row(status='REMOVED')
        self.row(conference=self.second, status='REMOVED')
        self.assertEqual(self.count(status='REMOVED'), 2)

    def test_legacy_api_fact_change_invalidates_only_the_old_display_key(self):
        row = self.row()
        response = self.post(self.payload(row, home_score=5))
        self.assertEqual(response.status_code, 200, response.content)
        row.refresh_from_db()
        self.assertNotIn('display_fixture_key', row.source_details)
        self.assertEqual(row.source_details['event_id'], 'retained-source-id')

    def test_unchanged_api_update_or_new_source_metadata_preserves_valid_keys(self):
        row = self.row()
        self.assertEqual(self.post(self.payload(row)).status_code, 200)
        row.refresh_from_db()
        self.assertEqual(row.source_details['display_fixture_key'], 'v1:' + 'a' * 64)
        self.assertEqual(self.post(self.payload(row, home_score=5, source_details={'display_fixture_key': 'v1:' + 'b' * 64})).status_code, 200)
        row.refresh_from_db()
        self.assertEqual(row.source_details['display_fixture_key'], 'v1:' + 'b' * 64)

    def test_legacy_store_update_also_invalidates_old_display_evidence(self):
        row = self.row()
        payload = self.payload(row, away_score=2)
        payload.pop('conference')
        payload['date'] = row.date
        store_schedule(self.first, [payload])
        row.refresh_from_db()
        self.assertNotIn('display_fixture_key', row.source_details)
        self.assertEqual(row.source_details['event_id'], 'retained-source-id')

    def test_api_replay_cannot_restore_a_quarantined_source_key(self):
        key = 'v1:' + 'a' * 64
        marker = {'event': 'first:baseball:1', 'error': 'School identity conflict', 'blocked_display_keys': [key]}
        row = self.row(source_details={'identity_quarantine': marker, 'event_id': 'kept'})
        response = self.post(self.payload(row, source_details={'display_fixture_key': key, 'event_id': 'old export'}))
        self.assertEqual(response.status_code, 200)
        row.refresh_from_db()
        self.assertNotIn('display_fixture_key', row.source_details)
        self.assertEqual(row.source_details['identity_quarantine'], marker)
        self.row(conference=self.second)
        self.assertEqual(self.count(), 2)
