"""Captured school identities distinguish duplicated feeds from doubleheaders."""
import copy
import datetime as dt
import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import TestCase
from django.utils.dateparse import parse_datetime

from competition.models import SiteAudit
from league.calendar_reviews import apply_reviewed_calendar_aliases
from league.game_reconciliation import apply_game_reconciliation, build_game_plan
from league.calendar_reviews import validate_reviewed_replacement
from league.extra_statistics import HITTING_EXTRA_FIELDS, PITCHING_EXTRA_FIELDS
from league.ingestion import prepare_game_logs, schedule_snapshot_plan, store_game, store_schedule
from league.models import Conference, ConferenceMembership, Player, RealGame, RealTeam, ScheduledGame
from league.sources import SourceError, canonical_url, normalize_name, parse_boxscore, parse_calendar_json, read_capture

ROOT = Path(__file__).parent / 'source_fixtures' / 'fixture_identity_reviews2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text())


def context(raw):
    game = copy.deepcopy(raw)
    game['date'] = dt.date.fromisoformat(game['date'])
    game['start_time_utc'] = parse_datetime(game['start_time_utc'])
    return game


def fingerprint(rows, optional_fields):
    return sorted(json.dumps({key: value.casefold() if key in {'first_name', 'last_name'} else value
                              for key, value in row.items() if key not in optional_fields}, sort_keys=True) for row in rows)


class ReviewedFixtureAliasesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = get_user_model().objects.create_superuser(username='meta')
        cls.games = [context(item['game']) for item in MANIFEST['contexts']]
        cls.teams = {}
        for game in cls.games:
            sport = game['sport']
            for side in ('away', 'home'):
                name = game[side + '_team_name']
                if (sport, name) not in cls.teams:
                    cls.teams[sport, name] = RealTeam.objects.create(name=name, sport=sport,
                        abbreviation='T' + str(len(cls.teams)), aliases=game[side + '_source']['aliases'],
                        roster_url=game[side + '_source']['athletics_url'].rstrip('/') + '/sports/' + sport + '/roster/2026')
        cls.parsed, cls.prepared = [], []
        players = {}
        for rule in MANIFEST['replacements']:
            game = next(g for g in cls.games if g['source_event_id'] == rule['event'])
            capture = next(c for c in MANIFEST['captures'] if c['url'] == rule['canonical_url'])
            body, _ = read_capture(ROOT / capture['metadata'])
            parsed = parse_boxscore(body, teams={game[side + '_team_name']: game[side + '_source']['aliases']
                for side in ('away', 'home')}, game_date=game['date'], sport=game['sport'])
            for kind in ('hitting', 'pitching'):
                for name, rows in parsed[kind].items():
                    team = cls.teams[game['sport'], name]
                    for row in rows:
                        key = (team.pk, normalize_name(row['first_name'] + ' ' + row['last_name']))
                        if key not in players:
                            players[key] = Player.objects.create(real_team=team, season=2026, position='IF',
                                first_name=row['first_name'], last_name=row['last_name'])
        for item, game in zip(MANIFEST['contexts'], cls.games):
            body, _ = read_capture(ROOT / item['capture'])
            parsed = parse_boxscore(body, teams={game[side + '_team_name']: game[side + '_source']['aliases']
                for side in ('away', 'home')}, game_date=game['date'], sport=game['sport'])
            imported = {team.pk for (sport, name), team in cls.teams.items()
                        if sport == game['sport'] and name not in {'Cal Lutheran', 'Roger Williams', 'Gwynedd Mercy University'}}
            for kind in ('hitting', 'pitching'):
                for name, rows in parsed[kind].items():
                    team = cls.teams[game['sport'], name]
                    if team.pk not in imported:
                        continue
                    for row in rows:
                        key = (team.pk, normalize_name(row['first_name'] + ' ' + row['last_name']))
                        if key not in players:
                            players[key] = Player.objects.create(real_team=team, season=2026, position='IF',
                                first_name=row['first_name'], last_name=row['last_name'])
            cls.parsed.append(parsed)
            cls.prepared.append(prepare_game_logs(parsed, game_date=game['date'], sport=game['sport'], imported_teams=imported,
                team_sources={game[side + '_team_name']: game[side + '_source'] for side in ('away', 'home')}))
        cls.conferences = {}
        for rule in [*MANIFEST['aliases'], *MANIFEST['replacements']]:
            slug, sport = rule['conference'], rule['sport']
            if slug not in cls.conferences:
                cls.conferences[slug] = Conference.objects.create(name=slug, slug=slug,
                    calendar_url='https://' + ('littleeast.com' if slug == 'littleeast' else 'newmacsports.com') + '/calendar.aspx?path=baseball',
                    softball_calendar_url='https://' + ('littleeast.com' if slug == 'littleeast' else 'newmacsports.com') + '/calendar.aspx?path=softball')
            for (team_sport, name), team in cls.teams.items():
                if team_sport == sport and name in {c['game'][side + '_team_name'] for c in MANIFEST['contexts'] if c['game']['source_event_id'].startswith(slug + ':' + sport + ':') for side in ('away', 'home')} and name not in {'Cal Lutheran', 'Roger Williams', 'Gwynedd Mercy University'}:
                    ConferenceMembership.objects.get_or_create(conference=cls.conferences[slug], sport=sport, season=2026, team=team)

    def test_captured_native_school_boxes_identify_the_reviewed_fixtures(self):
        for rule in MANIFEST['aliases']:
            school = next(row for row in MANIFEST['captures'] if row['url'] == rule['school_game_urls'][0])
            raw, _ = read_capture(ROOT / school['metadata'])
            game = next(g for g in self.games if g['source_event_id'] == rule['event'])
            parsed = parse_boxscore(raw, teams={game[side + '_team_name']: game[side + '_source']['aliases']
                for side in ('away', 'home')}, game_date=game['date'], sport=game['sport'])
            for event in (rule['event'], rule['legacy_event']):
                prior = self.parsed[next(i for i, g in enumerate(self.games) if g['source_event_id'] == event)]
                for kind in ('hitting', 'pitching'):
                    for name in prior[kind]:
                        if name in {'Cal Lutheran', 'Roger Williams', 'Gwynedd Mercy University'}:
                            continue
                        optional = HITTING_EXTRA_FIELDS if kind == 'hitting' else PITCHING_EXTRA_FIELDS
                        prior_rows, native_rows = prior[kind][name], parsed[kind][name]
                        # Identity and every baseline count must match exactly;
                        # a richer mirror can independently publish more columns.
                        self.assertEqual(fingerprint(prior_rows, optional), fingerprint(native_rows, optional), (event, kind, name))
                        by_name = lambda rows: {(row['first_name'].casefold(), row['last_name'].casefold()): row for row in rows}
                        prior_by_name, native_by_name = by_name(prior_rows), by_name(native_rows)
                        self.assertEqual(len(prior_by_name), len(prior_rows), (event, kind, name))
                        self.assertEqual(len(native_by_name), len(native_rows), (event, kind, name))
                        for identity, row in prior_by_name.items():
                            for field in optional:
                                other = native_by_name[identity].get(field)
                                if row.get(field) is not None and other is not None:
                                    self.assertEqual(row[field], other, (event, kind, name, identity, field))
            schedule = next(row for row in MANIFEST['captures'] if row['url'] == rule['school_schedule_url'])
            raw, _ = read_capture(ROOT / schedule['metadata'])
            soup = BeautifulSoup(raw, 'html.parser')
            native = rule['school_game_urls'][0].split('/boxscore/')[-1]
            self.assertEqual(len(soup.select('a[href$="/boxscore/' + native + '"]')), 1)

    def test_reviewed_duplicates_are_removed_before_numbering_actual_second_game(self):
        games = {g['source_event_id']: copy.deepcopy(g) for g in self.games}
        apply_reviewed_calendar_aliases(games)
        self.assertEqual(len(games), 7)
        kept = games['littleeast:baseball:61092']
        self.assertEqual(kept['duplicate_source_event_ids'], ['littleeast:baseball:62275'])
        for rule in MANIFEST['aliases']:
            capture = next(row for row in MANIFEST['captures'] if '/responsive-calendar.ashx' in row['url']
                and ('littleeast.com' if rule['conference'] == 'littleeast' else 'newmacsports.com') in row['url']
                and ('sport_id=1&' in row['url'] if rule['sport'] == 'baseball' else ('sport_id=12&' if rule['conference'] == 'littleeast' else 'sport_id=8&') in row['url']))
            body, _ = read_capture(ROOT / capture['metadata'])
            parsed = parse_calendar_json(body, conference_slug=rule['conference'], source_url=next(g['source_url'] for g in self.games if g['source_event_id'] == rule['event']),
                start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31), sport=rule['sport'], errors=[])
            by_id = {g['source_event_id']: g for g in parsed}
            self.assertFalse(rule['legacy_event'] in by_id, rule['legacy_event'])
            if rule['event'] == 'littleeast:baseball:61092':
                self.assertEqual(by_id['littleeast:baseball:61093']['game_number'], 2)

    def test_changed_reviewed_facts_never_suppress_a_source(self):
        for key, value in [('home_score', 16), ('start_time_utc', dt.datetime(2026, 3, 7, 20, tzinfo=dt.timezone.utc)),
                           ('home_team_name', 'Another school'), ('box_score_url', 'https://example.org/other')]:
            games = {g['source_event_id']: copy.deepcopy(g) for g in self.games[:3]}
            games['littleeast:baseball:62275'][key] = value
            apply_reviewed_calendar_aliases(games)
            self.assertEqual(len(games), 3, key)

    def test_replacement_preserves_original_facts_and_refuses_changed_body(self):
        games = {g['source_event_id']: copy.deepcopy(g) for g in self.games}
        original = copy.deepcopy(games['newmac:softball:75020'])
        apply_reviewed_calendar_aliases(games)
        replacement = games['newmac:softball:75020']
        self.assertEqual((replacement['away_score'], replacement['home_score']), (3, 2))
        review = replacement['source_details']['reviewed_fixture_replacement']
        self.assertEqual(review['original'], {key: original[key] for key in ('away_score', 'home_score', 'box_score_url')})
        capture = next(row for row in MANIFEST['captures'] if row['url'] == replacement['box_score_url'])
        body, _ = read_capture(ROOT / capture['metadata'])
        validate_reviewed_replacement(replacement, body)
        with self.assertRaisesMessage(SourceError, 'school fixture source changed'):
            validate_reviewed_replacement(replacement, body + b' ')

    def test_native_school_schedules_keep_both_emerson_games_and_keene_ordinals(self):
        for school, native_ids in [('https://emersonlions.com/sports/softball/schedule/2026?grid=true', ['4295', '4296']),
                                   ('https://keeneowls.com/sports/baseball/schedule/2026?grid=true', ['13998', '13999'])]:
            capture = next(row for row in MANIFEST['captures'] if row['url'] == school)
            body, _ = read_capture(ROOT / capture['metadata'])
            soup = BeautifulSoup(body, 'html.parser')
            rows = []
            for native in native_ids:
                link = soup.select_one('a[href$="/boxscore/' + native + '"]')
                self.assertIsNotNone(link)
                rows.append(link.find_parent('tr').get_text(' ', strip=True))
            self.assertNotEqual(rows[0], rows[1])
            if 'keeneowls' in school:
                self.assertIn(b'3.7.2026__Game_1_', body)
                self.assertIn(b'3.7.2026__Game_2_', body)
            else:
                self.assertIn('0-10', rows[0])
                self.assertIn('2-3', rows[1])

    def test_simultaneous_unreviewed_numbering_is_quarantined_without_merging_stats(self):
        first, duplicate = self.games[0], self.games[2]
        for game in (first, duplicate):
            ScheduledGame.objects.create(**{k: v for k, v in game.items() if k not in {'away_source', 'home_source'}})
        store_game(first, self.prepared[0])
        before = (RealGame.objects.count(), list(RealGame.objects.get().hitting_logs.values_list('pk', flat=True)))
        for force in (False, True):
            with self.assertRaisesMessage(SourceError, 'official school fixture evidence'):
                store_game(duplicate, self.prepared[2], force=force)
        self.assertEqual((RealGame.objects.count(), list(RealGame.objects.get().hitting_logs.values_list('pk', flat=True))), before)

    def test_reviewed_schedule_aliases_retire_despite_unrelated_quarantined_records(self):
        for number, rule in enumerate(MANIFEST['aliases']):
            with self.subTest(event=rule['legacy_event']):
                old = copy.deepcopy(next(g for g in self.games if g['source_event_id'] == rule['legacy_event']))
                fields = {key: value for key, value in old.items() if key not in {'away_source', 'home_source'}}
                conference = self.conferences[rule['conference']]
                duplicate = ScheduledGame.objects.create(conference=conference, **fields)
                unrelated = ScheduledGame.objects.create(conference=conference,
                    **{**fields, 'source_event_id': f'{rule["conference"]}:{rule["sport"]}:{990000 + number}'})
                kept = copy.deepcopy(next(g for g in self.games if g['source_event_id'] == rule['event']))
                records = {kept['source_event_id']: kept, old['source_event_id']: old}
                apply_reviewed_calendar_aliases(records)
                options = dict(sport=rule['sport'], start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31),
                    source_errors=[{'source_id': 'unrelated', 'error': 'Missing participant'}])
                before = list(ScheduledGame.objects.values())
                preview = schedule_snapshot_plan(conference, list(records.values()), **options)
                self.assertEqual(preview['reviewed_alias_removals'], [rule['legacy_event']])
                self.assertEqual(list(ScheduledGame.objects.values()), before)
                result = store_schedule(conference, list(records.values()), complete=True, **options)
                self.assertEqual(result['reviewed_aliases_removed'], [rule['legacy_event']])
                self.assertEqual(result['removals_blocked'], 'quarantined_source_records')
                duplicate.refresh_from_db(); unrelated.refresh_from_db()
                self.assertEqual((duplicate.status, unrelated.status), ('REMOVED', 'FINAL'))
                self.assertEqual(duplicate.source_details['reviewed_duplicate_retired']['event'], rule['event'])
                self.assertEqual(duplicate.source_details['display_fixture_key'], old['source_details']['display_fixture_key'])
                self.assertEqual(store_schedule(conference, list(records.values()), complete=True, **options)['reviewed_aliases_removed'], [])

    def test_changed_schedule_alias_facts_or_quarantine_prevent_automatic_retirement(self):
        rule = MANIFEST['aliases'][0]
        old = copy.deepcopy(next(g for g in self.games if g['source_event_id'] == rule['legacy_event']))
        fields = {key: value for key, value in old.items() if key not in {'away_source', 'home_source'}}
        conference = self.conferences[rule['conference']]
        duplicate = ScheduledGame.objects.create(conference=conference, **fields)
        kept = copy.deepcopy(next(g for g in self.games if g['source_event_id'] == rule['event']))
        records = {kept['source_event_id']: kept, old['source_event_id']: old}
        apply_reviewed_calendar_aliases(records)
        options = dict(sport='baseball', start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31),
            complete=True, source_errors=[{'error': 'Unrelated incomplete record'}])
        for update in ({'home_score': 16}, {'game_number': 3}, {'box_score_url': 'https://example.org/changed'},
                       {'source_details': {**fields['source_details'], 'display_fixture_key': 'v1:' + '0' * 64}},
                       {'source_details': {**fields['source_details'], 'identity_quarantine': {'error': 'Changed school'}}}):
            with self.subTest(update=update):
                ScheduledGame.objects.filter(pk=duplicate.pk).update(**update)
                result = store_schedule(conference, list(records.values()), **options)
                self.assertEqual(result['reviewed_aliases_removed'], [])
                duplicate.refresh_from_db(); self.assertEqual(duplicate.status, 'FINAL')
                ScheduledGame.objects.filter(pk=duplicate.pk).update(**fields)
        changed_host = copy.deepcopy(kept)
        changed_host['away_source']['athletics_url'] = 'https://unverified.example'
        self.assertEqual(store_schedule(conference, [changed_host], **options)['reviewed_aliases_removed'], [])
        duplicate.refresh_from_db(); self.assertEqual(duplicate.status, 'FINAL')

    def test_identical_lines_at_distinct_doubleheader_starts_stay_two_games(self):
        first, second = copy.deepcopy(self.games[0]), copy.deepcopy(self.games[2])
        second['start_time_utc'] += dt.timedelta(hours=3)
        for game in (first, second):
            ScheduledGame.objects.create(**{k: v for k, v in game.items() if k not in {'away_source', 'home_source'}})
        store_game(first, self.prepared[0])
        store_game(second, self.prepared[0])
        self.assertEqual(RealGame.objects.count(), 2)

    def test_changed_evidence_or_missing_native_player_preserves_the_original_game(self):
        from league.models import HittingGameLog, PitchingGameLog

        rule = MANIFEST['replacements'][0]
        index = next(i for i, game in enumerate(self.games) if game['source_event_id'] == rule['event'])
        store_game(self.games[index], self.prepared[index])
        before = (list(RealGame.objects.values()), list(HittingGameLog.objects.values()), list(PitchingGameLog.objects.values()))
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            for capture in MANIFEST['captures']:
                body, metadata = read_capture(ROOT / capture['metadata'])
                for file in (capture['metadata'], metadata['file']):
                    (cache / file).write_bytes((ROOT / file).read_bytes())
                url = canonical_url(capture['url'])
                (cache / ('url-' + hashlib.sha256(url.encode()).hexdigest() + '.index.json')).write_text(
                    json.dumps({'metadata': capture['metadata'], 'requested_url': url, 'final_url': canonical_url(metadata['url'])}))
            scope = dict(season=2026, sport='softball', conferences=['newmac'], capture_dir=cache)
            capture = next(c for c in MANIFEST['captures'] if c['url'] == rule['canonical_url'])
            body, metadata = read_capture(ROOT / capture['metadata'])
            filename = cache / metadata['file']
            original = filename.read_bytes()
            filename.write_bytes(original + b'changed')
            with patch('league.sources._public_url', side_effect=AssertionError('Unexpected network')):
                result = apply_game_reconciliation(actor=self.actor, **scope)
            self.assertEqual(result['changes'], [])
            self.assertTrue(result['pending_sources'])
            filename.write_bytes(original)
            native = parse_boxscore(body, teams={game[side + '_team_name']: game[side + '_source']['aliases']
                for side in ('away', 'home') for game in [self.games[index]]}, game_date=dt.date(2026, 4, 18), sport='softball')
            old_names = {(row['first_name'].casefold(), row['last_name'].casefold())
                         for rows in self.parsed[index]['hitting'].values() for row in rows}
            new_names = {(row['first_name'].casefold(), row['last_name'].casefold())
                         for rows in native['hitting'].values() for row in rows}
            first, last = next(iter(new_names - old_names))
            with transaction.atomic():
                Player.objects.filter(first_name__iexact=first, last_name__iexact=last).delete()
                with patch('league.sources._public_url', side_effect=AssertionError('Unexpected network')):
                    result = apply_game_reconciliation(actor=self.actor, **scope)
                self.assertEqual(result['changes'], [])
                self.assertTrue(result['pending_sources'])
                transaction.set_rollback(True)
        self.assertEqual((list(RealGame.objects.values()), list(HittingGameLog.objects.values()), list(PitchingGameLog.objects.values())), before)
        self.assertFalse(SiteAudit.objects.exists())

    def test_audited_repair_preserves_all_canonical_game_and_stat_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            for capture in MANIFEST['captures']:
                body, metadata = read_capture(ROOT / capture['metadata'])
                for file in (capture['metadata'], metadata['file']):
                    (cache / file).write_bytes((ROOT / file).read_bytes())
                (cache / ('url-' + hashlib.sha256(canonical_url(capture['url']).encode()).hexdigest() + '.index.json')).write_text(
                    json.dumps({'metadata': capture['metadata'], 'requested_url': canonical_url(capture['url']), 'final_url': canonical_url(capture['url'])}))
            for game, prepared in zip(self.games, self.prepared):
                store_game(game, prepared)
            emerson_rule = MANIFEST['replacements'][0]
            emerson = RealGame.objects.get(source_url=canonical_url(emerson_rule['legacy_url']))
            original_emerson_id = emerson.pk
            old_emerson_hitting = list(emerson.hitting_logs.values())
            canonical = {r['event']: RealGame.objects.get(source_url=canonical_url(r['canonical_url'])) for r in MANIFEST['aliases']}
            ids = {event: (game.pk, list(game.hitting_logs.values_list('pk', flat=True)), list(game.pitching_logs.values_list('pk', flat=True)))
                   for event, game in canonical.items()}
            with patch('league.sources._public_url', side_effect=AssertionError('Unexpected network')):
                for slug, sport in {('littleeast', 'baseball'), ('littleeast', 'softball'), ('newmac', 'baseball'), ('newmac', 'softball')}:
                    scope = dict(season=2026, sport=sport, conferences=[slug], capture_dir=cache)
                    plan = apply_game_reconciliation(actor=self.actor, **scope)
                    self.assertEqual(plan['conflicts'], [])
                    self.assertTrue(plan['changes'])
                    self.assertEqual(build_game_plan(**scope)['changes'], [])
            self.assertEqual(RealGame.objects.count(), 7)
            self.assertEqual(SiteAudit.objects.filter(action='catalog_game_reconciled').count(), 6)
            for event, game in canonical.items():
                game.refresh_from_db()
                self.assertEqual((game.pk, list(game.hitting_logs.values_list('pk', flat=True)), list(game.pitching_logs.values_list('pk', flat=True))), ids[event])
            self.assertEqual(RealGame.objects.get(source_url=canonical_url(self.games[1]['box_score_url'])).game_number, 2)
            emerson = RealGame.objects.get(source_url=emerson_rule['canonical_url'])
            self.assertEqual(emerson.pk, original_emerson_id)
            audit = SiteAudit.objects.get(action='catalog_game_reconciled', after__target=original_emerson_id)
            self.assertEqual({row['id'] for row in audit.before['statistics']['league.hittinggamelog']},
                             {row['id'] for row in old_emerson_hitting})
            self.assertTrue(audit.after['creates'])
            self.assertEqual(sum(emerson.hitting_logs.filter(player__real_team__name='Emerson College').values_list('runs', flat=True)), 2)
