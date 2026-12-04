"""Identical legitimate doubleheaders remain distinct and require human evidence."""
import datetime as dt
import io
import json

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from league.models import Conference, ConferenceMembership, RealTeam, Player, RealGame, HittingGameLog, PitchingGameLog
from league.stat_signatures import audit_stat_signatures


class StoredStatisticsReviewTests(TestCase):
    def setUp(self):
        self.conference = Conference.objects.create(name='Review', slug='review')
        self.home = RealTeam.objects.create(name='Home', abbreviation='HOME', conference=self.conference)
        self.away = RealTeam.objects.create(name='Away', abbreviation='AWAY')
        ConferenceMembership.objects.create(conference=self.conference, team=self.home, season=2026, sport='baseball')
        self.player = Player.objects.create(first_name='Real', last_name='Athlete', position='P', real_team=self.home, season=2026)
        self.games = []
        for number in (1, 2):
            game = RealGame.objects.create(date=dt.date(2026, 3, 7), home_team=self.home, away_team=self.away,
                game_number=number, source_url=f'https://official-school.example/game/{number}')
            HittingGameLog.objects.create(game=game, player=self.player, ab=2, hits=1)
            PitchingGameLog.objects.create(game=game, player=self.player, outs=3)
            self.games.append(game)

    def test_identical_distinct_doubleheaders_are_review_only_and_never_deleted_or_errors(self):
        before = list(RealGame.objects.values()), list(HittingGameLog.objects.values()), list(PitchingGameLog.objects.values())
        output = io.StringIO()
        call_command('audit_stat_signatures', season=2026, sport='baseball', conference=['review'], stdout=output)
        report = json.loads(output.getvalue())
        self.assertEqual(report['review_count'], 1)
        item = report['review_items'][0]
        self.assertEqual([game['game_number'] for game in item['games']], [1, 2])
        self.assertEqual([game['source_url'] for game in item['games']], [game.source_url for game in self.games])
        self.assertEqual(item['participants_without_stored_logs'], [self.away.pk])
        self.assertTrue(item['review_only'])
        self.assertEqual(report['automatic_actions'], 0)
        self.assertEqual(before, (list(RealGame.objects.values()), list(HittingGameLog.objects.values()), list(PitchingGameLog.objects.values())))

    def test_every_statistic_and_decision_participates_but_entry_timestamps_do_not(self):
        PitchingGameLog.objects.filter(game=self.games[1]).update(entered_at=dt.datetime(2026, 5, 1, tzinfo=dt.timezone.utc))
        self.assertEqual(audit_stat_signatures(season=2026, sport='baseball')['review_count'], 1)
        PitchingGameLog.objects.filter(game=self.games[1]).update(outs=6)
        self.assertEqual(audit_stat_signatures(season=2026, sport='baseball')['review_count'], 0)
        PitchingGameLog.objects.filter(game=self.games[1]).update(outs=3, save_game=True)
        self.assertEqual(audit_stat_signatures(season=2026, sport='baseball')['review_count'], 0)

    def test_date_sport_membership_and_sample_scopes_are_respected(self):
        self.assertEqual(audit_stat_signatures(season=2027, sport='all')['review_count'], 0)
        self.assertEqual(audit_stat_signatures(season=2026, sport='softball')['review_count'], 0)
        other = Conference.objects.create(name='Other', slug='other')
        self.assertEqual(audit_stat_signatures(season=2026, sport='all', conferences=['other'])['review_count'], 0)
        self.conference.is_sample = True
        self.conference.save()
        self.assertEqual(audit_stat_signatures(season=2026, sport='all')['review_count'], 0)
        with self.assertRaises(CommandError):
            call_command('audit_stat_signatures', season=2026, sport='all', conference=['unknown'], stdout=io.StringIO())
