"""Roster details from exact, individually reviewed official PDF documents."""
import copy
import datetime as dt
import hashlib
import json
from pathlib import Path
import re

from league.roster_documents import DOCUMENTS, parse_roster_document
from league.sources import SourceError, canonical_url, fetch_source, normalize_name, read_capture, school_source_hosts


PROFILE_FIELDS = ('height_inches', 'weight_lbs', 'hometown', 'high_school', 'roster_position', 'bio')
_ROW = re.compile(r'(\d{1,3}) (.+?) (?:Fy\.|Fr\.|So\.|Jr\.|Sr\.|Gr\.) ([A-Z0-9/]+) [LRBS]/[LRBS] (.+)')


def attach_document_profiles(records, *, review, season):
    """Called only after the complete document bytes and table passed review checks."""
    for record in records:
        raw = {'roster_position': record.pop('_profile_position'), 'hometown': record.pop('_profile_hometown')}
        row = record.pop('_document_row')
        source_fields = {}
        profile = {'source_url': review['url'], 'source_sha256': review['sha256'], 'source_fields': source_fields}
        for field, value in raw.items():
            # Preserve the extraction defect as evidence, without publishing a
            # guessed character in a searchable hometown.
            if '\ufffd' in value:
                profile.setdefault('_warnings', []).append({'field': field, 'raw_value': value,
                    'error': 'The reviewed PDF has an unreadable text character.'})
                continue
            profile[field] = value
            source_fields[field] = {'source_url': review['url'], 'source_sha256': review['sha256'],
                'season': season, 'raw_value': value, 'document_page': review['page'] + 1,
                'document_team_heading': review['team_heading'],
                'document_athlete_name': f"{record['first_name']} {record['last_name']}",
                'document_jersey': record['_jersey'], 'document_row': row}
        record['profile'] = profile
    return records


def reviewed_document_source(player, *, field, source_url, digest, evidence):
    """Authorize an exact document for this school, sport, season and athlete only."""
    hosts = school_source_hosts(player.real_team.roster_url)
    review = next((review for (host, sport, season), review in DOCUMENTS.items()
        if host in hosts and sport == player.real_team.sport and season == player.season
        and canonical_url(source_url) == canonical_url(review['url']) and digest == review['sha256']), None)
    if review is None or field not in {'roster_position', 'hometown'}:
        return False
    if (type(evidence.get('document_page')) is not int or any(not isinstance(evidence.get(key), str)
            for key in ('document_team_heading', 'document_athlete_name', 'document_jersey', 'document_row'))):
        return False
    if (evidence.get('document_page') != review['page'] + 1
            or evidence.get('document_team_heading') != review['team_heading']
            or normalize_name(evidence.get('document_athlete_name', '')) != normalize_name(f'{player.first_name} {player.last_name}')
            or evidence.get('season') != player.season):
        return False
    match = _ROW.fullmatch(evidence.get('document_row', ''))
    if match is None:
        return False
    jersey, name, position, hometown = match.groups()
    return (jersey == evidence.get('document_jersey')
        and normalize_name(name) == normalize_name(f'{player.first_name} {player.last_name}')
        and evidence.get('raw_value') == {'roster_position': position, 'hometown': hometown}[field])


def stamp_document_retrieval(profile, *, capture_dir):
    """Use verified capture wall time; bytes alone establish no retrieval time."""
    if not capture_dir:
        return
    root = Path(capture_dir)
    digest, url = profile['source_sha256'], canonical_url(profile['source_url'])
    candidates = [root / (digest + '-' + hashlib.sha256(url.encode()).hexdigest()[:16] + '.source.json'),
                  root / (digest + '.source.json')]
    for path in candidates:
        if not path.exists():
            continue
        _, metadata = read_capture(path)
        if metadata.get('sha256') != digest or canonical_url(metadata.get('url', '')) != url:
            continue
        value = metadata.get('fetched_at')
        try:
            timestamp = dt.datetime.fromisoformat(value)
        except (ValueError, TypeError) as exc:
            raise SourceError('Invalid reviewed-document retrieval timestamp.') from exc
        if timestamp.utcoffset() is None:
            raise SourceError('Reviewed-document retrieval timestamp needs a timezone.')
        profile['retrieved_at'] = value
        for evidence in profile['source_fields'].values():
            evidence['retrieved_at'] = value
        return


def enrich_document_profiles(records, *, athletics_url, season, sport, capture_dir=None, refresh=False):
    """Fetch the scoped reviewed PDF and enrich existing, validated roster identities."""
    hosts = school_source_hosts(athletics_url)
    review = next((review for (host, selected_sport, selected_season), review in DOCUMENTS.items()
        if host in hosts and selected_sport == sport and selected_season == season), None)
    if review is None:
        return None
    content = fetch_source(review['url'], capture_dir=capture_dir, refresh=refresh,
        maximum_bytes=8_000_000, expected_hosts=school_source_hosts(review['url']))
    document = parse_roster_document(content, review=review, season=season, sport=sport)
    identities = {normalize_name(f"{row['first_name']} {row['last_name']}"): row for row in document}
    output, warnings = copy.deepcopy(records), []
    for record in output:
        name = f"{record['first_name']} {record['last_name']}"
        matched = identities.get(normalize_name(name))
        if matched is None or record.get('season', season) != season:
            raise SourceError('Player profile identity or season is absent from the reviewed roster document.')
        profile = copy.deepcopy(matched['profile'])
        stamp_document_retrieval(profile, capture_dir=capture_dir)
        for warning in profile.pop('_warnings', []):
            warnings.append({'player': name, 'source_url': review['url'], **warning})
        record['profile'] = profile
    return {'records': output, 'warnings': warnings, 'source_url': review['url'], 'biography_requests': 0,
        'biographies_unrequested': len(output),
        'counts': {field: sum(record.get('profile', {}).get(field) not in (None, '') for record in output)
            for field in PROFILE_FIELDS}}
