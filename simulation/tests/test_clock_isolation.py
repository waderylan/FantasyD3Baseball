import datetime as dt
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.utils import timezone

from fantasy_baseball import clock
from simulation.isolation import load_workspace, require_simulation_instance
from simulation.workspaces import create_workspace, validate_config


class ClockIsolationTests(SimpleTestCase):
    def test_bound_business_time_is_context_local_and_wall_time_is_untouched(self):
        instant = dt.datetime(2026, 1, 2, 4, tzinfo=dt.timezone.utc)
        wall = timezone.now()
        with clock.bind(instant):
            self.assertEqual(clock.now(), instant)
            self.assertEqual(clock.localdate(), dt.date(2026, 1, 1))
            self.assertEqual(clock.current_year(), 2026)
            self.assertGreaterEqual(timezone.now(), wall)
            with clock.bind(instant + dt.timedelta(days=1)):
                self.assertEqual(clock.now(), instant + dt.timedelta(days=1))
            self.assertEqual(clock.now(), instant)
        self.assertGreaterEqual(clock.now(), wall)
        with self.assertRaises(ValueError):
            with clock.bind(dt.datetime(2026, 1, 1)):
                pass

    def test_existing_timezone_mock_still_controls_default_business_time(self):
        instant = dt.datetime(2026, 2, 3, tzinfo=dt.timezone.utc)
        with patch('competition.services.timezone.now', return_value=instant):
            self.assertEqual(clock.now(), instant)

    def test_marker_rejects_root_database_moved_workspace_and_unmarked_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            workspace = base / '.local' / 'simulations' / 'test-run'
            workspace.mkdir(parents=True)
            with self.assertRaises(ImproperlyConfigured):
                load_workspace(workspace, base_dir=base)
            marker = {'schema': 1, 'name': workspace.name, 'workspace': str(workspace.resolve()),
                      'database': str(workspace.resolve() / 'simulation.sqlite3'), 'secret_key': 'x' * 64}
            (workspace / 'simulation-instance.json').write_text(json.dumps(marker))
            self.assertEqual(load_workspace(workspace, base_dir=base)[0], workspace.resolve())
            for database in (base / 'db.sqlite3', ':memory:', base / 'other.sqlite3'):
                with self.assertRaises(ImproperlyConfigured):
                    load_workspace(workspace, base_dir=base, database_path=database)
            marker['workspace'] = str(base / 'different')
            (workspace / 'simulation-instance.json').write_text(json.dumps(marker))
            with self.assertRaises(ImproperlyConfigured):
                load_workspace(workspace, base_dir=base)
        with self.assertRaises(ImproperlyConfigured):
            require_simulation_instance()

    def test_creation_refuses_existing_paths_and_never_copies_any_database(self):
        start, end = dt.date(2026, 1, 1), dt.date(2026, 1, 3)
        config = validate_config(season=2026, start_date=start, end_date=end,
                                  conferences=['liberty'], sports=['baseball'])
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            ordinary = base / 'db.sqlite3'
            ordinary.write_bytes(b'ordinary-data-must-not-be-copied-or-changed')
            workspace = create_workspace(base_dir=base, name='new-run', season=2026,
                                         start_date=start, end_date=end, config=config)
            self.assertEqual((workspace / 'simulation.sqlite3').read_bytes(), b'')
            self.assertEqual(ordinary.read_bytes(), b'ordinary-data-must-not-be-copied-or-changed')
            marker = (workspace / 'simulation-instance.json').read_bytes()
            with self.assertRaises(FileExistsError):
                create_workspace(base_dir=base, name='new-run', season=2026, start_date=start, end_date=end, config=config)
            self.assertEqual((workspace / 'simulation-instance.json').read_bytes(), marker)

    def test_schedule_defaults_to_a_future_monday_and_stays_inside_its_season(self):
        arguments = {'season': 2026, 'start_date': dt.date(2026, 1, 1), 'end_date': dt.date(2026, 12, 31),
                     'conferences': ['liberty'], 'sports': ['baseball']}
        self.assertEqual(validate_config(**arguments)['first_week_date'], '2026-01-05')
        arguments['start_date'] = dt.date(2026, 1, 5)
        self.assertEqual(validate_config(**arguments)['first_week_date'], '2026-01-12')
        for first, weeks in [(dt.date(2026, 1, 5), 12), (dt.date(2026, 1, 8), 12), (dt.date(2026, 12, 28), 1)]:
            with self.assertRaises(ValidationError):
                validate_config(**arguments, first_week_date=first, regular_weeks=weeks)
