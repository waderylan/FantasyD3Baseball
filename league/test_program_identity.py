"""Official hosts disambiguate generic labels without overriding named schools."""
import json
from pathlib import Path

from django.test import TestCase

from league.ingestion import TeamIdentityConflict, resolve_team
from league.models import RealTeam
from league.sources import SourceError, _team_label, read_capture


class ProgramIdentityTests(TestCase):
    def setUp(self):
        self.mass = RealTeam.objects.create(name='Wheaton College (Mass.)', abbreviation='WHEATONMA',
            sport='baseball', aliases=['Wheaton (Mass.)'], roster_url='https://wheatoncollegelyons.com/sports/baseball/roster/{season}')
        self.illinois = RealTeam.objects.create(name='Wheaton College', abbreviation='CCIWHEATON',
            sport='baseball', roster_url='https://athletics.wheaton.edu/sports/baseball/roster/{season}')
        self.wesleyan = RealTeam.objects.create(name='Wesleyan University', abbreviation='WES',
            sport='baseball', roster_url='https://athletics.wesleyan.edu/sports/baseball/roster/{season}')

    def test_actual_newmac_generic_label_uses_the_official_massachusetts_host(self):
        root = Path(__file__).parent / 'source_fixtures' / '2026'
        manifest = json.loads((root / 'manifest.json').read_text())
        case = next(row for row in manifest['cases'] if row['kind'] == 'calendar'
                    and row['conference'] == 'newmac' and row['sport'] == 'baseball')
        payload = json.loads(read_capture(root / case['capture'])[0])
        schools = [game.get(side) or {} for game in payload for side in ('school', 'opponent')]
        actual = [school for school in schools if school.get('title') == 'Wheaton College'
                  and school.get('athletics_website') == 'https://wheatoncollegelyons.com/']
        self.assertTrue(actual)
        self.assertEqual(resolve_team(actual[0]['title'], sport='baseball',
            athletics_url=actual[0]['athletics_website']), self.mass)
        self.assertEqual(RealTeam.objects.count(), 3)

    def test_explicit_campus_and_different_school_conflicts_still_reject(self):
        for name, host in [('Wheaton College (Mass.)', 'athletics.wheaton.edu'),
                           ('Wheaton (Mass.)', 'athletics.wesleyan.edu')]:
            with self.subTest(name=name, host=host), self.assertRaises(TeamIdentityConflict):
                resolve_team(name, sport='baseball', athletics_url='https://' + host)

    def test_unqualified_calendar_label_retains_the_campus_from_its_known_alias(self):
        teams = {'Trinity': ['Trinity College (Conn.)'], 'Opponent': []}
        self.assertEqual(_team_label('Trinity (Conn.) 5', teams), 'Trinity')
        for label in ('Trinity (TX) 5', 'Trinity (Texas) 5'):
            with self.subTest(label=label), self.assertRaises(SourceError):
                _team_label(label, teams)
