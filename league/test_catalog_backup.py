from contextlib import closing
from io import StringIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.test import SimpleTestCase

from league.management.commands.backup_catalog import backup_sqlite


class CatalogBackupTests(SimpleTestCase):
    def test_backup_includes_committed_wal_and_preserves_source(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / 'source.sqlite3'
            target = Path(directory) / 'backup.sqlite3'
            with closing(sqlite3.connect(source)) as writer:
                writer.execute('PRAGMA journal_mode=WAL')
                writer.execute('PRAGMA wal_autocheckpoint=0')
                writer.execute('CREATE TABLE catalog (name TEXT)')
                writer.execute("INSERT INTO catalog VALUES ('Official school')")
                writer.commit()
                self.assertTrue(Path(str(source) + '-wal').stat().st_size > 0)
                self.assertEqual(backup_sqlite(source, target), target.resolve())
                with closing(sqlite3.connect(target)) as backup:
                    self.assertEqual(backup.execute('SELECT name FROM catalog').fetchall(), [('Official school',)])
                self.assertEqual(writer.execute('SELECT count(*) FROM catalog').fetchone(), (1,))

    def test_existing_destination_is_preserved(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / 'source.sqlite3'
            target = Path(directory) / 'backup.sqlite3'
            with closing(sqlite3.connect(source)):
                pass
            target.write_bytes(b'keep this backup')
            with self.assertRaises(FileExistsError):
                backup_sqlite(source, target)
            self.assertEqual(target.read_bytes(), b'keep this backup')
            with self.assertRaises(ValueError):
                backup_sqlite(source, source)

    def test_missing_source_does_not_create_database_or_destination(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / 'missing.sqlite3'
            target = Path(directory) / 'backup.sqlite3'
            with self.assertRaises(sqlite3.OperationalError):
                backup_sqlite(source, target)
            self.assertFalse(source.exists())
            self.assertFalse(target.exists())

    def test_command_reports_verified_backup_checksum(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / 'source.sqlite3'
            target = Path(directory) / 'backup.sqlite3'
            with closing(sqlite3.connect(source)) as database:
                database.execute('CREATE TABLE catalog (name TEXT)')
            config = {'ENGINE': 'django.db.backends.sqlite3', 'NAME': source}
            output = StringIO()
            with patch('league.management.commands.backup_catalog.connections') as connections:
                connections.__getitem__.return_value.settings_dict = config
                call_command('backup_catalog', output=str(target), stdout=output)
                with self.assertRaises(CommandError):
                    call_command('backup_catalog', output=str(target))
            self.assertIn('Backup verified:', output.getvalue())
            self.assertIn('SHA256:', output.getvalue())

    def test_invalid_source_leaves_no_backup(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / 'invalid.sqlite3'
            target = Path(directory) / 'backup.sqlite3'
            source.write_bytes(b'not a database')
            with self.assertRaises(sqlite3.DatabaseError):
                backup_sqlite(source, target)
            self.assertFalse(target.exists())
            self.assertEqual(source.read_bytes(), b'not a database')
