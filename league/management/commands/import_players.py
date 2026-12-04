"""Import explicitly scoped roster corrections from CSV or Excel."""
import csv
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from league.ingestion import resolve_team
from league.management.commands.sync_rosters import store_roster
from league.sources import SourceError, _class_year, _split_full_name, normalize_name, parse_position


class Command(BaseCommand):
    help = 'Import a season roster CSV or a Draft Board Excel sheet. Existing statistics and ownership are preserved.'

    def add_arguments(self, parser):
        parser.add_argument('--file', required=True)
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball'], default='baseball')
        parser.add_argument('--sheet', default='Draft Board')
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--clear', action='store_true', help='Rejected: roster imports never delete shared player records.')

    def handle(self, *args, **options):
        if options['clear']:
            raise CommandError('Roster imports preserve shared player records. --clear is not supported.')
        if not 1900 <= options['season'] <= 2200:
            raise CommandError('Season must be between 1900 and 2200.')
        path = Path(options['file'])
        if not path.is_file():
            raise CommandError(f'File not found: {path}')
        try:
            if path.suffix.lower() == '.csv':
                with path.open(encoding='utf-8-sig', newline='') as stream:
                    rows = list(csv.DictReader(stream))
            elif path.suffix.lower() == '.xlsx':
                import openpyxl
                workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
                try:
                    if options['sheet'] not in workbook.sheetnames:
                        raise SourceError(f'Excel sheet {options["sheet"]!r} not found.')
                    rows = [{'name': row[0], 'class_year': row[1], 'position': row[2], 'team': row[3]}
                            for row in workbook[options['sheet']].iter_rows(min_row=2, values_only=True) if any(row[:4])]
                finally:
                    workbook.close()
            else:
                raise SourceError('Roster file must be .csv or .xlsx.')
            grouped = {}
            seen = set()
            for index, row in enumerate(rows, start=2):
                position = str(row.get('position') or '').strip()
                if position.lower() in {'manager', 'mgr', 'team manager', 'student manager'}:
                    continue
                team = resolve_team(row.get('team', ''), sport=options['sport'])
                if row.get('first_name') and row.get('last_name'):
                    first, last = row['first_name'].strip(), row['last_name'].strip()
                else:
                    first, last = _split_full_name(row.get('name', ''))
                identity = (team.pk, normalize_name(first), normalize_name(last))
                if identity in seen:
                    raise SourceError(f'Duplicate roster identity at row {index}: {first} {last}.')
                seen.add(identity)
                grouped.setdefault(team.pk, (team, []))[1].append({
                    'first_name': first, 'last_name': last, 'position': parse_position(position),
                    'class_year': _class_year(row.get('class_year') or ''), 'season': options['season'],
                    'source_id': str(row.get('source_id') or ''), 'source_url': str(row.get('source_url') or ''),
                    'photo_url': str(row.get('photo_url') or ''),
                })
            if not seen:
                raise SourceError('Roster file contains no player records.')
            if not options['dry_run']:
                with transaction.atomic():
                    for team, records in grouped.values():
                        store_roster(team, records)
        except (SourceError, ValueError, OSError, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'{len(seen)} {options["sport"]} roster records validated for {options["season"]}.')
