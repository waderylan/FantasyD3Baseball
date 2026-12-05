"""Strict recovery from individually reviewed official roster documents."""
import hashlib
import io
import re
from urllib.parse import urlsplit, urljoin

from bs4 import BeautifulSoup
from pypdf import PdfReader

from league.sources import (SourceError, _class_year, _split_full_name, fetch_source,
                            normalize_name, parse_position, school_source_hosts, canonical_url, parse_program_logo)


# The cover's season is artwork, rather than extractable PDF text. The pinned
# document was visually checked: "2026 SOFTBALL SCIAC TOURNAMENT" on page 1;
# page 5 identifies La Verne and contains the complete 23-player roster.
DOCUMENTS = {
    ('leopardathletics.com', 'softball', 2026): {
        'url': 'https://s3.us-east-2.amazonaws.com/sidearm.nextgen.sites/laverne.sidearmsports.com/documents/2026/5/7/SB_Tournament_History_26.pdf',
        'sha256': '9f80d0bbefba1fe5058aed4983412882a02ccfb2a85237d9531badb0906aca3f',
        'cover_label': '2026 SOFTBALL SCIAC TOURNAMENT',
        'team_heading': 'No. 3 La Verne LEOPARDS', 'page': 4, 'players': 23,
        'creation_date': "D:20260504175833-07'00'",
    },
}


def parse_document_rows(text, *, team_heading, season, source_url, expected_players):
    """Parse one reviewed team's bounded, explicit roster table, never schedules."""
    lines = [re.sub(r'\s+', ' ', value).strip() for value in text.splitlines() if value.strip()]
    if lines.count(team_heading) != 1 or lines[0] != team_heading:
        raise SourceError('Roster document does not identify the reviewed program section.')
    header = '# Name Yr. Pos. B/T Hometown'
    if lines.count(header) != 1:
        raise SourceError('Roster document has no unique supported column header.')
    start = lines.index(header) + 1
    stop = next((i for i in range(start, len(lines)) if lines[i].startswith('Head Coach:')), None)
    if stop is None:
        raise SourceError('Roster document has no explicit end to its player table.')
    records, seen_names, seen_numbers = [], set(), set()
    for line in lines[start:stop]:
        match = re.fullmatch(r'(\d{1,3}) (.+?) (Fy\.|Fr\.|So\.|Jr\.|Sr\.|Gr\.) ([A-Z0-9/]+) [LRBS]/[LRBS] (.+)', line)
        if not match:
            raise SourceError(f'Unsupported or incomplete document roster row: {line!r}.')
        number, name, year, position, hometown = match.groups()
        first, last = _split_full_name(name)
        key = (normalize_name(first), normalize_name(last))
        if key in seen_names or number in seen_numbers:
            raise SourceError('Duplicate athlete name or jersey in roster document.')
        seen_names.add(key)
        seen_numbers.add(number)
        records.append({'first_name': first, 'last_name': last, 'position': parse_position(position),
                        'class_year': _class_year(year), 'season': season, 'source_id': '',
                        'source_url': source_url, 'photo_url': '', '_jersey': number,
                        '_profile_position': position, '_profile_hometown': hometown, '_document_row': line})
    if len(records) != expected_players:
        raise SourceError(f'Roster document contains {len(records)} players; expected {expected_players}.')
    return records


def parse_roster_document(content, *, review, season, sport):
    """Accept exactly the reviewed bytes and scope before extracting player facts."""
    if sport != 'softball' or season != 2026 or review not in DOCUMENTS.values():
        raise SourceError('No reviewed roster document for the requested season and sport.')
    if not isinstance(content, bytes) or len(content) > 8_000_000 or hashlib.sha256(content).hexdigest() != review['sha256']:
        raise SourceError('Official roster document differs from its reviewed checksum.')
    try:
        pdf = PdfReader(io.BytesIO(content), strict=True)
        if pdf.is_encrypted or not 1 <= len(pdf.pages) <= 20 or pdf.metadata.get('/CreationDate') != review['creation_date']:
            raise SourceError('Official roster document metadata differs from the reviewed season evidence.')
        text = pdf.pages[review['page']].extract_text()
    except SourceError:
        raise
    except Exception as exc:
        raise SourceError('Cannot parse the reviewed official roster PDF.') from exc
    records = parse_document_rows(text, team_heading=review['team_heading'], season=season,
                                 source_url=review['url'], expected_players=review['players'])
    from league.profile_documents import attach_document_profiles
    return attach_document_profiles(records, review=review, season=season)


def _enrich_identities(records, content, *, source_url, season, sport):
    # Import lazily: supplements also use the ordinary biography recovery parser.
    from league.roster_supplements import parse_stat_identities
    parsed = parse_stat_identities(content, source_url=source_url, season=season, sport=sport, athletics_url=source_url)
    identities = {(normalize_name(row['first_name']), normalize_name(row['last_name'])): row
                  for row in parsed['identities']}
    if len(identities) != len(parsed['identities']):
        raise SourceError('Official season statistics contain ambiguous complete athlete names.')
    soup = BeautifulSoup(content, 'html.parser')
    jerseys = {}
    for anchor in soup.select('a[data-player-id]'):
        row = anchor.find_parent('tr')
        badge = row.select_one('.mobile-jersey-number') if row else None
        if badge:
            jerseys.setdefault(anchor['data-player-id'], set()).add(badge.get_text(strip=True))
    for record in records:
        identity = identities.get((normalize_name(record['first_name']), normalize_name(record['last_name'])))
        if identity:
            if jerseys.get(identity['source_id']) != {record['_jersey']}:
                raise SourceError('Official season statistics disagree with the document athlete jersey.')
            record.update(source_id=identity['source_id'], source_url=identity['source_url'])


def recover_document_roster(*, athletics_url, season, sport, capture_dir=None, refresh=False):
    """Return a season-pinned document recovery, or None when no review exists."""
    host = (urlsplit(athletics_url).hostname or '').lower().removeprefix('www.')
    review = DOCUMENTS.get((host, sport, season))
    if review is None:
        return None
    content = fetch_source(review['url'], capture_dir=capture_dir, refresh=refresh,
                           maximum_bytes=8_000_000, expected_hosts={urlsplit(review['url']).hostname})
    records = parse_roster_document(content, review=review, season=season, sport=sport)
    from league.profile_documents import stamp_document_retrieval
    for record in records:
        stamp_document_retrieval(record['profile'], capture_dir=capture_dir)
    stats_url = f'https://{host}/sports/{sport}/stats/{season}'
    stats = fetch_source(stats_url, capture_dir=capture_dir, refresh=refresh,
                         expected_hosts=school_source_hosts(athletics_url))
    _enrich_identities(records, stats, source_url=stats_url, season=season, sport=sport)
    # Images identify people, not a season's position. A current school card may
    # supply a photo only when BOTH its exact full name and its bio ID match the
    # dated PDF plus requested-season statistics above. Never copy card positions.
    roster_url = f'https://{host}/sports/{sport}/roster/{season}'
    media = fetch_source(roster_url, capture_dir=capture_dir, refresh=refresh,
                         expected_hosts=school_source_hosts(athletics_url))
    soup = BeautifulSoup(media, 'html.parser')
    by_id = {record['source_id']: record for record in records if record['source_id']}
    for card in soup.select('li.sidearm-roster-player'):
        anchor = card.select_one('.sidearm-roster-player-name a[href]')
        image = card.select_one('.sidearm-roster-player-image img')
        if anchor is None or image is None:
            continue
        record = by_id.get(urlsplit(anchor['href']).path.rstrip('/').split('/')[-1])
        image_url = image.get('data-src') or image.get('data-original') or image.get('src')
        if (record and image_url and not image_url.startswith('data:') and
                normalize_name(anchor.get_text(' ', strip=True)) == normalize_name(record['first_name'] + ' ' + record['last_name'])):
            record['photo_url'] = canonical_url(urljoin(roster_url, image_url))
    for record in records:
        record.pop('_jersey')
    return {'url': roster_url, 'records': records, 'logo_url': parse_program_logo(media, source_url=roster_url),
            'provenance': [{'source_url': review['url'], 'sha256': review['sha256'], 'season': season,
                            'sport': sport, 'transport': 'reviewed-pdf', 'cover_label': review['cover_label'],
                            'roster_page': review['page'] + 1, 'team_heading': review['team_heading'],
                            'statistics_url': stats_url, 'statistics_sha256': hashlib.sha256(stats).hexdigest(),
                            'image_source_url': roster_url, 'image_source_sha256': hashlib.sha256(media).hexdigest(),
                            'linked_source_ids': sum(bool(row['source_id']) for row in records)}]}
