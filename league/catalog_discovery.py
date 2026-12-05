"""Discover annual membership from official standings and validate school rosters."""
import datetime as dt
import hashlib
import re
import urllib.parse

from bs4 import BeautifulSoup
from django.db import transaction

from league.ingestion import discover_games, resolve_team
from league.management.commands.sync_rosters import store_roster, roster_difference
from league.models import ConferenceMembership, RealTeam
from league.sources import SourceError, canonical_url, fetch_source, normalize_name, parse_roster, school_source_hosts, parse_program_logo
from league.roster_recovery import recover_roster
from league.program_onboarding import resolve_program
from league.catalog_sources import roster_source_url


def parse_standings(content, *, source_url, season, sport):
    soup = BeautifulSoup(content, 'html.parser')
    table = next((table for table in soup.select('table') if table.caption and
                  re.search(rf'\b{season}\b.*{sport}.*standings', table.caption.get_text(' ', strip=True), re.I)), None)
    if table is None:
        raise SourceError(f'Official standings do not identify {season} {sport}.')
    members = {}
    for row in table.select('tbody tr'):
        cells = row.find_all(['td', 'th'], recursive=False)
        if not cells:
            continue
        anchor = next((cell.find('a', href=True) for cell in cells[:2] if cell.find('a', href=True)
                       and cell.find('a', href=True).get_text(' ', strip=True)), None)
        if anchor is None:
            continue
        label = anchor.get_text(' ', strip=True)
        if not label:
            continue
        image = row.find('img', src=True)
        members[label] = {'label': label, 'schedule_url': urllib.parse.urljoin(source_url, anchor['href']),
                          'logo_url': urllib.parse.urljoin(source_url, image['src']) if image else ''}
    if not members:
        raise SourceError('No schools found in official season standings.')
    return list(members.values())


def standings_for_season(conference, *, season, sport, capture_dir=None, refresh=True):
    if conference.adapter == 'presto':
        if conference.slug != 'sunyac':
            raise SourceError('No reviewed Presto membership source for this conference.')
        from league.presto_calendar import sunyac_standings_for_season
        return sunyac_standings_for_season(season=season, sport=sport, capture_dir=capture_dir, refresh=refresh)
    url = conference.website_url.rstrip('/') + '/standings.aspx?' + urllib.parse.urlencode({'path': sport})
    content = fetch_source(url, capture_dir=capture_dir, refresh=refresh)
    try:
        return url, parse_standings(content, source_url=url, season=season, sport=sport)
    except SourceError:
        soup = BeautifulSoup(content, 'html.parser')
        options = [option for option in soup.select('select option')
                   if re.search(rf'^\s*{season}\b.*{sport}', option.get_text(' ', strip=True), re.I)]
        if len(options) != 1 or not re.fullmatch(r'\d+', options[0].get('value', '')):
            raise SourceError(f'No published {season} {sport} standings are linked by {conference}.')
        url += '&standings=' + options[0]['value']
        content = fetch_source(url, capture_dir=capture_dir, refresh=refresh)
        return url, parse_standings(content, source_url=url, season=season, sport=sport)


def discover_roster_source(*, athletics_url, existing_url, season, sport, capture_dir=None, position_overrides=None, refresh=False, allow_unknown_positions=False, include_records=False, include_profiles=False, include_profile_bios=False):
    expected_hosts = school_source_hosts(athletics_url or existing_url)
    def result(url, records, provenance, logo_url='', content=None):
        summary = {'url': url, 'players': len(records), 'photos': sum(bool(player['photo_url']) for player in records), 'logo_url': logo_url}
        document_profiles = [record.get('profile', {}) for record in records]
        if include_profiles and document_profiles and all(
                profile.get('source_fields') and all('document_page' in evidence
                    for evidence in profile['source_fields'].values()) for profile in document_profiles):
            from league.profile_documents import PROFILE_FIELDS
            summary['profile_counts'] = {field: sum(profile.get(field) not in (None, '')
                for profile in document_profiles) for field in PROFILE_FIELDS}
            summary['profile_warnings'] = [{'player': f"{record['first_name']} {record['last_name']}", **warning}
                for record in records for warning in record['profile'].get('_warnings', [])]
        elif include_profiles:
            from league.player_profiles import enrich_roster_profiles
            try:
                if content is None:
                    content = fetch_source(url, capture_dir=capture_dir, refresh=refresh, expected_hosts=expected_hosts)
                enriched = enrich_roster_profiles(content, records, source_url=url, season=season, sport=sport,
                    include_bios=include_profile_bios, capture_dir=capture_dir, refresh=refresh)
                records = enriched['records']
                summary['profile_warnings'] = enriched['warnings']
                summary['profile_counts'] = enriched['counts']
            except SourceError as exc:
                # Optional profile details cannot replace or invalidate the
                # independently verified primary roster. No profile is applied.
                summary['profile_warnings'] = [{'source_url': url, 'message': str(exc)}]
                summary['profile_counts'] = {}
        if include_records:
            summary.update(records=records, provenance=provenance)
        return summary

    candidates = []
    if existing_url:
        candidates.append(roster_source_url(existing_url, season=season, sport=sport))
    if athletics_url:
        base = canonical_url(athletics_url)
        candidates.extend([roster_source_url(urllib.parse.urljoin(base, f'/sports/{sport}/roster/{season}'), season=season, sport=sport),
                           urllib.parse.urljoin(base, f'/roster.aspx?path={sport}&season={season}')])
    failures = []
    checked = set()
    for url in candidates:
        if url in checked:
            continue
        checked.add(url)
        try:
            content = fetch_source(url, capture_dir=capture_dir, refresh=refresh, expected_hosts=expected_hosts)
            players = parse_roster(content, source_url=url, season=season, sport=sport, position_overrides=position_overrides)
            return result(url, players, [{'source_url': url, 'season': season, 'sha256': hashlib.sha256(content).hexdigest()}], parse_program_logo(content, source_url=url), content)
        except SourceError as exc:
            failures.append({'url': url, 'error': str(exc)})
    # A school's sport page can expose a nonstandard roster route. Discover its
    # real link, then verify the season heading rather than rewriting it blindly.
    if athletics_url:
        landing_url = urllib.parse.urljoin(athletics_url, f'/sports/{sport}')
        try:
            soup = BeautifulSoup(fetch_source(landing_url, capture_dir=capture_dir, refresh=refresh, expected_hosts=expected_hosts), 'html.parser')
            links = []
            for anchor in soup.select('a[href]'):
                href = urllib.parse.urljoin(landing_url, anchor['href'])
                text = anchor.get_text(' ', strip=True).lower()
                if ('roster' in href.lower() or 'roster' in text) and (sport in href.lower() or sport in text):
                    links.append(href)
            for url in dict.fromkeys(links):
                if url in checked:
                    continue
                checked.add(url)
                try:
                    content = fetch_source(url, capture_dir=capture_dir, refresh=refresh, expected_hosts=expected_hosts)
                    players = parse_roster(content, source_url=url, season=season, sport=sport, position_overrides=position_overrides)
                    return result(url, players, [{'source_url': url, 'season': season, 'sha256': hashlib.sha256(content).hexdigest()}], parse_program_logo(content, source_url=url), content)
                except SourceError as exc:
                    failures.append({'url': url, 'error': str(exc)})
        except SourceError as exc:
            failures.append({'url': landing_url, 'error': str(exc)})
    try:
        recovered = recover_roster(athletics_url=athletics_url, existing_url=existing_url, season=season, sport=sport,
                                    capture_dir=capture_dir, refresh=refresh, position_overrides=position_overrides,
                                    allow_unknown_positions=allow_unknown_positions)
        return result(recovered['url'], recovered['records'], recovered['provenance'], recovered.get('logo_url', ''))
    except SourceError as exc:
        failures.append({'recovery_error': str(exc)})
    raise SourceError(f'No verified {season} {sport} roster source. Attempts: {failures}')


def discover_conference(conference, *, season, sport, capture_dir=None, refresh=True, allow_unknown_positions=False,
                        prefer_registry_metadata=False, include_played_identities=False,
                        include_profiles=False, include_profile_bios=False):
    from league.catalog_sources import ROSTER_POSITION_CORRECTIONS
    standings_url, members = standings_for_season(conference, season=season, sport=sport, capture_dir=capture_dir, refresh=refresh)
    prefer_registry_metadata = prefer_registry_metadata or conference.adapter == 'presto'
    calendar_errors = []
    school_metadata = {}
    if prefer_registry_metadata:
        # A registry row supplies a school's verified identity and source host,
        # never its annual membership. The freshly fetched standings above
        # independently select which programs belong in this requested year.
        from league.catalog_sources import CONFERENCES, conference_teams, school_aliases
        if conference.slug not in CONFERENCES:
            raise SourceError('No verified school metadata registry for this conference.')
        for name, abbreviation, domain in conference_teams(conference.slug, sport):
            school_metadata[name] = {'aliases': school_aliases(name, abbreviation),
                                     'athletics_url': f'https://{domain}/', 'abbreviation': abbreviation}
    else:
        games = discover_games(conference, sport=sport, start=dt.date(season, 1, 1), end=dt.date(season, 12, 31), capture_dir=capture_dir, refresh=refresh, source_errors=calendar_errors)
        for game in games:
            for side in ('away', 'home'):
                name = game[side + '_team_name']
                metadata = game[side + '_source']
                school_metadata.setdefault(name, metadata)
    report = {'conference': conference.slug, 'season': season, 'sport': sport,
              'standings_url': standings_url, 'members': [], 'removed_team_ids': [], 'failures': 0,
              'allow_unknown_positions': allow_unknown_positions}
    report['calendar_source_errors'] = calendar_errors
    report['completeness_limitations'] = []
    report['metadata_mode'] = 'registry' if prefer_registry_metadata else 'calendar'
    found_ids = set()
    for member in members:
        item = {**member, 'status': 'error'}
        try:
            try:
                existing = resolve_team(member['label'], sport=sport)
            except SourceError:
                existing = None
            candidates = [(name, data) for name, data in school_metadata.items()
                          if normalize_name(member['label']) in {normalize_name(value) for value in [name, *data['aliases']]}]
            if existing:
                name = existing.name
                found_ids.add(existing.pk)
                candidates = [(other_name, data) for other_name, data in school_metadata.items()
                              if normalize_name(other_name) in {normalize_name(value) for value in [existing.name, existing.abbreviation, *existing.aliases]}]
            elif len(candidates) == 1:
                name = candidates[0][0]
            else:
                raise SourceError('School label could not be mapped to one official calendar program.')
            if len(candidates) > 1:
                raise SourceError('School has conflicting official calendar identities.')
            metadata = candidates[0][1] if candidates else {}
            abbreviation = (existing.abbreviation if existing else metadata.get('abbreviation')
                            or 'X' + hashlib.sha256((sport + name).encode()).hexdigest()[:8].upper())
            athletics_url = metadata.get('athletics_url') or ''
            if not athletics_url and existing and existing.roster_url:
                parsed = urllib.parse.urlsplit(existing.roster_url)
                athletics_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, '/', '', ''))
            corrections = ROSTER_POSITION_CORRECTIONS.get((existing.abbreviation, sport, season), {}) if existing else {}
            roster = discover_roster_source(athletics_url=athletics_url, existing_url=existing.roster_url if existing else '',
                                             season=season, sport=sport, capture_dir=capture_dir,
                                             position_overrides={key: value['position'] for key, value in corrections.items()}, refresh=refresh,
                                             allow_unknown_positions=allow_unknown_positions, include_records=True,
                                             include_profiles=include_profiles, include_profile_bios=include_profile_bios)
            if include_played_identities:
                from league.roster_supplements import complete_roster_identities
                primary = roster['records']
                source_team = RealTeam(name=name, abbreviation=abbreviation, sport=sport, roster_url=roster['url'])
                completed = complete_roster_identities(source_team, primary, season=season, capture_dir=capture_dir,
                    refresh=refresh, allow_unknown_positions=allow_unknown_positions)
                roster.update(primary_players=len(primary), records=completed['records'], players=len(completed['records']),
                              photos=sum(bool(record.get('photo_url')) for record in completed['records']),
                              played_identity_discovery={key: value for key, value in completed.items() if key != 'records'})
                report['completeness_limitations'].extend({'program': member['label'], **limitation}
                                                         for limitation in completed.get('limitations', []))
            exact_aliases = list(dict.fromkeys([member['label'], *metadata.get('aliases', []),
                                               *(existing.aliases if existing else [])]))
            candidate = resolve_program(name=name,
                abbreviation=abbreviation,
                sport=sport, season=season, conference=conference, athletics_url=roster['url'], aliases=exact_aliases,
                existing_id=existing.pk if existing else None)
            if candidate.pk:
                existing = candidate
                found_ids.add(existing.pk)
            if existing:
                records = roster['records']
                roster['unverified_database_players'] = roster_difference(existing, records)
                item['roster'] = roster
                if roster['unverified_database_players']:
                    raise SourceError(f'Existing player records absent from the official roster: {roster["unverified_database_players"]}')
            item.update(status='ready', team_id=existing.pk if existing else None, name=name,
                        abbreviation=existing.abbreviation if existing else abbreviation,
                        logo_url=canonical_url(member['logo_url'] or roster.get('logo_url') or metadata.get('logo_url'))
                            if member['logo_url'] or roster.get('logo_url') or metadata.get('logo_url') else '',
                        aliases=list(dict.fromkeys([member['label'], *metadata.get('aliases', []), *(existing.aliases if existing else [])])),
                        roster=roster, position_corrections=corrections)
        except SourceError as exc:
            item['error'] = str(exc)
            report['failures'] += 1
        report['members'].append(item)
    existing_ids = set(ConferenceMembership.objects.filter(conference=conference, sport=sport, season=season).values_list('team_id', flat=True))
    report['removed_team_ids'] = sorted(existing_ids - found_ids)
    return report


@transaction.atomic
def apply_discovery(conference, report, *, capture_dir=None, allow_removals=False):
    if report['failures'] or any(member['status'] != 'ready' for member in report['members']):
        raise SourceError('Discovery has unresolved schools; no catalog changes applied.')
    if report['removed_team_ids'] and not allow_removals:
        raise SourceError('Membership removals require --allow-removals after reviewing the output manifest.')
    for member in report['members']:
        url = member['roster']['url']
        team = resolve_program(name=member['name'], abbreviation=member['abbreviation'], sport=report['sport'],
            season=report['season'], conference=conference, athletics_url=url, aliases=member['aliases'],
            existing_id=member['team_id'])
        team.roster_url = re.sub(rf'(?<=/){report["season"]}(?=/|$)', '{season}', url)
        team.roster_url = team.roster_url.replace(f'season={report["season"]}', 'season={season}')
        team.aliases = list(dict.fromkeys([*team.aliases, team.name, team.abbreviation, *member['aliases']]))
        logo_url = member['logo_url'] or member['roster'].get('logo_url') or team.logo_url
        team.logo_url = canonical_url(logo_url) if logo_url else ''
        team.conference = conference
        team.full_clean()
        team.save()
        membership, _ = ConferenceMembership.objects.get_or_create(team=team, season=report['season'],
                                                                   defaults={'conference': conference, 'sport': report['sport'], 'source_url': report['standings_url']})
        if membership.conference_id != conference.pk or membership.sport != report['sport']:
            raise SourceError(f'{team} already has conflicting season membership.')
        if membership.source_url != report['standings_url']:
            membership.source_url = report['standings_url']
            membership.save(update_fields=['source_url'])
        players = member['roster'].get('records')
        if not players:
            raise SourceError('Discovery has no validated roster records. Run discovery again before applying it.')
        store_roster(team, players)
    if allow_removals:
        ConferenceMembership.objects.filter(pk__in=ConferenceMembership.objects.filter(conference=conference, season=report['season'],
                                                                                     team_id__in=report['removed_team_ids']).values('pk')).delete()
    from league.program_coaches import sync_program_coaches
    sync_program_coaches(season=report['season'], sport=report['sport'], conferences=[conference])
