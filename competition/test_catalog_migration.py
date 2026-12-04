"""Exercise the real migration graph against an isolated pre-import schema."""
import copy
import datetime
import json
import unittest
from unittest.mock import patch

from django.contrib.auth.hashers import check_password, make_password
from django.db import connections
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.exceptions import IrreversibleError
from django.db.models.query import QuerySet
from django.utils import timezone


class CatalogMigrationTests(unittest.TestCase):
    alias = 'default'
    old_targets = [('competition', '0005_draft_preparation'),
                   ('league', '0030_sample_catalog_marker')]

    def setUp(self):
        self.original_connection = connections['default']
        config = copy.deepcopy(self.original_connection.settings_dict)
        config['NAME'] = ':memory:'
        wrapper = self.original_connection.__class__(config, alias=self.alias)
        connections[self.alias] = wrapper
        self.connection = wrapper
        self.addCleanup(self.restore_connection)
        self.executor = MigrationExecutor(wrapper)
        self.executor.migrate(self.old_targets)
        self.old_apps = self.executor.loader.project_state(self.old_targets).apps

    def restore_connection(self):
        self.connection.close()
        connections[self.alias] = self.original_connection

    def objects(self, apps, app, name):
        return apps.get_model(app, name).objects.using(self.alias)

    def old(self, name):
        return self.objects(self.old_apps, 'league', name)

    def migrate_forward(self):
        self.executor = MigrationExecutor(self.connection)
        targets = self.executor.loader.graph.leaf_nodes()
        self.executor.migrate(targets)
        return self.executor.loader.project_state(targets).apps

    def test_empty_install_creates_no_competition_or_users(self):
        apps = self.migrate_forward()
        for app, name in [('auth', 'User'), ('competition', 'League'),
                          ('competition', 'SiteAudit')]:
            self.assertEqual(self.objects(apps, app, name).count(), 0)
        tables = set(self.connection.introspection.table_names())
        self.assertNotIn('league_fantasyteam', tables)
        self.assertNotIn('league_pointsettings', tables)
        self.assertIn('league_hittinggamelog', tables)
        self.assertIn('league_pitchinggamelog', tables)

    def test_position_change_preserves_source_slot_and_full_roster_ownership(self):
        member = self.old('FantasyTeam').create(name='Original owner', password_hash=make_password('secret'))
        program = self.old('RealTeam').create(name='Original college', abbreviation='OLD')
        # This is the original database's roster shape: an OF retained in IF4
        # plus two owned players without saved slots. Moving the OF silently
        # drops the last pitcher, although all 18 source owners fit their slots.
        source_slots = [('C', 'C', 1)] + [('IF', 'IF', n) for n in range(1, 4)]
        source_slots += [('OF', 'IF', 4)]
        source_slots += [('OF', 'OF', n) for n in range(1, 4)]
        source_slots += [('OF', 'DH', 1), ('OF', 'BN', 1), ('OF', 'BN', 3)]
        source_slots += [('P', 'P', n) for n in range(1, 6)] + [('P', 'BN', 4)]
        players = []
        for index, (position, slot_type, slot_number) in enumerate(source_slots):
            player = self.old('Player').create(
                first_name='Original', last_name=str(index), real_team_id=program.pk,
                position=position, season=2026, fantasy_team_id=member.pk)
            players.append(player)
            self.old('RosterSlot').create(fantasy_team_id=member.pk, player_id=player.pk,
                                         slot_type=slot_type, slot_number=slot_number)
        # OF1-3, DH, BN1, BN3, and IF4 already account for seven OFs.
        # The two genuinely unslotted owners are the OF in that list and a P.
        unslotted_of = players[5]
        self.old('RosterSlot').filter(player_id=unslotted_of.pk).delete()
        pitcher = self.old('Player').create(first_name='Unslotted', last_name='Pitcher',
            real_team_id=program.pk, position='P', season=2026, fantasy_team_id=member.pk)
        players.append(pitcher)
        for owner_number, roster_size in [(2, 8), (3, 2)]:
            owner = self.old('FantasyTeam').create(name=f'Owner {owner_number}', password_hash='!')
            for index in range(roster_size):
                players.append(self.old('Player').create(
                    first_name=f'Owner {owner_number}', last_name=str(index),
                    real_team_id=program.pk, position='IF', season=2026, fantasy_team_id=owner.pk))
        opponent = self.old('RealTeam').create(name='Visitor', abbreviation='VIS')
        game = self.old('RealGame').create(date=datetime.date(2026, 3, 18),
            home_team_id=program.pk, away_team_id=opponent.pk, source_url='https://example.org/original')
        log = self.old('HittingGameLog').create(player_id=players[4].pk, game_id=game.pk,
            ab=4, hits=1, doubles=2)

        apps = self.migrate_forward()
        roster = self.objects(apps, 'competition', 'RosterEntry')
        self.assertEqual(roster.count(), 28)
        self.assertEqual(set(roster.values_list('player_id', flat=True)), {p.pk for p in players})
        changed_position = roster.get(player_id=players[4].pk)
        self.assertEqual((changed_position.slot_type, changed_position.slot_number), ('IF', 4))
        report = self.objects(apps, 'competition', 'SiteAudit').get(action='migration_import').after
        self.assertTrue(any('retained despite current position OF' in issue for issue in report['issues']))
        self.assertFalse(any('ownership archived only' in issue for issue in report['issues']))
        unchanged = self.objects(apps, 'league', 'HittingGameLog').get(pk=log.pk)
        self.assertEqual((unchanged.game_id, unchanged.player_id, unchanged.ab, unchanged.hits,
                          unchanged.doubles), (game.pk, players[4].pk, 4, 1, 2))
        self.assertEqual(self.objects(apps, 'league', 'RealGame').get(pk=game.pk).source_url,
                         'https://example.org/original')

    def test_import_failure_rolls_back_accounts_and_keeps_original_tables_for_retry(self):
        member = self.old('FantasyTeam').create(name='Original owner', password_hash=make_password('secret'))
        create = QuerySet.create

        def fail_final_report(queryset, **kwargs):
            if queryset.model._meta.label_lower == 'competition.siteaudit' and kwargs.get('action') == 'migration_import':
                raise RuntimeError('Simulated failed import report')
            return create(queryset, **kwargs)

        with patch.object(QuerySet, 'create', fail_final_report):
            with self.assertRaisesRegex(RuntimeError, 'Simulated failed import report'):
                self.migrate_forward()
        self.assertEqual(self.old('FantasyTeam').get(pk=member.pk).password_hash, member.password_hash)
        self.assertEqual(self.objects(self.old_apps, 'auth', 'User').count(), 0)
        self.assertEqual(self.objects(self.old_apps, 'competition', 'League').count(), 0)
        self.assertEqual(self.objects(self.old_apps, 'competition', 'SiteAudit').count(), 0)
        with self.connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM django_migrations WHERE app='competition' AND name='0006_import_single_league'")
            self.assertEqual(cursor.fetchone()[0], 0)
        apps = self.migrate_forward()
        self.assertEqual(self.objects(apps, 'auth', 'User').count(), 1)
        self.assertEqual(self.objects(apps, 'competition', 'League').count(), 1)

    def test_downgrade_refuses_before_recreating_empty_original_tables(self):
        self.old('FantasyTeam').create(name='Original owner', password_hash=make_password('secret'))
        apps = self.migrate_forward()
        # Reversible feature tables may be removed before reaching the catalog
        # boundary. Check that the irreversible core itself stays untouched.
        core_targets = [('competition', '0008_league_discovery'),
                        ('league', '0033_schedule_source_lifecycle')]
        MigrationExecutor(self.connection).migrate(core_targets)
        tables = set(self.connection.introspection.table_names())
        self.assertNotIn('league_fantasyteam', tables)
        executor = MigrationExecutor(self.connection)
        with self.assertRaises(IrreversibleError):
            executor.migrate(self.old_targets)
        self.assertEqual(set(self.connection.introspection.table_names()), tables)
        self.assertEqual(self.objects(apps, 'auth', 'User').count(), 1)
        self.assertEqual(self.objects(apps, 'competition', 'League').count(), 1)

    def test_existing_facts_credentials_snapshots_and_private_boundaries_survive(self):
        commish_hash = make_password('commissioner-secret')
        member_hash = make_password('member-secret')
        commish = self.old('FantasyTeam').create(
            name='Commissioner', password_hash=commish_hash, is_commissioner=True)
        member = self.old('FantasyTeam').create(
            name='Member', display_name='First team', password_hash=member_hash)
        other = self.old('FantasyTeam').create(
            name='Opponent', display_name='Second team', password_hash=make_password('other-secret'))
        conference = self.old('Conference').create(
            name='Conference', slug='conference', website_url='https://example.org')
        program = self.old('RealTeam').create(name='College', abbreviation='COL', conference_id=conference.pk)
        opponent = self.old('RealTeam').create(name='Visitor', abbreviation='VIS')
        self.old('ConferenceMembership').create(
            conference_id=conference.pk, team_id=program.pk, season=2026)
        player = self.old('Player').create(
            first_name='Existing', last_name='Hitter', real_team_id=program.pk,
            position='IF', season=2026, fantasy_team_id=member.pk,
            fantasy_team_since=datetime.date(2026, 3, 9), cached_season_points='999.25')
        unknown = self.old('Player').create(
            first_name='Date', last_name='Unknown', real_team_id=program.pk,
            position='P', season=2026, fantasy_team_id=other.pk)
        coach = self.old('Coach').create(
            first_name='College', last_name='Coach', real_team_id=program.pk,
            fantasy_team_id=member.pk)
        game = self.old('RealGame').create(
            date=datetime.date(2026, 3, 10), home_team_id=program.pk,
            away_team_id=opponent.pk, source_url='https://example.org/box/?id=original',
            winner_id=program.pk)
        # Invalid old raw facts stay intact for source correction, rather than
        # becoming invented zeroes during a schema migration.
        hitting = self.old('HittingGameLog').create(
            player_id=player.pk, game_id=game.pk, ab=4, hits=1, doubles=2,
            entered_by_id=commish.pk)
        pitching = self.old('PitchingGameLog').create(
            player_id=unknown.pk, game_id=game.pk, outs=17, er=2, so=9,
            entered_by_id=commish.pk)
        self.old('RosterSlot').create(fantasy_team_id=member.pk,
                                      slot_type='IF', slot_number=1, player_id=player.pk)
        self.old('RosterSlot').create(fantasy_team_id=other.pk,
                                      slot_type='P', slot_number=1, player_id=unknown.pk)
        week = self.old('Week').create(week_number=1, start_date=datetime.date(2026, 3, 9),
                                       end_date=datetime.date(2026, 3, 15))
        empty_week = self.old('Week').create(week_number=2, start_date=datetime.date(2026, 3, 16),
                                             end_date=datetime.date(2026, 3, 22))
        self.old('ExcludedDay').create(week_id=week.pk, date=datetime.date(2026, 3, 11))
        # A previous owner differs from the current owner.
        self.old('WeeklyLineupSlot').create(fantasy_team_id=other.pk, week_id=week.pk,
                                            slot_type='IF', slot_number=1, player_id=player.pk)
        self.old('WeeklyLineupSlot').create(fantasy_team_id=other.pk, week_id=week.pk,
                                            slot_type='BN', slot_number=1, player_id=player.pk)
        self.old('Matchup').create(week_id=week.pk, team_1_id=member.pk, team_2_id=other.pk)
        self.old('Matchup').create(week_id=week.pk, team_1_id=other.pk, team_2_id=member.pk)
        self.old('PointSettings').create(single='3.25', coach_win='8.50')
        self.old('LeagueSettings').create(normal_mode=True)
        self.old('Transaction').create(transaction_type='add', fantasy_team_id=member.pk,
                                        player_id=player.pk, notes='Original transaction')
        self.old('PendingRequest').create(request_type='coach_win', submitted_by_id=member.pk,
                                           coach_id=coach.pk, game_id=game.pk,
                                           user_message='Original review request')
        self.old('ActivityEntry').create(entry_type='add', fantasy_team_id=member.pk,
                                         player_id=player.pk, description='Original activity')
        trade = self.old('Trade').create(sender_id=member.pk, receiver_id=other.pk, status='amended')
        self.old('TradeItem').create(trade_id=trade.pk, coach_id=coach.pk, direction='give')

        # A matching account name and another private competition must remain
        # untouched; an imported player may be owned once in each league.
        existing_user = self.objects(self.old_apps, 'auth', 'User').create(
            username='Member', password=make_password('unrelated-secret'),
            is_staff=True, is_superuser=True)
        unrelated = self.objects(self.old_apps, 'competition', 'League').create(
            name='Separate league', commissioner_id=existing_user.pk, season=2026)
        unrelated_team = self.objects(self.old_apps, 'competition', 'Team').create(
            league_id=unrelated.pk, owner_id=existing_user.pk, name='Separate team')
        self.objects(self.old_apps, 'competition', 'RosterEntry').create(
            league_id=unrelated.pk, team_id=unrelated_team.pk, player_id=player.pk,
            slot_type='IF', slot_number=1)
        before_game = self.old('RealGame').get(pk=game.pk).__dict__.copy()

        apps = self.migrate_forward()
        objects = lambda name: self.objects(apps, 'competition', name)
        imported = objects('League').exclude(pk=unrelated.pk).get()
        report = objects('SiteAudit').get(league_id=imported.pk, action='migration_import').after
        team = objects('Team').get(pk=report['teams'][str(member.pk)])
        previous_owner = objects('Team').get(pk=report['teams'][str(other.pk)])
        user = self.objects(apps, 'auth', 'User').get(pk=team.owner_id)
        self.assertEqual(user.password, member_hash)
        self.assertTrue(check_password('member-secret', user.password))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertNotEqual(user.pk, existing_user.pk)
        self.assertEqual(user.username, f'Member-import-{member.pk}')
        commissioner = self.objects(apps, 'auth', 'User').get(pk=imported.commissioner_id)
        self.assertEqual(commissioner.password, commish_hash)
        self.assertFalse(commissioner.is_staff)
        self.assertFalse(commissioner.is_superuser)
        self.assertEqual(objects('Team').filter(league_id=imported.pk).count(), 2)
        self.assertEqual(imported.scoring['single'], '3.25')
        self.assertEqual(imported.scoring['coach_win'], '8.50')
        self.assertEqual(list(imported.conferences.values_list('pk', flat=True)), [conference.pk])
        self.assertTrue(objects('LeaguePolicy').get(league_id=imported.pk).roster_locked)
        roster = objects('RosterEntry').get(league_id=imported.pk, player_id=player.pk)
        self.assertEqual(roster.team_id, team.pk)
        self.assertEqual(timezone.localtime(roster.acquired_at).date(), datetime.date(2026, 3, 9))
        unknown_roster = objects('RosterEntry').get(league_id=imported.pk, player_id=unknown.pk)
        self.assertEqual(unknown_roster.acquired_at.isoformat(), report['ownership_observed_at'])
        self.assertEqual(objects('CoachRosterEntry').get(league_id=imported.pk).coach_id, coach.pk)
        snapshots = objects('Lineup').filter(week_id=report['weeks'][str(week.pk)])
        self.assertEqual(snapshots.count(), 1)
        self.assertEqual(snapshots.get().team_id, previous_owner.pk)
        self.assertEqual(snapshots.get().player_id, player.pk)
        self.assertEqual(objects('CoachLineup').count(), 0)
        frozen_empty = objects('Week').get(pk=report['weeks'][str(empty_week.pk)])
        self.assertIsNotNone(frozen_empty.locked_at)
        self.assertFalse(objects('Lineup').filter(week_id=frozen_empty.pk).exists())
        self.assertEqual(objects('Week').get(pk=report['weeks'][str(week.pk)]).excluded_dates, ['2026-03-11'])
        self.assertEqual(objects('Matchup').filter(week__league_id=imported.pk).count(), 1)
        self.assertTrue(any('duplicate' in issue for issue in report['issues']))
        self.assertTrue(objects('Activity').filter(league_id=imported.pk, description='Original activity').exists())
        self.assertEqual(objects('RosterEntry').filter(player_id=player.pk).count(), 2)
        self.assertEqual(objects('RosterEntry').get(league_id=unrelated.pk).team_id, unrelated_team.pk)
        self.assertTrue(self.objects(apps, 'auth', 'User').get(pk=existing_user.pk).is_superuser)

        raw_hit = self.objects(apps, 'league', 'HittingGameLog').get(pk=hitting.pk)
        raw_pitch = self.objects(apps, 'league', 'PitchingGameLog').get(pk=pitching.pk)
        self.assertEqual((raw_hit.ab, raw_hit.hits, raw_hit.doubles), (4, 1, 2))
        self.assertEqual((raw_pitch.outs, raw_pitch.er, raw_pitch.so), (17, 2, 9))
        after_game = self.objects(apps, 'league', 'RealGame').get(pk=game.pk).__dict__
        before_game.pop('_state')
        self.assertEqual(before_game, {key: value for key, value in after_game.items() if key != '_state'})
        self.assertEqual(self.objects(apps, 'league', 'Player').get(pk=player.pk).first_name, 'Existing')
        archives = objects('SiteAudit').filter(league_id=imported.pk, action='migration_archive')
        archive_data = {entry.before['model']: entry.before['rows'] for entry in archives}
        self.assertEqual(archive_data['PendingRequest'][0]['user_message'], 'Original review request')
        self.assertEqual(archive_data['Trade'][0]['status'], 'amended')
        self.assertEqual(archive_data['HittingGameLog'][0]['entered_by_id'], commish.pk)
        self.assertNotIn('password_hash', json.dumps(archive_data))
        self.assertNotIn(commish_hash, json.dumps(archive_data))
        self.assertEqual(archive_data['Player'][0]['cached_season_points'], '999.25')
        self.assertNotIn('fantasy_team', {field.name for field in raw_hit.player._meta.fields})
