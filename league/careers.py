"""Verified career identities and historical annual summaries.

Published annual totals have no historical as-of date. Only completed business
years are visible; current-season screens always use dated imported game logs.
"""
import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q

from fantasy_baseball import clock
from .models import ConferenceMembership, Player, PlayerCareerLink, PlayerCareerSeason
from .player_statistics import player_totals, totals_from_raw
from .sources import SourceError, canonical_url, require_source_host, school_source_hosts


def _real_players():
    samples = ConferenceMembership.objects.filter(team_id=OuterRef('real_team_id'),
        season=OuterRef('season'), conference__is_sample=True)
    return Player.objects.exclude(real_team__conference__is_sample=True).exclude(Exists(samples))


def _related_ids(player_ids, *, limit=1000):
    real = _real_players().values('pk')
    found = set(_real_players().filter(pk__in=player_ids).values_list('pk', flat=True))
    frontier = set(found)
    while frontier:
        links = PlayerCareerLink.objects.filter(Q(player_id__in=frontier) | Q(other_player_id__in=frontier),
            player_id__in=real, other_player_id__in=real,
            player__real_team__sport=F('other_player__real_team__sport'))
        related = {pk for pair in links.values_list('player_id', 'other_player_id') for pk in pair}
        frontier = related - found
        found.update(frontier)
        if limit and len(found) > limit:
            raise ValidationError('Career identity group exceeds the review limit.')
    return found


def _empty(player):
    return {'season': player.season - 1, 'player': None, 'hitting': {}, 'pitching': {},
            'school': None, 'school_name': '', 'source_url': '', 'summary_only': False}


def _snapshot_row(snapshot):
    sport = snapshot.player.real_team.sport
    raw_hitting = {**snapshot.hitting, **{key: value for key, value in snapshot.fielding.items()
        if key in ('putouts', 'assists', 'errors')}}
    hitting = totals_from_raw(raw_hitting, 'hitting', sport=sport) if snapshot.hitting else {}
    pitching = totals_from_raw(snapshot.pitching, 'pitching', sport=sport) if snapshot.pitching else {}
    for kind, totals in (('hitting', hitting), ('pitching', pitching)):
        raw = snapshot.hitting if kind == 'hitting' else snapshot.pitching
        for metric, value in raw.get('published_rates', {}).items():
            maximum = {'average': 1, 'avg': 1, 'obp': 1, 'slugging': 4, 'slg': 4,
                       'ops': 5, 'era': 10000, 'whip': 10000}.get(metric)
            try:
                rate = Decimal(str(value))
            except (InvalidOperation, TypeError, ValueError):
                continue
            denominator = raw.get('ab') if kind == 'hitting' else raw.get('outs')
            if (maximum is not None and rate.is_finite() and 0 <= rate <= maximum and denominator
                    and metric in totals and totals[metric] is None):
                totals[metric] = rate
    return {'season': snapshot.season, 'player': None, 'hitting': hitting, 'pitching': pitching,
            'school': snapshot.player.real_team if snapshot.school_name.strip().casefold() == snapshot.player.real_team.name.strip().casefold() else None,
            'school_name': snapshot.school_name, 'source_url': snapshot.source_url,
            'summary_only': True, 'retrieved_at': snapshot.retrieved_at}


def _annual_rows(player, people, totals, snapshots):
    rows = {}
    for person in people:
        line = totals[person.pk]
        if not any(line[kind].get('games') for kind in ('hitting', 'pitching')):
            continue
        rows[person.season] = {'season': person.season, 'player': person,
            'hitting': line['hitting'], 'pitching': line['pitching'], 'school': person.real_team,
            'school_name': person.real_team.name, 'source_url': person.source_url, 'summary_only': False}
    snapshots_by_year = {}
    for snapshot in snapshots:
        snapshots_by_year.setdefault(snapshot.season, []).append(snapshot)
    for season, snapshots in snapshots_by_year.items():
        conflict = False
        known = {'hitting': {}, 'pitching': {}, 'fielding': {}}
        schools = {item.school_name.strip().casefold() for item in snapshots if item.school_name.strip()}
        for snapshot in snapshots:
            for kind in known:
                for key, value in getattr(snapshot, kind).items():
                    if value is None or key == 'published_rates':
                        continue
                    if key in known[kind] and known[kind][key] != value:
                        conflict = True
                    known[kind][key] = value
        snapshot = snapshots[-1]
        if conflict or len(schools) > 1:
            rows[season] = {'season': season, 'player': None, 'hitting': {}, 'pitching': {},
                'school': None, 'school_name': '', 'source_url': '', 'summary_only': True,
                'source_conflict': True, 'coverage_note': 'Official annual summaries disagree; source review is pending.'}
            continue
        row = _snapshot_row(snapshot)
        row['player'] = next((person for person in people if person.season == snapshot.season and
            person.real_team_id == snapshot.player.real_team_id and person.source_id == snapshot.source_player_id), None)
        rows[snapshot.season] = row
    return [rows[year] for year in sorted(rows, reverse=True)]


def career_statistics(player):
    """Return verified annual lines, newest first, without inventing season rosters."""
    ids = _related_ids([player.pk])
    people = list(Player.objects.filter(pk__in=ids, real_team__sport=player.real_team.sport,
        season__lte=clock.current_year()).select_related('real_team').order_by('-season', 'pk'))
    snapshots = PlayerCareerSeason.objects.filter(player_id__in=ids,
        player__real_team__sport=player.real_team.sport, season__lt=clock.current_year()).select_related(
            'player__real_team').order_by('retrieved_at', 'pk')
    return _annual_rows(player, people, player_totals(people), snapshots)


def previous_season_statistics(players):
    """Map current IDs to source-proven previous-year stats, including summary-only rows."""
    players = list(players)
    output = {player.pk: _empty(player) for player in players}
    # Traverse all requested careers together and aggregate dated historical
    # games in batches. Read count depends on years/depth, not player count.
    real = set(_real_players().filter(pk__in=output).values_list('pk', flat=True))
    eligible = {player.pk: player for player in players if player.pk in real and player.season - 1 < clock.current_year()}
    if not eligible:
        return output
    ids = _related_ids(eligible, limit=None)
    graph = {pk: set() for pk in ids}
    for first, second in PlayerCareerLink.objects.filter(player_id__in=ids, other_player_id__in=ids,
            player__real_team__sport=F('other_player__real_team__sport')).values_list('player_id', 'other_player_id'):
        graph[first].add(second)
        graph[second].add(first)
    years = {person.season - 1 for person in eligible.values()}
    people = list(Player.objects.filter(pk__in=ids, season__in=years).select_related('real_team'))
    totals = player_totals(people)
    snapshots = list(PlayerCareerSeason.objects.filter(player_id__in=ids, season__in=years,
        season__lt=clock.current_year()).select_related('player__real_team').order_by('retrieved_at', 'pk'))
    people_by_id = {person.pk: person for person in people}
    snapshots_by_anchor = {}
    for snapshot in snapshots:
        snapshots_by_anchor.setdefault(snapshot.player_id, []).append(snapshot)
    for player in eligible.values():
        component, frontier = set(), {player.pk}
        while frontier:
            component.update(frontier)
            frontier = {other for pk in frontier for other in graph.get(pk, ())} - component
            if len(component) > 1000:
                raise ValidationError('Career identity group exceeds the review limit.')
        annual = _annual_rows(player,
            [people_by_id[pk] for pk in component if pk in people_by_id and people_by_id[pk].real_team.sport == player.real_team.sport],
            totals, [row for pk in component for row in snapshots_by_anchor.get(pk, ()) if row.player.real_team.sport == player.real_team.sport])
        for row in annual:
            if row['season'] == player.season - 1:
                output[player.pk] = row
                break
    return output


@transaction.atomic
def link_career_players(player, other_player, *, source_url, source_sha256, evidence, actor=None):
    """Trusted CLI or meta commissioner assertion; names never establish identity."""
    if actor is not None and not (actor.is_active and actor.is_staff and actor.is_superuser):
        raise PermissionDenied('Only the meta commissioner may link source identities.')
    if player.pk == other_player.pk or player.real_team.sport != other_player.real_team.sport:
        raise ValidationError('Select two distinct source identities for the same sport.')
    source_url = canonical_url(source_url)
    hosts = school_source_hosts(player.source_url or player.real_team.roster_url) | school_source_hosts(
        other_player.source_url or other_player.real_team.roster_url) | {'ncaa.org', 'www.ncaa.org', 'stats.ncaa.org'}
    require_source_host(source_url, hosts)
    if not re.fullmatch(r'[0-9a-f]{64}', source_sha256 or '') or not isinstance(evidence, str) or not 12 <= len(evidence.strip()) <= 4000:
        raise ValidationError('Provide the captured official source checksum and an explicit identity explanation.')
    # Lock the actual player rows; do not trust a caller's stale season/sport.
    locked = list(Player.objects.select_for_update().filter(pk__in=[player.pk, other_player.pk])
        .select_related('real_team').order_by('pk'))
    if len(locked) != 2 or locked[0].real_team.sport != locked[1].real_team.sport:
        raise ValidationError('Source identities are unavailable or have different sports.')
    if _real_players().filter(pk__in=[item.pk for item in locked]).count() != 2:
        raise ValidationError('Sample athletes cannot be linked to the shared career catalog.')
    group = Player.objects.filter(pk__in=_related_ids([item.pk for item in locked])).values_list('season', flat=True)
    years = list(group)
    if len(years) != len(set(years)):
        raise ValidationError('The linked career would contain two identities for the same season.')
    link, created = PlayerCareerLink.objects.get_or_create(player=locked[0], other_player=locked[1],
        defaults={'source_url': source_url, 'source_sha256': source_sha256, 'evidence': evidence.strip()})
    if created:
        from competition.models import SiteAudit
        SiteAudit.objects.create(actor=actor, action='career_identity_link', reason=evidence.strip(),
            after={'link_id': link.pk, 'player_id': locked[0].pk, 'other_player_id': locked[1].pk,
                   'source_url': source_url, 'source_sha256': source_sha256})
    return link
