"""Local launcher supervises the server and both independent bounded workers."""
from io import StringIO
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings


class ServeLeaguesTests(SimpleTestCase):
    def test_invalid_options_do_not_launch_processes(self):
        for values in ({'port': 80}, {'iterations': 0}, {'interval': 0}):
            with self.subTest(values=values), patch('competition.management.commands.serve_leagues.subprocess.Popen') as process:
                with self.assertRaises(CommandError):
                    call_command('serve_leagues', **values)
                process.assert_not_called()

    def test_keyboard_interrupt_stops_both_children_and_uses_no_reloader(self):
        with TemporaryDirectory() as directory, override_settings(BASE_DIR=directory):
            server, worker, stats = MagicMock(), MagicMock(), MagicMock()
            server.poll.return_value = worker.poll.return_value = stats.poll.return_value = None
            with patch('competition.management.commands.serve_leagues.socket.socket'), patch(
                    'competition.management.commands.serve_leagues.subprocess.Popen', side_effect=[server, worker, stats]) as process, patch(
                    'competition.management.commands.serve_leagues.time.sleep', side_effect=KeyboardInterrupt):
                call_command('serve_leagues', stdout=StringIO())
            self.assertEqual(process.call_count, 3)
            self.assertIn('--noreload', process.call_args_list[0].args[0])
            self.assertIn('run_league_jobs', process.call_args_list[1].args[0])
            self.assertIn('process_stat_alerts', process.call_args_list[2].args[0])
            server.terminate.assert_called_once()
            worker.terminate.assert_called_once()
            stats.terminate.assert_called_once()
            server.wait.assert_called_once_with(timeout=5)

    def test_worker_failure_stops_server_instead_of_silently_losing_timers(self):
        with TemporaryDirectory() as directory, override_settings(BASE_DIR=directory):
            server, worker, stats = MagicMock(), MagicMock(), MagicMock()
            server.poll.return_value = None
            worker.poll.return_value = 1
            worker.returncode = 1
            stats.poll.return_value = None
            with patch('competition.management.commands.serve_leagues.socket.socket'), patch(
                    'competition.management.commands.serve_leagues.subprocess.Popen', side_effect=[server, worker, stats]):
                with self.assertRaisesMessage(CommandError, 'League worker stopped'):
                    call_command('serve_leagues', stdout=StringIO())
            server.terminate.assert_called_once()
