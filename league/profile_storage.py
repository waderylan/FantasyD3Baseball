"""Validate and store published roster metadata without changing player identities."""
from decimal import Decimal, InvalidOperation
import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from league.models import Player, PlayerProfile
from league.sources import SourceError, canonical_url, require_source_host, school_source_hosts


PROFILE_FIELDS = ('height_inches', 'weight_lbs', 'hometown', 'high_school', 'roster_position', 'bio')
_RANGES = {'height_inches': (36, 100), 'weight_lbs': (40, 600)}
_LENGTHS = {'hometown': 200, 'high_school': 200, 'roster_position': 80, 'bio': 100_000}


def _source(url, digest, hosts, *, player=None, field=None, evidence=None):
    url = canonical_url(url)
    if len(url) > 500 or not isinstance(digest, str) or not re.fullmatch(r'[a-fA-F0-9]{64}', digest):
        raise SourceError('Profile evidence requires a bounded source URL and SHA-256 digest.')
    try:
        require_source_host(url, hosts)
    except SourceError:
        from league.profile_documents import reviewed_document_source
        if player is None or not reviewed_document_source(player, field=field,
                source_url=url, digest=digest.lower(), evidence=evidence or {}):
            raise
    return url, digest.lower()


def validate_player_profile(player, profile, *, season=None):
    """Return a normalized, evidenced nonempty update; never infer missing values."""
    if not isinstance(profile, dict):
        raise SourceError('Player profile must be an object.')
    season = player.season if season is None else season
    if season != player.season or profile.get('season', season) != season:
        raise SourceError('Player profile season does not match its player record.')
    if profile.get('sport', player.real_team.sport) != player.real_team.sport:
        raise SourceError('Player profile sport does not match its program.')
    # A PDF-only athlete may use a shared storage URL as their source identity.
    # That URL must never authorize every file served from the storage host.
    from league.roster_documents import DOCUMENTS
    document_hosts = set().union(*(school_source_hosts(item['url']) for item in DOCUMENTS.values()))
    hosts = school_source_hosts(player.real_team.roster_url) - document_hosts
    if not hosts:
        hosts = school_source_hosts(player.source_url) - document_hosts
    if not hosts:
        raise SourceError('Player profile requires a verified official school source.')
    evidence = profile.get('source_fields', {})
    if not isinstance(evidence, dict):
        raise SourceError('Profile field evidence must be an object.')
    result = {'source_fields': {}}
    for field in PROFILE_FIELDS:
        value = profile.get(field)
        if value is None or value == '':
            continue
        if field in _RANGES:
            try:
                if isinstance(value, bool):
                    raise InvalidOperation
                value = Decimal(str(value))
                low, high = _RANGES[field]
                if not value.is_finite() or not low <= value <= high or value != value.quantize(Decimal('.01')):
                    raise InvalidOperation
            except (InvalidOperation, ValueError, TypeError) as exc:
                raise SourceError(f'Invalid published {field}.') from exc
        elif not isinstance(value, str) or len(value) > _LENGTHS[field] or '\x00' in value:
            raise SourceError(f'Invalid published {field}.')
        else:
            value = ' '.join(value.split()) if field == 'high_school' else value.strip()
            if not value:
                continue
        source = evidence.get(field)
        if not isinstance(source, dict) or source.get('season') != season or isinstance(source.get('season'), bool):
            raise SourceError(f'{field} needs evidence for the requested player season.')
        url, digest = _source(source.get('source_url', ''), source.get('source_sha256', ''), hosts,
            player=player, field=field, evidence=source)
        raw = source.get('raw_value')
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 100_000:
            raise SourceError(f'{field} needs the published raw value.')
        if source.get('document_page') is not None and value != raw:
            raise SourceError('Reviewed-document metadata must match its published raw value.')
        result[field] = value
        result['source_fields'][field] = {**source, 'source_url': url, 'source_sha256': digest}
    if not result['source_fields']:
        return None
    top_url, top_sha = profile.get('source_url', ''), profile.get('source_sha256', '')
    try:
        result['source_url'], result['source_sha256'] = _source(top_url, top_sha, hosts)
    except SourceError:
        for field, source in result['source_fields'].items():
            try:
                result['source_url'], result['source_sha256'] = _source(top_url, top_sha, hosts,
                    player=player, field=field, evidence=source)
                break
            except SourceError:
                continue
        else:
            raise SourceError('Player profile source is not a reviewed official document.')
    retrieved_at = profile.get('retrieved_at')
    if isinstance(retrieved_at, str):
        try:
            retrieved_at = parse_datetime(retrieved_at)
        except (ValueError, TypeError) as exc:
            raise SourceError('Invalid profile retrieval timestamp.') from exc
        if retrieved_at is None:
            raise SourceError('Invalid profile retrieval timestamp.')
    if retrieved_at is not None and (not hasattr(retrieved_at, 'utcoffset') or timezone.is_naive(retrieved_at)):
        raise SourceError('Profile retrieval timestamp must include a timezone.')
    # Retrieval is evidence time, independent of the simulator business clock.
    result['retrieved_at'] = retrieved_at
    return result


def _clear_reviewed_hometown_delimiter(stored, incoming):
    """Repair only a proven empty combined-column value from identical source bytes."""
    if incoming.get('hometown') not in (None, ''):
        return
    old = stored.hometown
    stripped = old.strip()
    published_school = incoming.get('high_school')
    if not (stripped == '/' or (stripped.startswith('/') and published_school
                                and stripped[1:].strip() == published_school)):
        return
    evidence = stored.source_fields.get('hometown')
    if (not isinstance(evidence, dict) or evidence.get('raw_value') != old
            or type(evidence.get('season')) is not int or evidence['season'] != stored.player.season):
        return
    # The new parser must have read this same unchanged official page for a
    # validated fact. A blank or a later source response cannot erase history.
    if not any(evidence.get('source_url') == source['source_url']
               and evidence.get('source_sha256') == source['source_sha256']
               for source in incoming['source_fields'].values()):
        return
    stored.hometown = ''
    stored.source_fields = {field: source for field, source in stored.source_fields.items() if field != 'hometown'}


def _remove_empty_hometown_placeholder(player, profile):
    """Delete only a delimiter-only profile disproved by identical roster bytes."""
    if profile.get('source_fields', {}) != {}:
        return
    stored = PlayerProfile.objects.select_for_update().filter(player=player).first()
    if stored is None or stored.hometown.strip() != '/':
        return
    if any(getattr(stored, field) not in (None, '') for field in PROFILE_FIELDS if field != 'hometown'):
        return
    if not isinstance(stored.source_fields, dict) or set(stored.source_fields) != {'hometown'}:
        return
    evidence = stored.source_fields['hometown']
    if (not isinstance(evidence, dict) or evidence.get('raw_value') != stored.hometown
            or type(evidence.get('season')) is not int or evidence['season'] != player.season):
        return
    # Empty snapshots have no per-field proof. Their top-level source must
    # still be a verified school response, with the same URL and exact bytes.
    try:
        hosts = school_source_hosts(player.real_team.roster_url)
        if not hosts:
            return
        url, digest = _source(profile.get('source_url', ''), profile.get('source_sha256', ''), hosts)
    except SourceError:
        return
    if evidence.get('source_url') == url and evidence.get('source_sha256') == digest:
        stored.delete()


@transaction.atomic
def store_player_profile(player, profile, *, season=None):
    """Upsert validated metadata and preserve previously sourced absent fields."""
    player = Player.objects.select_related('real_team').select_for_update().get(pk=player.pk)
    values = validate_player_profile(player, profile, season=season)
    if values is None:
        _remove_empty_hometown_placeholder(player, profile)
        return None
    stored = PlayerProfile.objects.filter(player=player).first() or PlayerProfile(player=player)
    _clear_reviewed_hometown_delimiter(stored, values)
    if (values['retrieved_at'] is None and stored.source_url == values['source_url']
            and stored.source_sha256 == values['source_sha256']):
        values.pop('retrieved_at')
    values['source_fields'] = {**stored.source_fields, **values['source_fields']}
    for field, value in values.items():
        setattr(stored, field, value)
    try:
        stored.full_clean()
    except ValidationError as exc:
        raise SourceError(f'Invalid player profile: {exc}') from exc
    stored.save()
    return stored
