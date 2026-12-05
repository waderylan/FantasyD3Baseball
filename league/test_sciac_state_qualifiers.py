"""Live-discovered Louisiana captions keep the New Jersey campus separate."""
import datetime as dt
import json
from pathlib import Path

from django.test import SimpleTestCase

from league.ingestion import validate_game_totals
from league.published_totals import compare_published_totals
from league.sources import SourceError, _team_label, parse_boxscore, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'sciac_state_qualifiers2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text())


class SciacStateQualifierTests(SimpleTestCase):
    def test_both_actual_primary_and_official_school_boxes_preserve_scores_and_totals(self):
        self.assertEqual({row['game']['source_event_id'] for row in MANIFEST['games']},
                         {'sciac:baseball:60222', 'sciac:baseball:60223'})
        self.assertEqual([row['game']['game_number'] for row in MANIFEST['games']], [1, 2])
        for case in MANIFEST['games']:
            game = {**case['game'], 'date': dt.date.fromisoformat(case['game']['date'])}
            teams = {game[side + '_team_name']: game[side + '_source']['aliases'] for side in ('away', 'home')}
            for source in case['sources']:
                with self.subTest(event=game['source_event_id'], url=source['url']):
                    raw, _ = read_capture(ROOT / source['capture'])
                    parsed = parse_boxscore(raw, teams=teams, game_date=game['date'], sport='baseball')
                    validate_game_totals(parsed, game)
                    compare_published_totals(raw, parsed)
                    self.assertEqual(sum(row['runs'] for row in parsed['hitting']['Centenary College (Louisiana)']), 4)

    def test_louisiana_abbreviation_does_not_match_new_jersey_in_either_direction(self):
        louisiana = {'Centenary College (Louisiana)': ['Centenary'], 'Occidental': []}
        new_jersey = {'Centenary University (New Jersey)': ['Centenary'], 'Occidental': []}
        self.assertEqual(_team_label('Centenary (La.) 4', louisiana), 'Centenary College (Louisiana)')
        with self.assertRaises(SourceError):
            _team_label('Centenary (La.) 4', new_jersey)
        with self.assertRaises(SourceError):
            _team_label('Centenary (N.J.) 4', louisiana)
        with self.assertRaises(SourceError):
            _team_label('Centenary (La.) 4', {'Centenary': ['Centenary (New Jersey)'], 'Occidental': []})

    def test_actual_box_with_conflicting_new_jersey_caption_still_rejects(self):
        case = MANIFEST['games'][0]
        game = case['game']
        raw, _ = read_capture(ROOT / case['sources'][0]['capture'])
        altered = raw.replace(b'Centenary (La.)', b'Centenary (N.J.)')
        self.assertNotEqual(raw, altered)
        with self.assertRaisesRegex(SourceError, 'Cannot identify stat table team'):
            parse_boxscore(altered, teams={game[side + '_team_name']: game[side + '_source']['aliases']
                                           for side in ('away', 'home')},
                           game_date=dt.date(2026, 2, 7), sport='baseball')
