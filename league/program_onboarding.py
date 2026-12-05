"""Adopt exact verified program identities without replacing existing rows."""
import hashlib
import json

from django.core.exceptions import PermissionDenied
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction

from league.models import Conference, ConferenceMembership, RealTeam
from league.sources import SourceError, canonical_url, normalize_name, school_source_hosts


def references(team):
    """Inspect every installed reverse relation, including hidden through rows."""
    result = {}
    for relation in RealTeam._meta.get_fields(include_hidden=True):
        if not relation.auto_created or relation.concrete or not relation.related_model:
            continue
        model, field = relation.related_model, relation.field
        if not getattr(field, 'attname', None):
            raise SourceError('Unreviewed program relationship; catalog adoption requires review.')
        count = model._base_manager.filter(**{field.attname: team.pk}).count()
        if count:
            result[f'{model._meta.label_lower}.{field.name}'] = count
    return result


def identity_candidates(*, name, abbreviation, sport, athletics_url, aliases=()):
    if sport not in {'baseball', 'softball'}:
        raise SourceError('Program adoption needs an explicit baseball or softball identity.')
    if not name.strip() or not abbreviation.strip():
        raise SourceError('Program adoption requires a verified name and abbreviation.')
    canonical_url(athletics_url)
    hosts = school_source_hosts(athletics_url)
    labels = {normalize_name(value) for value in [name, abbreviation, *aliases] if value}
    candidates = []
    for team in RealTeam.objects.filter(sport=sport).select_related('conference').order_by('pk'):
        own_name = normalize_name(team.name)
        abbreviation_match = normalize_name(team.abbreviation) == normalize_name(abbreviation)
        alias_match = bool(labels & {normalize_name(value) for value in team.aliases})
        host_match = bool(team.roster_url and hosts & school_source_hosts(team.roster_url))
        if not (own_name in labels or abbreviation_match or alias_match or host_match):
            continue
        if team.roster_url and not host_match:
            if own_name == normalize_name(name) or abbreviation_match:
                raise SourceError(f'Program row {team.pk} ({team.name}) has a conflicting official school host.')
            # An unqualified alias shared by two known campuses does not make
            # the other campus a candidate when its official host differs.
            continue
        # Stored aliases alone may be polluted. Positive adoption requires the
        # row's own exact name to be among the reviewed school labels.
        if own_name not in labels:
            raise SourceError(f'Program identity conflicts with row {team.pk} ({team.name}); '
                              'an abbreviation, host or stored alias alone cannot rename another school.')
        candidates.append(team)
    return candidates


def _validate_configured(team, *, conference, season, sport, explicit=False):
    if team.sport != sport or (team.conference and team.conference.is_sample):
        raise SourceError(f'Program row {team.pk} has a conflicting sport or sample identity.')
    annual = ConferenceMembership.objects.filter(team=team)
    if annual.exclude(sport=sport).exists():
        raise SourceError(f'Program row {team.pk} has conflicting annual sport history.')
    if annual.filter(conference__is_sample=True).exists():
        raise SourceError(f'Program row {team.pk} has sample annual membership; no adoption is allowed.')
    if annual.filter(season=season).exclude(conference_id=conference.pk, sport=sport).exists():
        raise SourceError(f'Program row {team.pk} already has conflicting annual membership in {season}.')
    configured_in_scope = annual.filter(season=season, conference_id=conference.pk, sport=sport).exists()
    if not explicit and not configured_in_scope and ((team.conference_id and team.conference_id != conference.pk)
            or annual.exclude(conference_id=conference.pk, sport=sport).exists()):
        raise SourceError(f'Program row {team.pk} is already configured for a different conference; '
                          'review its institution and annual realignment explicitly.')


def resolve_program(*, name, abbreviation, sport, athletics_url, conference, season, aliases=(), existing_id=None):
    if conference.is_sample:
        raise SourceError('A sample conference cannot configure official program identities.')
    rows = identity_candidates(name=name, abbreviation=abbreviation, sport=sport,
                               athletics_url=athletics_url, aliases=aliases)
    for team in rows:
        _validate_configured(team, conference=conference, season=season, sport=sport, explicit=existing_id == team.pk)
    if existing_id is not None and not any(team.pk == existing_id for team in rows):
        raise SourceError('Discovery program ID no longer matches its verified school identity and sport.')
    if len(rows) > 1:
        raise SourceError(f'Ambiguous verified program {name}: rows {[row.pk for row in rows]}. '
                          'Run reconcile_program_catalog to review empty external duplicates; no rows adopted.')
    return rows[0] if rows else RealTeam(name=name, abbreviation=abbreviation, sport=sport)


def _snapshot(team):
    return json.loads(json.dumps({field.attname: getattr(team, field.attname)
                                 for field in team._meta.concrete_fields}, cls=DjangoJSONEncoder))


def build_program_plan(*, season, sport, conferences):
    from league.catalog_sources import (CONFERENCES, conference_defaults, conference_teams, school_aliases,
                                        conference_membership_source)
    if season != 2026 or sport not in {'baseball', 'softball', 'all'} or not conferences:
        raise SourceError('Explicit verified 2026 conference and sport scope is required.')
    slugs = list(CONFERENCES) if list(conferences) == ['all'] else list(conferences)
    if set(slugs) - set(CONFERENCES):
        raise SourceError('Choose configured official conference slugs.')
    report = {'season': season, 'sport': sport, 'conferences': slugs, 'changes': [], 'conflicts': [],
              'adoptions': [], 'automatic_reference_transfers': 0}
    for slug in slugs:
        conf = Conference.objects.filter(slug=slug).first()
        if conf and conf.is_sample:
            raise SourceError('A sample conference cannot configure official program identities.')
        conf = conf or Conference(slug=slug, **conference_defaults(slug))
        for game_sport in ('baseball', 'softball') if sport == 'all' else (sport,):
            for name, abbreviation, host in conference_teams(slug, game_sport):
                proof = {'conference': slug, 'season': season, 'sport': game_sport, 'name': name,
                    'abbreviation': abbreviation, 'athletics_url': 'https://' + host,
                    'aliases': school_aliases(name, abbreviation),
                    'standings_url': conference_membership_source(slug, game_sport, season)}
                proof['registry_sha256'] = hashlib.sha256(json.dumps(proof, sort_keys=True).encode()).hexdigest()
                try:
                    rows = identity_candidates(name=name, abbreviation=abbreviation, sport=game_sport,
                        athletics_url=proof['athletics_url'], aliases=proof['aliases'])
                    for row in rows:
                        _validate_configured(row, conference=conf, season=season, sport=game_sport)
                    if len(rows) < 2:
                        report['adoptions'].append({**proof, 'existing_id': rows[0].pk if rows else None})
                        continue
                    refs = {row.pk: references(row) for row in rows}
                    referenced = [row for row in rows if refs[row.pk]]
                    if len(referenced) > 1:
                        raise SourceError(f'Multiple referenced program identities {[row.pk for row in referenced]}; '
                                          'native source and reference reconciliation is required.')
                    canonical = [row for row in rows if normalize_name(row.name) == normalize_name(name)]
                    # Choosing among unused rows changes no historical identity.
                    keeper = referenced[0] if referenced else (canonical or rows)[0]
                    removed = [row for row in rows if row.pk != keeper.pk]
                    if any(row.conference_id or refs[row.pk] for row in removed):
                        raise SourceError('Only unconfigured external rows with zero global references may be removed.')
                    report['changes'].append({'proof': proof, 'keep_id': keeper.pk,
                        'remove_ids': [row.pk for row in removed], 'rows': [_snapshot(row) for row in rows],
                        'references': refs})
                except SourceError as exc:
                    report['conflicts'].append({'proof': proof, 'error': str(exc)})
    report['applied'] = False
    return report


@transaction.atomic
def apply_program_plan(*, season, sport, conferences, actor):
    from competition.models import SiteAudit
    from fantasy_baseball.admin_site import is_meta_admin
    if actor is None or not is_meta_admin(actor):
        raise PermissionDenied('An active meta commissioner must apply program identity reconciliation.')
    list(RealTeam.objects.select_for_update().values_list('pk', flat=True))
    report = build_program_plan(season=season, sport=sport, conferences=conferences)
    if report['conflicts']:
        raise SourceError('Program identity conflicts remain; no catalog rows changed.')
    for change in report['changes']:
        keeper = RealTeam.objects.get(pk=change['keep_id'])
        removed = list(RealTeam.objects.filter(pk__in=change['remove_ids']).order_by('pk'))
        for row in removed:
            if row.conference_id or references(row):
                raise SourceError('Program references changed during reconciliation; no changes applied.')
        SiteAudit.objects.create(actor=actor, action='catalog_program_reconciled',
            reason='Consolidate exact registry-proven external aliases with zero references; preserve the unique referenced program PK.',
            before={'rows': change['rows'], 'references': change['references']},
            after={'kept_id': keeper.pk, 'removed_ids': change['remove_ids'], 'proof': change['proof']})
        keeper.aliases = list(dict.fromkeys([*keeper.aliases,
            *[label for row in removed for label in (row.name, row.abbreviation, *row.aliases)]]))
        keeper.save(update_fields=['aliases'])
        for row in removed:
            row.delete()
    report['applied'] = True
    return report
