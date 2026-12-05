"""Evidence-backed, atomic repair of legacy catalog identities.

Names alone are diagnostic. Only the reviewed season-specific rules below may
change identities. No absent roster member is deleted.
"""
import gzip
import hashlib
import json
from collections import defaultdict
from copy import copy
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction

from competition.models import League, RosterEntry, SiteAudit, SLOT_ELIGIBLE
from league.models import ConferenceMembership, Player
from league.sources import normalize_name, parse_roster


FIXTURES = Path(__file__).parent / 'source_fixtures' / 'roster_audit2026'
SUPPLEMENTAL = Path(__file__).parent / 'source_fixtures' / 'catalog_reconciliation2026'
RULES = (
    {'key': 'bard-sergio-2026', 'team': 'Bard College', 'source_id': '7966',
     'names': [('Sergio', 'Hormazabal')], 'legacy': {('IF', 'FY'), ('OF', '')},
     'preferred': ('IF', 'FY'),
     'roster': 'https://bardathletics.com/sports/baseball/roster/2026',
     'sha256': '8d4fa47a008f8892be1894c7da27a431a2ede61f272c2f5f241d3f6ee9330ca8',
     'evidence': ['https://bardathletics.com/sports/baseball/roster/sergio-hormazabal/7966']},
    {'key': 'bard-boucher-2026', 'team': 'Bard College', 'source_id': '7938',
     'names': [('Charles-Antoine', 'Boucher')], 'legacy': {('OF', 'SO')},
     'preferred': ('OF', 'SO'),
     'roster': 'https://bardathletics.com/sports/baseball/roster/2026',
     'sha256': '8d4fa47a008f8892be1894c7da27a431a2ede61f272c2f5f241d3f6ee9330ca8',
     'evidence': ['https://bardathletics.com/sports/baseball/roster/charles-antoine-boucher/7938']},
    {'key': 'union-raphael-2026', 'team': 'Union College', 'source_id': '18738',
     'names': [('Benjamin', 'Raphael'), ('Ben', 'Raphael')], 'legacy': {('IF', 'JR')},
     'preferred': ('IF', 'JR'),
     'roster': 'https://unionathletics.com/sports/baseball/roster/2026',
     'sha256': 'd3b82c96274d5fba705d4464b6042864fb3a7427b890305c59d4039f82f4bb72',
     # Same #5, class, position, height, handedness, hometown and school in
     # the official March 2026 program and captured Union roster.
     'evidence': ['https://s3.us-east-2.amazonaws.com/sidearm.nextgen.sites/vassarathletics.com/documents/2026/3/28/Union.pdf',
                  'https://unionathletics.com/sports/baseball/roster/ben-raphael/18738']},
)

PRESERVED = {
    ('St. Lawrence University', 'Lukas', 'Sharrock'): {
        'reason': 'Absent from current roster; official 2026 season preview names this returning sophomore. Preserve identity and history.',
        'evidence': 'https://saintsathletics.com/news/2026/2/19/season-preview-veteran-core-leads-saints-baseball-into-the-2026-season-opener-versus-bates.aspx',
    },
}

# Every current reverse FK has an explicit policy. New relations fail closed.
POLICIES = {
    'league.playerprofile': (),
    'league.hittinggamelog': ('game_id',),
    'league.pitchinggamelog': ('game_id',),
    'competition.rosterentry': None,
    'competition.draftpick': ('draft_id',),
    'competition.lineup': ('team_id', 'week_id'),
    'competition.tradeitem': ('trade_id',),
    'competition.statdispute': None,
    'competition.statoverride': ('league_id', 'game_id', 'stat_type'),
    'competition.watchedplayer': ('league_id', 'owner_id'),
    'competition.draftqueueitem': ('team_id',),
    'competition.tradelisting': ('team_id',),
    'competition.waiverclaim': ('round_id', 'team_id', 'submitted_by_id'),
}
DEDUPLICATE = {'league.hittinggamelog', 'league.pitchinggamelog', 'league.playerprofile',
               'competition.statoverride', 'competition.watchedplayer'}
LEAGUE_PATHS = {
    'competition.rosterentry': 'league_id',
    'competition.draftpick': 'draft__league_id',
    'competition.lineup': 'week__league_id',
    'competition.tradeitem': 'trade__league_id',
    'competition.statdispute': 'league_id',
    'competition.statoverride': 'league_id',
    'competition.watchedplayer': 'league_id',
    'competition.draftqueueitem': 'team__league_id',
    'competition.tradelisting': 'league_id',
    'competition.waiverclaim': 'league_id',
}


def snapshot(obj):
    """Keep original primary keys, timestamps, all stats, and tenant references."""
    return json.loads(json.dumps({field.attname: getattr(obj, field.attname)
                                 for field in obj._meta.concrete_fields}, cls=DjangoJSONEncoder))


def scoped_players(*, season, sport, conferences):
    if not 1900 <= season <= 2200 or sport not in {'baseball', 'softball'} or not conferences:
        raise ValidationError('Explicit valid season, sport, and conference scope is required.')
    memberships = ConferenceMembership.objects.filter(season=season, sport=sport,
                                                     conference__slug__in=conferences)
    missing = set(conferences) - set(memberships.values_list('conference__slug', flat=True))
    if missing:
        raise ValidationError(f'No season memberships for conferences: {sorted(missing)}.')
    return Player.objects.filter(season=season, real_team__sport=sport,
                                 real_team_id__in=memberships.values('team_id')).select_related('real_team').order_by('pk')


def official_record(rule):
    raw = gzip.decompress((FIXTURES / f'{rule["sha256"]}.html.gz').read_bytes())
    if hashlib.sha256(raw).hexdigest() != rule['sha256']:
        raise ValidationError(f'Source checksum mismatch for {rule["key"]}.')
    records = parse_roster(raw.decode('utf-8'), source_url=rule['roster'], season=2026, sport='baseball')
    matches = [record for record in records if record['source_id'] == rule['source_id']]
    if len(matches) != 1:
        raise ValidationError(f'Official identity unavailable for {rule["key"]}.')
    return matches[0]


def supporting_capture(url):
    """Check the exact official publication reviewed for a nickname or omission."""
    manifest = json.loads((SUPPLEMENTAL / 'manifest.json').read_text(encoding='utf-8'))
    matches = [capture for capture in manifest['captures'] if capture['url'] == url]
    if len(matches) != 1:
        raise ValidationError(f'Missing reviewed supporting source: {url}.')
    capture = matches[0]
    raw = gzip.decompress((SUPPLEMENTAL / capture['file']).read_bytes())
    if hashlib.sha256(raw).hexdigest() != capture['sha256']:
        raise ValidationError(f'Supporting source checksum mismatch: {url}.')
    return capture


def _same_payload(first, second, *, include_timestamps=False):
    ignored = {'id', 'player_id'}
    if not include_timestamps:
        ignored.update({'entered_at', 'created_at'})
    return {k: v for k, v in first.items() if k not in ignored} == {
        k: v for k, v in second.items() if k not in ignored}


def reference_plan(players, target, *, target_fields=None):
    """Reject semantic and constraint conflicts before any row is changed."""
    ids = [player.pk for player in players]
    transfers, redundant, conflicts = [], [], []
    for relation in Player._meta.related_objects:
        model, field = relation.related_model, relation.field.attname
        label = model._meta.label_lower
        rows = list(model.objects.filter(**{f'{field}__in': ids}).order_by('pk'))
        if label not in POLICIES:
            if rows:
                conflicts.append(f'Unsupported reference model {label}; add a reviewed policy.')
            continue
        if label == 'league.playerprofile' and rows:
            from league.profile_storage import PROFILE_FIELDS, validate_player_profile
            from league.sources import SourceError
            canonical = copy(target)
            for key, value in (target_fields or {}).items():
                setattr(canonical, key, value)
            for row in rows:
                values = {key: getattr(row, key) for key in (*PROFILE_FIELDS,
                    'source_url', 'source_sha256', 'source_fields', 'retrieved_at')}
                try:
                    if validate_player_profile(canonical, values, season=canonical.season) is None:
                        raise SourceError('Profile has no evidenced fields.')
                except (SourceError, ValidationError) as exc:
                    conflicts.append(f'Profile {row.pk} is invalid for canonical player {target.pk}: {exc}')
        # Duplicate live ownership is invalid even when slots/teams differ.
        if label == 'competition.rosterentry':
            live = defaultdict(list)
            for row in rows:
                if row.released_at is None:
                    live[row.league_id].append(row)
            for league_id, owned in live.items():
                if len(owned) > 1:
                    conflicts.append(f'Duplicate live ownership in league {league_id}: {[r.pk for r in owned]}.')
            # Do not rewrite overlapping historical ownership into two owners.
            for index, first in enumerate(rows):
                for second in rows[index + 1:]:
                    if first.player_id == second.player_id or first.league_id != second.league_id:
                        continue
                    if ((first.released_at is None or second.acquired_at < first.released_at)
                            and (second.released_at is None or first.acquired_at < second.released_at)):
                        conflicts.append(f'Overlapping ownership in league {first.league_id}: {first.pk}, {second.pk}.')
        if label == 'competition.lineup':
            weeks = defaultdict(list)
            for row in rows:
                weeks[row.week_id].append(row)
            for week_id, entries in weeks.items():
                if len(entries) > 1:
                    conflicts.append(f'Multiple historical lineup entries in week {week_id}: {[r.pk for r in entries]}.')
        groups = defaultdict(list)
        for row in rows:
            key_fields = POLICIES[label]
            if label == 'competition.waiverclaim':
                if field == 'drop_player_id':
                    key_fields = None
                elif row.drop_player_id in ids:
                    conflicts.append(f'Waiver claim {row.pk} would add and drop the same athlete.')
            # An empty key groups the one profile allowed per canonical player.
            # None retains independent rows for relations without deduplication.
            key = tuple(getattr(row, key) for key in key_fields) if key_fields is not None else ('pk', row.pk)
            groups[key].append(row)
        for group in groups.values():
            # Prefer the existing canonical reference, otherwise preserve oldest PK.
            group.sort(key=lambda row: (getattr(row, field) != target.pk, row.pk))
            keeper = group[0]
            if getattr(keeper, field) != target.pk:
                transfers.append({'model': label, 'id': keeper.pk, 'field': field})
            for duplicate in group[1:]:
                if label in DEDUPLICATE and _same_payload(snapshot(keeper), snapshot(duplicate),
                        include_timestamps=label == 'league.playerprofile'):
                    redundant.append({'model': label, 'row': snapshot(duplicate), 'kept_id': keeper.pk})
                else:
                    conflicts.append(f'Conflicting {label} records: {keeper.pk}, {duplicate.pk}.')
    return {'transfers': transfers, 'redundant': redundant, 'conflicts': conflicts}


def build_plan(*, season, sport, conferences):
    players = list(scoped_players(season=season, sport=sport, conferences=conferences))
    plan = {'season': season, 'sport': sport, 'conferences': sorted(set(conferences)),
            'changes': [], 'unresolved': [], 'preserved': [], 'conflicts': []}
    reviewed = set()
    if (season, sport) == (2026, 'baseball'):
        for rule in RULES:
            named = [p for p in players if p.real_team.name == rule['team']
                     and ((p.first_name, p.last_name) in rule['names'] or p.source_id == rule['source_id'])]
            if not named:
                continue
            canonical = official_record(rule)
            supporting = [supporting_capture(rule['evidence'][0])] if rule['key'] == 'union-raphael-2026' else []
            reasons = []
            for player in named:
                if (player.first_name, player.last_name) not in rule['names']:
                    reasons.append(f'Unexpected name for source ID on player {player.pk}.')
                if player.source_id and player.source_id != rule['source_id']:
                    reasons.append(f'Conflicting source ID on player {player.pk}.')
                if not player.source_id and (player.position, player.class_year) not in rule['legacy']:
                    reasons.append(f'Unreviewed legacy attributes on player {player.pk}.')
                if player.source_url and player.source_url != canonical['source_url']:
                    reasons.append(f'Conflicting source URL on player {player.pk}.')
            official = [p for p in named if p.source_id == rule['source_id']]
            preferred = official or [p for p in named if (p.position, p.class_year) == rule['preferred']]
            if len(preferred) != 1:
                reasons.append(f'No unique canonical legacy or official identity for {rule["key"]}.')
            # The reviewed Sergio split consists of one IF/FY and one OF/blank.
            if rule['key'] == 'bard-sergio-2026' and len(named) > 1 and (
                    len(named) != 2 or len({(p.position, p.class_year) for p in named}) != 2):
                reasons.append('Unreviewed Sergio duplicate pattern.')
            if rule['key'] == 'union-raphael-2026' and len(named) > 1 and (
                    len(named) != 2 or len({p.first_name for p in named}) != 2):
                reasons.append('Unreviewed Raphael duplicate pattern.')
            if rule['key'] == 'bard-boucher-2026' and len(named) > 1:
                reasons.append('Unreviewed Boucher duplicate pattern.')
            if reasons:
                plan['conflicts'].extend(reasons)
                continue
            target = preferred[0]
            reviewed.update(p.pk for p in named)
            fields = {key: value for key, value in canonical.items() if getattr(target, key) != value}
            removed = [p for p in named if p.pk != target.pk]
            if not removed and not fields:
                continue
            refs = reference_plan(named, target, target_fields=fields)
            for entry in RosterEntry.objects.filter(player__in=named, released_at__isnull=True):
                if canonical['position'] not in SLOT_ELIGIBLE.get(entry.slot_type, set()):
                    refs['conflicts'].append(f'Canonical position is ineligible for live roster entry {entry.pk}.')
            change = {'rule': rule['key'], 'target': target.pk, 'remove': [p.pk for p in removed],
                      'fields': fields, 'players_before': [snapshot(p) for p in named],
                      'evidence': [rule['roster'], *rule['evidence']], 'source_sha256': rule['sha256'],
                      'supporting_captures': supporting, **refs}
            plan['changes'].append(change)
            plan['conflicts'].extend(refs['conflicts'])
        for player in players:
            key = (player.real_team.name, player.first_name, player.last_name)
            if key in PRESERVED:
                capture = supporting_capture(PRESERVED[key]['evidence'])
                plan['preserved'].append({'player': player.pk, **PRESERVED[key], 'supporting_capture': capture})
    groups = defaultdict(list)
    for player in players:
        groups[(player.real_team_id, normalize_name(player.first_name), normalize_name(player.last_name))].append(player.pk)
    for ids in groups.values():
        if len(ids) > 1 and not set(ids) <= reviewed:
            plan['unresolved'].append({'players': ids, 'reason': 'Duplicate name requires official identity evidence; preserved.'})
    plan['conflicts'] = sorted(set(plan['conflicts']))
    return plan


def apply_reconciliation(*, season, sport, conferences, actor):
    from django.apps import apps
    from league.models import RealTeam

    if actor is None or not (actor.is_active and actor.is_staff and actor.is_superuser):
        raise ValidationError('An active staff superuser is required to reconcile the catalog.')
    with transaction.atomic():
        if not get_user_model().objects.select_for_update().filter(
                pk=actor.pk, is_active=True, is_staff=True, is_superuser=True).exists():
            raise ValidationError('An active staff superuser is required to reconcile the catalog.')
        # Source writes lock real teams; fantasy writes lock leagues. Lock those
        # parents before re-reading every affected player and reference.
        candidates = scoped_players(season=season, sport=sport, conferences=conferences)
        team_ids = list(candidates.values_list('real_team_id', flat=True).distinct())
        list(RealTeam.objects.select_for_update().filter(pk__in=team_ids).order_by('pk'))
        # Include eligible leagues before taking player locks: a roster writer
        # with no existing reference must also finish before identity changes.
        league_ids = set(League.objects.filter(season=season, sport=sport,
            conferences__slug__in=conferences).values_list('pk', flat=True))
        for relation in Player._meta.related_objects:
            path = LEAGUE_PATHS.get(relation.related_model._meta.label_lower)
            if path:
                league_ids.update(relation.related_model.objects.filter(
                    **{f'{relation.field.attname}__in': candidates.values('pk')}).values_list(path, flat=True))
        list(League.objects.select_for_update().filter(pk__in=league_ids).order_by('pk'))
        players = list(candidates.select_for_update())
        for relation in Player._meta.related_objects:
            list(relation.related_model.objects.select_for_update().filter(
                **{f'{relation.field.attname}__in': [p.pk for p in players]}).order_by('pk'))
        plan = build_plan(season=season, sport=sport, conferences=conferences)
        if plan['conflicts'] or plan['unresolved']:
            raise ValidationError(plan['conflicts'] or ['Unresolved duplicate identities; no changes applied.'])
        for change in plan['changes']:
            for archived in change['redundant']:
                apps.get_model(archived['model']).objects.filter(pk=archived['row']['id']).delete()
            for transfer in change['transfers']:
                apps.get_model(transfer['model']).objects.filter(pk=transfer['id']).update(
                    **{transfer['field']: change['target']})
            # A restrictive Collector prevents accidental cascading data loss.
            removed = Player.objects.filter(pk__in=change['remove'])
            for player in removed:
                if any(relation.related_model.objects.filter(**{relation.field.attname: player.pk}).exists()
                       for relation in Player._meta.related_objects):
                    raise ValidationError(f'Untransferred references remain for player {player.pk}.')
            removed.delete()
            Player.objects.filter(pk=change['target']).update(**change['fields'])
            SiteAudit.objects.create(actor=actor, action='catalog_identity_reconciled',
                reason=f'Verified {change["rule"]}; complete original merged rows and mapping retained.',
                before={'players': change['players_before'], 'redundant_rows': change['redundant']},
                after={'canonical_player': change['target'], 'removed_players': change['remove'],
                       'fields': change['fields'], 'transfers': change['transfers'],
                       'evidence': change['evidence'], 'source_sha256': change['source_sha256'],
                       'supporting_captures': change['supporting_captures'],
                       'scope': {key: plan[key] for key in ('season', 'sport', 'conferences')}})
        return plan
