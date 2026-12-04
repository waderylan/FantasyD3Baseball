"""Read-only review of identical stored game statistics, including doubleheaders."""
from collections import defaultdict
import hashlib
import json

from django.core.exceptions import ValidationError
from django.db.models import Q

from .api_views import HITTING_FIELDS, PITCHING_FIELDS, DECISION_FIELDS
from .models import Conference, ConferenceMembership, RealGame, HittingGameLog, PitchingGameLog


def audit_stat_signatures(*, season, sport, conferences=None):
    """Equal statistics request review; they never establish a duplicate fixture."""
    if type(season) is not int or not 1900 <= season <= 2200 or sport not in {'baseball', 'softball', 'all'}:
        raise ValidationError('Choose a season from 1900 to 2200 and baseball, softball, or all.')
    sports = ['baseball', 'softball'] if sport == 'all' else [sport]
    requested = set(conferences or [])
    if requested == {'all'}:
        requested.clear()
    known = set(Conference.objects.filter(is_sample=False).values_list('slug', flat=True))
    if requested - known:
        raise ValidationError(f'Unknown or sample conferences: {sorted(requested - known)}.')
    memberships = ConferenceMembership.objects.filter(season=season, sport__in=sports, conference__is_sample=False)
    if requested:
        memberships = memberships.filter(conference__slug__in=requested)
    member_ids = set(memberships.values_list('team_id', flat=True))
    sample_ids = set(ConferenceMembership.objects.filter(season=season, conference__is_sample=True).values_list('team_id', flat=True))
    games = RealGame.objects.filter(date__year=season, home_team__sport__in=sports, away_team__sport__in=sports)
    games = games.exclude(home_team__conference__is_sample=True).exclude(away_team__conference__is_sample=True)
    games = games.exclude(home_team_id__in=sample_ids).exclude(away_team_id__in=sample_ids)
    if requested:
        games = games.filter(Q(home_team_id__in=member_ids) | Q(away_team_id__in=member_ids))
    games = list(games.select_related('home_team', 'away_team').order_by('date', 'pk'))
    games = [game for game in games if game.home_team.sport == game.away_team.sport]
    game_ids = [game.pk for game in games]
    payloads = {pk: {'hitting': [], 'pitching': []} for pk in game_ids}
    identities = {}
    for kind, model, fields in [('hitting', HittingGameLog, HITTING_FIELDS),
                                ('pitching', PitchingGameLog, PITCHING_FIELDS + DECISION_FIELDS)]:
        for row in model.objects.filter(game_id__in=game_ids).order_by('game_id', 'player_id').values(
                'game_id', 'player_id', 'player__real_team_id', 'player__season', 'player__source_id', *fields).iterator():
            identities[row['player_id']] = {'player_id': row['player_id'], 'team_id': row['player__real_team_id'],
                'season': row['player__season'], 'source_id': row['player__source_id']}
            payloads[row['game_id']][kind].append({'player_id': row['player_id'], **{field: row[field] for field in fields}})
    groups = defaultdict(list)
    signatures = {}
    for game in games:
        payload = payloads[game.pk]
        if not payload['hitting'] and not payload['pitching']:
            continue
        signature = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        signatures[game.pk] = signature
        key = (game.date, game.home_team.sport, tuple(sorted([game.home_team_id, game.away_team_id])), signature)
        groups[key].append(game)
    items = []
    for (date, game_sport, team_ids, signature), matching in groups.items():
        if len(matching) < 2:
            continue
        payload = payloads[matching[0].pk]
        player_ids = sorted({row['player_id'] for rows in payload.values() for row in rows})
        logged_teams = {identities[pk]['team_id'] for pk in player_ids}
        teams = {team.pk: team for team in [matching[0].home_team, matching[0].away_team]}
        items.append({'code': 'identical_stored_statistics', 'date': date.isoformat(), 'sport': game_sport,
            'stat_signature_sha256': signature,
            'teams': [{'id': pk, 'name': teams[pk].name, 'abbreviation': teams[pk].abbreviation} for pk in team_ids],
            'games': [{'id': game.pk, 'game_number': game.game_number, 'source_url': game.source_url,
                       'home_team_id': game.home_team_id, 'away_team_id': game.away_team_id, 'winner_id': game.winner_id} for game in matching],
            'log_counts': {kind: len(rows) for kind, rows in payload.items()},
            'participants_without_stored_logs': sorted(set(team_ids) - logged_teams),
            'player_identities': [identities[pk] for pk in player_ids], 'statistics': payload,
            'review_only': True,
            'instruction': 'Compare official schedules, distinct game sources and published cumulative totals. Identical statistics alone do not authorize combining or deleting games.'})
    return {'schema': 1, 'season': season, 'sport': sport, 'conferences': sorted(requested),
            'games_scoped': len(games), 'games_with_stored_statistics': len(signatures),
            'review_count': len(items), 'review_only': True, 'review_items': items,
            'signature_fields': {'hitting': ['player_id', *HITTING_FIELDS], 'pitching': ['player_id', *PITCHING_FIELDS, *DECISION_FIELDS]},
            'excluded_metadata': ['row IDs', 'game IDs', 'game numbers', 'source URLs', 'entered_at timestamps'],
            'automatic_actions': 0}
