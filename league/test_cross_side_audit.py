"""Opposing publication differences request review and never repair records."""
import datetime as dt
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from league.cross_side_audit import FIELDS, audit_cross_side_stats
from league.models import Conference, ConferenceMembership, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam, ScheduledGame


class CrossSideStatisticsAuditTests(TestCase):
    def setUp(self):
        self.conference = Conference.objects.create(name='Conference', slug='scope')
        self.home = RealTeam.objects.create(name='Home College', abbreviation='HOME', sport='baseball', conference=self.conference)
        self.away = RealTeam.objects.create(name='Away College', abbreviation='AWAY', sport='baseball')
        ConferenceMembership.objects.create(team=self.home, conference=self.conference, season=2026, sport='baseball')
        self.home_player = Player.objects.create(first_name='Home', last_name='Player', real_team=self.home,
            season=2026, position='P')
        self.away_player = Player.objects.create(first_name='Away', last_name='Player', real_team=self.away,
            season=2026, position='P')
        self.game = RealGame.objects.create(date=dt.date(2026, 3, 7), home_team=self.home, away_team=self.away,
            source_url='https://conference.example/box/1')
        for player in (self.home_player, self.away_player):
            HittingGameLog.objects.create(game=self.game, player=player, ab=3, **dict.fromkeys(FIELDS, 1))
            PitchingGameLog.objects.create(game=self.game, player=player, outs=3, **dict.fromkeys(FIELDS, 1))

    def audit(self, **options):
        return audit_cross_side_stats(season=options.pop('season', 2026), sport=options.pop('sport', 'all'), **options)

    def schedule(self, event, url, **changes):
        values = {'date': self.game.date, 'sport': 'baseball', 'game_number': 1,
            'home_team_name': self.home.name, 'away_team_name': self.away.name,
            'home_score': 1, 'away_score': 1, 'status': 'FINAL', 'source_event_id': event,
            'source_url': 'https://conference.example/calendar', 'box_score_url': url,
            'start_time_utc': dt.datetime(2026, 3, 7, 17, tzinfo=dt.timezone.utc),
            'source_details': {'display_fixture_key': 'v1:' + 'a' * 64}}
        return ScheduledGame.objects.create(**{**values, **changes})

    def test_equal_complete_sides_check_every_field_and_do_not_write_or_fetch(self):
        models = (RealGame, Player, HittingGameLog, PitchingGameLog, ScheduledGame)
        before = [list(model.objects.order_by('pk').values()) for model in models]
        with patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected HTTP')):
            report = self.audit()
        self.assertEqual(report['checked_opposing_pairs'], 2)
        self.assertEqual(report['field_comparisons'], 10)
        self.assertEqual(report['review_count'], 0)
        self.assertEqual(report['automatic_actions'], 0)
        self.assertEqual(report['missing_sides'], [])
        self.assertEqual(before, [list(model.objects.order_by('pk').values()) for model in models])

    def test_each_of_the_five_fields_produces_an_exact_nonfatal_review(self):
        for field in FIELDS:
            with self.subTest(field=field):
                PitchingGameLog.objects.filter(player=self.away_player).update(**{field: 2})
                report = self.audit()
                self.assertEqual(report['status'], 'review')
                self.assertEqual(report['review_count'], 1)
                self.assertEqual(report['conflicting_opposing_pairs'], 1)
                self.assertEqual(report['field_difference_count'], 1)
                item = report['review_items'][0]
                self.assertEqual(item['game_id'], self.game.pk)
                self.assertEqual(item['primary_source_url'], self.game.source_url)
                self.assertEqual(item['opposing_pairs'][0]['differences'],
                    [{'field': field, 'hitting': 1, 'opposing_pitching': 2, 'delta': -1}])
                self.assertEqual(item['source_evidence']['linkage'], 'primary_url_only')
                self.assertIn('first publisher', item['source_evidence']['limitation'])
                PitchingGameLog.objects.filter(player=self.away_player).update(**{field: 1})

    def test_two_conflicting_directions_count_one_game_and_command_stays_successful(self):
        PitchingGameLog.objects.filter(game=self.game).update(hits=2)
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / 'reports' / 'audit.json'
            output = io.StringIO()
            call_command('audit_cross_side_stats', season=2026, sport='all', report=str(path), stdout=output)
            report = json.loads(path.read_text())
        self.assertEqual(report, json.loads(output.getvalue()))
        self.assertEqual((report['review_count'], report['conflicting_opposing_pairs'], report['field_difference_count']), (1, 2, 2))
        self.assertNotIn('error_count', report)
        self.assertEqual(RealGame.objects.count(), 1)

    def test_absent_or_partial_program_sides_are_visible_and_not_compared_as_zero(self):
        PitchingGameLog.objects.filter(player=self.away_player).delete()
        report = self.audit()
        self.assertEqual(report['checked_opposing_pairs'], 0)
        self.assertEqual(report['review_count'], 0)
        self.assertEqual(report['missing_program_sides'], 1)
        self.assertEqual(report['missing_sides'][0]['program_sides'][0]['missing_kinds'], ['pitching'])
        HittingGameLog.objects.filter(player=self.away_player).delete()
        self.assertEqual(self.audit()['missing_sides'][0]['program_sides'][0]['missing_kinds'], ['hitting', 'pitching'])

    def test_year_sport_and_annual_conference_scope_do_not_fall_back(self):
        self.assertEqual(self.audit(season=2027)['games_scoped'], 0)
        self.assertEqual(self.audit(sport='softball')['games_scoped'], 0)
        other = Conference.objects.create(name='Other', slug='other')
        self.assertEqual(self.audit(conferences=['other'])['games_scoped'], 0)
        self.home.conference = other; self.home.save()
        self.assertEqual(self.audit(conferences=['scope'])['checked_opposing_pairs'], 2)
        self.assertEqual(self.audit(conferences=['other'])['games_scoped'], 0)
        ConferenceMembership.objects.filter(team=self.home).update(sport='softball')
        self.assertEqual(self.audit()['games_scoped'], 0)

    def test_sample_and_mixed_sport_games_cannot_establish_agreement(self):
        sample = Conference.objects.create(name='Demo', slug='demo', is_sample=True)
        self.away.conference = sample; self.away.save()
        self.assertEqual(self.audit()['sample_games_excluded'], 1)
        self.away.conference = None; self.away.sport = 'softball'; self.away.save()
        report = self.audit()
        self.assertEqual(report['checked_opposing_pairs'], 0)
        self.assertEqual(report['skipped_games'][0]['code'], 'participant_sport_or_identity')
        self.away.sport = 'baseball'; self.away.save()
        ConferenceMembership.objects.create(team=self.away, conference=sample, season=2025, sport='baseball')
        self.assertEqual(self.audit()['games_scoped'], 0)

    def test_a_current_conference_without_annual_membership_does_not_establish_scope(self):
        ConferenceMembership.objects.all().delete()
        self.assertEqual(self.audit()['games_scoped'], 0)
        self.assertEqual(self.audit(conferences=['scope'])['games_scoped'], 0)

    def test_wrong_year_or_nonparticipant_logs_skip_the_game_instead_of_changing_totals(self):
        self.home_player.season = 2025; self.home_player.save()
        report = self.audit()
        self.assertEqual(report['checked_opposing_pairs'], 0)
        self.assertEqual(report['skipped_games'][0]['code'], 'invalid_log_identity')
        self.assertEqual(len(report['skipped_games'][0]['logs']), 2)
        self.home_player.season = 2026; self.home_player.real_team = RealTeam.objects.create(name='Third', abbreviation='THIRD')
        self.home_player.save()
        self.assertEqual(self.audit()['checked_opposing_pairs'], 0)

    def test_linked_calendar_sources_require_the_primary_verified_fixture_signature(self):
        PitchingGameLog.objects.filter(player=self.away_player).update(hits=2)
        self.schedule('primary', self.game.source_url)
        self.schedule('mirror', 'https://second.example/box/2')
        self.schedule('wrong-key', 'https://third.example/box/3', source_details={'display_fixture_key': 'v1:' + 'b' * 64})
        self.schedule('wrong-number', 'https://third.example/box/4', game_number=2)
        self.schedule('wrong-start', 'https://third.example/box/5', start_time_utc=dt.datetime(2026, 3, 7, 19, tzinfo=dt.timezone.utc))
        self.schedule('no-proof', 'https://third.example/box/6', source_details={})
        evidence = self.audit()['review_items'][0]['source_evidence']
        self.assertEqual(evidence['linkage'], 'verified_calendar_signature')
        self.assertEqual({r['source_event_id'] for r in evidence['calendar_sources']}, {'primary', 'mirror'})
        self.assertIn('not which publisher supplied', evidence['limitation'])
        self.schedule('contradictory-anchor', self.game.source_url, home_score=2)
        evidence = self.audit()['review_items'][0]['source_evidence']
        self.assertEqual(evidence['linkage'], 'ambiguous_primary_calendar_evidence')
        self.assertEqual({r['source_event_id'] for r in evidence['calendar_sources']}, {'primary', 'contradictory-anchor'})

    def test_limit_is_explicit_and_invalid_scope_is_rejected(self):
        RealGame.objects.create(date=self.game.date, home_team=self.home, away_team=self.away, game_number=2)
        report = self.audit(limit=1)
        self.assertEqual((report['available_games'], report['games_scoped'], report['truncated']), (2, 1, True))
        for changes in ({'season': 1800}, {'sport': 'other'}, {'limit': 0}, {'conference': ['unknown']}):
            with self.subTest(changes=changes), self.assertRaises(CommandError):
                call_command('audit_cross_side_stats', **{'season': 2026, 'sport': 'all', **changes}, stdout=io.StringIO())
