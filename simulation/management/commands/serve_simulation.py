"""Serve one marked local instance and its bounded worker together."""
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from simulation.isolation import instance_environment, load_workspace


class Command(BaseCommand):
    help = 'Open an existing isolated simulation on loopback with its source worker. Ctrl+C stops both.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--name', required=True)
        parser.add_argument('--port', type=int, default=8775)
        parser.add_argument('--iterations', type=int, default=3600)
        parser.add_argument('--interval', type=float, default=1)

    def handle(self, *args, **options):
        name, port = options['name'], options['port']
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', name):
            raise CommandError('Choose an existing simulation name.')
        if not 1024 <= port <= 65535 or not 1 <= options['iterations'] <= 100000 or not .1 <= options['interval'] <= 30:
            raise CommandError('Use port 1024-65535, 1-100000 iterations, and an interval of 0.1-30 seconds.')
        workspace, _ = load_workspace(Path(settings.BASE_DIR) / '.local' / 'simulations' / name,
                                      base_dir=settings.BASE_DIR)
        with socket.socket() as listener:
            try:
                listener.bind(('127.0.0.1', port))
            except OSError as exc:
                raise CommandError(f'Port {port} is already in use. Choose another port.') from exc
        environment = instance_environment(workspace)
        environment['PYTHONUNBUFFERED'] = '1'
        command = [sys.executable, str(Path(settings.BASE_DIR) / 'manage.py')]
        process_options = {'cwd': settings.BASE_DIR, 'env': environment,
            'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0}
        children, logs = [], []
        exited = None
        try:
            for label, arguments in [('server', ['runserver', f'127.0.0.1:{port}', '--noreload']),
                    ('worker', ['simulation_worker', '--iterations', str(options['iterations']),
                                '--interval', str(options['interval']), '--max-days', '1'])]:
                stream = (workspace / f'{label}.log').open('a', encoding='utf-8')
                logs.append(stream)
                process = subprocess.Popen([*command, *arguments, '--settings=fantasy_baseball.simulation_settings'],
                    stdout=stream, stderr=subprocess.STDOUT, **process_options)
                children.append((label, process))
            self.stdout.write(f'Season simulator: http://127.0.0.1:{port}/simulation/\n'
                              f'Instance: {workspace}\nSource work begins when queued from the page. Ctrl+C stops both processes.')
            self.stdout.flush()
            while True:
                exited = next(((label, process.returncode) for label, process in children if process.poll() is not None), None)
                if exited:
                    break
                time.sleep(.25)
        except KeyboardInterrupt:
            self.stdout.write('Stopping the local simulator. Completed steps are preserved.')
        finally:
            for _, process in children:
                if process.poll() is None:
                    process.terminate()
            for _, process in children:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            for stream in logs:
                stream.close()
        if exited and exited[1]:
            raise CommandError(f'{exited[0].capitalize()} stopped with exit {exited[1]}; see {workspace / (exited[0] + ".log")}.')
