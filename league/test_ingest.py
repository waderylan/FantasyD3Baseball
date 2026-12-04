import copy
import datetime
import io
import json
from unittest.mock import patch

from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from league import api_views
from league.models import Conference, ConferenceMembership, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam, ScheduledGame
from league.transport import ingest_url, post_payload


@override_settings(INGEST_SECRET='integration-secret')
class IngestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.conference = Conference.objects.create(name='Test Conference', slug='test')
        cls.home = RealTeam.objects.create(name='Home', abbreviation='HOM', conference=cls.conference)
        cls.away = RealTeam.objects.create(name='Away', abbreviation='AWY', conference=cls.conference)
        cls.other = RealTeam.objects.create(name='Other', abbreviation='OTH', conference=cls.conference)
        cls.player = Player.objects.create(first_name='Sam', last_name='Walker III', position='IF', real_team=cls.home, season=2026)
        cls.pitcher = Player.objects.create(first_name='Alex', last_name='Arm', position='P', real_team=cls.away, season=2026)

    def setUp(self):
        self.factory = RequestFactory()

    def log(self, player, pitching=False):
        result = {'player_first_name': player.first_name, 'player_last_name': player.last_name,
                  'player_team': player.real_team.abbreviation, 'player_season': player.season}
        result.update(dict.fromkeys(api_views.PITCHING_FIELDS if pitching else api_views.HITTING_FIELDS, 0))
        if pitching:
            result.update(dict.fromkeys(api_views.DECISION_FIELDS, False))
        return result

    def payload(self):
        return {'games': [{'date': '2026-03-20', 'home_team': 'HOM', 'away_team': 'AWY', 'game_number': 1,
                           'source_url': 'https://example.org/box%20score?id=123', 'replace_logs': True,
                           'hitting_logs': [self.log(self.player)], 'pitching_logs': [self.log(self.pitcher, True)]}]}

    def post(self, payload, view=api_views.ingest, token='integration-secret'):
        request = self.factory.post('/api/ingest/', data=json.dumps(payload), content_type='application/json',
                                    HTTP_AUTHORIZATION=f'Bearer {token}')
        return view(request)

    def assertRejected(self, payload, expected=400):
        response = self.post(payload)
        self.assertEqual(response.status_code, expected, response.content)
        self.assertEqual(RealGame.objects.count(), 0)
        self.assertEqual(HittingGameLog.objects.count(), 0)
        self.assertEqual(PitchingGameLog.objects.count(), 0)

    def test_authentication_and_method(self):
        self.assertEqual(self.post(self.payload(), token='incorrect').status_code, 401)
        self.assertEqual(api_views.ingest(self.factory.get('/api/ingest/')).status_code, 405)
        with override_settings(INGEST_SECRET=''):
            self.assertEqual(self.post(self.payload()).status_code, 503)

    def test_invalid_json_and_wrong_content_type(self):
        for body in ('{"games": NaN}', '{"games": [], "games": []}', '\ud800'):
            request = self.factory.post('/api/ingest/', data=body.encode('utf-8', errors='surrogatepass'),
                                        content_type='application/json', HTTP_AUTHORIZATION='Bearer integration-secret')
            self.assertEqual(api_views.ingest(request).status_code, 400)
        request = self.factory.post('/api/ingest/', data='{}', content_type='text/plain',
                                    HTTP_AUTHORIZATION='Bearer integration-secret')
        self.assertEqual(api_views.ingest(request).status_code, 415)

    def test_import_and_repeat_are_idempotent(self):
        for _ in range(2):
            self.assertEqual(self.post(self.payload()).status_code, 200)
        self.assertEqual(RealGame.objects.count(), 1)
        self.assertEqual(HittingGameLog.objects.count(), 1)
        self.assertEqual(PitchingGameLog.objects.count(), 1)

    def test_different_source_alias_updates_same_natural_game(self):
        self.assertEqual(self.post(self.payload()).status_code, 200)
        payload = self.payload()
        payload['games'][0]['source_url'] = 'https://different.org/game/123'
        self.assertEqual(self.post(payload).status_code, 200)
        self.assertEqual(RealGame.objects.count(), 1)

    def test_reversed_fixture_cannot_create_a_second_game_or_bypass_batch_identity(self):
        payload = self.payload()
        reversed_game = copy.deepcopy(payload['games'][0])
        reversed_game.update(home_team='AWY', away_team='HOM', source_url='https://mirror.example.org/box/123')
        payload['games'].append(reversed_game)
        self.assertRejected(payload)
        self.assertEqual(self.post(self.payload()).status_code, 200)
        self.assertEqual(self.post({'games': [reversed_game]}).status_code, 400)
        self.assertEqual(RealGame.objects.count(), 1)

    def test_source_id_disambiguates_same_named_players_and_survives_name_changes(self):
        self.player.source_id = 'official-123'
        self.player.save(update_fields=['source_id'])
        Player.objects.create(real_team=self.home, season=2026, first_name=self.player.first_name,
            last_name=self.player.last_name, position='IF', source_id='official-456')
        payload = self.payload()
        self.assertRejected(payload)
        log = payload['games'][0]['hitting_logs'][0]
        log.update(player_source_id='official-123', player_first_name='Published nickname')
        self.assertEqual(self.post(payload).status_code, 200)
        self.assertEqual(HittingGameLog.objects.get().player_id, self.player.pk)
        output = io.StringIO()
        call_command('export_stats', start_date='2026-03-01', end_date='2026-03-31', stdout=output)
        exported = json.loads(output.getvalue())['games'][0]['hitting_logs'][0]
        self.assertEqual(exported['player_source_id'], 'official-123')

    def test_supplied_source_id_never_falls_back_to_name_or_another_sport(self):
        self.player.source_id = 'right-id'
        self.player.save(update_fields=['source_id'])
        payload = self.payload()
        payload['games'][0]['hitting_logs'][0]['player_source_id'] = 'wrong-id'
        self.assertRejected(payload)

    def test_source_url_cannot_move_game_or_merge_doubleheader(self):
        self.assertEqual(self.post(self.payload()).status_code, 200)
        payload = self.payload()
        payload['games'][0]['game_number'] = 2
        self.assertEqual(self.post(payload).status_code, 400)
        self.assertEqual(RealGame.objects.get().game_number, 1)

    def test_identical_doubleheader_stat_lines_are_distinct(self):
        payload = self.payload()
        second = copy.deepcopy(payload['games'][0])
        second.update(game_number=2, source_url='https://example.org/box%20score?id=124')
        payload['games'].append(second)
        self.assertEqual(self.post(payload).status_code, 200)
        self.assertEqual(RealGame.objects.count(), 2)

    def test_bad_later_record_rolls_back_entire_batch(self):
        payload = self.payload()
        second = copy.deepcopy(payload['games'][0])
        second.update(game_number=2, source_url='https://example.org/game/124')
        second['hitting_logs'][0]['hits'] = 'bad'
        payload['games'].append(second)
        self.assertRejected(payload)

    def test_bad_later_database_identity_rolls_back_prior_writes(self):
        original = RealGame.objects.create(date=datetime.date(2026, 3, 21), home_team=self.home, away_team=self.away,
                                           source_url='https://example.org/existing')
        payload = self.payload()
        second = copy.deepcopy(payload['games'][0])
        second.update(game_number=2, source_url=original.source_url)
        payload['games'].append(second)
        self.assertEqual(self.post(payload).status_code, 400)
        self.assertEqual(list(RealGame.objects.values_list('pk', flat=True)), [original.pk])
        self.assertEqual(HittingGameLog.objects.count(), 0)

    def test_rejects_nondictionary_records(self):
        for value in (None, 1, [], 'text'):
            with self.subTest(value=value):
                self.assertRejected({'games': [value]})

    def test_rejects_invalid_numbers_without_coercion(self):
        for value in (-1, True, 1.2, '2', None):
            with self.subTest(value=value):
                payload = self.payload()
                payload['games'][0]['hitting_logs'][0]['hits'] = value
                self.assertRejected(payload)

    def test_rejects_string_booleans(self):
        payload = self.payload()
        payload['games'][0]['pitching_logs'][0]['win'] = 'false'
        self.assertRejected(payload)

    def test_rejects_conflicting_pitcher_decisions_atomically(self):
        for decisions in (('win', 'loss'), ('win', 'save_game'), ('loss', 'save_game')):
            with self.subTest(decisions=decisions):
                payload = self.payload()
                for field in decisions:
                    payload['games'][0]['pitching_logs'][0][field] = True
                self.assertRejected(payload)

    def test_rejects_invalid_baseball_totals(self):
        for key, value in (('hits', 2), ('doubles', 1)):
            payload = self.payload()
            payload['games'][0]['hitting_logs'][0][key] = value
            self.assertRejected(payload)

    def test_rejects_unrelated_player_team(self):
        payload = self.payload()
        payload['games'][0]['hitting_logs'][0]['player_team'] = 'OTH'
        self.assertRejected(payload)

    def test_season_identity_selects_correct_player(self):
        previous = Player.objects.create(first_name=self.player.first_name, last_name=self.player.last_name,
                                         position='IF', real_team=self.home, season=2025)
        self.assertEqual(self.post(self.payload()).status_code, 200)
        self.assertEqual(HittingGameLog.objects.get().player_id, self.player.pk)
        self.assertFalse(HittingGameLog.objects.filter(player=previous).exists())

    def test_rejects_player_season_mismatch(self):
        payload = self.payload()
        payload['games'][0]['hitting_logs'][0]['player_season'] = 2025
        self.assertRejected(payload)

    def test_softball_and_baseball_abbreviations_resolve_separately(self):
        home = RealTeam.objects.create(name='Home', abbreviation='HOM', conference=self.conference, sport='softball')
        away = RealTeam.objects.create(name='Away', abbreviation='AWY', conference=self.conference, sport='softball')
        player = Player.objects.create(first_name=self.player.first_name, last_name=self.player.last_name,
                                        position='IF', real_team=home, season=2026)
        pitcher = Player.objects.create(first_name=self.pitcher.first_name, last_name=self.pitcher.last_name,
                                         position='P', real_team=away, season=2026)
        payload = self.payload()
        payload['sport'] = 'softball'
        self.assertEqual(self.post(payload).status_code, 200)
        game = RealGame.objects.get()
        self.assertEqual((game.home_team_id, game.away_team_id), (home.pk, away.pk))
        self.assertEqual(HittingGameLog.objects.get().player_id, player.pk)
        self.assertEqual(PitchingGameLog.objects.get().player_id, pitcher.pk)

    def test_rejects_unknown_sport(self):
        payload = self.payload()
        payload['sport'] = 'basketball'
        self.assertRejected(payload)

    def test_rejects_bad_dates_and_game_numbers(self):
        for key, value in (('date', '2026-02-30'), ('date', '20260320'), ('game_number', '1'), ('game_number', 0)):
            payload = self.payload()
            payload['games'][0][key] = value
            self.assertRejected(payload)

    def test_rejects_duplicate_player_logs(self):
        payload = self.payload()
        payload['games'][0]['hitting_logs'].append(copy.deepcopy(payload['games'][0]['hitting_logs'][0]))
        self.assertRejected(payload)

    def test_complete_replacement_removes_obsolete_logs_and_winner(self):
        payload = self.payload()
        payload['games'][0]['pitching_logs'][0]['win'] = True
        self.assertEqual(self.post(payload).status_code, 200)
        self.assertEqual(RealGame.objects.get().winner_id, self.away.pk)
        payload['games'][0]['pitching_logs'] = []
        self.assertEqual(self.post(payload).status_code, 200)
        self.assertFalse(PitchingGameLog.objects.exists())
        self.assertIsNone(RealGame.objects.get().winner_id)

    def test_export_preserves_empty_doubleheader_and_roundtrips(self):
        for number in (1, 2):
            RealGame.objects.create(date=datetime.date(2026, 3, 20), home_team=self.home, away_team=self.away, game_number=number)
        output = io.StringIO()
        call_command('export_stats', start_date='2026-03-20', end_date='2026-03-20', stdout=output)
        payload = json.loads(output.getvalue())
        self.assertEqual(len(payload['games']), 2)
        self.assertEqual(self.post(payload).status_code, 200)
        self.assertEqual(RealGame.objects.count(), 2)

    def test_schedule_identity_preserves_doubleheader_and_conference(self):
        base = {'date': '2026-03-20', 'conference': 'test', 'away_team_name': 'Away', 'home_team_name': 'Home',
                'status': 'FINAL', 'away_score': 2, 'home_score': 3}
        payload = {'schedule': [{**base, 'source_event_id': 'test:game1'}, {**base, 'source_event_id': 'test:game2'}]}
        for _ in range(2):
            response = self.post(payload, view=api_views.ingest_schedule)
            self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(ScheduledGame.objects.count(), 2)

    def test_schedule_invalid_record_rolls_back_batch(self):
        payload = {'schedule': [{'source_event_id': 'test:one', 'conference': 'test', 'date': '2026-03-20',
                                 'away_team_name': 'Away', 'home_team_name': 'Home', 'status': 'UPCOMING'}, None]}
        self.assertEqual(self.post(payload, view=api_views.ingest_schedule).status_code, 400)
        self.assertFalse(ScheduledGame.objects.exists())

    def test_fixture_export_excludes_private_fields(self):
        import tempfile
        from pathlib import Path
        ConferenceMembership.objects.create(conference=self.conference, team=self.home, season=2026)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'catalog.json'
            call_command('dump_scraper_fixture', output=str(output), stdout=io.StringIO())
            data = json.loads(output.read_text(encoding='utf-8'))
            player = next(row for row in data if row['model'] == 'league.player')
            self.assertEqual(player['fields']['season'], 2026)
            self.assertTrue(any(row['model'] == 'league.conferencemembership' for row in data))
            self.assertNotIn('fantasy_team', player['fields'])
            self.assertFalse(any('password' in key for row in data for key in row['fields']))

    def test_dry_run_does_not_expose_any_secret_characters(self):
        output = io.StringIO()
        call_command('export_stats', start_date='2026-03-20', end_date='2026-03-20', send=True,
                     dry_run=True, url='https://example.org', secret='unique-private-token', stdout=output)
        self.assertNotIn('unique-private-token', output.getvalue())
        self.assertIn('[redacted]', output.getvalue())


class TransportTests(SimpleTestCase):
    def test_canonical_url_preserves_percent_path_and_distinct_game_ids(self):
        first = api_views.canonical_source_url('https://EXAMPLE.org/box%20score?id=1&utm_source=x#top')
        second = api_views.canonical_source_url('https://example.org/box%20score?id=2')
        self.assertEqual(first, 'https://example.org/box%20score?id=1')
        self.assertNotEqual(first, second)

    def test_send_origin_requires_https_except_loopback(self):
        self.assertEqual(ingest_url('http://127.0.0.1:8000', '/api/ingest/'), 'http://127.0.0.1:8000/api/ingest/')
        for url in ('http://example.org', 'https://user:secret@example.org', 'https://example.org?token=x', 'https://example.org/path'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                ingest_url(url, '/api/ingest/')

    def test_redirect_handler_never_replays_authorization(self):
        from league.transport import _NoRedirect
        self.assertIsNone(_NoRedirect().redirect_request(None, None, 302, '', {}, 'https://evil.example/'))

