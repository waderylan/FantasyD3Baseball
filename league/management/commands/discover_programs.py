"""Export national school discovery data without asserting season membership."""
import datetime as dt
import json
from pathlib import Path

from bs4 import BeautifulSoup
from django.core.management.base import BaseCommand, CommandError

from league.sources import SourceError, canonical_url, fetch_source


def parse_directory(content, *, sport):
    soup = BeautifulSoup(content, 'html.parser')
    records = []
    seen = set()
    for anchor in soup.select(f'a[href*="/athletic-scholarships/{sport}/"]'):
        parent = anchor.parent.parent
        cells = parent.find_all('div', recursive=False)
        if len(cells) != 5 or cells[-1].get_text(' ', strip=True) != 'D3':
            continue
        url = canonical_url(anchor['href'])
        if url in seen:
            continue
        seen.add(url)
        records.append({'name': anchor.get_text(' ', strip=True), 'location': cells[1].get_text(' ', strip=True),
                        'school_type': cells[2].get_text(' ', strip=True),
                        'conference_label': cells[3].get_text(' ', strip=True), 'directory_url': url})
    expected = None
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get('@type') == 'ItemList' and 'Division 3' in data.get('name', ''):
            expected = data.get('numberOfItems')
    if not records or expected != len(records):
        raise SourceError(f'Directory coverage mismatch: parsed {len(records)}, structured source count {expected}.')
    return records


class Command(BaseCommand):
    help = 'Export the national NCSA discovery directory; verify season membership on official conference sites before importing.'

    def add_arguments(self, parser):
        parser.add_argument('--sport', choices=['baseball', 'softball'], default='baseball')
        parser.add_argument('--output', required=True)
        parser.add_argument('--capture-dir')

    def handle(self, *args, **options):
        sport = options['sport']
        url = f'https://www.ncsasports.org/{sport}/division-3-colleges'
        try:
            records = parse_directory(fetch_source(url, capture_dir=options['capture_dir']), sport=sport)
        except SourceError as exc:
            raise CommandError(str(exc)) from exc
        report = {'schema': 1, 'sport': sport, 'source_url': url,
                  'retrieved_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                  'season_membership_verified': False, 'programs': records}
        Path(options['output']).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        self.stdout.write(f'{len(records)} {sport} programs exported; conference labels require season verification.')
