"""Supervise the local web server and timed league processor together."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Run the local site, timed league worker, and private stat-alert worker. Ctrl+C stops all.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--port', type=int, default=8000)
        parser.add_argument('--iterations', type=int, default=3600,
                            help='Worker batch length; completed batches restart automatically.')
        parser.add_argument('--interval', type=float, default=1)

    def handle(self, *args, **options):
        port, iterations, interval = options['port'], options['iterations'], options['interval']
        if not 1024 <= port <= 65535 or not 1 <= iterations <= 3600 or not .1 <= interval <= 30:
            raise CommandError('Use port 1024–65535, 1–3600 iterations, and an interval of 0.1–30 seconds.')
        if os.environ.get('DJANGO_SETTINGS_MODULE') == 'fantasy_baseball.simulation_settings':
            raise CommandError('Use serve_simulation for an isolated simulation.')
        with socket.socket() as listener:
            try:
                listener.bind(('127.0.0.1', port))
            except OSError as exc:
                raise CommandError(f'Port {port} is in use. Choose another port.') from exc
        directory = Path(settings.BASE_DIR) / '.local' / 'league-server'
        directory.mkdir(parents=True, exist_ok=True)
        environment = dict(os.environ, PYTHONUNBUFFERED='1')
        command = [sys.executable, str(Path(settings.BASE_DIR) / 'manage.py')]
        process_options = {'cwd': settings.BASE_DIR, 'env': environment,
                           'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0}
        children, streams = {}, {}

        def start(label, arguments):
            if label in streams:
                streams[label].close()
            stream = (directory / f'{label}.log').open('a', encoding='utf-8')
            streams[label] = stream
            children[label] = subprocess.Popen([*command, *arguments], stdout=stream,
                stderr=subprocess.STDOUT, **process_options)

        try:
            start('server', ['runserver', f'127.0.0.1:{port}', '--noreload'])
            worker_arguments = ['run_league_jobs', '--iterations', str(iterations), '--interval', str(interval)]
            start('worker', worker_arguments)
            stats_arguments = ['process_stat_alerts', '--iterations', '3600', '--interval', '30']
            start('stat-alerts', stats_arguments)
            self.stdout.write(f'Fantasy D3: http://127.0.0.1:{port}/\nTimed league actions and stat alerts are running. Ctrl+C stops all processes.\nLogs: {directory}')
            self.stdout.flush()
            while True:
                server, worker = children['server'], children['worker']
                if server.poll() is not None:
                    raise CommandError(f'Local server stopped with exit {server.returncode}; see {directory / "server.log"}.')
                if worker.poll() is not None:
                    if worker.returncode:
                        raise CommandError(f'League worker stopped with exit {worker.returncode}; see {directory / "worker.log"}.')
                    # The job command bounds its iterations. Restart only a
                    # successful batch; failures stop both children visibly.
                    start('worker', worker_arguments)
                stats = children['stat-alerts']
                if stats.poll() is not None:
                    if stats.returncode:
                        raise CommandError(f'Stat-alert worker stopped with exit {stats.returncode}; see {directory / "stat-alerts.log"}.')
                    start('stat-alerts', stats_arguments)
                time.sleep(.25)
        except KeyboardInterrupt:
            self.stdout.write('Stopping the local site and league worker.')
        finally:
            for child in children.values():
                if child.poll() is None:
                    child.terminate()
            for child in children.values():
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)
            for stream in streams.values():
                stream.close()
