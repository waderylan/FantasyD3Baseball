"""Materialize checked-in source captures as a resumable, offline HTTP cache."""
import hashlib
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from league.sources import SourceError, canonical_url, capture_source, read_capture


def restore_cache(manifest_path, cache_dir):
    path = Path(manifest_path)
    manifest = json.loads(path.read_text(encoding='utf-8'))
    entries = []
    if isinstance(manifest.get('captures'), dict):
        for requested_url, pointer in manifest['captures'].items():
            entries.append((requested_url, pointer['metadata'], pointer.get('final_url'), pointer.get('transport', 'http')))
    elif isinstance(manifest.get('cases'), list):
        for case in manifest['cases']:
            entries.append((None, case['capture'], None, 'http'))
    else:
        raise SourceError('Source manifest needs a captures mapping or cases list.')
    if not entries:
        raise SourceError('Source manifest contains no captures.')
    verified = []
    seen = {}
    for requested_url, filename, final_url, transport in entries:
        if Path(filename).name != filename:
            raise SourceError('Capture metadata must be in the manifest directory.')
        content, metadata = read_capture(path.parent / filename)
        requested_url = canonical_url(requested_url or metadata['url'])
        final_url = canonical_url(final_url or metadata['url'])
        if canonical_url(metadata['url']) != final_url:
            raise SourceError(f'Captured redirect identity differs for {requested_url}.')
        if requested_url in seen:
            if seen[requested_url] != metadata['sha256']:
                raise SourceError(f'Source manifest has conflicting responses for {requested_url}.')
            continue
        seen[requested_url] = metadata['sha256']
        verified.append((requested_url, final_url, transport, filename))
    destination = Path(cache_dir)
    # Check every checksum before creating any restored cache entry.
    for requested_url, final_url, transport, filename in verified:
        content, original = read_capture(path.parent / filename)
        metadata = capture_source(content, url=original['url'], directory=destination,
                                  content_type=original.get('content_type', 'text/html'), compress=True)
        metadata['fetched_at'] = original['fetched_at']
        (destination / metadata['metadata_file']).write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
        index = destination / ('url-' + hashlib.sha256(requested_url.encode()).hexdigest() + '.index.json')
        index.write_text(json.dumps({'metadata': metadata['metadata_file'], 'requested_url': requested_url,
                                     'final_url': final_url, 'transport': transport}) + '\n', encoding='utf-8')
    return len(verified)


class Command(BaseCommand):
    help = 'Restore validated source captures into a local cache. No network or database writes.'

    def add_arguments(self, parser):
        parser.add_argument('--manifest', required=True)
        parser.add_argument('--cache-dir', required=True)

    def handle(self, *args, **options):
        try:
            restored = restore_cache(options['manifest'], options['cache_dir'])
        except (SourceError, ValueError, KeyError, OSError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'{restored} source responses restored with verified checksums and original retrieval dates.')
