"""Validated shared-catalog imports. Fantasy scoring never runs during ingestion."""
import datetime as dt
import hashlib
import re
from urllib.parse import urlsplit

from django.db import transaction
from django.db.models import Q

from league.models import Conference, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam, ScheduledGame
from league.sources import SourceError, calendar_api_url, canonical_url, fetch_source, match_name, normalize_name, parse_calendar_json
from league.schedule_identity import preserve_schedule_metadata


class TeamIdentityConflict(SourceError):
    """Official source fields disagree about an established school identity."""


def resolve_team(name, *, sport, create_opponent=False, athletics_url=None):
    # Display names vary by publisher. An official athletics origin identifies
    # the configured program before a previously imported opponent alias can.
    if athletics_url:
        host = (urlsplit(athletics_url).hostname or '').lower().removeprefix('www.')
        matches = [team for team in RealTeam.objects.filter(sport=sport).exclude(roster_url='')
                   if (urlsplit(team.roster_url).hostname or '').lower().removeprefix('www.') == host]
        if len(matches) == 1:
            key = normalize_name(name)
            named = [team for team in RealTeam.objects.filter(sport=sport).exclude(roster_url='')
                     if key in {normalize_name(value) for value in [team.name, team.abbreviation, *team.aliases]}]
            unqualified_host_name = normalize_name(re.sub(r'\([^)]*\)', '', matches[0].name))
            if len(named) == 1 and named[0].pk != matches[0].pk and key != unqualified_host_name:
                raise TeamIdentityConflict(f'Official school name {name!r} conflicts with athletics host {host!r}.')
            return matches[0]
        if len(matches) > 1:
            raise TeamIdentityConflict(f'Multiple {sport} programs use official athletics host {host!r}. Reconcile the catalog.')
    direct = RealTeam.objects.filter(sport=sport, name__iexact=name).first()
    if direct is not None:
        return direct
    direct = RealTeam.objects.filter(sport=sport, abbreviation__iexact=name).first()
    if direct is not None:
        return direct
    key = normalize_name(name)
    teams = list(RealTeam.objects.filter(sport=sport))
    canonical_matches = [team for team in teams if key in {normalize_name(team.name), normalize_name(team.abbreviation)}]
    if len(canonical_matches) == 1:
        return canonical_matches[0]
    if len(canonical_matches) > 1:
        raise SourceError(f'Duplicate canonical {sport} program identity for {name!r}. Reconcile the catalog before importing.')
    matches = [team for team in teams
               if key in {normalize_name(value) for value in [team.name, team.abbreviation, *team.aliases]}]
    if not matches and create_opponent:
        abbreviation = 'X' + hashlib.sha256((sport + ':' + name).encode()).hexdigest()[:8].upper()
        return RealTeam.objects.create(name=name, abbreviation=abbreviation, sport=sport)
    if len(matches) != 1:
        raise SourceError(f'No unique {sport} program for {name!r}. Configure an exact alias in admin.')
    return matches[0]


def date_argument(value):
    for pattern in ('%Y-%m-%d', '%m/%d/%Y', '%m-%d-%Y'):
        try:
            return dt.datetime.strptime(value, pattern).date()
        except ValueError:
            pass
    raise SourceError(f'Invalid date {value!r}; use YYYY-MM-DD.')


def selected_conferences(slugs):
    slugs = slugs or ['liberty']
    if 'all' in slugs:
        if len(slugs) != 1:
            raise SourceError('--conference all cannot be combined with individual conference slugs.')
        conferences = list(Conference.objects.filter(is_sample=False).exclude(calendar_url='', softball_calendar_url=''))
        if not conferences:
            raise SourceError('No official conference sources are configured. Run setup_catalog --sources-only first.')
        return conferences
    conferences = list(Conference.objects.filter(slug__in=slugs))
    missing = set(slugs) - {conference.slug for conference in conferences}
    if missing:
        raise SourceError(f'Unknown conferences {sorted(missing)}. Run setup_catalog --season 2026 first.')
    return conferences


def discover_games(conference, *, sport, start, end, capture_dir=None, refresh=False, source_errors=None):
    if conference.adapter == 'presto':
        from league.presto_calendar import calendar_url, parse_presto_calendar
        configured = conference.softball_calendar_url if sport == 'softball' else conference.calendar_url
        if not configured:
            raise SourceError(f'No {sport} calendar source configured for {conference}.')
        url = calendar_url(configured, start.year)
        content = fetch_source(url, capture_dir=capture_dir, refresh=refresh)
        return parse_presto_calendar(content, conference_slug=conference.slug, source_url=url,
                                     sport=sport, start=start, end=end, errors=source_errors)
    if conference.adapter != 'sidearm':
        raise SourceError(f'Unsupported source adapter {conference.adapter!r}.')
    calendar_url = conference.softball_calendar_url if sport == 'softball' else conference.calendar_url
    if not calendar_url:
        raise SourceError(f'No {sport} calendar source configured for {conference}.')
    page = fetch_source(calendar_url, capture_dir=capture_dir, refresh=refresh)
    api_url = calendar_api_url(page, calendar_url=calendar_url, start=start, end=end)
    content = fetch_source(api_url, capture_dir=capture_dir, refresh=refresh)
    return parse_calendar_json(content, conference_slug=conference.slug, source_url=calendar_url,
                               sport=sport, start=start, end=end, errors=source_errors)


def validate_game_totals(parsed, game):
    """Distinguish same-day games using independently published final scores."""
    for side in ('away', 'home'):
        score = game.get(side + '_score')
        if score is not None:
            team = game[side + '_team_name']
            runs = sum(record['runs'] for record in parsed['hitting'][team])
            if runs != score:
                raise SourceError(f'{team} box-score runs {runs} differ from calendar final score {score}.')


def _schedule_teams(game):
    teams = {}
    for side in ('away', 'home'):
        if side in game.get('unresolved_sides', []):
            continue
        metadata = game.get(side + '_source') or {}
        try:
            teams[side] = resolve_team(game[side + '_team_name'], sport=game['sport'], athletics_url=metadata.get('athletics_url'))
        except TeamIdentityConflict:
            raise
        except SourceError:
            # Unknown external opponents remain explicit publisher identities.
            continue
    return teams


def _schedule_conflict(game, exc, source_errors):
    if source_errors is None:
        raise exc
    if not isinstance(source_errors, list):
        raise SourceError('Schedule source errors must be collected in a mutable list.')
    error = {'source_id': game['source_event_id'], 'event': game['source_event_id'],
             'date': game['date'].isoformat(), 'source_url': game.get('source_url', ''),
             'phase': 'schedule_identity', 'error': str(exc)}
    if error not in source_errors:
        source_errors.append(error)


def _schedule_removal_plan(conference, games, *, sport, start, end, source_errors=None, allow_empty=False):
    seen = [game['source_event_id'] for game in games]
    stale = ScheduledGame.objects.filter(conference=conference, sport=sport, date__range=(start, end)).exclude(source_event_id__in=seen).exclude(status='REMOVED')
    count = stale.count()
    blocked = 'quarantined_source_records' if source_errors else 'empty_snapshot_requires_explicit_allow_empty' if not games and count and not allow_empty else ''
    return {'would_remove': count, 'removals_blocked': blocked}


def schedule_snapshot_plan(conference, games, *, sport, start, end, source_errors=None, allow_empty=False):
    games = list(games)
    quarantined = []
    for game in games:
        try:
            _schedule_teams(game)
        except TeamIdentityConflict as exc:
            _schedule_conflict(game, exc, source_errors)
            quarantined.append(game['source_event_id'])
    from league.calendar_reviews import reviewed_schedule_retirements
    reviewed = reviewed_schedule_retirements(conference, games, sport=sport, start=start, end=end, quarantined=quarantined)
    return {**_schedule_removal_plan(conference, games, sport=sport, start=start, end=end,
        source_errors=source_errors, allow_empty=allow_empty), 'quarantined_events': quarantined,
        'reviewed_alias_removals': [row.source_event_id for row, _ in reviewed]}


@transaction.atomic
def store_schedule(conference, games, *, sport=None, start=None, end=None, complete=False, source_errors=None, allow_empty=False):
    games = list(games)
    if complete and (sport not in {'baseball', 'softball'} or not isinstance(start, dt.date)
                     or not isinstance(end, dt.date) or start > end or start.year != end.year):
        raise SourceError('A complete schedule snapshot requires an explicit sport and ordered single-season date window.')
    created = updated = 0
    quarantined = []
    seen = set()
    for game in games:
        event_id = game['source_event_id']
        if event_id in seen:
            raise SourceError(f'Duplicate schedule source event {event_id}.')
        seen.add(event_id)
        if not event_id.startswith(f'{conference.slug}:{game["sport"]}:'):
            raise SourceError(f'Schedule event {event_id} does not match its conference and sport.')
        if complete and (game['sport'] != sport or not start <= game['date'] <= end):
            raise SourceError(f'Schedule event {event_id} lies outside the complete snapshot scope.')
        if any(not isinstance(game.get(side + '_team_name'), str) or not game[side + '_team_name'].strip() for side in ('away', 'home')):
            raise SourceError(f'Schedule event {event_id} has an invalid participant identity.')
        existing = ScheduledGame.objects.filter(source_event_id=event_id).first()
        if existing and (existing.conference_id != conference.pk or existing.sport != game['sport'] or existing.date.year != game['date'].year):
            raise SourceError(f'Schedule event {event_id} conflicts with an existing conference, sport, or season.')
        try:
            teams = _schedule_teams(game)
        except TeamIdentityConflict as exc:
            _schedule_conflict(game, exc, source_errors)
            quarantined.append(event_id)
            if existing and isinstance(existing.source_details, dict):
                details = dict(existing.source_details)
                prior = details.get('identity_quarantine') or {}
                blocked = list(prior.get('blocked_display_keys', [])) if isinstance(prior, dict) else []
                key = details.pop('display_fixture_key', None)
                if key and key not in blocked:
                    blocked.append(key)
                details['identity_quarantine'] = {'event': event_id, 'error': str(exc), 'blocked_display_keys': blocked}
                existing.source_details = details
                existing.save(update_fields=['source_details'])
            continue
        fields = {key: value for key, value in game.items() if key not in ('away_source', 'home_source', 'unresolved_sides', 'duplicate_source_event_ids')}
        if game.get('duplicate_source_event_ids'):
            fields['source_details'] = {**fields.get('source_details', {}), 'duplicate_source_event_ids': game['duplicate_source_event_ids']}
        preserve_schedule_metadata(existing, fields, revalidated=True)
        scheduled, is_new = ScheduledGame.objects.update_or_create(
            source_event_id=event_id, defaults={**fields, 'conference': conference},
        )
        for side, team in teams.items():
            metadata = game.get(side + '_source') or {}
            team.aliases = list(dict.fromkeys([*team.aliases, *metadata.get('aliases', [])]))
            if metadata.get('logo_url'):
                team.logo_url = metadata['logo_url']
            team.save(update_fields=['aliases', 'logo_url'])
        created += is_new
        updated += not is_new
    removed = 0
    reviewed_removed = []
    blocked = ''
    if complete:
        from django.utils import timezone
        from league.calendar_reviews import reviewed_schedule_retirements
        for duplicate, review in reviewed_schedule_retirements(conference, games, sport=sport, start=start, end=end,
                                                               quarantined=quarantined):
            duplicate.source_details = {**duplicate.source_details, 'reviewed_duplicate_retired': {
                key: review[key] for key in ('event', 'legacy_event', 'legacy_sha256', 'canonical_sha256',
                    'school_schedule_url', 'school_game_urls', 'reason')}}
            duplicate.status = 'REMOVED'
            duplicate.save(update_fields=['source_details', 'status', 'last_updated'])
            reviewed_removed.append(duplicate.source_event_id)
        removed = len(reviewed_removed)
        plan = _schedule_removal_plan(conference, games, sport=sport, start=start, end=end, source_errors=source_errors, allow_empty=allow_empty)
        stale = ScheduledGame.objects.filter(conference=conference, sport=sport, date__range=(start, end)).exclude(source_event_id__in=seen).exclude(status='REMOVED')
        blocked = plan['removals_blocked']
        if not blocked:
            removed += stale.update(status='REMOVED', last_updated=timezone.now())
    return {'created': created, 'updated': updated, 'removed': removed, 'removals_blocked': blocked,
            'quarantined_events': quarantined, 'reviewed_aliases_removed': reviewed_removed}


def prepare_game_logs(parsed, *, game_date, sport, imported_teams=None, team_sources=None):
    """Resolve all rows before writing. Opponents outside the imported universe are explicit coverage omissions."""
    prepared = {'hitting': [], 'pitching': [], 'unmatched': [], 'omitted_teams': []}
    from league.catalog_sources import PLAYER_NAME_ALIASES
    for kind in ('hitting', 'pitching'):
        for team_name, records in parsed[kind].items():
            try:
                team = resolve_team(team_name, sport=sport, athletics_url=(team_sources or {}).get(team_name, {}).get('athletics_url'))
            except TeamIdentityConflict:
                raise
            except SourceError:
                if imported_teams is None:
                    raise
                if team_name not in prepared['omitted_teams']:
                    prepared['omitted_teams'].append(team_name)
                continue
            if imported_teams is not None and team.pk not in imported_teams:
                if team_name not in prepared['omitted_teams']:
                    prepared['omitted_teams'].append(team_name)
                continue
            players = list(Player.objects.filter(real_team=team, season=game_date.year))
            candidates = [{'first_name': player.first_name, 'last_name': player.last_name, 'player': player} for player in players]
            seen = set()
            for record in records:
                match = match_name(record['first_name'], record['last_name'], candidates)
                if match is None:
                    key = normalize_name(record['first_name'] + ' ' + record['last_name'])
                    alias = PLAYER_NAME_ALIASES.get((team.abbreviation, sport, game_date.year), {}).get(key)
                    if alias:
                        targets = [candidate for candidate in candidates if candidate['player'].source_id == alias['source_id']]
                        if len(targets) != 1:
                            raise SourceError(f'Configured player alias {key!r} has no unique official roster identity.')
                        match = targets[0]
                if match is None:
                    prepared['unmatched'].append(f'{team.abbreviation} {record["first_name"]} {record["last_name"]}')
                    continue
                player = match['player']
                if player.pk in seen:
                    raise SourceError(f'{player} appears twice in {kind} table.')
                seen.add(player.pk)
                stats = {key: value for key, value in record.items() if key not in ('first_name', 'last_name')}
                prepared[kind].append((player, stats))
    if prepared['unmatched']:
        raise SourceError('Unmatched players; game not imported: ' + '; '.join(prepared['unmatched']))
    if not prepared['hitting'] or not prepared['pitching']:
        raise SourceError('No complete rostered team found in box score.')
    return prepared


@transaction.atomic
def store_game(game_data, prepared, *, force=False, dry_run=False):
    if dry_run:
        return {'skipped': 0, 'lines': len(prepared['hitting']) + len(prepared['pitching'])}
    away = resolve_team(game_data['away_team_name'], sport=game_data['sport'], create_opponent=True,
                        athletics_url=(game_data.get('away_source') or {}).get('athletics_url'))
    home = resolve_team(game_data['home_team_name'], sport=game_data['sport'], create_opponent=True,
                        athletics_url=(game_data.get('home_source') or {}).get('athletics_url'))
    # The fixture may not exist yet. Lock its participants in a fixed order so
    # concurrent PostgreSQL imports cannot both create opposite orientations.
    # SQLite serializes this transaction through its configured IMMEDIATE mode.
    list(RealTeam.objects.select_for_update().filter(pk__in=[away.pk, home.pk]).order_by('pk').values_list('pk', flat=True))
    url = canonical_url(game_data['box_score_url'])
    game = RealGame.objects.select_for_update().filter(source_url=url).first()
    mirror_key = None
    if game is None:
        from league.game_identity import reject_simultaneous_ordinals
        reject_simultaneous_ordinals(game_data, away=away, home=home, resolve_team=resolve_team)
        candidates = list(RealGame.objects.select_for_update().filter(date=game_data['date'],
            game_number=game_data['game_number']).filter(Q(away_team=away, home_team=home) | Q(away_team=home, home_team=away)))
        if len(candidates) > 1:
            raise SourceError('Multiple real games share these participants, date and game number; reconcile them before importing.')
        game = candidates[0] if candidates else None
        if game:
            from league.game_identity import require_matching_overlap, require_mirror_identity
            mirror_key = require_mirror_identity(game, game_data, away=away, home=home, resolve_team=resolve_team)
            require_matching_overlap(game, prepared)
    if game and (({game.home_team_id, game.away_team_id} != {home.pk, away.pk}) or game.date != game_data['date'] or game.game_number != game_data['game_number']
                 or (mirror_key is None and (game.home_team_id != home.pk or game.away_team_id != away.pk))):
        raise SourceError('Source URL is already attached to a different fixture.')
    imported_team_ids = {player.real_team_id for kind in ('hitting', 'pitching') for player, stats in prepared[kind]}
    scores_known = game_data['home_score'] is not None and game_data['away_score'] is not None
    expected_winner = (home if game_data['home_score'] > game_data['away_score'] else
                       away if game_data['away_score'] > game_data['home_score'] else None) if scores_known else None
    if mirror_key and scores_known and game.winner_id != (expected_winner.pk if expected_winner else None):
        raise SourceError('Alternate box score conflicts with the existing game winner; game not combined.')
    if game and not force:
        identical = not scores_known or game.winner_id == (expected_winner.pk if expected_winner else None)
        for kind, model in [('hitting', HittingGameLog), ('pitching', PitchingGameLog)]:
            fields = sorted({field for player, stats in prepared[kind] for field in stats})
            actual = {row['player_id']: {field: row[field] for field in fields}
                      for row in model.objects.filter(game=game, player__real_team_id__in=imported_team_ids).values('player_id', *fields)}
            expected = {player.pk: {key: value for key, value in stats.items() if value is not None}
                        for player, stats in prepared[kind]}
            # A source without an optional column cannot erase an earlier
            # verified value or make an otherwise identical replay non-idempotent.
            actual = {pk: {field: values[field] for field in expected.get(pk, {})}
                      for pk, values in actual.items()}
            invalid = model.objects.filter(game=game).exclude(player__real_team_id__in=[away.pk, home.pk]).exists()
            wrong_season = model.objects.filter(game=game).exclude(player__season=game_data['date'].year).exists()
            if actual != expected or invalid or wrong_season:
                identical = False
        if identical:
            return {'skipped': 1, 'lines': 0, 'game_id': game.pk, 'mirror_fixture_key': mirror_key}
    if game is None:
        game = RealGame.objects.create(date=game_data['date'], away_team=away, home_team=home,
                                       game_number=game_data['game_number'], source_url=url)
    removed_stale = 0
    for kind, model in [('hitting', HittingGameLog), ('pitching', PitchingGameLog)]:
        # A complete validated source replaces these participants' lines.
        # Preserve a valid omitted opponent imported by another conference.
        expected_ids = [player.pk for player, stats in prepared[kind]]
        stale = model.objects.filter(game=game, player__real_team_id__in=imported_team_ids).exclude(player_id__in=expected_ids)
        removed_stale += stale.count()
        stale.delete()
        invalid = model.objects.filter(game=game).exclude(player__real_team_id__in=[away.pk, home.pk])
        removed_stale += invalid.count()
        invalid.delete()
        wrong_season = model.objects.filter(game=game).exclude(player__season=game_data['date'].year)
        removed_stale += wrong_season.count()
        wrong_season.delete()
        for player, stats in prepared[kind]:
            model.objects.update_or_create(game=game, player=player,
                defaults={key: value for key, value in stats.items() if value is not None})
    if scores_known:
        game.winner = expected_winner
        game.save(update_fields=['winner'])
    return {'skipped': 0, 'lines': len(prepared['hitting']) + len(prepared['pitching']), 'removed_stale_logs': removed_stale,
            'game_id': game.pk, 'mirror_fixture_key': mirror_key}
