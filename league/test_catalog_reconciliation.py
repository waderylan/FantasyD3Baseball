"""Regression coverage for audited identity merges and tenant history."""
import datetime
import io
from contextlib import contextmanager
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from competition.models import (Draft, DraftPick, DraftQueueItem, League, Lineup,
                                RosterEntry, SiteAudit, StatDispute, StatOverride,
                                Team, Trade, TradeItem, WatchedPlayer, Week)
from league.catalog_reconciliation import apply_reconciliation, build_plan, snapshot
from league.models import (Conference, ConferenceMembership, HittingGameLog,
                           PitchingGameLog, Player, PlayerProfile, RealGame, RealTeam)


class CatalogReconciliationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = get_user_model().objects.create_superuser(username='meta', password='test-only')
        cls.other = get_user_model().objects.create_user(username='manager')
        cls.conference = Conference.objects.create(name='Liberty', slug='liberty')
        cls.bard = RealTeam.objects.create(name='Bard College', abbreviation='BARD')
        cls.union = RealTeam.objects.create(name='Union College', abbreviation='UNI')
        cls.slu = RealTeam.objects.create(name='St. Lawrence University', abbreviation='SLU')
        for team in (cls.bard, cls.union, cls.slu):
            ConferenceMembership.objects.create(conference=cls.conference, team=team, season=2026, sport='baseball')
        cls.sergio = Player.objects.create(real_team=cls.bard, first_name='Sergio', last_name='Hormazabal', position='IF', class_year='FY')
        cls.duplicate = Player.objects.create(real_team=cls.bard, first_name='Sergio', last_name='Hormazabal', position='OF')
        cls.boucher = Player.objects.create(real_team=cls.bard, first_name='Charles-Antoine', last_name='Boucher', position='OF', class_year='SO')
        cls.benjamin = Player.objects.create(real_team=cls.union, first_name='Benjamin', last_name='Raphael', position='IF', class_year='JR')
        cls.ben = Player.objects.create(real_team=cls.union, first_name='Ben', last_name='Raphael', position='IF', class_year='JR',
                                       source_id='18738', source_url='https://unionathletics.com/sports/baseball/roster/ben-raphael/18738')
        cls.lukas = Player.objects.create(real_team=cls.slu, first_name='Lukas', last_name='Sharrock', position='P', class_year='SO')
        cls.game = RealGame.objects.create(date=datetime.date(2026, 3, 1), home_team=cls.bard, away_team=cls.union)
        cls.league = League.objects.create(name='First league', season=2026, commissioner=cls.other)
        cls.league.conferences.add(cls.conference)
        cls.team = Team.objects.create(league=cls.league, owner=cls.other, name='First team')
        cls.second = League.objects.create(name='Second league', season=2026, commissioner=cls.other)
        cls.second.conferences.add(cls.conference)
        cls.second_team = Team.objects.create(league=cls.second, owner=cls.other, name='Second team')

    def plan(self, **kwargs):
        return build_plan(season=2026, sport='baseball', conferences=['liberty'], **kwargs)

    def apply(self, **kwargs):
        return apply_reconciliation(season=2026, sport='baseball', conferences=['liberty'], actor=kwargs.pop('actor', self.actor), **kwargs)

    def week(self, number=1):
        start = datetime.date(2026, 3, 2) + datetime.timedelta(weeks=number - 1)
        return Week.objects.create(league=self.league, number=number, start_date=start, end_date=start + datetime.timedelta(days=6))

    def test_preview_reads_verified_capture_and_preserves_roster_omission(self):
        before = list(Player.objects.values())
        plan = self.plan()
        self.assertEqual(len(plan['changes']), 3)
        self.assertEqual(plan['conflicts'], [])
        self.assertEqual(plan['unresolved'], [])
        self.assertEqual(plan['preserved'][0]['player'], self.lukas.pk)
        self.assertEqual(before, list(Player.objects.values()))
        self.assertFalse(SiteAudit.objects.exists())
        self.apply()
        self.sergio.refresh_from_db()
        self.boucher.refresh_from_db()
        self.assertEqual(self.sergio.source_id, '7966')
        self.assertEqual(self.boucher.source_id, '7938')
        self.assertTrue(Player.objects.filter(pk=self.lukas.pk).exists())
        self.assertFalse(Player.objects.filter(pk__in=[self.duplicate.pk, self.benjamin.pk]).exists())
        self.assertEqual(self.plan()['changes'], [])
        self.assertEqual(SiteAudit.objects.count(), 3)
        self.apply()
        self.assertEqual(SiteAudit.objects.count(), 3)

    def test_transfers_every_reference_and_keeps_tenant_history(self):
        old = self.benjamin
        now = timezone.now()
        historical = RosterEntry.objects.create(league=self.league, team=self.team, player=old,
            slot_type='IF', acquired_at=now - datetime.timedelta(days=20), released_at=now - datetime.timedelta(days=10))
        live = RosterEntry.objects.create(league=self.league, team=self.team, player=self.ben, slot_type='IF')
        other_live = RosterEntry.objects.create(league=self.second, team=self.second_team, player=old, slot_type='IF')
        draft = Draft.objects.create(league=self.league)
        pick = DraftPick.objects.create(draft=draft, number=1, round_number=1, team=self.team, player=old)
        lineup = Lineup.objects.create(team=self.team, week=self.week(), player=old, slot_type='IF', slot_number=1)
        trade = Trade.objects.create(league=self.league, sender=self.team,
            receiver=Team.objects.create(league=self.league, owner=self.actor, name='Receiver'))
        item = TradeItem.objects.create(trade=trade, player=old, direction='give')
        dispute = StatDispute.objects.create(league=self.league, team=self.team, player=old, game=self.game,
            stat_type='hitting', proposed_data={'hits': 2})
        override = StatOverride.objects.create(league=self.league, player=old, game=self.game, stat_type='hitting', data={'hits': 2})
        watch = WatchedPlayer.objects.create(league=self.league, owner=self.other, player=old)
        queue = DraftQueueItem.objects.create(team=self.team, player=old, rank=3)
        hitting = HittingGameLog.objects.create(player=old, game=self.game, ab=4, hits=2, doubles=1, runs=1)
        pitching = PitchingGameLog.objects.create(player=old, game=self.game, outs=7, hits=2, so=3)
        rows = [historical, other_live, pick, lineup, item, dispute, override, watch, queue, hitting, pitching]
        before = [snapshot(row) for row in rows]
        self.apply()
        for row, original in zip(rows, before):
            row.refresh_from_db()
            expected = {**original, 'player_id': self.ben.pk}
            self.assertEqual(snapshot(row), expected)
        live.refresh_from_db()
        self.assertEqual(live.player_id, self.ben.pk)
        audit = SiteAudit.objects.get(after__canonical_player=self.ben.pk)
        self.assertEqual(audit.actor, self.actor)
        self.assertIsNone(audit.league)
        self.assertIn(self.benjamin.pk, audit.after['removed_players'])
        self.assertEqual(len(audit.after['transfers']), len(rows))
        self.assertEqual(RosterEntry.objects.filter(league=self.league).count(), 2)
        self.assertEqual(RosterEntry.objects.filter(league=self.second).count(), 1)

    def test_identical_stat_rows_are_archived_before_deduplication(self):
        keep = HittingGameLog.objects.create(player=self.ben, game=self.game, ab=3, hits=1)
        duplicate = HittingGameLog.objects.create(player=self.benjamin, game=self.game, ab=3, hits=1)
        original = snapshot(duplicate)
        self.apply()
        self.assertEqual(HittingGameLog.objects.count(), 1)
        self.assertTrue(HittingGameLog.objects.filter(pk=keep.pk).exists())
        audit = SiteAudit.objects.get(after__canonical_player=self.ben.pk)
        self.assertEqual(audit.before['redundant_rows'][0]['row'], original)
        self.assertEqual(audit.before['redundant_rows'][0]['kept_id'], keep.pk)

    def profile(self, player, **overrides):
        url = 'https://unionathletics.com/sports/baseball/roster/ben-raphael/18738'
        if player.real_team_id == self.bard.pk:
            url = 'https://bardathletics.com/sports/baseball/roster/sergio-hormazabal/7966'
        values = {'hometown': 'Albany, N.Y.', 'height_inches': '72.50',
            'source_url': url, 'source_sha256': 'a' * 64,
            'retrieved_at': datetime.datetime(2026, 12, 4, tzinfo=datetime.timezone.utc),
            'source_fields': {key: {'source_url': url, 'source_sha256': 'a' * 64,
                'season': 2026, 'raw_value': value} for key, value in
                [('hometown', 'Albany, N.Y.'), ('height_inches', '6-0.5')]}}
        values.update(overrides)
        return PlayerProfile.objects.create(player=player, **values)

    def test_profile_transfers_from_removed_identity_with_primary_key_and_evidence_preserved(self):
        profile = self.profile(self.benjamin)
        before = snapshot(profile)
        self.apply()
        profile.refresh_from_db()
        self.assertEqual(snapshot(profile), {**before, 'player_id': self.ben.pk})
        self.assertFalse(Player.objects.filter(pk=self.benjamin.pk).exists())
        audit = SiteAudit.objects.get(after__canonical_player=self.ben.pk)
        self.assertIn({'model': 'league.playerprofile', 'id': profile.pk, 'field': 'player_id'},
            audit.after['transfers'])

    def test_profile_on_canonical_identity_does_not_block_reviewed_correction(self):
        profile = self.profile(self.sergio)
        before = snapshot(profile)
        self.assertEqual(self.plan()['conflicts'], [])
        self.apply()
        profile.refresh_from_db()
        self.sergio.refresh_from_db()
        self.assertEqual(snapshot(profile), before)
        self.assertEqual(self.sergio.source_id, '7966')
        self.assertEqual(profile.player_id, self.sergio.pk)

    def test_identical_profiles_keep_canonical_row_and_archive_complete_redundant_evidence(self):
        duplicate = self.profile(self.benjamin)
        keep = self.profile(self.ben)
        original = snapshot(duplicate)
        self.apply()
        self.assertFalse(PlayerProfile.objects.filter(pk=duplicate.pk).exists())
        keep.refresh_from_db()
        self.assertEqual(keep.player_id, self.ben.pk)
        audit = SiteAudit.objects.get(after__canonical_player=self.ben.pk)
        self.assertIn({'model': 'league.playerprofile', 'row': original, 'kept_id': keep.pk},
            audit.before['redundant_rows'])

    def test_different_profile_facts_or_evidence_stop_every_reconciliation_write(self):
        for difference in ('hometown', 'height_inches', 'source_fields', 'retrieved_at'):
            with self.subTest(difference=difference):
                duplicate = self.profile(self.benjamin)
                keep = self.profile(self.ben)
                if difference == 'hometown':
                    keep.hometown = 'Boston, Mass.'
                elif difference == 'height_inches':
                    keep.height_inches = '73.00'
                elif difference == 'source_fields':
                    keep.source_fields['hometown']['source_sha256'] = 'b' * 64
                else:
                    keep.retrieved_at += datetime.timedelta(seconds=1)
                keep.save()
                before_players = list(Player.objects.order_by('pk').values())
                before_profiles = list(PlayerProfile.objects.order_by('pk').values())
                self.assertTrue(any('Conflicting league.playerprofile records' in error
                    for error in self.plan()['conflicts']))
                with self.assertRaises(ValidationError):
                    self.apply()
                self.assertEqual(before_players, list(Player.objects.order_by('pk').values()))
                self.assertEqual(before_profiles, list(PlayerProfile.objects.order_by('pk').values()))
                self.assertFalse(SiteAudit.objects.exists())
                PlayerProfile.objects.filter(pk__in=[duplicate.pk, keep.pk]).delete()

    def test_profile_incompatible_with_canonical_source_scope_blocks_transfer(self):
        profile = self.profile(self.benjamin)
        profile.source_fields['hometown']['season'] = 2027
        profile.save(update_fields=['source_fields'])
        before = snapshot(profile)
        self.assertTrue(any('invalid for canonical player' in error for error in self.plan()['conflicts']))
        with self.assertRaises(ValidationError):
            self.apply()
        profile.refresh_from_db()
        self.assertEqual(snapshot(profile), before)
        self.assertTrue(Player.objects.filter(pk=self.benjamin.pk).exists())
        self.assertFalse(SiteAudit.objects.exists())

    def test_new_feature_references_keep_claim_bids_and_both_player_roles(self):
        from competition.community_models import TradeListing
        from competition.waiver_models import WaiverClaim, WaiverRound
        round = WaiverRound.objects.create(league=self.league, closes_at=timezone.now(), mode='faab')
        acquire = WaiverClaim.objects.create(league=self.league, round=round, team=self.team,
            submitted_by=self.other, player=self.benjamin, drop_player=self.sergio, rank=1, bid=37)
        drop = WaiverClaim.objects.create(league=self.league, round=round, team=self.team,
            submitted_by=self.other, player=self.boucher, drop_player=self.benjamin, rank=2, bid=11)
        listing = TradeListing.objects.create(league=self.league, team=self.team, player=self.benjamin, note='Private manager note')
        ids = acquire.pk, drop.pk, listing.pk
        self.apply()
        acquire.refresh_from_db(); drop.refresh_from_db(); listing.refresh_from_db()
        self.assertEqual((acquire.pk, drop.pk, listing.pk), ids)
        self.assertEqual((acquire.player_id, acquire.bid, drop.drop_player_id, drop.bid, listing.player_id),
                         (self.ben.pk, 37, self.ben.pk, 11, self.ben.pk))

    def test_identity_merge_rejects_conflicting_claims_or_self_drops_atomically(self):
        from competition.waiver_models import WaiverClaim, WaiverRound
        round = WaiverRound.objects.create(league=self.league, closes_at=timezone.now(), mode='faab')
        claim = WaiverClaim.objects.create(league=self.league, round=round, team=self.team,
            submitted_by=self.other, player=self.benjamin, drop_player=self.ben, rank=1, bid=37)
        before = snapshot(claim)
        with self.assertRaises(ValidationError):
            self.apply()
        claim.refresh_from_db()
        self.assertEqual(snapshot(claim), before)
        self.assertTrue(Player.objects.filter(pk=self.benjamin.pk).exists())

    def test_conflicting_stats_roll_back_entire_scope(self):
        HittingGameLog.objects.create(player=self.ben, game=self.game, ab=3, hits=1)
        HittingGameLog.objects.create(player=self.benjamin, game=self.game, ab=3, hits=2)
        before = list(Player.objects.values())
        with self.assertRaisesRegex(ValidationError, 'Conflicting league.hittinggamelog'):
            self.apply()
        self.assertEqual(before, list(Player.objects.values()))
        self.assertEqual(HittingGameLog.objects.count(), 2)
        self.assertFalse(SiteAudit.objects.exists())

    def test_same_league_ownership_conflict_preserves_both_owners(self):
        away = Team.objects.create(league=self.league, owner=self.actor, name='Other owner')
        RosterEntry.objects.create(league=self.league, team=self.team, player=self.ben, slot_type='IF')
        RosterEntry.objects.create(league=self.league, team=away, player=self.benjamin, slot_type='IF')
        with self.assertRaisesRegex(ValidationError, 'Duplicate live ownership'):
            self.apply()
        self.assertEqual(RosterEntry.objects.count(), 2)
        self.assertTrue(Player.objects.filter(pk=self.duplicate.pk).exists())
        self.assertFalse(SiteAudit.objects.exists())

    def test_historical_snapshot_draft_and_override_collisions_are_explicit(self):
        week = self.week()
        Lineup.objects.create(team=self.team, week=week, player=self.ben, slot_type='IF', slot_number=1)
        Lineup.objects.create(team=self.team, week=week, player=self.benjamin, slot_type='IF', slot_number=2)
        draft = Draft.objects.create(league=self.league)
        DraftPick.objects.create(draft=draft, number=1, round_number=1, team=self.team, player=self.ben)
        DraftPick.objects.create(draft=draft, number=2, round_number=2, team=self.team, player=self.benjamin)
        for player, hits in [(self.ben, 1), (self.benjamin, 2)]:
            StatOverride.objects.create(league=self.league, player=player, game=self.game, stat_type='hitting', data={'hits': hits})
        conflicts = '\n'.join(self.plan()['conflicts'])
        for expected in ['historical lineup', 'competition.draftpick', 'competition.statoverride']:
            self.assertIn(expected, conflicts)
        with self.assertRaises(ValidationError):
            self.apply()
        self.assertEqual(Lineup.objects.count(), 2)
        self.assertEqual(DraftPick.objects.count(), 2)
        self.assertEqual(StatOverride.objects.count(), 2)

    def test_rejects_live_slot_incompatible_with_official_identity(self):
        RosterEntry.objects.create(league=self.league, team=self.team, player=self.duplicate, slot_type='OF')
        with self.assertRaisesRegex(ValidationError, 'ineligible for live roster'):
            self.apply()

    def test_unreviewed_duplicate_is_reported_once_and_blocks_apply(self):
        for unused in range(3):
            Player.objects.create(real_team=self.bard, first_name='Unknown', last_name='Identity', position='P')
        plan = self.plan()
        self.assertEqual(len(plan['unresolved']), 1)
        self.assertEqual(len(plan['unresolved'][0]['players']), 3)
        with self.assertRaisesRegex(ValidationError, 'Unresolved duplicate'):
            self.apply()
        self.assertTrue(Player.objects.filter(pk=self.duplicate.pk).exists())

    def test_conflicting_official_source_identity_is_never_overwritten(self):
        self.duplicate.source_id = 'other-official-player'
        self.duplicate.save()
        with self.assertRaisesRegex(ValidationError, 'Conflicting source ID'):
            self.apply()
        self.duplicate.refresh_from_db()
        self.assertEqual(self.duplicate.source_id, 'other-official-player')

    def test_unreviewed_extra_legacy_rows_and_missing_evidence_block_apply(self):
        Player.objects.create(real_team=self.union, first_name='Benjamin', last_name='Raphael', position='IF', class_year='JR')
        with self.assertRaisesRegex(ValidationError, 'Unreviewed Raphael duplicate pattern'):
            self.apply()
        self.assertFalse(SiteAudit.objects.exists())
        with patch('league.catalog_reconciliation.supporting_capture', side_effect=ValidationError('source evidence missing')):
            with self.assertRaisesRegex(ValidationError, 'source evidence missing'):
                self.apply()
        self.assertTrue(Player.objects.filter(pk=self.duplicate.pk).exists())

    def test_scope_uses_season_memberships_and_keeps_other_sport_and_year(self):
        past = Player.objects.create(real_team=self.bard, season=2025, first_name='Sergio', last_name='Hormazabal', position='P')
        softball = RealTeam.objects.create(name='Bard College', abbreviation='BARD', sport='softball')
        other = Player.objects.create(real_team=softball, first_name='Sergio', last_name='Hormazabal', position='P')
        wrong_conference = Conference.objects.create(name='Wrong', slug='wrong')
        self.bard.conference = wrong_conference
        self.bard.save()
        self.apply()
        self.assertTrue(Player.objects.filter(pk=past.pk, source_id='').exists())
        self.assertTrue(Player.objects.filter(pk=other.pk, source_id='').exists())
        with self.assertRaisesRegex(ValidationError, 'No season memberships'):
            build_plan(season=2025, sport='baseball', conferences=['liberty'])
        with self.assertRaises(ValidationError):
            build_plan(season=2026, sport='baseball', conferences=[])

    def test_apply_requires_active_staff_superuser(self):
        for actor in [None, self.other]:
            with self.assertRaisesRegex(ValidationError, 'active staff superuser'):
                self.apply(actor=actor)
        self.actor.is_active = False
        with self.assertRaises(ValidationError):
            self.apply()
        self.assertFalse(SiteAudit.objects.exists())

    def test_revoked_meta_role_cannot_apply_with_a_cached_actor(self):
        before = list(Player.objects.values())
        for field in ('is_active', 'is_staff', 'is_superuser'):
            with self.subTest(field=field):
                get_user_model().objects.filter(pk=self.actor.pk).update(**{field: False})
                self.assertTrue(getattr(self.actor, field))
                with self.assertRaisesRegex(ValidationError, 'active staff superuser'):
                    self.apply()
                self.assertEqual(list(Player.objects.values()), before)
                self.assertFalse(SiteAudit.objects.exists())
                get_user_model().objects.filter(pk=self.actor.pk).update(**{field: True})

    def test_meta_role_revoked_at_transaction_entry_is_rechecked(self):
        before = list(Player.objects.values())
        real_atomic = transaction.atomic

        @contextmanager
        def revoke_before_entry(*args, **kwargs):
            get_user_model().objects.filter(pk=self.actor.pk).update(is_staff=False)
            with real_atomic(*args, **kwargs):
                yield

        with patch('league.catalog_reconciliation.transaction.atomic', revoke_before_entry):
            with self.assertRaisesRegex(ValidationError, 'active staff superuser'):
                self.apply()
        self.assertEqual(list(Player.objects.values()), before)
        self.assertFalse(SiteAudit.objects.exists())

    def test_audit_failure_rolls_back_merges_and_stat_transfers(self):
        log = PitchingGameLog.objects.create(player=self.duplicate, game=self.game, outs=1)
        before = list(Player.objects.values())
        with patch('league.catalog_reconciliation.SiteAudit.objects.create', side_effect=ValidationError('audit unavailable')):
            with self.assertRaisesRegex(ValidationError, 'audit unavailable'):
                self.apply()
        self.assertEqual(before, list(Player.objects.values()))
        log.refresh_from_db()
        self.assertEqual(log.player_id, self.duplicate.pk)
        self.assertFalse(SiteAudit.objects.exists())

    def test_cli_defaults_to_preview_requires_actor_and_is_idempotent(self):
        args = ['--season', '2026', '--sport', 'baseball', '--conference', 'liberty']
        output = io.StringIO()
        call_command('reconcile_catalog', *args, stdout=output)
        self.assertIn('3 reviewed changes', output.getvalue())
        self.assertTrue(Player.objects.filter(pk=self.duplicate.pk).exists())
        for extra in [['--apply'], ['--apply', '--actor', self.other.username], ['--apply', '--actor', 'missing']]:
            with self.assertRaises(CommandError):
                call_command('reconcile_catalog', *args, *extra, stdout=io.StringIO())
        call_command('reconcile_catalog', *args, '--apply', '--actor', self.actor.username, stdout=io.StringIO())
        output = io.StringIO()
        call_command('reconcile_catalog', *args, '--dry-run', stdout=output)
        self.assertIn('0 reviewed changes', output.getvalue())
