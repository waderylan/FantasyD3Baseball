"""Recover official rosters from season-scoped biographies or rendered HTML.

No position, identity, or membership is inferred. Captures contain public page
content only; browser cookies and storage are discarded after each request.
"""
import hashlib
import json
import os
import re
import urllib.parse
from pathlib import Path

from bs4 import BeautifulSoup

from league.sources import (SourceError, _public_url, canonical_url, capture_source,
                            fetch_source, normalize_name, parse_position, parse_roster, require_source_host, school_source_hosts,
                            roster_season_matches, parse_program_logo)


STAFF_ROLES = {'student assistant', 'student assistant coach', 'team manager',
               'student manager', 'manager'}


def _headings(soup):
    return ' '.join(tag.get_text(' ', strip=True) for tag in soup.select('title,h1,h2,table caption'))


class BiographyRoleConflict(SourceError):
    """Requested-season staff evidence conflicts with another explicit role."""


def biography_position(content, *, source_url, season, sport, player_name):
    """Return a named athlete's explicit position in the requested season only."""
    soup = BeautifulSoup(content, 'html.parser')
    identity = soup.select_one('h2.sidearm-roster-player-heading .sidearm-roster-player-name')
    if identity is None or normalize_name(identity.get_text(' ', strip=True)) != normalize_name(player_name):
        raise SourceError('Biography identity does not match the linked roster athlete.')
    if not re.search(rf'\b{sport}\b', _headings(soup), re.I):
        raise SourceError('Biography does not identify the requested sport.')
    # Historical cards retain the season even when Sidearm redirects an old
    # biography ID to the current year. Never use another season's position.
    historical = []
    for card in soup.select('.sidearm-roster-player-historical li.sidearm-list-card-item'):
        year = card.select_one('.sidearm-roster-player-first-name')
        if year and year.get_text(strip=True) == str(season):
            field = card.select_one('.sidearm-roster-player-position-short')
            if field and field.get_text(strip=True):
                historical.append(field.get_text(' ', strip=True))
    values = historical
    if not values and roster_season_matches(soup, season=season, sport=sport):
        values = []
        for label in soup.select('.sidearm-roster-player-fields .sidearm-roster-player-field-label'):
            if label.get_text(strip=True).lower().rstrip(':') in {'position', 'pos.'}:
                sibling = label.find_next_sibling()
                if sibling and sibling.get_text(strip=True):
                    values.append(sibling.get_text(' ', strip=True))
    normalized = {value.casefold() for value in values}
    if len(normalized) != 1:
        if any(value.casefold() in STAFF_ROLES or re.search(r'\b(?:assistant|asst|coach|manager|mgr|staff)\b', value, re.I)
               for value in values):
            raise BiographyRoleConflict('Requested-season biography has conflicting explicit staff roles.')
        raise SourceError(f'Biography has no unique explicit {season} position or staff role.')
    value = values[0]
    if value.casefold() in STAFF_ROLES or re.search(r'\b(?:assistant|asst|coach|manager|mgr|staff)\b', value, re.I):
        return {'role': 'staff', 'value': value, 'source_url': source_url, 'season': season}
    return {'role': 'player', 'value': value, 'position': parse_position(value),
            'source_url': source_url, 'season': season}


def parse_roster_with_biographies(content, *, source_url, season, sport='baseball',
                                  capture_dir=None, refresh=False, provenance=None,
                                  position_overrides=None, allow_unknown_positions=False):
    """Validate a full roster, resolving invalid position cells from linked bios."""
    try:
        return parse_roster(content, source_url=source_url, season=season, sport=sport,
                            position_overrides=position_overrides)
    except SourceError as original:
        soup = BeautifulSoup(content, 'html.parser')
        if not roster_season_matches(soup, season=season, sport=sport):
            raise original
        changed = False
        errors = []
        evidence = []
        for table in soup.find_all('table'):
            headers = [re.sub(r'[^a-z]', '', cell.get_text(' ', strip=True).lower())
                       for cell in table.select('thead tr:last-child th')]
            name_index = next((i for i, key in enumerate(headers) if key in {'fullname', 'name', 'player'}), None)
            pos_index = next((i for i, key in enumerate(headers) if key in {'pos', 'position', 'positions'}), None)
            if name_index is None or pos_index is None:
                continue
            for row in table.select('tbody tr'):
                cells = row.find_all(['td', 'th'], recursive=False)
                if len(cells) <= max(name_index, pos_index):
                    continue  # The strict parser reports malformed rows below.
                position = cells[pos_index].get_text(' ', strip=True)
                if position.casefold() in STAFF_ROLES:
                    cells[pos_index].string = 'manager'
                    evidence.append({'role': 'staff', 'value': position, 'source_url': source_url, 'season': season})
                    changed = True
                    continue
                anchor = cells[name_index].find('a', href=True)
                href = urllib.parse.urljoin(source_url, anchor['href']) if anchor else ''
                source_id = urllib.parse.urlsplit(href).path.rstrip('/').split('/')[-1]
                try:
                    parse_position((position_overrides or {}).get(source_id, position))
                    continue
                except SourceError:
                    pass
                name = cells[name_index].get_text(' ', strip=True)
                try:
                    if not href:
                        raise SourceError('Missing same-school biography link.')
                    require_source_host(href, school_source_hosts(source_url))
                    bio = fetch_source(href, capture_dir=capture_dir, refresh=refresh, expected_hosts=school_source_hosts(source_url))
                    proof = biography_position(bio, source_url=href, season=season, sport=sport, player_name=name)
                    proof.update(player=name, source_id=source_id, roster_value=position)
                    evidence.append(proof)
                    # The base parser already excludes explicitly labelled managers.
                    cells[pos_index].string = 'manager' if proof['role'] == 'staff' else proof['value']
                    changed = True
                except SourceError as exc:
                    if isinstance(exc, BiographyRoleConflict):
                        raise
                    problem = {'player': name, 'source_id': source_id, 'source_url': href,
                               'roster_value': position, 'error': str(exc), 'season': season}
                    if allow_unknown_positions and not position.strip():
                        evidence.append({**problem, 'role': 'unknown', 'position': 'UNK'})
                        cells[pos_index].string = 'UNK'
                        changed = True
                    else:
                        errors.append(problem)
        if provenance is not None:
            provenance.extend(evidence)
        if errors:
            raise SourceError(f'Unresolved official roster positions: {errors}') from original
        if not changed:
            raise original
        return parse_roster(str(soup), source_url=source_url, season=season, sport=sport,
                            position_overrides=position_overrides,
                            **({'allow_unknown_positions': True} if allow_unknown_positions else {}))


def fetch_rendered_roster(url, *, season, sport, capture_dir=None, expected_hosts=None):
    from league.source_session import current_source_session, observe_source_request
    session = current_source_session()
    options = {'season': season, 'sport': sport, 'capture_dir': capture_dir, 'expected_hosts': expected_hosts}
    if session is None:
        return _fetch_rendered_roster(url, **options)
    options['capture_dir'] = capture_dir or session.capture_dir
    with observe_source_request(url, transport='browser-rendered') as trace:
        result = _fetch_rendered_roster(url, **options, trace=trace)
        trace.update(sha256=hashlib.sha256(result).hexdigest(), bytes=len(result))
        return result


def _fetch_rendered_roster(url, *, season, sport, capture_dir=None, expected_hosts=None, trace=None):
    """Render a public roster in a fresh browser; save no authentication state."""
    if os.environ.get('FANTASY_SOURCE_OFFLINE', '').lower() in ('1', 'true', 'yes'):
        raise SourceError('Browser recovery is unavailable; offline source mode blocks network requests.')
    try:
        from playwright.sync_api import Error as BrowserError, sync_playwright
    except ImportError as exc:
        raise SourceError('Browser recovery requires uv sync --group dev.') from exc
    url = canonical_url(url)
    expected_hosts = expected_hosts if expected_hosts is not None else school_source_hosts(url)
    require_source_host(url, expected_hosts)
    _public_url(url)
    try:
        with sync_playwright() as playwright:
            browser = None
            for channel in (None, 'msedge', 'chrome'):
                try:
                    browser = playwright.chromium.launch(headless=True, **({'channel': channel} if channel else {}))
                    break
                except BrowserError:
                    continue
            if browser is None:
                raise SourceError('No installed Playwright Chromium, Edge, or Chrome browser is available.')
            try:
                context = browser.new_context(service_workers='block')
                public_hosts = set()
                def guard(route):
                    requested = route.request.url
                    if urllib.parse.urlsplit(requested).scheme not in {'http', 'https'}:
                        route.abort()
                        return
                    host = urllib.parse.urlsplit(requested).netloc
                    try:
                        if route.request.is_navigation_request() and route.request.frame.parent_frame is None:
                            require_source_host(requested, expected_hosts)
                        if host not in public_hosts:
                            _public_url(requested)
                            public_hosts.add(host)
                    except SourceError:
                        route.abort()
                        return
                    route.continue_()
                context.route('**/*', guard)
                page = context.new_page()
                if trace is not None:
                    trace['http_attempted'] = True
                response = page.goto(url, wait_until='domcontentloaded', timeout=45000)
                if trace is not None:
                    trace.update(final_url=page.url, http_status=response.status if response else None)
                if response is None or response.status >= 400:
                    raise SourceError(f'Browser roster returned HTTP {response.status if response else "no response"}.')
                page.wait_for_function("""() => document.querySelector('table tbody tr') &&
                    /roster/i.test(document.querySelector('h1')?.textContent || '')""", timeout=20000)
                final_url = canonical_url(page.url)
                require_source_host(final_url, expected_hosts)
                content = page.content().encode('utf-8')
                if len(content) > 15000000:
                    raise SourceError('Rendered roster exceeds 15000000 bytes.')
                # A successful browser navigation alone does not establish season.
                parse_roster(content, source_url=url, season=season, sport=sport)
                if capture_dir:
                    metadata = capture_source(content, url=final_url, directory=capture_dir)
                    index = Path(capture_dir) / ('url-' + hashlib.sha256(url.encode()).hexdigest() + '.index.json')
                    index.write_text(json.dumps({'metadata': metadata['metadata_file'], 'requested_url': url,
                                                 'final_url': final_url, 'transport': 'browser-rendered'}) + '\n', encoding='utf-8')
                return content
            finally:
                browser.close()
    except BrowserError as exc:
        raise SourceError(f'Cannot render official roster: {exc}') from exc


def recover_roster(team=None, *, season, sport, capture_dir=None, refresh=False,
                   athletics_url=None, existing_url=None, position_overrides=None, allow_unknown_positions=False):
    """Return a complete verified roster and evidence, or raise with all attempts.

    ``team`` needs only ``roster_url``. Discovery may instead pass athletics_url
    and existing_url before a RealTeam exists. This function never writes models.
    """
    existing_url = existing_url or (team.roster_url if team is not None else '')
    existing_url = existing_url.format(season=season) if existing_url else ''
    if not athletics_url and existing_url:
        parts = urllib.parse.urlsplit(existing_url)
        athletics_url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, '/', '', ''))
    if not athletics_url:
        raise SourceError('Roster recovery requires an official school origin.')
    base = canonical_url(athletics_url)
    expected_hosts = school_source_hosts(base)
    presto_sport = {'baseball': 'bsb', 'softball': 'sball'}[sport]
    candidates = [existing_url, urllib.parse.urljoin(base, f'/sports/{sport}/roster/{season}'),
                  urllib.parse.urljoin(base, f'/sports/{presto_sport}/{season-1}-{str(season)[-2:]}/roster')]
    failures = []
    for url in dict.fromkeys(candidate for candidate in candidates if candidate):
        proof = []
        try:
            content = fetch_source(url, capture_dir=capture_dir, refresh=refresh, expected_hosts=expected_hosts)
            try:
                records = parse_roster_with_biographies(content, source_url=url, season=season, sport=sport,
                                                       capture_dir=capture_dir, refresh=refresh, provenance=proof,
                                                       position_overrides=position_overrides,
                                                       allow_unknown_positions=allow_unknown_positions)
            except SourceError:
                # Presto's public page sometimes requires JavaScript. Never
                # render a blank-position roster to hide a validation failure.
                if b'JavaScript is disabled' not in content and b'Incapsula' not in content:
                    raise
                content = fetch_rendered_roster(url, season=season, sport=sport, capture_dir=capture_dir, expected_hosts=expected_hosts)
                records = parse_roster(content, source_url=url, season=season, sport=sport,
                                       position_overrides=position_overrides)
                proof.append({'source_url': url, 'season': season, 'transport': 'browser-rendered'})
            proof.insert(0, {'source_url': url, 'season': season, 'sha256': hashlib.sha256(content).hexdigest()})
            return {'url': url, 'records': records, 'provenance': proof,
                    'logo_url': parse_program_logo(content, source_url=url)}
        except SourceError as exc:
            failures.append({'url': url, 'error': str(exc), 'provenance': proof})
    from league.roster_documents import recover_document_roster
    try:
        recovered = recover_document_roster(athletics_url=base, season=season, sport=sport,
                                             capture_dir=capture_dir, refresh=refresh)
        if recovered:
            recovered['provenance'][0]['primary_failures'] = failures
            return recovered
    except SourceError as exc:
        failures.append({'transport': 'reviewed-pdf', 'error': str(exc)})
    raise SourceError(f'No verified recovered {season} {sport} roster. Attempts: {failures}')
