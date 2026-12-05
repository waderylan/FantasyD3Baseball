"""Exact official evidence corrects mislabeled opponents and one scoped label."""
import copy
import datetime as dt
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.utils.dateparse import parse_datetime

from league.calendar_reviews import apply_reviewed_calendar_aliases, validate_reviewed_replacement
from league.ingestion import store_schedule, validate_game_totals
from league.models import Conference, ScheduledGame
from league.management.commands.scrape_stats import read_game
from league.published_totals import compare_published_totals
from league.source_recovery import parse_school_schedule
from league.sources import SourceError, canonical_url, parse_boxscore, parse_calendar_json, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'liberty_softball_corrections2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text())


def original_context(review):
    game = copy.deepcopy(review['original_context'])
    game['date'] = dt.date.fromisoformat(game['date'])
    game['start_time_utc'] = parse_datetime(game['start_time_utc'])
    return game


def captured(url):
    return read_capture(ROOT / MANIFEST['captures'][canonical_url(url)]['metadata'])[0]


class ReviewedSoftballOpponentTests(SimpleTestCase):
    def test_correct_opponents_are_proved_by_native_schedule_and_complete_independent_boxes(self):
        for review in MANIFEST['corrections']:
            with self.subTest(event=review['event']):
                game = original_context(review)
                apply_reviewed_calendar_aliases({review['event']: game})
                self.assertEqual(game['away_team_name'], review['updates'].get('away_team_name', review['legacy_facts']['away_team_name']))
                archive = game['source_details']['reviewed_fixture_correction']
                self.assertEqual(archive['original'], {key: review['original_context'][key] for key in review['updates']})
                self.assertEqual(archive['original_facts'], review['legacy_facts'])
                aliases = {game[side + '_team_name']: game[side + '_source']['aliases'] for side in ('home', 'away')}
                primary = captured(game['box_score_url'])
                validate_reviewed_replacement(game, primary)
                parsed = parse_boxscore(primary, teams=aliases, game_date=game['date'], sport='softball')
                compare_published_totals(primary, parsed)
                validate_game_totals(parsed, game)
                for evidence in review['native_evidence']:
                    body = captured(evidence['schedule_url'])
                    self.assertEqual(hashlib.sha256(body).hexdigest(), evidence['schedule_sha256'])
                    rows = parse_school_schedule(body, source_url=evidence['schedule_url'], season=2026, sport='softball')
                    expected = dict(evidence['schedule_row'], date=game['date'])
                    published_rows = [{key: row[key] for key in expected} for row in rows]
                    self.assertIn(expected, published_rows)
                    if evidence.get('box_score_url'):
                        native = captured(evidence['box_score_url'])
                        self.assertEqual(hashlib.sha256(native).hexdigest(), evidence['box_sha256'])
                        native_parsed = parse_boxscore(native, teams=aliases, game_date=game['date'], sport='softball')
                        compare_published_totals(native, native_parsed)
                        validate_game_totals(native_parsed, game)

    def test_full_conference_capture_applies_only_the_exact_event_reviews(self):
        games = parse_calendar_json(captured(MANIFEST['calendar_url']), conference_slug='liberty',
            source_url='https://libertyleagueathletics.com/calendar.aspx?path=softball',
            start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31), sport='softball', errors=[])
        corrected = [game for game in games if game['source_details'].get('reviewed_fixture_correction')]
        self.assertEqual({game['source_event_id'] for game in corrected}, {row['event'] for row in MANIFEST['corrections']})

    def test_normal_importer_checks_independent_published_totals_for_corrected_sources(self):
        review = MANIFEST['corrections'][0]
        game = original_context(review)
        apply_reviewed_calendar_aliases({review['event']: game})
        with patch('league.management.commands.scrape_stats.fetch_source', return_value=captured(game['box_score_url'])), \
                patch('league.management.commands.scrape_stats.resolve_team', side_effect=SourceError('No local roster in source-only replay')), \
                patch('league.published_totals.compare_published_totals', wraps=compare_published_totals) as audit:
            read_game(game, {'sport': 'softball', 'capture_dir': None, 'refresh': False})
        audit.assert_called_once()

    def test_pioneer_alias_is_limited_to_one_reviewed_event(self):
        review = next(row for row in MANIFEST['corrections'] if row['event'] == 'liberty:softball:68281')
        game = original_context(review)
        original_aliases = list(game['away_source']['aliases'])
        self.assertNotIn('Pioneer', original_aliases)
        apply_reviewed_calendar_aliases({review['event']: game})
        self.assertEqual(game['away_source']['aliases'], [*original_aliases, 'Pioneer'])
        other = original_context(review)
        other['source_event_id'] = 'liberty:softball:999999'
        apply_reviewed_calendar_aliases({other['source_event_id']: other})
        self.assertEqual(other['away_source']['aliases'], original_aliases)

    def test_changed_year_scores_participants_hosts_or_source_never_receive_a_correction(self):
        for review in MANIFEST['corrections']:
            for field, value in [('date', dt.date(2025, 3, 2)), ('sport', 'baseball'), ('away_score', 99),
                                 ('home_score', 99), ('away_team_name', 'Different school'),
                                 ('home_team_name', 'Different school'), ('source_event_id', 'liberty:softball:999999'),
                                 ('source_url', 'https://unverified.example/calendar'),
                                 ('box_score_url', 'https://libertyleagueathletics.com/changed'),
                                 ('game_time', 'Different published time'),
                                 ('start_time_utc', dt.datetime(2026, 3, 2, tzinfo=dt.timezone.utc)),
                                 ('home_source', {'athletics_url': 'https://unverified.example'}),
                                 ('away_source', {'athletics_url': 'https://unverified.example'})]:
                with self.subTest(event=review['event'], field=field):
                    game = original_context(review)
                    game[field] = value
                    before = copy.deepcopy(game)
                    apply_reviewed_calendar_aliases({review['event']: game})
                    self.assertEqual(game, before)

    def test_changed_primary_body_requires_new_review_instead_of_importing_counts(self):
        for review in MANIFEST['corrections']:
            game = original_context(review)
            apply_reviewed_calendar_aliases({review['event']: game})
            with self.assertRaisesMessage(SourceError, 'corrected fixture source changed'):
                validate_reviewed_replacement(game, captured(game['box_score_url']) + b'changed')


class ReviewedSoftballSchedulePersistenceTests(TestCase):
    def test_schedule_refresh_preserves_original_id_and_archives_old_facts(self):
        conference = Conference.objects.create(name='Liberty League', slug='liberty')
        for review in MANIFEST['corrections']:
            game = original_context(review)
            old = ScheduledGame.objects.create(conference=conference,
                **{key: value for key, value in game.items() if key not in {'away_source', 'home_source'}})
            apply_reviewed_calendar_aliases({review['event']: game})
            store_schedule(conference, [game], complete=False, sport='softball',
                           start=game['date'], end=game['date'])
            old.refresh_from_db()
            self.assertEqual(old.away_team_name, review['updates'].get('away_team_name', review['legacy_facts']['away_team_name']))
            self.assertEqual(old.source_details['reviewed_fixture_correction']['original_facts'], review['legacy_facts'])
            self.assertEqual(ScheduledGame.objects.get(source_event_id=review['event']).pk, old.pk)
