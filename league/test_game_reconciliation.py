"""Real-source regressions for legacy fixtures, raw archives, and tenant links."""
import datetime as dt
import hashlib
import io
import json
import tempfile
from types import SimpleNamespace
from contextlib import contextmanager
from django.db import transaction
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from competition.models import League, SiteAudit, StatDispute, StatOverride, Team
from league.catalog_reconciliation import snapshot
from league.game_reconciliation import apply_game_reconciliation, build_game_plan, reviewed_mirror_policy, reviewed_source_identity
from league.ingestion import TeamIdentityConflict
from league.management.commands.scrape_stats import read_game
from league.models import Conference, ConferenceMembership, HittingGameLog, Player, RealGame, RealTeam
from league.sources import SourceError, canonical_url, capture_source, parse_boxscore, parse_calendar_json, read_capture


FIXTURES = Path(__file__).parent / 'source_fixtures' / 'legacy_statistics2026'
MANIFEST = json.loads((FIXTURES / 'manifest.json').read_text())
CASE = MANIFEST['cases'][0]
RAW, METADATA = read_capture(FIXTURES / CASE['capture'])
GAME = {**CASE['game'], 'date': dt.date.fromisoformat(CASE['game']['date'])}
PARSED = parse_boxscore(RAW, teams=CASE['teams'], game_date=GAME['date'], sport='baseball')


class GameReconciliationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = get_user_model().objects.create_superuser(username='meta')
        cls.owner = get_user_model().objects.create_user(username='manager')
        cls.conference = Conference.objects.create(name='Liberty', slug='liberty',
            calendar_url='https://libertyleagueathletics.com/calendar.aspx?path=baseball')
        cls.teams = {}
        for side in ('home', 'away'):
            name = GAME[side + '_team_name']
            cls.teams[name] = RealTeam.objects.create(name=name, abbreviation=side.upper(),
                roster_url=GAME[side + '_source']['athletics_url'].rstrip('/') + '/sports/baseball/roster/{season}')
        cls.real = cls.teams[GAME['home_team_name']]
        cls.opponent = cls.teams[GAME['away_team_name']]
        cls.placeholder = RealTeam.objects.create(name='Legacy generic opponent', abbreviation='OLD')
        ConferenceMembership.objects.create(conference=cls.conference, team=cls.real, season=2026, sport='baseball')
        cls.players = {}
        for kind in ('hitting', 'pitching'):
            for name, records in PARSED[kind].items():
                for record in records:
                    key = (name, record['first_name'], record['last_name'])
                    if key not in cls.players:
                        cls.players[key] = Player.objects.create(real_team=cls.teams[name],
                            first_name=key[1], last_name=key[2], position='IF')
        cls.source_url = canonical_url(GAME['box_score_url'])
        cls.canonical = RealGame.objects.create(date=GAME['date'], away_team=cls.opponent,
            home_team=cls.real, game_number=GAME['game_number'], source_url=cls.source_url)
        cls.legacy = RealGame.objects.create(date=GAME['date'], away_team=cls.real,
            home_team=cls.placeholder, game_number=1,
            source_url=cls.source_url.replace('%2F', '%2f').replace('%3D', '%3d'))
        cls.expected = CASE['expected'][0]
        cls.player = cls.players[(cls.expected['team'], cls.expected['first_name'], cls.expected['last_name'])]
        stats = {key: value for key, value in cls.expected.items() if key not in {'team', 'first_name', 'last_name'}}
        cls.fresh_log = HittingGameLog.objects.create(player=cls.player, game=cls.canonical, **stats)
        cls.stale_log = HittingGameLog.objects.create(player=cls.player, game=cls.legacy, **{**stats, 'triples': stats['hits'] + 1})
        cls.league = League.objects.create(name='Private one', commissioner=cls.owner, season=2026)
        cls.league.conferences.add(cls.conference)
        cls.team = Team.objects.create(league=cls.league, owner=cls.owner, name='Private team')

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.cache = Path(self.directory.name)
        self.api = 'https://libertyleagueathletics.com/calendar-feed?season=2026'
        self.capture(self.conference.calendar_url, b'<h1>2026 baseball calendar</h1>')
        self.capture(self.api, b'[]', 'application/json')
        self.capture(self.source_url, RAW)
        self.enterContext(patch('league.game_reconciliation.calendar_api_url', return_value=self.api))
        self.discovery = self.enterContext(patch('league.game_reconciliation.discover_games', return_value=[GAME]))
        self.enterContext(patch('league.sources._public_url', side_effect=AssertionError('Unexpected network')))

    def capture(self, url, raw, content_type='text/html'):
        metadata = capture_source(raw, url=url, directory=self.cache, content_type=content_type)
        pointer = self.cache / ('url-' + hashlib.sha256(canonical_url(url).encode()).hexdigest() + '.index.json')
        pointer.write_text(json.dumps({'metadata': metadata['metadata_file'], 'requested_url': canonical_url(url), 'final_url': canonical_url(url)}))

    def scope(self):
        return {'season': 2026, 'sport': 'baseball', 'conferences': ['liberty'], 'capture_dir': self.cache}

    def plan(self):
        return build_game_plan(**self.scope())

    def apply(self, actor=None):
        return apply_game_reconciliation(actor=actor or self.actor, **self.scope())

    def test_real_source_deduplicates_fixture_and_archives_exact_invalid_stats(self):
        before_game, before_log = snapshot(self.legacy), snapshot(self.stale_log)
        plan = self.plan()
        self.assertEqual(len(plan['changes']), 1)
        self.assertEqual(plan['pending_sources'], [])
        self.assertEqual(plan['conflicts'], [])
        self.assertTrue(RealGame.objects.filter(pk=self.legacy.pk).exists())
        self.apply()

        self.assertFalse(RealGame.objects.filter(pk=self.legacy.pk).exists())
        self.assertTrue(RealGame.objects.filter(pk=self.canonical.pk).exists())
        self.assertEqual(HittingGameLog.objects.count(), len(PARSED['hitting'][self.real.name]))
        self.fresh_log.refresh_from_db()
        self.assertEqual(self.fresh_log.triples, self.expected['triples'])
        audit = SiteAudit.objects.get(action='catalog_game_reconciled')
        self.assertIn(before_game, audit.before['games'])
        self.assertIn(before_log, audit.before['statistics']['league.hittinggamelog'])
        self.assertEqual(audit.after['source_evidence'][-1]['sha256'], METADATA['sha256'])
        self.assertEqual(audit.after['remove'], [self.legacy.pk])
        self.assertEqual(self.plan()['changes'], [])
        self.apply()
        self.assertEqual(SiteAudit.objects.count(), 1)

    def test_revoked_meta_role_cannot_apply_with_a_cached_actor(self):
        before = (list(RealGame.objects.values()), list(HittingGameLog.objects.values()))
        for field in ('is_active', 'is_staff', 'is_superuser'):
            with self.subTest(field=field):
                get_user_model().objects.filter(pk=self.actor.pk).update(**{field: False})
                self.assertTrue(getattr(self.actor, field))
                with self.assertRaisesRegex(ValidationError, 'active staff superuser'):
                    self.apply()
                self.assertEqual((list(RealGame.objects.values()), list(HittingGameLog.objects.values())), before)
                self.assertFalse(SiteAudit.objects.exists())
                get_user_model().objects.filter(pk=self.actor.pk).update(**{field: True})

    def test_meta_role_revoked_at_transaction_entry_is_rechecked(self):
        real_atomic = transaction.atomic

        @contextmanager
        def revoke_before_entry(*args, **kwargs):
            get_user_model().objects.filter(pk=self.actor.pk).update(is_staff=False)
            with real_atomic(*args, **kwargs):
                yield

        with patch('league.game_reconciliation.transaction.atomic', revoke_before_entry):
            with self.assertRaisesRegex(ValidationError, 'active staff superuser'):
                self.apply()
        self.assertEqual(RealGame.objects.count(), 2)
        self.assertFalse(SiteAudit.objects.exists())

    def test_tenant_disputes_and_overrides_keep_original_rows_and_league_boundaries(self):
        dispute = StatDispute.objects.create(league=self.league, team=self.team, player=self.player,
            game=self.legacy, stat_type='hitting', proposed_data={'hits': 2}, message='Original historical claim')
        first = StatOverride.objects.create(league=self.league, player=self.player, game=self.legacy,
            stat_type='hitting', data={'hits': 2})
        second_league = League.objects.create(name='Private two', season=2026, commissioner=self.owner)
        second = StatOverride.objects.create(league=second_league, player=self.player, game=self.canonical,
            stat_type='hitting', data={'hits': 3})
        originals = [snapshot(row) for row in (dispute, first, second)]
        self.apply()
        for row, original in zip((dispute, first, second), originals):
            row.refresh_from_db()
            self.assertEqual(snapshot(row), {**original, 'game_id': self.canonical.pk})
        self.assertEqual(StatOverride.objects.filter(league=self.league).get().data, {'hits': 2})
        self.assertEqual(StatOverride.objects.filter(league=second_league).get().data, {'hits': 3})

    def test_conflicting_same_league_overrides_reject_entire_transaction(self):
        for game, value in [(self.canonical, 2), (self.legacy, 3)]:
            StatOverride.objects.create(league=self.league, game=game, player=self.player, stat_type='hitting', data={'hits': value})
        before = list(HittingGameLog.objects.values())
        self.assertIn('Conflicting league', '\n'.join(self.plan()['conflicts']))
        with self.assertRaises(ValidationError):
            self.apply()
        self.assertEqual(before, list(HittingGameLog.objects.values()))
        self.assertEqual(RealGame.objects.count(), 2)
        self.assertEqual(StatOverride.objects.count(), 2)
        self.assertFalse(SiteAudit.objects.exists())

    def test_identical_overrides_are_archived_without_losing_original_payload(self):
        first = StatOverride.objects.create(league=self.league, game=self.canonical, player=self.player, stat_type='hitting', data={'hits': 2})
        duplicate = StatOverride.objects.create(league=self.league, game=self.legacy, player=self.player, stat_type='hitting', data={'hits': 2})
        original = snapshot(duplicate)
        self.apply()
        self.assertEqual(list(StatOverride.objects.values_list('pk', flat=True)), [first.pk])
        self.assertIn(original, SiteAudit.objects.get().before['references']['competition.statoverride'])

    def test_one_fixture_metadata_correction_keeps_game_and_stat_primary_keys(self):
        HittingGameLog.objects.filter(pk=self.fresh_log.pk).delete()
        self.canonical.delete()
        old_id = self.legacy.pk
        log_id = self.stale_log.pk
        self.apply()
        self.legacy.refresh_from_db()
        self.stale_log.refresh_from_db()
        self.assertEqual(self.legacy.pk, old_id)
        self.assertEqual(self.legacy.home_team_id, self.real.pk)
        self.assertEqual(self.legacy.away_team_id, self.opponent.pk)
        self.assertEqual(self.legacy.game_number, GAME['game_number'])
        self.assertEqual(self.legacy.source_url, self.source_url)
        self.assertEqual(self.stale_log.pk, log_id)
        self.assertEqual(self.stale_log.game_id, old_id)
        self.assertEqual(self.stale_log.triples, self.expected['triples'])

    def test_corrects_overwritten_canonical_stat_row_from_complete_published_source(self):
        self.fresh_log.hits = 0
        self.fresh_log.triples = 1
        self.fresh_log.save()
        original = snapshot(self.fresh_log)
        self.apply()
        self.fresh_log.refresh_from_db()
        self.assertEqual(self.fresh_log.triples, self.expected['triples'])
        self.assertEqual(self.fresh_log.hits, self.expected['hits'])
        self.assertIn(original, SiteAudit.objects.get().before['statistics']['league.hittinggamelog'])

    def test_audit_failure_rolls_back_raw_stats_game_and_tenant_changes(self):
        before = list(HittingGameLog.objects.values())
        with patch('league.game_reconciliation.SiteAudit.objects.create', side_effect=ValidationError('audit unavailable')):
            with self.assertRaises(ValidationError):
                self.apply()
        self.assertEqual(before, list(HittingGameLog.objects.values()))
        self.assertEqual(RealGame.objects.count(), 2)

    def test_conflicting_calendar_number_for_identical_url_is_pending_and_preserved(self):
        self.discovery.return_value = [GAME, {**GAME, 'source_event_id': 'liberty:baseball:duplicate', 'game_number': GAME['game_number'] + 1}]
        plan = self.plan()
        self.assertEqual(plan['changes'], [])
        self.assertEqual(len(plan['pending_sources']), 1)
        self.assertEqual(plan['conflicts'], [])
        self.apply()
        self.assertEqual(RealGame.objects.count(), 2)
        self.assertFalse(SiteAudit.objects.exists())

    def test_missing_captured_boxscore_cannot_fetch_or_mutate(self):
        for path in self.cache.glob('url-*'):
            pointer = json.loads(path.read_text())
            if pointer['requested_url'] == self.source_url:
                path.unlink()
        plan = self.plan()
        self.assertEqual(plan['changes'], [])
        self.assertIn('Missing captured source', plan['pending_sources'][0]['error'])
        self.apply()
        self.assertEqual(RealGame.objects.count(), 2)

    def test_different_source_urls_require_matching_complete_statistics(self):
        alias = 'https://libertyleagueathletics.com/boxscore.aspx?id=independent-view&path=baseball'
        self.legacy.home_team = self.opponent
        self.legacy.away_team = self.real
        self.legacy.game_number = GAME['game_number']
        self.legacy.source_url = alias
        self.legacy.save()
        self.capture(alias, RAW)
        plan = self.plan()
        self.assertEqual(plan['changes'][0]['remove'], [self.legacy.pk])
        self.assertIn('identical complete', plan['changes'][0]['source_evidence'][-1]['role'])
        soup = BeautifulSoup(RAW, 'html.parser')
        table = next(table for table in soup.select('table') if table.select_one('thead')
                     and 'AB' in table.thead.get_text() and 'Jack Johnson' in table.get_text())
        cell = table.select_one('tbody tr td[data-label="AB"]')
        cell.string = str(int(cell.get_text()) + 1)
        self.capture(alias, str(soup).encode())
        rejected = self.plan()
        self.assertEqual(rejected['changes'], [])
        self.assertTrue(rejected['pending_sources'])
        self.assertEqual(RealGame.objects.count(), 2)
        self.assertFalse(SiteAudit.objects.exists())

    def test_cli_is_read_only_by_default_and_requires_meta_actor_for_apply(self):
        args = ['--season', '2026', '--sport', 'baseball', '--conference', 'liberty', '--capture-dir', str(self.cache)]
        call_command('reconcile_game_catalog', *args, stdout=io.StringIO())
        self.assertEqual(RealGame.objects.count(), 2)
        for extra in [['--apply'], ['--apply', '--actor', self.owner.username]]:
            with self.assertRaises(CommandError):
                call_command('reconcile_game_catalog', *args, *extra, stdout=io.StringIO())
        call_command('reconcile_game_catalog', *args, '--apply', '--actor', self.actor.username, stdout=io.StringIO())
        self.assertEqual(RealGame.objects.count(), 1)


class ReviewedSchoolSourceTests(TestCase):
    def test_exact_reviewed_wheaton_source_can_reconcile_without_changing_calendar_facts(self):
        RealTeam.objects.create(name='Wheaton College (Mass.)', abbreviation='WHEATONMA',
            aliases=['Wheaton (Mass.)'], roster_url='https://wheatoncollegelyons.com/sports/baseball/roster/{season}')
        RealTeam.objects.create(name='Wesleyan University', abbreviation='WES',
            roster_url='https://athletics.wesleyan.edu/sports/baseball/roster/{season}')
        RealTeam.objects.create(name='University of Rochester', abbreviation='ROC',
            roster_url='https://uofrathletics.com/sports/baseball/roster/{season}')
        raw_calendar, _ = read_capture(FIXTURES / MANIFEST['calendar_capture'])
        games = parse_calendar_json(raw_calendar, conference_slug='liberty', source_url='https://libertyleagueathletics.com',
            start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31))
        game = next(game for game in games if game['source_event_id'] == 'liberty:baseball:67921')
        fixture = Path(__file__).parent / 'source_fixtures' / 'game_reconciliation2026'
        manifest = json.loads((fixture / 'manifest.json').read_text())
        pointer = manifest['captures'][canonical_url(game['box_score_url'])]
        raw_box, metadata = read_capture(fixture / pointer['metadata'])
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            captured = capture_source(raw_box, url=game['box_score_url'], directory=cache)
            index = cache / ('url-' + hashlib.sha256(canonical_url(game['box_score_url']).encode()).hexdigest() + '.index.json')
            index.write_text(json.dumps({'metadata': captured['metadata_file'], 'requested_url': canonical_url(game['box_score_url']),
                                        'final_url': canonical_url(game['box_score_url'])}))
            options = {'sport': 'baseball', 'capture_dir': directory, 'refresh': False}
            with self.assertRaises(TeamIdentityConflict):
                read_game(game, options)
            corrected, review = reviewed_source_identity(game, cache)
            self.assertEqual(game['away_source']['athletics_url'], 'http://athletics.wesleyan.edu')
            self.assertEqual(corrected['away_source']['athletics_url'], '')
            self.assertEqual(review['box_score_sha256'], metadata['sha256'])
            parsed = read_game(corrected, options)
            self.assertEqual(sum(row['runs'] for row in parsed['hitting']['Wheaton (Mass.)']), 9)
            self.assertEqual(sum(row['runs'] for row in parsed['hitting']['University of Rochester']), 10)
            original, no_review = reviewed_source_identity({**game, 'away_score': 8}, cache)
            self.assertIsNone(no_review)
            captured = capture_source(raw_box + b' ', url=game['box_score_url'], directory=cache)
            index.write_text(json.dumps({'metadata': captured['metadata_file'], 'requested_url': canonical_url(game['box_score_url']),
                                        'final_url': canonical_url(game['box_score_url'])}))
            with self.assertRaisesMessage(SourceError, 'source changed'):
                reviewed_source_identity(game, cache)


class ReviewedMirrorPolicyTests(SimpleTestCase):
    def test_two_pinned_real_mirrors_show_field_differences_and_reject_identity_or_hash_changes(self):
        root = Path(__file__).parent / 'source_fixtures' / 'game_reconciliation2026'
        manifest = json.loads((root / 'manifest.json').read_text())
        for rule in manifest['mirror_conflicts']:
            game = {**rule['fixture'], 'source_event_id': rule['event'], 'date': dt.date.fromisoformat(rule['fixture']['date'])}
            aliases = {game['away_team_name']: ['Skidmore', 'SKIDMORE', 'SKD'],
                       game['home_team_name']: ['Bard', 'BARD']}
            parsed, evidence = {}, {}
            for label in ('legacy', 'canonical'):
                url = rule[label + '_url']
                raw, meta = read_capture(root / manifest['captures'][url]['metadata'])
                parsed[label] = parse_boxscore(raw, teams=aliases, game_date=game['date'], sport='baseball')
                evidence[label] = {'requested_url': url, 'sha256': meta['sha256']}
            keys = sorted({(team, row['first_name'], row['last_name']) for result in parsed.values()
                           for kind in ('hitting', 'pitching') for team, rows in result[kind].items() for row in rows})
            players = {key: SimpleNamespace(pk=index, first_name=key[1], last_name=key[2]) for index, key in enumerate(keys, 1)}
            prepared = {}
            for label, result in parsed.items():
                prepared[label] = {'omitted_teams': []}
                for kind in ('hitting', 'pitching'):
                    prepared[label][kind] = [(players[(team, row['first_name'], row['last_name'])],
                        {key: value for key, value in row.items() if key not in {'first_name', 'last_name'}})
                        for team, rows in result[kind].items() for row in rows]
            resolved = reviewed_mirror_policy(game, evidence['canonical'], evidence['legacy'], prepared['canonical'], prepared['legacy'])
            self.assertEqual(resolved['reason'], 'resolved official mirror conflict using current calendar-linked source')
            self.assertTrue(resolved['field_differences'])
            self.assertIn('does not establish independent season-total agreement', resolved['limitation'])
            if rule['event'].endswith(':67993'):
                sergio = next(row for row in resolved['field_differences'] if row['name'] == 'Sergio Hormazabal')
                self.assertEqual(sergio['fields']['doubles'], {'prior': 1, 'current': 0})
                self.assertEqual(sergio['fields']['rbi'], {'prior': 1, 'current': 0})
            with self.assertRaisesMessage(SourceError, 'body hash changed'):
                reviewed_mirror_policy(game, {**evidence['canonical'], 'sha256': 'changed'}, evidence['legacy'],
                                       prepared['canonical'], prepared['legacy'])
            shortened = {**prepared['legacy'], 'pitching': prepared['legacy']['pitching'][:-1]}
            with self.assertRaisesMessage(SourceError, 'player identities differ'):
                reviewed_mirror_policy(game, evidence['canonical'], evidence['legacy'], prepared['canonical'], shortened)
            with self.assertRaisesMessage(SourceError, 'fixture changed'):
                reviewed_mirror_policy({**game, 'home_score': game['home_score'] + 1}, evidence['canonical'], evidence['legacy'],
                                       prepared['canonical'], prepared['legacy'])
