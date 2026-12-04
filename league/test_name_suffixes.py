"""Actual roster and school-box suffix formats preserve one source identity."""
import datetime as dt
import json
from pathlib import Path

from django.test import SimpleTestCase, TestCase

from league.management.commands.sync_rosters import store_roster
from league.models import HittingGameLog, Player, RealGame, RealTeam
from league.sources import _split_full_name, parse_boxscore, parse_roster, read_capture


FIXTURES = Path(__file__).parent / 'source_fixtures'


def north_park_lee():
    root = FIXTURES / 'roster_audit2026'
    manifest = json.loads((root / 'manifest.json').read_text())
    source = next(row for row in manifest['audit']['sources'] if row['team'] == 'CCINPU' and row['sport'] == 'baseball')
    content, metadata = read_capture(root / manifest['captures'][source['url']]['metadata'])
    return next(row for row in parse_roster(content, source_url=source['url'], season=2026) if row['source_id'] == '7071')


class NameSuffixSourceTests(SimpleTestCase):
    def test_actual_roster_and_same_game_source_bio_anchor_prove_the_same_suffix_name(self):
        roster = north_park_lee()
        self.assertEqual((roster['first_name'], roster['last_name']), ('LeBaron', 'Lee Jr.'))
        root = FIXTURES / 'full_season_regressions2026'
        case = next(row for row in json.loads((root / 'manifest.json').read_text())['cases'] if row['event'] == 'cciw:baseball:89629')
        content, metadata = read_capture(root / case['capture'])
        self.assertIn(b'/sports/baseball/roster/jr-lee/7071', content)
        parsed = parse_boxscore(content, teams=case['teams'], sport='baseball', game_date=dt.date.fromisoformat(case['date']))
        self.assertEqual([(row['first_name'], row['last_name'], row['outs']) for row in parsed['pitching']['North Park University']
                          if row['last_name'].startswith('Lee')], [('LeBaron', 'Lee Jr.', 18)])
        self.assertEqual(_split_full_name('Lee, LeBaron, Jr.'), ('LeBaron', 'Lee Jr.'))
        self.assertEqual(_split_full_name('Lee, V.'), ('V.', 'Lee'))


class NameSuffixIdentityTests(TestCase):
    def test_authoritative_roster_refresh_corrects_name_without_changing_player_or_history(self):
        team = RealTeam.objects.create(name='North Park University', abbreviation='CCINPU')
        opponent = RealTeam.objects.create(name='Other', abbreviation='OTHER')
        player = Player.objects.create(first_name='Jr.', last_name='LeBaron Lee', real_team=team, season=2026,
                                       source_id='7071', position='P')
        previous_year = Player.objects.create(first_name='Earlier', last_name='Player', real_team=team, season=2025,
                                              source_id='7071', position='IF')
        game = RealGame.objects.create(date=dt.date(2026, 4, 1), home_team=team, away_team=opponent)
        log = HittingGameLog.objects.create(game=game, player=player, ab=2, hits=1)
        store_roster(team, [north_park_lee()])
        player.refresh_from_db()
        previous_year.refresh_from_db()
        self.assertEqual((player.first_name, player.last_name), ('LeBaron', 'Lee Jr.'))
        self.assertEqual((previous_year.first_name, previous_year.last_name), ('Earlier', 'Player'))
        self.assertEqual(HittingGameLog.objects.get(pk=log.pk).player_id, player.pk)
        self.assertEqual(HittingGameLog.objects.get(pk=log.pk).hits, 1)
        self.assertEqual(Player.objects.count(), 2)
