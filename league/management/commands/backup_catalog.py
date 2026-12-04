"""Take a consistent full SQLite backup before source catalog maintenance."""
import hashlib
from contextlib import closing
from pathlib import Path
import sqlite3

from django.core.management.base import BaseCommand, CommandError
from django.db import connections


def backup_sqlite(source, destination):
    """Include committed WAL data and refuse to replace any existing file."""
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if source == destination:
        raise ValueError('Backup destination must differ from the configured database.')
    # Open the source first, in read-only mode: a typo must not create a new DB.
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=30)) as origin:
        with destination.open('xb'):
            pass
        try:
            with closing(sqlite3.connect(destination)) as target:
                origin.backup(target)
                result = target.execute('PRAGMA integrity_check').fetchall()
                if result != [('ok',)]:
                    raise ValueError(f'Backup integrity check failed: {result!r}')
        except Exception:
            destination.unlink(missing_ok=True)
            raise
    return destination


class Command(BaseCommand):
    help = 'Back up the complete configured SQLite database, including committed WAL data, without overwriting files.'

    def add_arguments(self, parser):
        parser.add_argument('--output', required=True, help='New private .sqlite3 backup path; parent directory must exist.')

    def handle(self, *args, **options):
        config = connections['default'].settings_dict
        source = str(config['NAME'])
        if config['ENGINE'] != 'django.db.backends.sqlite3' or source == ':memory:' or source.startswith('file:'):
            raise CommandError('backup_catalog requires a file-backed SQLite default database.')
        try:
            destination = backup_sqlite(source, options['output'])
            checksum = hashlib.sha256()
            with destination.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    checksum.update(chunk)
            digest = checksum.hexdigest()
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'Backup verified: {destination}\nSHA256: {digest}')
