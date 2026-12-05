"""Atomic, audited persistence for independently validated career source reports."""
import re

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from fantasy_baseball import clock
from .career_sources import FIELDING, _integer, _validate
from .careers import _real_players, link_career_players
from .models import Player, PlayerCareerSeason
from .sources import SourceError, canonical_url, require_source_host, school_source_hosts


def validate_player_career_report(player, report):
    """Validate source evidence and every annual row without writing data."""
    if not isinstance(report, dict) or report.get('player_id') != player.pk or not isinstance(report.get('seasons'), list):
        raise SourceError('Career report does not identify this roster athlete.')
    hosts = school_source_hosts(player.real_team.roster_url)
    validated, years = [], set()
    for raw in report['seasons']:
        if not isinstance(raw, dict):
            raise SourceError('Career season must be an object.')
        year = raw.get('season')
        if type(year) is not int or not 1900 <= year < min(player.season, clock.current_year()) or year in years:
            raise SourceError('Career import requires unique, completed years before the roster season.')
        years.add(year)
        if raw.get('publisher') not in ('sidearm', 'presto'):
            raise SourceError('Unsupported career source publisher.')
        values = {key: raw.get(key) for key in ('source_player_id', 'publisher', 'school_name', 'source_url',
            'bio_source_url', 'source_sha256', 'bio_sha256', 'raw_data', 'identity_evidence', 'hitting', 'pitching', 'fielding')}
        for key in ('source_url', 'bio_source_url'):
            if not isinstance(values[key], str) or not values[key]:
                raise SourceError('Career evidence requires official source URLs.')
            values[key] = canonical_url(values[key])
            require_source_host(values[key], hosts)
        if values['bio_source_url'] != canonical_url(player.source_url):
            raise SourceError('Career evidence uses a different current athlete biography.')
        for key in ('source_sha256', 'bio_sha256'):
            if not isinstance(values[key], str) or not re.fullmatch(r'[0-9a-f]{64}', values[key]):
                raise SourceError('Career evidence needs captured response checksums.')
        if not isinstance(values['school_name'], str) or len(values['school_name']) > 150:
            raise SourceError('Career school label is invalid.')
        if not isinstance(values['source_player_id'], str) or len(values['source_player_id']) > 150:
            raise SourceError('Career season source identity is invalid.')
        for key in ('hitting', 'pitching', 'fielding', 'raw_data', 'identity_evidence'):
            if not isinstance(values[key], dict):
                raise SourceError('Career statistics and their evidence must be objects.')
        evidence = values['identity_evidence']
        if not evidence.get('season_params') and not evidence.get('career_row_url'):
            raise SourceError('Career season has no explicit biography identity evidence.')
        if evidence.get('season_params'):
            params = evidence['season_params']
            if not isinstance(params, dict) or params.get('year') != year or params.get('path') != player.real_team.sport or str(params.get('rp_id')) != values['source_player_id']:
                raise SourceError('Career historical roster controls disagree with the imported year or sport.')
        elif evidence.get('career_row_url'):
            from urllib.parse import urlsplit
            href = canonical_url(evidence['career_row_url'])
            require_source_host(href, hosts)
            if f'/{year-1}-{str(year)[-2:]}/' not in urlsplit(href).path or urlsplit(href).path.rstrip('/').split('/')[-1] != values['source_player_id']:
                raise SourceError('Career row source link disagrees with its explicit academic year.')
        for kind in ('hitting', 'pitching'):
            if values[kind]:
                _validate(values[kind], kind, player.real_team.sport)
        if set(values['fielding']) - set(FIELDING):
            raise SourceError('Career fielding summary has unsupported fields.')
        for key, value in values['fielding'].items():
            _integer(value, key)
        stamp = parse_datetime(raw.get('retrieved_at', ''))
        if stamp is None or timezone.is_naive(stamp):
            raise SourceError('Career retrieval evidence requires an aware wall-clock timestamp.')
        values['retrieved_at'] = stamp
        validated.append((year, values))
    return validated


@transaction.atomic
def store_player_career(player, report, *, actor=None):
    if actor is not None and not (actor.is_active and actor.is_staff and actor.is_superuser):
        raise PermissionDenied('Only the meta commissioner may import career source facts.')
    player = _real_players().select_for_update().select_related('real_team').get(pk=player.pk)
    validated = validate_player_career_report(player, report)
    years = {year for year, values in validated}
    # The entire athlete report has passed validation before any write.
    before = list(PlayerCareerSeason.objects.filter(player=player, season__in=years).values('id', 'season', 'source_sha256'))
    changed = 0
    for year, values in validated:
        existing = PlayerCareerSeason.objects.filter(player=player, season=year).first()
        if existing and all(getattr(existing, key) == value for key, value in values.items() if key != 'retrieved_at'):
            continue
        PlayerCareerSeason.objects.update_or_create(player=player, season=year, defaults=values)
        changed += 1
        # Exact source IDs published together on this school biography can
        # associate existing annual records. Never create missing roster rows.
        if values['publisher'] == 'sidearm':
            matches = list(_real_players().filter(real_team=player.real_team, season=year,
                source_id=values['source_player_id']).select_related('real_team'))
            if len(matches) > 1:
                raise SourceError('Historical source ID has multiple annual roster identities.')
            if matches:
                link_career_players(player, matches[0], source_url=values['bio_source_url'],
                    source_sha256=values['bio_sha256'], evidence=f'Official biography historical controls explicitly map roster ID {player.source_id} to {year} roster ID {values["source_player_id"]}.', actor=actor)
    if changed:
        from competition.models import SiteAudit
        SiteAudit.objects.create(actor=actor, action='career_seasons_sync', reason='Imported verified official biography career statistics.',
            before={'player_id': player.pk, 'seasons': before}, after={'player_id': player.pk,
                'seasons': [{'season': year, 'source_url': values['source_url'], 'source_sha256': values['source_sha256']} for year, values in validated]})
    return {'seasons_written': changed, 'seasons_validated': len(validated)}
