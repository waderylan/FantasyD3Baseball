"""Official 2026 CNE membership, school schedules, rosters and final boxes."""
from contextlib import ExitStack
import datetime as dt
import io
import json
import os
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from competition.models import League, Team
from competition.services import eligible_coaches, eligible_players
from league.catalog_cne import CNE_CONFERENCES, CNE_TEAM_ALIASES, CNE_VERIFIED_SEASON, cne_roster_source_url
from league.catalog_discovery import apply_discovery, discover_conference, parse_standings
from league.catalog_sources import conference_teams
from league.ingestion import validate_game_totals
from league.models import Conference, ConferenceMembership, Player, PlayerProfile, RealGame, RealTeam
from league.player_profiles import enrich_roster_profiles
from league.program_onboarding import build_program_plan
from league.published_totals import compare_published_totals
from league.source_recovery import parse_school_schedule
from league.sources import (SourceError, canonical_url, normalize_name, parse_boxscore,
                            parse_calendar_json, parse_roster, read_capture)


ROOT = Path(__file__).parent / 'source_fixtures' / 'cne2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
START, END = dt.date(2026, 1, 1), dt.date(2026, 12, 31)


def captured(url, **kwargs):
    key = canonical_url(url)
    if key not in MANIFEST['captures']:
        raise AssertionError(f'Uncaptured CNE source: {url}')
    return read_capture(ROOT / MANIFEST['captures'][key]['metadata'])[0]


def parsed_games(feed):
    errors = []
    games = parse_calendar_json(captured(feed['api_url']), conference_slug='cne', sport=feed['sport'],
        source_url=feed['calendar_url'], start=START, end=END, errors=errors)
    return games, errors


def host(url):
    return (urlsplit(url).hostname or '').lower().removeprefix('www.')


class CneCapturedSourcesTests(SimpleTestCase):
    def test_separate_official_memberships_bind_providence_and_exclude_charlotte(self):
        self.assertEqual(CNE_VERIFIED_SEASON, 2026)
        for feed in MANIFEST['feeds']:
            members = parse_standings(captured(feed['standings_url']), source_url=feed['standings_url'], season=2026, sport=feed['sport'])
            self.assertEqual([row['label'] for row in members], feed['members'])
            registry = conference_teams('cne', feed['sport'])
            self.assertEqual(len(members), 10 if feed['sport'] == 'baseball' else 11)
            self.assertEqual({normalize_name(row['label']) for row in members},
                {next(normalize_name(label) for label in [name, *CNE_TEAM_ALIASES[abbr]]
                      if normalize_name(label) in {normalize_name(row['label']) for row in members})
                 for name, abbr, _ in registry})
            jwu = feed['program_metadata']['CNEJWU']
            self.assertEqual(host(jwu['athletics_url']), 'providence.jwuathletics.com')
            self.assertTrue(all('charlotte' not in domain for _, _, domain in registry))
            self.assertEqual(any(abbr == 'CNEUNE' for _, abbr, _ in registry), feed['sport'] == 'softball')
            with self.assertRaises(SourceError):
                parse_standings(captured(feed['standings_url']), source_url=feed['standings_url'], season=2027, sport=feed['sport'])

    def test_both_complete_conference_calendars_keep_source_dates_and_doubleheaders(self):
        for feed in MANIFEST['feeds']:
            games, errors = parsed_games(feed)
            self.assertEqual(errors, [])
            self.assertEqual(len(games), 330 if feed['sport'] == 'baseball' else 345)
            self.assertEqual(sum(game['status'] == 'FINAL' for game in games), feed['final_games'])
            self.assertEqual(len({game['source_event_id'] for game in games}), len(games))
            self.assertTrue(all(START <= game['date'] <= END for game in games))
            self.assertTrue(any(game['game_number'] == 2 for game in games))

    def test_every_primary_roster_has_exact_2026_positions_ids_and_portraits_where_published(self):
        counts = {'baseball': 0, 'softball': 0}
        portraits = 0
        for source in MANIFEST['rosters']:
            records = parse_roster(captured(source['url']), source_url=source['url'], season=2026, sport=source['sport'])
            with self.subTest(school=source['name'], sport=source['sport']):
                self.assertEqual(len(records), source['players'])
                self.assertEqual(sum(bool(row['photo_url']) for row in records), source['photos'])
                self.assertEqual(len({row['source_id'] for row in records}), len(records))
                self.assertTrue(all(row['source_id'] and row['position'] in {'C', 'IF', 'OF', 'P'} for row in records))
                self.assertTrue(all(row['season'] == 2026 for row in records))
            counts[source['sport']] += len(records)
            portraits += source['photos']
        self.assertEqual(counts, {'baseball': 423, 'softball': 225})
        self.assertEqual(portraits, 640)

    def test_real_roster_profiles_match_published_field_coverage_without_biography_requests(self):
        for source in MANIFEST['rosters']:
            records = parse_roster(captured(source['url']), source_url=source['url'], season=2026, sport=source['sport'])
            result = enrich_roster_profiles(captured(source['url']), records, source_url=source['url'], season=2026, sport=source['sport'])
            with self.subTest(school=source['name'], sport=source['sport']):
                self.assertEqual(result['counts'], source['profile_counts'])
                self.assertEqual(result['biography_requests'], 0)
                self.assertEqual(result['counts']['roster_position'], len(records))
                for record in result['records']:
                    for evidence in record['profile']['source_fields'].values():
                        self.assertEqual(evidence['season'], 2026)
                        self.assertTrue(evidence['raw_value'])

    def test_six_existing_school_schedules_independently_link_twenty_five_cne_opponent_games(self):
        conference_games = {game['source_event_id']: game for feed in MANIFEST['feeds'] for game in parsed_games(feed)[0]}
        total_games = cne_games = 0
        for source in MANIFEST['school_schedules']:
            records = parse_school_schedule(captured(source['url']), source_url=source['url'], season=2026, sport=source['sport'])
            self.assertEqual(len(records), source['completed_games'])
            total_games += len(records)
            for proof in source['cne_opponents']:
                self.assertTrue(any(str(row['date']) == proof['date'] and row['opponent'] == proof['opponent']
                    and row['school_score'] == proof['school_score'] and row['opponent_score'] == proof['opponent_score'] for row in records))
                name, abbreviation, school_host = next(row for row in conference_teams('cne', source['sport']) if row[0] == proof['conference_program'])
                self.assertTrue(proof['conference_events'])
                for event_id in proof['conference_events']:
                    game = conference_games[event_id]
                    self.assertEqual(str(game['date']), proof['date'])
                    sides = [side for side in ('home', 'away') if host(game[side + '_source']['athletics_url']) == school_host]
                    self.assertEqual(len(sides), 1)
                    side = sides[0]
                    other = 'away' if side == 'home' else 'home'
                    self.assertEqual((game[side + '_score'], game[other + '_score']), (proof['opponent_score'], proof['school_score']))
                cne_games += 1
        self.assertEqual((total_games, cne_games), (259, 25))

    def test_four_real_intra_conference_boxes_match_calendar_and_published_totals(self):
        self.assertEqual(len(MANIFEST['boxscores']), 4)
        for case in MANIFEST['boxscores']:
            content = captured(case['game']['box_score_url'])
            game = {**case['game'], 'date': dt.date.fromisoformat(case['game']['date'])}
            parsed = parse_boxscore(content, teams=case['teams'], game_date=game['date'], sport=case['sport'])
            validate_game_totals(parsed, game)
            self.assertEqual(compare_published_totals(content, parsed), case['published'])
            self.assertEqual(sum(map(len, parsed['hitting'].values())), case['hitting'])
            self.assertEqual(sum(map(len, parsed['pitching'].values())), case['pitching'])

    def test_presto_route_overrides_are_limited_to_verified_2026_default_urls(self):
        for source in MANIFEST['rosters']:
            default = f'https://{source["host"]}/sports/{source["sport"]}/roster/2026'
            self.assertEqual(cne_roster_source_url(default, season=2026, sport=source['sport']), source['url'])
        for url, season in [('https://ecgulls.com/sports/baseball/roster/2027', 2027),
                            ('https://ecgulls.com/custom/roster', 2026),
                            ('https://ecgulls.com/sports/baseball/roster/2026?custom=1', 2026)]:
            self.assertEqual(cne_roster_source_url(url, season=season, sport='baseball'), url)


class CneOnboardingTests(TestCase):
    def test_captured_discovery_adopts_existing_program_id_preserves_references_and_is_repeatable(self):
        actor = get_user_model().objects.create_user(username='operator', is_staff=True, is_superuser=True)
        existing = RealTeam.objects.create(name='Curry College', abbreviation='XCURRENT', sport='baseball')
        duplicate = RealTeam.objects.create(name='Curry', abbreviation='XEMPTY', sport='baseball')
        opponent = RealTeam.objects.create(name='External opponent', abbreviation='OTHER', sport='baseball')
        game = RealGame.objects.create(home_team=existing, away_team=opponent, winner=existing, date=dt.date(2026, 2, 1))
        charlotte = RealTeam.objects.create(name='Johnson & Wales (N.C.)', abbreviation='NCJWU', sport='softball')
        league = League.objects.create(name='Private league', season=2026, commissioner=actor)
        private_team = Team.objects.create(league=league, owner=actor, name='Keep this team')
        plan = build_program_plan(season=2026, sport='all', conferences=['cne'])
        self.assertEqual(plan['conflicts'], [])
        change = next(item for item in plan['changes'] if item['proof']['abbreviation'] == 'CNECURR')
        self.assertEqual((change['keep_id'], change['remove_ids']), (existing.pk, [duplicate.pk]))
        call_command('reconcile_program_catalog', season=2026, sport='all', conference=['cne'], apply=True, actor='operator', stdout=io.StringIO())
        call_command('setup_catalog', season=2026, sport='all', conference=['cne'], stdout=io.StringIO())
        conference = Conference.objects.get(slug='cne')
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}))
            for module in ('league.catalog_discovery', 'league.ingestion', 'league.roster_recovery'):
                stack.enter_context(patch(module + '.fetch_source', side_effect=captured))
            for sport in ('baseball', 'softball'):
                report = discover_conference(conference, season=2026, sport=sport, refresh=False, include_profiles=True)
                self.assertEqual(report['failures'], 0, report)
                apply_discovery(conference, report)
        self.assertEqual(ConferenceMembership.objects.filter(conference=conference, season=2026).count(), 21)
        self.assertEqual(Player.objects.filter(real_team__conference=conference, season=2026).count(), 648)
        self.assertEqual(PlayerProfile.objects.filter(player__real_team__conference=conference).count(), 648)
        game.refresh_from_db()
        self.assertEqual((game.home_team_id, game.winner_id), (existing.pk, existing.pk))
        self.assertEqual(RealTeam.objects.get(pk=existing.pk).abbreviation, 'CNECURR')
        charlotte.refresh_from_db()
        self.assertIsNone(charlotte.conference_id)
        self.assertFalse(ConferenceMembership.objects.filter(team=charlotte).exists())
        self.assertEqual(Team.objects.get(pk=private_team.pk).name, 'Keep this team')
        league.conferences.add(conference)
        self.assertEqual(eligible_players(league).count(), 423)
        self.assertEqual(eligible_coaches(league).count(), 10)
        before = list(Player.objects.order_by('pk').values_list('pk', 'source_id'))
        call_command('setup_catalog', season=2026, sport='all', conference=['cne'], stdout=io.StringIO())
        self.assertEqual(list(Player.objects.order_by('pk').values_list('pk', 'source_id')), before)
