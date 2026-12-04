"""Merge locally captured responses after checking URL identity and checksums."""
import datetime as dt
import gzip
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from league.sources import SourceError, canonical_url, read_capture


INDEX_NAME = re.compile(r'url-([0-9a-f]{64})\.index\.json\Z')


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _local_file(directory, name):
    if not isinstance(name, str) or not name or any(char in name for char in '/\\:') or name in ('.', '..'):
        raise SourceError('Capture paths must be plain filenames.')
    path = directory / name
    if path.resolve().parent != directory.resolve() or path.is_symlink():
        raise SourceError('Capture paths must stay inside their cache directory.')
    return path


def _candidate(directory, index):
    match = INDEX_NAME.fullmatch(index.name)
    if not match:
        raise SourceError('Invalid source cache index basename.')
    _local_file(directory, index.name)
    pointer = json.loads(index.read_text(encoding='utf-8'))
    metadata_path = _local_file(directory, pointer['metadata'])
    metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
    _local_file(directory, metadata['file'])
    _, metadata = read_capture(metadata_path)
    final_url = canonical_url(metadata['url'])
    requested = pointer.get('requested_url')
    if requested:
        requested = canonical_url(requested)
    else:
        # A legacy hash is not reversible. Only the recorded URL itself, or
        # its same-URL HTTP upgrade, can establish its requested identity.
        possibilities = [final_url]
        if urlsplit(final_url).scheme == 'https':
            possibilities.append(urlsplit(final_url)._replace(scheme='http').geturl())
        requested = next((url for url in possibilities if _hash(url) == match[1]), None)
        if requested is None:
            raise SourceError('Legacy index has no provable requested URL.')
    if _hash(requested) != match[1]:
        raise SourceError('Index filename hash differs from its requested URL.')
    if pointer.get('final_url'):
        if canonical_url(pointer['final_url']) != final_url:
            raise SourceError('Index final URL differs from capture metadata.')
    elif final_url not in (requested, urlsplit(requested)._replace(scheme='https').geturl()):
        raise SourceError('Legacy redirect has no verified final URL provenance.')
    timestamp = dt.datetime.fromisoformat(metadata['fetched_at'])
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise SourceError('Capture retrieval timestamp needs a timezone.')
    return {'directory': str(directory), 'index': index.name, 'metadata_path': str(metadata_path),
            'requested_url': requested, 'final_url': final_url, 'sha256': metadata['sha256'],
            'fetched_at': metadata['fetched_at'], 'transport': pointer.get('transport', metadata.get('transport', 'http')),
            'timestamp': timestamp, 'pointer': pointer, 'metadata': metadata}


def _immutable_file(directory, name, content):
    """Keep earlier artifacts, including malformed files occupying a basename."""
    path = directory / name
    attempt = 0
    while path.exists():
        if not path.is_symlink() and path.is_file() and path.read_bytes() == content:
            return path.name
        attempt += 1
        path = directory / (str(attempt) + '-' + name)
    with path.open('xb') as stream:
        stream.write(content)
    return path.name


def _metadata_file(directory, name, metadata):
    attempt = 0
    while True:
        actual = (str(attempt) + '-' if attempt else '') + name
        path = directory / actual
        content = (json.dumps({**metadata, 'metadata_file': actual}, indent=2) + '\n').encode()
        if path.exists():
            if not path.is_symlink() and path.is_file() and path.read_bytes() == content:
                return actual
            attempt += 1
            continue
        with path.open('xb') as stream:
            stream.write(content)
        return actual


def _verify_candidate(item):
    directory, index = item
    try:
        return _candidate(directory, index), None
    except (SourceError, OSError, ValueError, KeyError, TypeError) as exc:
        return None, {'directory': str(directory), 'index': index.name, 'error': str(exc)}


def merge_caches(sources, destination, *, progress=None):
    destination = Path(destination).resolve()
    directories = []
    for source in sources:
        source = Path(source).resolve()
        if not source.is_dir():
            raise SourceError(f'Source cache is not a directory: {source}')
        if source not in directories:
            directories.append(source)
    if destination.is_dir() and destination not in directories:
        directories.append(destination)
    report = {'sources': [str(path) for path in directories], 'destination': str(destination),
              'scanned': 0, 'verified': 0, 'skipped': [], 'selected': [], 'superseded': [],
              'selection': 'Newest verified retrieval timestamp; equal timestamps use SHA-256 and final URL as deterministic ties.'}
    winners = {}
    inputs = [(directory, index) for directory in directories for index in sorted(directory.glob('*.index.json'))]
    # Local checksum reads are independent. Preserve input ordering when
    # selecting winners so equal-date ties do not depend on thread timing.
    with ThreadPoolExecutor(max_workers=8) as executor:
        for candidate, error in executor.map(_verify_candidate, inputs):
            report['scanned'] += 1
            if progress and report['scanned'] % 500 == 0:
                progress('checked', report['scanned'], len(inputs))
            if error:
                report['skipped'].append(error)
                continue
            report['verified'] += 1
            url = candidate['requested_url']
            previous = winners.get(url)
            rank = lambda item: (item['timestamp'], item['sha256'], item['final_url'])
            if previous is None or rank(candidate) > rank(previous):
                if previous:
                    report['superseded'].append(_provenance(previous))
                winners[url] = candidate
            else:
                report['superseded'].append(_provenance(candidate))
    destination.mkdir(parents=True, exist_ok=True)
    for url, candidate in sorted(winners.items()):
        # Recheck the selected body immediately before writing. Inputs may be
        # read from an actively populated directory, never trusted by filename.
        content, original = read_capture(candidate['metadata_path'])
        if original != candidate['metadata']:
            raise SourceError(f'Capture changed during merge: {candidate["metadata_path"]}')
        extension = '.json' if 'json' in original.get('content_type', '') else '.pdf' if content.startswith(b'%PDF') else '.html'
        body = _immutable_file(destination, candidate['sha256'] + extension + '.gz', gzip.compress(content, mtime=0))
        metadata = {**original, 'url': candidate['final_url'], 'file': body,
                    'requested_url': url, 'transport': candidate['transport']}
        metadata.setdefault('merge_origin', _provenance(candidate))
        version = _hash(json.dumps([candidate['fetched_at'], candidate['final_url'], candidate['transport']]))[:16]
        name = candidate['sha256'] + '-' + _hash(url)[:16] + '-' + version + '.source.json'
        actual_name = _metadata_file(destination, name, metadata)
        # An occupied filename never replaces its old metadata. The index is
        # the only mutable pointer, after its chosen capture was validated.
        pointer = {**candidate['pointer'], 'metadata': actual_name, 'requested_url': url,
                   'final_url': candidate['final_url'], 'transport': candidate['transport']}
        index = destination / ('url-' + _hash(url) + '.index.json')
        if index.is_symlink():
            raise SourceError(f'Destination index is a symlink: {index}')
        temporary = destination / (index.name + '.merge-tmp')
        with temporary.open('x', encoding='utf-8') as stream:
            stream.write(json.dumps(pointer, indent=2) + '\n')
        temporary.replace(index)
        report['selected'].append({**_provenance(candidate), 'output_metadata': actual_name})
        if progress and len(report['selected']) % 500 == 0:
            progress('materialized', len(report['selected']), len(winners))
    report['selected_count'] = len(report['selected'])
    report['skipped_count'] = len(report['skipped'])
    report['superseded_count'] = len(report['superseded'])
    return report


def _provenance(candidate):
    return {key: candidate[key] for key in ('directory', 'index', 'requested_url', 'final_url',
                                           'sha256', 'fetched_at', 'transport')}
