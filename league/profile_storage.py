"""Validate and store published roster metadata without changing player identities."""
from decimal import Decimal, InvalidOperation
import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from league.models import Player, PlayerProfile
from league.sources import SourceError, canonical_url, require_source_host, school_source_hosts


PROFILE_FIELDS = ('height_inches', 'weight_lbs', 'hometown', 'roster_position', 'bio')
_RANGES = {'height_inches': (36, 100), 'weight_lbs': (40, 600)}
_LENGTHS = {'hometown': 200, 'roster_position': 80, 'bio': 100_000}


def _source(url, digest, hosts):
    url = canonical_url(url)
    require_source_host(url, hosts)
    if len(url) > 500 or not isinstance(digest, str) or not re.fullmatch(r'[a-fA-F0-9]{64}', digest):
        raise SourceError('Profile evidence requires a bounded source URL and SHA-256 digest.')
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
    hosts = school_source_hosts(player.source_url) | school_source_hosts(player.real_team.roster_url)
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
            value = value.strip()
            if not value:
                continue
        source = evidence.get(field)
        if not isinstance(source, dict) or source.get('season') != season or isinstance(source.get('season'), bool):
            raise SourceError(f'{field} needs evidence for the requested player season.')
        url, digest = _source(source.get('source_url', ''), source.get('source_sha256', ''), hosts)
        raw = source.get('raw_value')
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 100_000:
            raise SourceError(f'{field} needs the published raw value.')
        result[field] = value
        result['source_fields'][field] = {**source, 'source_url': url, 'source_sha256': digest}
    if not result['source_fields']:
        return None
    result['source_url'], result['source_sha256'] = _source(
        profile.get('source_url', ''), profile.get('source_sha256', ''), hosts)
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
    result['retrieved_at'] = retrieved_at or timezone.now()
    return result


@transaction.atomic
def store_player_profile(player, profile, *, season=None):
    """Upsert validated metadata and preserve previously sourced absent fields."""
    player = Player.objects.select_related('real_team').select_for_update().get(pk=player.pk)
    values = validate_player_profile(player, profile, season=season)
    if values is None:
        return None
    stored = PlayerProfile.objects.filter(player=player).first() or PlayerProfile(player=player)
    values['source_fields'] = {**stored.source_fields, **values['source_fields']}
    for field, value in values.items():
        setattr(stored, field, value)
    try:
        stored.full_clean()
    except ValidationError as exc:
        raise SourceError(f'Invalid player profile: {exc}') from exc
    stored.save()
    return stored
