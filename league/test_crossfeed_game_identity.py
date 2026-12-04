"""Actual neutral-site mirror imports require shared calendar evidence."""
import copy
import datetime
import json
from pathlib import Path

from django.test import TestCase
from django.utils.dateparse import parse_datetime

from .ingestion import store_game
from .models import HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam, ScheduledGame
from .sources import SourceError


class CrossfeedGameIdentityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixture = json.loads((Path(__file__).parent / 'source_fixtures' / 'crossfeed_identity2026.json').read_text(encoding='utf-8'))
        teams, players = {}, {}
        cls.games, cls.prepared = [], []
        for item in fixture['games']:
            for team in item['teams']:
                if team['id'] not in teams:
                    teams[team['id']] = RealTeam.objects.create(**{key: value for key, value in team.items() if key != 'id'})
            schedule = copy.deepcopy(item['schedule'])
            schedule['date'] = datetime.date.fromisoformat(schedule['date'])
            schedule['start_time_utc'] = parse_datetime(schedule['start_time_utc'])
            ScheduledGame.objects.create(**schedule)
            game = {'date': schedule['date'], 'game_number': schedule['game_number'], 'sport': schedule['sport'],
                'home_team_name': schedule['home_team_name'], 'away_team_name': schedule['away_team_name'],
                'home_score': schedule['home_score'], 'away_score': schedule['away_score'],
                'box_score_url': schedule['box_score_url'], 'source_event_id': schedule['source_event_id']}
            cls.games.append(game)
            prepared = {'hitting': [], 'pitching': []}
            for kind in prepared:
                for row in item[kind]:
                    data = row['player']
                    if data['id'] not in players:
                        players[data['id']] = Player.objects.create(real_team=teams[data['real_team_id']],
                            **{key: value for key, value in data.items() if key not in {'id', 'real_team_id'}})
                    prepared[kind].append((players[data['id']], row['stats']))
            cls.prepared.append(prepared)

    def import_first(self):
        store_game(self.games[0], self.prepared[0])
        return RealGame.objects.get()

    def test_actual_bates_st_lawrence_mirrors_form_one_complete_game(self):
        game = self.import_first()
        original = (game.pk, game.home_team_id, game.away_team_id, game.source_url, game.winner_id)
        original_hitting_ids = set(game.hitting_logs.values_list('pk', flat=True))
        store_game(self.games[1], self.prepared[1])
        for data, prepared in zip(self.games, self.prepared):
            self.assertEqual(store_game(data, prepared)['skipped'], 1)
        self.assertEqual(RealGame.objects.count(), 1)
        game.refresh_from_db()
        self.assertEqual((game.pk, game.home_team_id, game.away_team_id, game.source_url, game.winner_id), original)
        self.assertTrue(original_hitting_ids <= set(game.hitting_logs.values_list('pk', flat=True)))
        self.assertEqual((game.hitting_logs.count(), game.pitching_logs.count()), (33, 9))

    def test_changed_utc_or_key_cannot_combine_reversed_fixture(self):
        self.import_first()
        schedule = ScheduledGame.objects.get(source_event_id=self.games[1]['source_event_id'])
        schedule.start_time_utc += datetime.timedelta(hours=1)
        schedule.save(update_fields=['start_time_utc'])
        with self.assertRaisesMessage(SourceError, 'calendars disagree'):
            store_game(self.games[1], self.prepared[1])
        self.assertEqual(RealGame.objects.count(), 1)
        self.assertEqual(HittingGameLog.objects.count(), 17)

    def test_quarantined_calendar_does_not_supply_merge_identity(self):
        self.import_first()
        schedule = ScheduledGame.objects.get(source_event_id=self.games[1]['source_event_id'])
        schedule.source_details['identity_quarantine'] = {'error': 'School identity conflict'}
        schedule.save(update_fields=['source_details'])
        with self.assertRaisesMessage(SourceError, 'no current verified'):
            store_game(self.games[1], self.prepared[1])
        self.assertEqual(RealGame.objects.count(), 1)

    def test_unknown_primary_recovery_url_is_explicitly_unresolved(self):
        game = self.import_first()
        game.source_url = 'https://official-school.example/boxscore/unknown-provenance'
        game.save(update_fields=['source_url'])
        with self.assertRaisesMessage(SourceError, 'lack a unique verified'):
            store_game(self.games[1], self.prepared[1])
        self.assertEqual(RealGame.objects.count(), 1)

    def test_differing_mirror_lines_never_overwrite_even_with_force(self):
        self.import_first()
        store_game(self.games[1], self.prepared[1])
        altered = copy.deepcopy(self.prepared[1])
        player, stats = altered['hitting'][0]
        stats['hits'] += 1
        before = HittingGameLog.objects.get(player=player).hits
        for force in (False, True):
            with self.assertRaisesMessage(SourceError, 'conflicts with existing hitting'):
                store_game(self.games[1], altered, force=force)
        self.assertEqual(HittingGameLog.objects.get(player=player).hits, before)
        self.assertEqual(RealGame.objects.count(), 1)

    def test_same_source_cannot_change_home_assignment_without_mirror_evidence(self):
        self.import_first()
        changed = {**self.games[1], 'box_score_url': self.games[0]['box_score_url']}
        with self.assertRaisesMessage(SourceError, 'different fixture'):
            store_game(changed, self.prepared[1])

    def test_existing_ambiguous_pair_requires_explicit_reconciliation(self):
        game = self.import_first()
        RealGame.objects.create(date=game.date, home_team=game.away_team, away_team=game.home_team,
            game_number=game.game_number, source_url='https://example.org/another-box')
        with self.assertRaisesMessage(SourceError, 'Multiple real games'):
            store_game(self.games[1], self.prepared[1])
        self.assertEqual(RealGame.objects.count(), 2)

    def test_different_doubleheader_number_is_not_combined(self):
        self.import_first()
        second = {**self.games[1], 'game_number': 2}
        store_game(second, self.prepared[1])
        self.assertEqual(RealGame.objects.count(), 2)

    def test_alternate_source_winner_conflict_rolls_back(self):
        game = self.import_first()
        game.winner = game.home_team if game.winner_id != game.home_team_id else game.away_team
        game.save(update_fields=['winner'])
        with self.assertRaisesMessage(SourceError, 'existing game winner'):
            store_game(self.games[1], self.prepared[1])
        self.assertEqual(HittingGameLog.objects.count(), 17)
        self.assertEqual(PitchingGameLog.objects.count(), 5)

    def test_matching_calendar_proof_also_handles_same_home_presentation(self):
        self.import_first()
        second = {**self.games[1], **{key: self.games[0][key] for key in
            ('home_team_name', 'away_team_name', 'home_score', 'away_score')}}
        result = store_game(second, self.prepared[1])
        self.assertEqual(RealGame.objects.count(), 1)
        self.assertTrue(result['mirror_fixture_key'].startswith('v1:'))
        self.assertEqual(HittingGameLog.objects.count(), 33)
