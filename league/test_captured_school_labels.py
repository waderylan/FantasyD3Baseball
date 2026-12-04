"""Captured official abbreviations remain restricted to known school hosts."""
import datetime as dt
import json
from pathlib import Path
from urllib.parse import urlsplit

from django.test import SimpleTestCase

from .catalog_sources import SOURCE_HOST_ALIASES
from .ingestion import validate_game_totals
from .published_totals import compare_published_totals
from .sources import SourceError, _team_label, parse_boxscore, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'school_labels2026'


class CapturedSchoolLabelTests(SimpleTestCase):
    def test_actual_crosswired_sources_and_wrong_campuses_remain_rejected(self):
        manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
        for case in manifest.get('rejected_cases', []):
            with self.subTest(label=case['label']):
                game = case['game']
                teams = {}
                for side in ('home', 'away'):
                    source = game[side + '_source']
                    host = (urlsplit(source.get('athletics_url', '')).hostname or '').lower().removeprefix('www.')
                    teams[game[side + '_team_name']] = [*source.get('aliases', []), *SOURCE_HOST_ALIASES.get(host, [])]
                body, _ = read_capture(ROOT / case['metadata'])
                with self.assertRaises(SourceError):
                    parse_boxscore(body, teams=teams, game_date=dt.date.fromisoformat(game['date']), sport=game['sport'])

    def test_actual_official_boxes_parse_without_changing_date_or_score_guards(self):
        manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
        for case in manifest['cases']:
            with self.subTest(label=case['label']):
                game = case['game']
                teams = {}
                for side in ('home', 'away'):
                    source = game[side + '_source']
                    host = (urlsplit(source.get('athletics_url', '')).hostname or '').lower().removeprefix('www.')
                    teams[game[side + '_team_name']] = [*source.get('aliases', []), *SOURCE_HOST_ALIASES.get(host, [])]
                body, metadata = read_capture(ROOT / case['metadata'])
                self.assertEqual(metadata['sha256'], case['sha256'])
                if case.get('expected_error'):
                    with self.assertRaisesMessage(SourceError, case['expected_error']):
                        parsed = parse_boxscore(body, teams=teams, game_date=dt.date.fromisoformat(game['date']), sport=game['sport'])
                        validate_game_totals(parsed, game)
                        compare_published_totals(body, parsed)
                    continue
                parsed = parse_boxscore(body, teams=teams, game_date=dt.date.fromisoformat(game['date']), sport=game['sport'])
                validate_game_totals(parsed, game)
                compare_published_totals(body, parsed)
                self.assertEqual(set(parsed['hitting']), set(teams))
                self.assertEqual(set(parsed['pitching']), set(teams))

    def test_rank_sport_and_season_decorations_are_format_only(self):
        self.assertEqual(_team_label('No. 12 Simpson 2026 Softball', {'Simpson': []}), 'Simpson')
        self.assertEqual(_team_label('SUNY Poly Softball 2026', {'Poly': ['SUNY Poly']}), 'Poly')
        with self.assertRaises(SourceError):
            _team_label('Hobart Baseball 2026', {'Clarkson University': [], 'Franklin & Marshall College': []})

    def test_standard_state_spelling_does_not_merge_other_campuses(self):
        for label, name in [('Carroll (Wis.)', 'Carroll (WI)'), ('Wartburg (Iowa)', 'Wartburg (IA)'),
                            ('Maryville (Tenn.)', 'Maryville (TN)'), ("St. Mary's (Ind.)", "St. Mary's (IN)")]:
            self.assertEqual(_team_label(label, {name: []}), name)
        for label, name in [('Trinity (TX)', 'Trinity (Conn.)'), ("St. Mary's (Ind.)", "Saint Mary's University (Minn.)"),
                            ('Carroll (Wis.)', 'Carroll (Mont.)'), ('JWU (Charlotte)', 'Johnson & Wales (Providence)')]:
            with self.subTest(label=label), self.assertRaises(SourceError):
                _team_label(label, {name: []})

    def test_host_aliases_are_not_global_opponent_aliases(self):
        with self.assertRaises(SourceError):
            _team_label('Mass.-Boston 7', {'UMass Dartmouth': SOURCE_HOST_ALIASES['corsairathletics.com']})
        with self.assertRaises(SourceError):
            _team_label('Wis.-Eau Claire 6', {'UW-La Crosse': SOURCE_HOST_ALIASES['uwlathletics.com']})
        with self.assertRaises(SourceError):
            _team_label('New Jersey City 3', {'Kean University': []})

    def test_providence_and_rhode_island_share_one_host_but_charlotte_stays_separate(self):
        providence = {'Johnson & Wales': SOURCE_HOST_ALIASES['jwuathletics.com']}
        charlotte = {'Johnson & Wales': SOURCE_HOST_ALIASES['charlotte.jwuathletics.com']}
        for qualifier in ('RI', 'R.I.', 'Rhode Island', 'Providence'):
            self.assertEqual(_team_label(f'Johnson & Wales ({qualifier}) 8', providence), 'Johnson & Wales')
            with self.assertRaises(SourceError):
                _team_label(f'Johnson & Wales ({qualifier}) 8', charlotte)
        for qualifier in ('Charlotte', 'N.C.', 'North Carolina'):
            with self.assertRaises(SourceError):
                _team_label(f'Johnson & Wales ({qualifier}) 8', providence)
        centenary = {'Centenary University': SOURCE_HOST_ALIASES['centenarycyclones.com']}
        for qualifier in ('NJ', 'N.J.', 'New Jersey'):
            self.assertEqual(_team_label(f'Centenary ({qualifier}) 4', centenary), 'Centenary University')
        with self.assertRaises(SourceError):
            _team_label('Centenary (LA) 4', centenary)
