"""Exact cumulative names resolve within one verified annual membership set."""
from urllib.parse import urlsplit

from league.catalog_sources import SOURCE_HOST_ALIASES
from league.models import ConferenceMembership
from league.sources import SourceError, normalize_name


def resolve_cumulative_team(name, *, conference, sport, season):
    key = normalize_name(name)
    memberships = ConferenceMembership.objects.filter(conference=conference, sport=sport, season=season,
                                                       team__sport=sport).select_related('team')
    matches = []
    for membership in memberships:
        team = membership.team
        host = (urlsplit(team.roster_url).hostname or '').lower().removeprefix('www.')
        names = [team.name, team.abbreviation, *team.aliases, *SOURCE_HOST_ALIASES.get(host, [])]
        if key in {normalize_name(value) for value in names}:
            matches.append(team)
    if len(matches) != 1:
        raise SourceError(f'No unique {season} {sport} cumulative program for {name!r} in {conference.slug}.')
    return matches[0]
