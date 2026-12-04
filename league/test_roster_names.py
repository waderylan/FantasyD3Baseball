"""Official structured names distinguish family names from jersey decorations."""
import json
from pathlib import Path

from bs4 import BeautifulSoup
from django.test import SimpleTestCase, TestCase

from league.sources import SourceError, _roster_name, match_name, parse_roster, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'roster_names2026'


class StructuredRosterNameTests(SimpleTestCase):
    def test_actual_rosters_keep_compound_given_names_and_discard_corroborated_badges(self):
        expected = {'12019': ('Chris', 'Calico'), '11975': ('Brooke', 'Howard'),
                    '21914': ('John Philip', 'Ferraro'), '24934': ('Sheldon Jay', 'Walker III')}
        found = {}
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        for url, source in manifest['captures'].items():
            body, _ = read_capture(ROOT / source['metadata'])
            players = parse_roster(body, source_url=url, season=2026, sport=source['sport'])
            for player in players:
                self.assertFalse(any(character.isdigit() for character in player['first_name'] + player['last_name']))
                if player['source_id'] in expected:
                    found[player['source_id']] = (player['first_name'], player['last_name'])
        self.assertEqual(found, expected)

    def test_only_identified_decorations_are_removed_and_suffixes_are_preserved(self):
        cell = BeautifulSoup('''<td data-sort="Walker III, Sheldon Jay"><a href="/24934">Sheldon Jay Walker III<span class="sidearm-roster-player-jersey-number">4</span><span class="sidearm-roster-player-position">P</span></a></td>''', 'html.parser').td
        self.assertEqual(_roster_name(cell.a, cell=cell), ('Sheldon Jay', 'Walker III'))
        numeric = BeautifulSoup('<a href="/1">Chris Calico 0</a>', 'html.parser').a
        with self.assertRaisesMessage(SourceError, 'numeric'):
            _roster_name(numeric)
        conflicting = BeautifulSoup('<td data-sort="Other, Person"><a href="/12019" aria-label="Chris Calico - View Full Bio">Chris Calico 0</a></td>', 'html.parser').td
        with self.assertRaisesMessage(SourceError, 'disagrees'):
            _roster_name(conflicting.a, cell=conflicting)
        comma_suffix = BeautifulSoup('<td data-sort="Lee, Jr., LeBaron"><a href="/7071">LeBaron Lee, Jr.</a></td>', 'html.parser').td
        self.assertEqual(_roster_name(comma_suffix.a, cell=comma_suffix), ('LeBaron', 'Lee Jr.'))

    def test_exact_complete_spelling_matches_compound_name_boundaries_without_fuzzy_matching(self):
        player = {'first_name': 'John Philip', 'last_name': 'Ferraro'}
        self.assertIs(match_name('John', 'Philip Ferraro', [player]), player)
        self.assertIsNone(match_name('John', 'Phillip Ferraro', [player]))
        self.assertIsNone(match_name('John', 'Ferraro', [player]))
        duplicate = {'first_name': 'John', 'last_name': 'Philip Ferraro'}
        with self.assertRaisesMessage(SourceError, 'Ambiguous complete'):
            match_name('John', 'Philip Ferraro', [player, duplicate])


class RosterNameHistoryTests(TestCase):
    def test_authoritative_source_id_corrects_badges_without_replacing_owned_player(self):
        from django.contrib.auth import get_user_model
        from competition.models import League, Team, RosterEntry
        from league.models import Conference, Player, RealTeam
        from league.management.commands.sync_rosters import store_roster
        owner = get_user_model().objects.create_user('name-owner')
        conference = Conference.objects.create(name='WIAC', slug='wiac')
        school = RealTeam.objects.create(name='UW-La Crosse', abbreviation='WIALC', conference=conference)
        player = Player.objects.create(real_team=school, first_name='Chris', last_name='Calico 0',
                                       position='IF', source_id='12019', season=2026)
        league = League.objects.create(name='Name history', commissioner=owner, season=2026)
        team = Team.objects.create(league=league, owner=owner, name='Owned')
        entry = RosterEntry.objects.create(league=league, team=team, player=player, slot_type='BN', slot_number=1)
        url = 'https://www.uwlathletics.com/sports/baseball/roster/2026'
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        body, _ = read_capture(ROOT / manifest['captures'][url]['metadata'])
        corrected = next(row for row in parse_roster(body, source_url=url, season=2026) if row['source_id'] == '12019')
        result = store_roster(school, [corrected], complete_source=True)
        player.refresh_from_db()
        entry.refresh_from_db()
        self.assertEqual((result['created'], result['updated']), (0, 1))
        self.assertEqual((player.first_name, player.last_name, entry.player_id), ('Chris', 'Calico', player.pk))
        self.assertIsNone(entry.released_at)
