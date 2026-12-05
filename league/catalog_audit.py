"""Read-only catalog consistency checks. No source discovery or roster inference."""
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db.models import Q

from .api_views import DECISION_FIELDS, HITTING_FIELDS, PITCHING_FIELDS, validate_log_statistics
from .models import Conference, ConferenceMembership, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam
from .sources import canonical_url
from .extra_statistics import HITTING_EXTRA_FIELDS, PITCHING_EXTRA_FIELDS


def audit_catalog(*, season, sport, conferences=None):
    if type(season) is not int or not 1900 <= season <= 2200 or sport not in {'baseball', 'softball', 'all'}:
        raise ValidationError('Choose an explicit season from 1900 to 2200 and baseball, softball, or all.')
    sports = {'baseball', 'softball'} if sport == 'all' else {sport}
    conference_rows = {row['id']: row for row in Conference.objects.values('id', 'slug', 'is_sample')}
    requested = set(conferences or [])
    if requested == {'all'}:
        requested = set()
    known = {row['slug'] for row in conference_rows.values() if not row['is_sample']}
    if requested - known:
        raise ValidationError(f'Unknown or sample conferences: {sorted(requested - known)}.')
    report = {'schema': 1, 'season': season, 'sport': sport, 'conferences': sorted(requested),
              'counts': {'memberships': 0, 'players': 0, 'games': 0, 'hitting_logs': 0, 'pitching_logs': 0}, 'errors': []}

    def error(code, model, ids, message):
        report['errors'].append({'code': code, 'model': model, 'ids': ids, 'message': message})

    teams = {row['id']: row for row in RealTeam.objects.values('id', 'sport', 'conference_id')}
    sample_ids = {pk for pk, team in teams.items() if conference_rows.get(team['conference_id'], {}).get('is_sample')}
    memberships = list(ConferenceMembership.objects.filter(season=season).values('id', 'team_id', 'conference_id', 'season', 'sport'))
    member_ids = set()
    for row in memberships:
        conference, team = conference_rows.get(row['conference_id']), teams.get(row['team_id'])
        if conference and conference['is_sample']:
            continue
        if requested and (not conference or conference['slug'] not in requested):
            continue
        if row['sport'] not in sports and (not team or team['sport'] not in sports):
            continue
        report['counts']['memberships'] += 1
        member_ids.add(row['team_id'])
        if team is None or conference is None:
            error('orphan_membership', 'ConferenceMembership', [row['id']], 'Membership references a missing team or conference.')
        elif row['sport'] != team['sport']:
            error('membership_sport', 'ConferenceMembership', [row['id']], 'Membership sport differs from its real team.')
    if requested and not report['counts']['memberships']:
        error('missing_scope_memberships', 'ConferenceMembership', [], 'No memberships exist for the requested conference, season, and sport scope.')

    def selected_team(team_id):
        team = teams.get(team_id)
        return bool(team and team['sport'] in sports and team_id not in sample_ids and (not requested or team_id in member_ids))

    # Bulk metadata reads keep query count constant as logs grow. Historical
    # players are retained so wrong-year lines can be diagnosed without queries.
    players = {row['id']: row for row in Player.objects.values('id', 'season', 'real_team_id')}
    player_ids = {pk for pk, row in players.items() if row['season'] == season and selected_team(row['real_team_id'])}
    report['counts']['players'] = len(player_ids)
    log_scope = Q(game__date__year=season) | Q(player__season=season)
    game_scope = Q(date__year=season)
    for model in (HittingGameLog, PitchingGameLog):
        game_scope |= Q(pk__in=model.objects.filter(player__season=season, player__real_team__sport__in=sports).values('game_id'))
    games = {row['id']: row for row in RealGame.objects.filter(game_scope).values(
        'id', 'date', 'home_team_id', 'away_team_id', 'winner_id', 'game_number', 'source_url')}
    game_ids = {pk for pk, row in games.items() if row['date'].year == season and
                (selected_team(row['home_team_id']) or selected_team(row['away_team_id'])) and
                not {row['home_team_id'], row['away_team_id']} & sample_ids}
    winning = defaultdict(list)
    for kind, model, fields in [('hitting', HittingGameLog, HITTING_FIELDS + HITTING_EXTRA_FIELDS),
                                ('pitching', PitchingGameLog, PITCHING_FIELDS + DECISION_FIELDS + PITCHING_EXTRA_FIELDS)]:
        for row in model.objects.filter(log_scope).order_by('pk').values('id', 'player_id', 'game_id', *fields).iterator():
            player, game = players.get(row['player_id']), games.get(row['game_id'])
            if row['game_id'] not in game_ids and row['player_id'] not in player_ids:
                continue
            if game and {game['home_team_id'], game['away_team_id']} & sample_ids:
                continue
            report['counts'][kind + '_logs'] += 1
            if game:
                game_ids.add(game['id'])
            if player is None or game is None:
                error('orphan_log', model.__name__, [row['id']], 'Log references a missing player or game.')
                continue
            label = f'{kind} log {row["id"]}'
            try:
                validate_log_statistics(row, pitching=kind == 'pitching', label=label)
            except ValidationError as exc:
                error('invalid_statistics', model.__name__, [row['id']], ' '.join(exc.messages))
            if player['season'] != game['date'].year:
                error('log_season', model.__name__, [row['id']], 'Player season differs from game year.')
            if player['real_team_id'] not in {game['home_team_id'], game['away_team_id']}:
                error('log_participant', model.__name__, [row['id']], 'Player real team is not a game participant.')
            participant_sports = {teams[pk]['sport'] for pk in (game['home_team_id'], game['away_team_id']) if pk in teams}
            if teams.get(player['real_team_id'], {}).get('sport') not in participant_sports or len(participant_sports) != 1:
                error('log_sport', model.__name__, [row['id']], 'Player and game participants do not share one sport.')
            if kind == 'pitching' and row['win']:
                winning[game['id']].append((row['id'], player['real_team_id']))

    urls, fixtures = defaultdict(list), defaultdict(list)
    for game_id in sorted(game_ids):
        row = games[game_id]
        participants = {row['home_team_id'], row['away_team_id']}
        participant_sports = {teams[pk]['sport'] for pk in participants if pk in teams}
        if len(participants) != 2 or any(pk not in teams for pk in participants):
            error('game_participants', 'RealGame', [game_id], 'Game needs two distinct existing participants.')
        if len(participant_sports) != 1:
            error('game_sport', 'RealGame', [game_id], 'Game participants have different sports.')
        if row['winner_id'] is not None and row['winner_id'] not in participants:
            error('game_winner', 'RealGame', [game_id], 'Winner is not a game participant.')
        if not 1 <= row['game_number'] <= 20:
            error('game_number', 'RealGame', [game_id], 'Game number must be from 1 to 20, matching ingestion.')
        if len(winning[game_id]) > 1 or (row['winner_id'] and any(team_id != row['winner_id'] for _, team_id in winning[game_id])):
            error('winning_pitcher', 'RealGame', [game_id], 'Winning pitcher records conflict with each other or the game winner.')
        fixtures[(row['date'], tuple(sorted(participants)), row['game_number'])].append(game_id)
        if row['source_url']:
            try:
                RealGame._meta.get_field('source_url').clean(row['source_url'], None)
                urls[canonical_url(row['source_url'])].append(game_id)
            except ValidationError as exc:
                error('game_source_url', 'RealGame', [game_id], ' '.join(exc.messages))
            except (ValueError, TypeError) as exc:
                error('game_source_url', 'RealGame', [game_id], str(exc))
    for code, groups, message in [('duplicate_source_url', urls, 'Games share one canonical source URL.'),
                                   ('duplicate_fixture', fixtures, 'Games share date, participants, and game number.')]:
        for ids in groups.values():
            if len(ids) > 1:
                error(code, 'RealGame', ids, message)
    report['counts']['games'] = len(game_ids)
    report['error_count'] = len(report['errors'])
    report['status'] = 'failed' if report['errors'] else 'passed'
    return report
