"""Repair existing fixture identities from complete, captured official sources.

Canonical URL aliases establish the source group. Calendar identity and final
scores must agree with the fully parsed box score before any correction applies.
Every replaced row is retained in the private append-only site audit.
"""
import datetime as dt
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from competition.models import League, SiteAudit, StatDispute, StatOverride
from league.catalog_reconciliation import snapshot
from league.ingestion import discover_games, prepare_game_logs, resolve_team, selected_conferences
from league.management.commands.scrape_stats import read_game
from league.models import ConferenceMembership, HittingGameLog, PitchingGameLog, RealGame, RealTeam
from league.sources import SourceError, calendar_api_url, canonical_url, fetch_source, read_capture


STAT_MODELS = {'hitting': HittingGameLog, 'pitching': PitchingGameLog}
REFERENCE_MODELS = {'competition.statdispute', 'competition.statoverride'}
REVIEW_MANIFEST = Path(__file__).parent / 'source_fixtures' / 'game_reconciliation2026' / 'manifest.json'


def reviewed_mirror_policy(game, evidence, alias_evidence, prepared, alias_prepared):
    """Resolve only the two reviewed official scoring mirrors, with all diffs."""
    reviews = json.loads(REVIEW_MANIFEST.read_text(encoding='utf-8'))
    pair = (canonical_url(alias_evidence['requested_url']), canonical_url(evidence['requested_url']))
    rules = [rule for rule in reviews.get('mirror_conflicts', [])
             if (rule['legacy_url'], rule['canonical_url']) == pair]
    if len(rules) != 1:
        return None
    rule = rules[0]
    actual = {key: game[key].isoformat() if key == 'date' else game[key] for key in rule['fixture']}
    if game['source_event_id'] != rule['event'] or actual != rule['fixture']:
        raise SourceError('Reviewed official mirror fixture changed; preserve both published versions.')
    if evidence['sha256'] != rule['canonical_sha256'] or alias_evidence['sha256'] != rule['legacy_sha256']:
        raise SourceError('Reviewed official mirror body hash changed; preserve both published versions.')
    if prepared['omitted_teams'] or alias_prepared['omitted_teams']:
        raise SourceError('Reviewed mirror correction requires both complete school identity sets.')
    differences = []
    for kind in STAT_MODELS:
        current = {player.pk: (player, stats) for player, stats in prepared[kind]}
        prior = {player.pk: stats for player, stats in alias_prepared[kind]}
        if set(current) != set(prior):
            raise SourceError('Reviewed official mirror player identities differ; preserve both versions.')
        for pk, (player, stats) in current.items():
            fields = {key: {'prior': prior[pk].get(key), 'current': stats.get(key)}
                      for key in stats.keys() | prior[pk].keys() if stats.get(key) != prior[pk].get(key)}
            if fields:
                differences.append({'kind': kind, 'player': pk, 'name': f'{player.first_name} {player.last_name}',
                                    'fields': fields})
    return {'reason': rule['reason'], 'limitation': rule['limitation'],
            'legacy_url': pair[0], 'canonical_url': pair[1],
            'legacy_sha256': alias_evidence['sha256'], 'canonical_sha256': evidence['sha256'],
            'field_differences': differences}


def reviewed_source_identity(game, capture_dir):
    """One reviewed bad host field may not override two agreeing school names.

This exception applies only to the exact captured 2026 source and score. Normal
ingestion still rejects the contradictory calendar metadata.
"""
    if game['source_event_id'] != 'liberty:baseball:67921' or game.get('sport') != 'baseball':
        return game, None
    actual = (game['date'], game['away_team_name'], game['home_team_name'], game['game_number'],
              game['away_score'], game['home_score'], (game.get('away_source') or {}).get('athletics_url'))
    reviewed = (dt.date(2026, 3, 11), 'Wheaton (Mass.)', 'University of Rochester', 1,
                9, 10, 'http://athletics.wesleyan.edu')
    if actual != reviewed:
        return game, None
    evidence = capture_evidence(game['box_score_url'], capture_dir)
    if evidence['sha256'] != 'bfcd44ba800a5adef8275d0efaba056a5fc6b410d538c76832adde217e3ed953':
        raise SourceError('Reviewed Wheaton fixture source changed; preserve it for renewed source review.')
    fixture_root = Path(__file__).parent / 'source_fixtures' / 'roster_audit2026'
    roster_meta = fixture_root / 'c3d4701e0ee49e292d98d43a551ad022d2d1f03a54a3bb176de3749ac625a974-c6e4ef81ca280bb8.source.json'
    _, roster = read_capture(roster_meta)
    team = resolve_team('Wheaton (Mass.)', sport='baseball')
    if urlsplit(team.roster_url).hostname != urlsplit(roster['url']).hostname:
        raise SourceError('Reviewed Wheaton name no longer resolves to the verified school roster.')
    corrected = {**game, 'away_source': {**game['away_source'], 'athletics_url': ''}}
    review = {'field': 'away_source.athletics_url', 'excluded_value': actual[-1],
              'reason': 'Reviewed exact dated box score and calendar school name both identify Wheaton (Mass.); conflicting host is excluded only from this audited identity repair.',
              'box_score_sha256': evidence['sha256'], 'roster_url': roster['url'], 'roster_sha256': roster['sha256']}
    return corrected, review


def capture_evidence(url, directory):
    """Require a checked capture; this operation never falls back to network."""
    url = canonical_url(url)
    directory = Path(directory)
    index = directory / ('url-' + hashlib.sha256(url.encode()).hexdigest() + '.index.json')
    if not index.exists():
        raise SourceError(f'Missing captured source for reconciliation: {url}.')
    pointer = json.loads(index.read_text(encoding='utf-8'))
    filename = pointer['metadata']
    if Path(filename).name != filename:
        raise SourceError('Invalid captured source metadata path.')
    content, metadata = read_capture(directory / filename)
    if pointer.get('requested_url', url) != url:
        raise SourceError('Capture does not identify the requested source URL.')
    # fetch_source also validates redirect provenance before returning this body.
    if fetch_source(url, capture_dir=directory) != content:
        raise SourceError('Captured response differs from the verified source body.')
    return {'requested_url': url, 'url': metadata['url'], 'sha256': metadata['sha256'],
            'fetched_at': metadata['fetched_at'], 'metadata': filename}


def _fixture(game, sport):
    teams = {side: resolve_team(game[side + '_team_name'], sport=sport,
                athletics_url=(game.get(side + '_source') or {}).get('athletics_url'))
             for side in ('away', 'home')}
    if teams['away'].pk == teams['home'].pk:
        raise SourceError('Official fixture resolves both sides to the same team.')
    return {'date': game['date'], 'game_number': game['game_number'],
            'away_team_id': teams['away'].pk, 'home_team_id': teams['home'].pk}


def _stat_actions(group, target, prepared, expected_teams, imported_teams):
    before, updates, deletes, conflicts, creates = {}, [], [], [], []
    ids = [game.pk for game in group]
    for kind, model in STAT_MODELS.items():
        label = model._meta.label_lower
        rows = list(model.objects.filter(game_id__in=ids).select_related('player').order_by('pk'))
        before[label] = [snapshot(row) for row in rows]
        official = {player.pk: stats for player, stats in prepared[kind]}
        grouped = defaultdict(list)
        for row in rows:
            grouped[row.player_id].append(row)
        for player_id, payload in official.items():
            if player_id not in grouped:
                creates.append({'model': label, 'fields': {'player_id': player_id, 'game_id': target.pk, **payload}})
        for player_id, lines in grouped.items():
            lines.sort(key=lambda row: (row.game_id != target.pk, row.pk))
            keeper = lines[0]
            payload = official.get(player_id)
            if payload is None:
                # A validated complete source proves a stale rostered line or
                # a line belonging to a different school is not in this game.
                # Retain valid external opponents omitted from this import scope.
                if keeper.player.real_team_id in imported_teams or keeper.player.real_team_id not in expected_teams:
                    deletes.extend({'model': label, 'id': row.pk,
                                    'reason': 'Absent from validated complete source scope or invalid fixture participant.'}
                                   for row in lines)
                    continue
                fields = [field.attname for field in model._meta.concrete_fields
                          if field.attname not in {'id', 'game_id', 'entered_at'}]
                if any(any(getattr(row, field) != getattr(keeper, field) for field in fields) for row in lines[1:]):
                    conflicts.append(f'Conflicting omitted-opponent {label} lines for player {player_id}.')
                    continue
                payload = {}
            changes = {key: value for key, value in payload.items() if getattr(keeper, key) != value}
            if keeper.game_id != target.pk:
                changes['game_id'] = target.pk
            if changes:
                updates.append({'model': label, 'id': keeper.pk, 'fields': changes})
            deletes.extend({'model': label, 'id': row.pk, 'kept_id': keeper.pk,
                            'reason': 'Duplicate source identity; canonical line verified against official parsed statistics.'}
                           for row in lines[1:])
    return before, updates, deletes, conflicts, creates


def _reference_actions(group, target):
    before, updates, deletes, conflicts = {}, [], [], []
    ids = [game.pk for game in group]
    for relation in RealGame._meta.related_objects:
        model = relation.related_model
        label = model._meta.label_lower
        if model in STAT_MODELS.values():
            continue
        rows = list(model.objects.filter(**{f'{relation.field.attname}__in': ids}).order_by('pk'))
        if not rows:
            continue
        before[label] = [snapshot(row) for row in rows]
        if label not in REFERENCE_MODELS:
            conflicts.append(f'Unreviewed fixture reference model: {label}.')
            continue
        grouped = defaultdict(list)
        for row in rows:
            key = (row.league_id, row.player_id, row.stat_type) if model is StatOverride else ('pk', row.pk)
            grouped[key].append(row)
        for lines in grouped.values():
            lines.sort(key=lambda row: (row.game_id != target.pk, row.pk))
            keeper = lines[0]
            if keeper.game_id != target.pk:
                updates.append({'model': label, 'id': keeper.pk, 'fields': {'game_id': target.pk}})
            for duplicate in lines[1:]:
                if duplicate.data != keeper.data:
                    conflicts.append(f'Conflicting league {keeper.league_id} stat overrides: {keeper.pk}, {duplicate.pk}.')
                else:
                    deletes.append({'model': label, 'id': duplicate.pk, 'kept_id': keeper.pk,
                                    'reason': 'Identical league-local override on duplicate source fixture.'})
    return before, updates, deletes, conflicts


def plan_fixture(game, group, *, sport, imported_teams, capture_dir, calendar_evidence, reserved_alias_ids=()):
    """Build one complete correction without changing any database object."""
    original_game = game
    game, review = reviewed_source_identity(game, capture_dir)
    expected = _fixture(game, sport)
    if any(old.date.year != game['date'].year for old in group):
        raise SourceError('A source URL group crosses seasons; preserve it for manual source review.')
    url = canonical_url(game['box_score_url'])
    exact = [old for old in group if old.source_url == url]
    matches = [old for old in group if all(getattr(old, key) == value for key, value in expected.items())]
    candidates = exact or matches or (group if len(group) == 1 else [])
    if len(candidates) != 1:
        raise SourceError('No unique canonical fixture in this source URL group.')
    target = candidates[0]
    other = list(RealGame.objects.filter(date=expected['date'], game_number=expected['game_number']).filter(
        Q(home_team_id=expected['home_team_id'], away_team_id=expected['away_team_id'])
        | Q(home_team_id=expected['away_team_id'], away_team_id=expected['home_team_id'])
    ).exclude(pk__in=[old.pk for old in group]).exclude(pk__in=reserved_alias_ids).order_by('pk'))
    fields = {key: value for key, value in expected.items() if getattr(target, key) != value}
    if target.source_url != url:
        fields['source_url'] = url
    if len(group) == 1 and not fields and not other:
        return None
    evidence = capture_evidence(url, capture_dir)
    parsed = read_game(game, {'sport': sport, 'capture_dir': capture_dir, 'refresh': False})
    prepared = prepare_game_logs(parsed, game_date=game['date'], sport=sport, imported_teams=imported_teams,
        team_sources={game[side + '_team_name']: game.get(side + '_source') or {} for side in ('away', 'home')})
    source_evidence = [*calendar_evidence, evidence]
    resolved_conflicts = []
    fingerprint = {kind: {player.pk: stats for player, stats in prepared[kind]} for kind in STAT_MODELS}
    # Old home/away reversals can expose a second official publisher URL.
    # Same date, schools, or score is insufficient: both complete official
    # batting AND pitching payloads must agree for the selected source scope.
    aliases = {}
    for candidate in [*group, *other]:
        if not candidate.source_url:
            raise SourceError(f'Possible duplicate fixture {candidate.pk} has no source evidence; preserve it.')
        if canonical_url(candidate.source_url) != url:
            aliases[canonical_url(candidate.source_url)] = candidate
    for candidate in aliases.values():
        alias_evidence = capture_evidence(candidate.source_url, capture_dir)
        alias_game = {**game, 'box_score_url': candidate.source_url}
        replacement = (game.get('source_details') or {}).get('reviewed_fixture_replacement')
        if replacement and canonical_url(candidate.source_url) == replacement['legacy_url']:
            alias_game = {**alias_game, **replacement['original'],
                'source_details': {key: value for key, value in game['source_details'].items()
                                   if key != 'reviewed_fixture_replacement'}}
        alias_parsed = read_game(alias_game, {'sport': sport, 'capture_dir': capture_dir, 'refresh': False})
        alias_prepared = prepare_game_logs(alias_parsed, game_date=game['date'], sport=sport, imported_teams=imported_teams,
            team_sources={game[side + '_team_name']: game.get(side + '_source') or {} for side in ('away', 'home')})
        alias_fingerprint = {kind: {player.pk: stats for player, stats in alias_prepared[kind]} for kind in STAT_MODELS}
        if alias_fingerprint != fingerprint:
            replacement = (game.get('source_details') or {}).get('reviewed_fixture_replacement')
            if replacement and canonical_url(candidate.source_url) == replacement['legacy_url']:
                if (evidence['sha256'] != replacement['canonical_sha256']
                        or alias_evidence['sha256'] != replacement['legacy_sha256'] or prepared['omitted_teams']):
                    raise SourceError('Reviewed fixture replacement requires unchanged evidence and complete school rosters.')
                policy = {**replacement, 'field_differences': 'Complete original and replacement player rows archived in this audit.'}
            else:
                policy = reviewed_mirror_policy(game, evidence, alias_evidence, prepared, alias_prepared)
            if policy is None:
                raise SourceError(f'Possible duplicate fixture {candidate.pk} has differing official statistics; preserve both identities.')
            resolved_conflicts.append(policy)
            role = policy['reason']
        else:
            role = 'Independent source alias; identical complete parsed hitting and pitching payloads.'
        source_evidence.append({**alias_evidence, 'role': role})
    group = [*group, *other]
    # Winner must follow the verified final after changing an opponent identity.
    home_score, away_score = game['home_score'], game['away_score']
    if home_score is None or away_score is None:
        raise SourceError('Fixture correction requires independently published final scores.')
    winner = expected['home_team_id'] if home_score > away_score else expected['away_team_id'] if away_score > home_score else None
    if target.winner_id != winner:
        fields['winner_id'] = winner
    stats_before, stat_updates, stat_deletes, conflicts, creates = _stat_actions(
        group, target, prepared, {expected['home_team_id'], expected['away_team_id']}, imported_teams)
    refs_before, ref_updates, ref_deletes, ref_conflicts = _reference_actions(group, target)
    conflicts.extend(ref_conflicts)
    return {'event': game['source_event_id'], 'target': target.pk,
            'remove': [old.pk for old in group if old.pk != target.pk],
            'fields': snapshot_fields(fields), 'games_before': [snapshot(old) for old in group],
            'statistics_before': stats_before, 'references_before': refs_before,
            'updates': stat_updates + ref_updates, 'deletes': stat_deletes + ref_deletes,
            'creates': creates,
            'verified_fixture': snapshot_fields({**expected, 'home_score': home_score, 'away_score': away_score}),
            'calendar_fixture': snapshot_fields(original_game), 'source_evidence': source_evidence,
            'reviewed_source_exception': review,
            'resolved_source_conflicts': resolved_conflicts,
            'omitted_teams': prepared['omitted_teams'], 'conflicts': sorted(set(conflicts))}


def snapshot_fields(values):
    from django.core.serializers.json import DjangoJSONEncoder
    return json.loads(json.dumps(values, cls=DjangoJSONEncoder))


def build_game_plan(*, season, sport, conferences, capture_dir, start=None, end=None):
    if not 1900 <= season <= 2200 or sport not in {'baseball', 'softball'} or not conferences:
        raise ValidationError('Explicit valid season, sport, and conference scope is required.')
    start, end = start or dt.date(season, 1, 1), end or dt.date(season, 12, 31)
    if start > end or start.year != season or end.year != season:
        raise ValidationError('Fixture dates must be ordered within the explicit season.')
    selected = selected_conferences(conferences)
    if any(conference.is_sample for conference in selected):
        raise ValidationError('Sample conferences are read-only and cannot be reconciled from real source facts.')
    plan = {'season': season, 'sport': sport, 'conferences': [c.slug for c in selected],
            'start': start.isoformat(), 'end': end.isoformat(), 'changes': [], 'conflicts': [], 'pending_sources': []}
    groups = defaultdict(list)
    # Legacy dates/opponents may be wrong, so identify candidates by exact
    # canonical official URL rather than excluding them with the fields to fix.
    for old in RealGame.objects.exclude(source_url__isnull=True).exclude(source_url='').order_by('pk'):
        try:
            groups[canonical_url(old.source_url)].append(old)
        except SourceError:
            continue
    processed = {}
    reviewed_aliases = {}
    reviews = json.loads(REVIEW_MANIFEST.read_text(encoding='utf-8'))
    from league.calendar_reviews import reviewed_aliases as calendar_aliases, reviewed_replacements
    reserved_alias_ids = set()
    reviewed_evidence = {}
    for alias in [*reviews.get('aliases', []), *calendar_aliases(), *reviewed_replacements()]:
        if (alias['season'], alias['sport']) != (season, sport) or alias['conference'] not in plan['conferences']:
            continue
        old_url, new_url = canonical_url(alias['legacy_url']), canonical_url(alias['canonical_url'])
        if old_url not in groups:
            continue
        try:
            for prefix, url in [('legacy', old_url), ('canonical', new_url)]:
                if capture_evidence(url, capture_dir)['sha256'] != alias[prefix + '_sha256']:
                    raise SourceError('Reviewed source alias capture changed; preserve both fixtures for renewed review.')
            if alias.get('school_schedule_url'):
                from league.calendar_reviews import REVIEW_MANIFEST as calendar_manifest
                captures = json.loads(calendar_manifest.read_text(encoding='utf-8'))['captures']
                urls = [alias['school_schedule_url'], *alias['school_game_urls']]
                if alias.get('corroborating_schedule_url'):
                    urls.append(alias['corroborating_schedule_url'])
                verified = []
                for source_url in urls:
                    expected = next(row for row in captures if row['url'] == source_url)
                    evidence = capture_evidence(source_url, capture_dir)
                    if evidence['sha256'] != expected['sha256']:
                        raise SourceError('Reviewed native school evidence changed; preserve fixture for renewed review.')
                    verified.append({**evidence, 'role': alias['reason']})
                reviewed_evidence[new_url] = verified
            groups[new_url] = [*groups.get(new_url, []), *groups[old_url]]
            reserved_alias_ids.update(old.pk for old in groups[old_url])
            reviewed_aliases[old_url] = new_url
        except (SourceError, OSError, ValueError, KeyError) as exc:
            plan['pending_sources'].append({'event': alias['event'], 'url': old_url, 'error': str(exc)})
    for conference in selected:
        imported = set(ConferenceMembership.objects.filter(conference=conference, season=season, sport=sport).values_list('team_id', flat=True))
        if not imported:
            raise ValidationError(f'No {season} {sport} season memberships for {conference.slug}.')
        calendar_url = conference.softball_calendar_url if sport == 'softball' else conference.calendar_url
        try:
            calendar = [capture_evidence(calendar_url, capture_dir)]
            page = fetch_source(calendar_url, capture_dir=capture_dir)
            api = calendar_api_url(page, calendar_url=calendar_url, start=start, end=end)
            calendar.append(capture_evidence(api, capture_dir))
            source_errors = []
            games = discover_games(conference, sport=sport, start=start, end=end,
                                   capture_dir=capture_dir, source_errors=source_errors)
            plan['pending_sources'].extend({'conference': conference.slug, **error} for error in source_errors)
        except (SourceError, OSError, ValueError, KeyError) as exc:
            plan['pending_sources'].append({'conference': conference.slug, 'error': str(exc)})
            continue
        for game in games:
            if game['status'] != 'FINAL' or not game['box_score_url']:
                continue
            url = canonical_url(game['box_score_url'])
            if url in reviewed_aliases:
                continue
            group = groups.get(url, [])
            if not group:
                continue
            try:
                change = plan_fixture(game, group, sport=sport, imported_teams=imported,
                                      capture_dir=capture_dir, calendar_evidence=[*calendar, *reviewed_evidence.get(url, [])],
                                      reserved_alias_ids=reserved_alias_ids)
                if change is None:
                    continue
                if url in processed:
                    prior = processed[url]
                    if prior is not None and prior['verified_fixture'] != change['verified_fixture']:
                        plan['changes'].remove(prior)
                        processed[url] = None
                        plan['pending_sources'].append({'conference': conference.slug, 'url': url,
                            'events': [prior['event'], game['source_event_id']], 'games': [old.pk for old in group],
                            'error': 'One source URL identifies conflicting calendar fixtures; group preserved without mutation.'})
                    continue
                processed[url] = change
                plan['changes'].append(change)
                plan['conflicts'].extend(change['conflicts'])
            except (SourceError, OSError, ValueError, KeyError) as exc:
                plan['pending_sources'].append({'conference': conference.slug, 'event': game['source_event_id'], 'url': url,
                                                'games': [old.pk for old in group], 'error': str(exc)})
    plan['conflicts'] = sorted({error for change in plan['changes'] for error in change['conflicts']})
    claimed = {}
    for change in plan['changes']:
        for old in change['games_before']:
            if old['id'] in claimed:
                plan['conflicts'].append(f'Overlapping source correction plans for fixture {old["id"]}: {claimed[old["id"]]}, {change["event"]}.')
            claimed[old['id']] = change['event']
    plan['conflicts'] = sorted(set(plan['conflicts']))
    return plan


def apply_game_reconciliation(*, actor, **scope):
    if actor is None or not (actor.is_active and actor.is_staff and actor.is_superuser):
        raise ValidationError('An active staff superuser is required to reconcile fixtures.')
    with transaction.atomic():
        if not get_user_model().objects.select_for_update().filter(
                pk=actor.pk, is_active=True, is_staff=True, is_superuser=True).exists():
            raise ValidationError('An active staff superuser is required to reconcile fixtures.')
        selected = selected_conferences(scope['conferences'])
        team_ids = list(ConferenceMembership.objects.filter(season=scope['season'], sport=scope['sport'],
                        conference__in=selected).values_list('team_id', flat=True))
        list(RealTeam.objects.select_for_update().filter(pk__in=team_ids).order_by('pk'))
        league_ids = set(League.objects.filter(season=scope['season'], sport=scope['sport'],
            conferences__in=selected).values_list('pk', flat=True))
        # Include legacy references even if their recorded league season is wrong.
        preview = build_game_plan(**scope)
        game_ids = {old['id'] for change in preview['changes'] for old in change['games_before']}
        for model in (StatDispute, StatOverride):
            league_ids.update(model.objects.filter(game_id__in=game_ids).values_list('league_id', flat=True))
        list(League.objects.select_for_update().filter(pk__in=league_ids).order_by('pk'))
        list(RealGame.objects.select_for_update().filter(pk__in=game_ids).order_by('pk'))
        for relation in RealGame._meta.related_objects:
            list(relation.related_model.objects.select_for_update().filter(
                **{f'{relation.field.attname}__in': game_ids}).order_by('pk'))
        plan = build_game_plan(**scope)
        if plan['conflicts']:
            raise ValidationError(plan['conflicts'])
        for change in plan['changes']:
            # Source, statistics, tenant references, and mapping are archived in
            # the same transaction as any deletes or authoritative replacements.
            reason = 'Verified canonical source URL, official calendar fixture, final scores, and complete parsed statistics.'
            if change['resolved_source_conflicts']:
                reason += ' ' + '; '.join(row['reason'] for row in change['resolved_source_conflicts']) + '.'
            SiteAudit.objects.create(actor=actor, action='catalog_game_reconciled', reason=reason,
                before={'games': change['games_before'], 'statistics': change['statistics_before'],
                        'references': change['references_before']},
                after={key: value for key, value in change.items() if key not in {
                    'games_before', 'statistics_before', 'references_before', 'conflicts'}})
            for action in change['deletes']:
                apps.get_model(action['model']).objects.filter(pk=action['id']).delete()
            for action in change['updates']:
                apps.get_model(action['model']).objects.filter(pk=action['id']).update(**action['fields'])
            for action in change['creates']:
                apps.get_model(action['model']).objects.create(**action['fields'])
            for old in RealGame.objects.filter(pk__in=change['remove']):
                if any(relation.related_model.objects.filter(**{relation.field.attname: old.pk}).exists()
                       for relation in RealGame._meta.related_objects):
                    raise ValidationError(f'Untransferred references remain for fixture {old.pk}.')
            RealGame.objects.filter(pk__in=change['remove']).delete()
            fields = dict(change['fields'])
            if 'date' in fields:
                fields['date'] = dt.date.fromisoformat(fields['date'])
            RealGame.objects.filter(pk=change['target']).update(**fields)
        return plan
