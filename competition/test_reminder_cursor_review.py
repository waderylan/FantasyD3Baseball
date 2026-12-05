"""Autocommit reminders must close scan cursors before callback rollbacks."""
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection, transaction
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext

from competition.community_models import Notification
from competition.models import League, LeaguePolicy
from competition.notifications import lineup_reminders


class ReminderCursorTests(TransactionTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user('reminder-cursor-owner')
        self.leagues = [self.create_league(f'League {i}') for i in range(5)]

    def create_league(self, name):
        league = League.objects.create(name=name, season=2026, commissioner=self.owner, status='active')
        LeaguePolicy.objects.create(league=league, features={'notifications': True})
        return league

    def test_actual_noop_commands_process_multiple_leagues_without_open_rollback_cursor(self):
        self.assertFalse(connection.in_atomic_block)
        for command in ('run_league_jobs', 'send_lineup_reminders'):
            with self.subTest(command=command):
                output = StringIO()
                # Every callback performs its real top-level atomic rollback:
                # these active leagues have no upcoming week to notify.
                call_command(command, stdout=output)
                self.assertIn('0', output.getvalue())
                self.assertFalse(League.objects.exclude(revision=0).exists())
                self.assertEqual(Notification.objects.count(), 0)

    def test_bounded_scan_closes_each_batch_and_ignores_new_leagues_until_next_pass(self):
        for command in ('run_league_jobs', 'send_lineup_reminders'):
            with self.subTest(command=command):
                module = f'competition.management.commands.{command}'
                expected = list(League.objects.order_by('pk').values_list('pk', flat=True))
                observed, batch_counts = [], []
                created = []
                with CaptureQueriesContext(connection) as queries:
                    def callback(league, **kwargs):
                        observed.append(league.pk)
                        batch_counts.append(sum('FROM "competition_league"' in query['sql']
                            and query['sql'].rstrip().endswith('LIMIT 2') for query in queries.captured_queries))
                        result = lineup_reminders(league, **kwargs)
                        if not created:
                            created.append(self.create_league(f'Created during {command}').pk)
                        return result
                    with patch(module + '.REMINDER_BATCH_SIZE', 2), patch(module + '.lineup_reminders', side_effect=callback):
                        call_command(command, stdout=StringIO())
                self.assertEqual(observed, expected)
                self.assertEqual(batch_counts, [i // 2 + 1 for i in range(len(expected))])
                self.assertNotIn(created[0], observed)
                self.assertFalse(League.objects.exclude(revision=0).exists())

    def test_noop_rollback_keeps_an_outer_transaction_usable(self):
        for command in ('run_league_jobs', 'send_lineup_reminders'):
            with self.subTest(command=command), transaction.atomic():
                League.objects.filter(pk=self.leagues[0].pk).update(name='Outer write survives')
                call_command(command, stdout=StringIO())
                self.assertFalse(transaction.get_rollback())
                self.assertEqual(League.objects.get(pk=self.leagues[0].pk).name, 'Outer write survives')
        self.assertFalse(League.objects.exclude(revision=0).exists())
