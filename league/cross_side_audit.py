"""Review opposing stored statistics without choosing between official versions."""
from collections import defaultdict
from functools import lru_cache

from django.core.exceptions import ValidationError
from django.db.models import Q

from league.game_identity import _signature
from league.ingestion import resolve_team
from league.models import Conference, ConferenceMembership, HittingGameLog, PitchingGameLog, RealGame, ScheduledGame
from league.sources import SourceError, canonical_url


FIELDS = ('runs', 'hits', 'bb', 'so', 'hr')
SOURCE_LIMITATION = (
    'RealGame.source_url can retain the first publisher. ScheduledGame links establish calendar fixture '
    'associations, not which publisher supplied each stored player row. Missing or ambiguous evidence '
    'does not authorize selecting a publisher or correcting statistics.'
)


def _game_details(game):
    return {'game_id': game.pk, 'date': game.date.isoformat(), 'sport': game.home_team.sport,
            'game_number': game.game_number, 'home_team_id': game.home_team_id,
            'away_team_id': game.away_team_id, 'home_team': game.home_team.name,
            'away_team': game.away_team.name, 'primary_source_url': game.source_url}


def _calendar_evidence(game, schedules, resolver):
    """Link alternate URLs only through the same verified calendar signature."""
    def signature(row):
        if row.date != game.date or row.sport != game.home_team.sport or row.game_number != game.game_number:
            return None
        return _signature(row, resolve_team=resolver, away=game.away_team, home=game.home_team)

    try:
        primary = canonical_url(game.source_url) if game.source_url else None
    except (SourceError, ValueError, TypeError):
        primary = None
    anchors = []
    for row in schedules:
        try:
            if primary and canonical_url(row.box_score_url) == primary:
                anchors.append(row)
        except (SourceError, ValueError, TypeError):
            continue
    signatures = {signature(row) for row in anchors}
    verified = len(signatures) == 1 and None not in signatures
    selected = [row for row in schedules if signature(row) in signatures] if verified else anchors
    return {'linkage': 'verified_calendar_signature' if verified else
                      'ambiguous_primary_calendar_evidence' if anchors else 'primary_url_only',
            'limitation': SOURCE_LIMITATION,
            'calendar_sources': [{'source_event_id': row.source_event_id, 'box_score_url': row.box_score_url,
                'calendar_url': row.source_url, 'date': row.date.isoformat(), 'sport': row.sport,
                'game_number': row.game_number, 'away_team': row.away_team_name, 'home_team': row.home_team_name,
                'away_score': row.away_score, 'home_score': row.home_score,
                'start_time_utc': row.start_time_utc.isoformat() if row.start_time_utc else None,
                'display_fixture_key': row.source_details.get('display_fixture_key')
                    if isinstance(row.source_details, dict) else None}
                for row in selected]}


def audit_cross_side_stats(*, season, sport, conferences=None, limit=None):
    """A review finding is nonfatal and never establishes a corrected value."""
    if type(season) is not int or not 1900 <= season <= 2200 or sport not in {'baseball', 'softball', 'all'}:
        raise ValidationError('Choose a season from 1900 to 2200 and baseball, softball, or all.')
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValidationError('Limit must be a positive integer.')
    sports = {'baseball', 'softball'} if sport == 'all' else {sport}
    requested = set(conferences or [])
    if requested == {'all'}:
        requested.clear()
    known = set(Conference.objects.filter(is_sample=False).values_list('slug', flat=True))
    if requested - known:
        raise ValidationError(f'Unknown or sample conferences: {sorted(requested - known)}.')
    memberships = ConferenceMembership.objects.filter(season=season, sport__in=sports,
        team__sport__in=sports, conference__is_sample=False)
    if requested:
        memberships = memberships.filter(conference__slug__in=requested)
    # A mismatched membership sport cannot establish the selected program pool.
    member_ids = {row['team_id'] for row in memberships.values('team_id', 'sport', 'team__sport')
                  if row['sport'] == row['team__sport']}
    sample_ids = set(ConferenceMembership.objects.filter(conference__is_sample=True).values_list('team_id', flat=True))
    candidates = list(RealGame.objects.filter(date__year=season).filter(
        Q(home_team_id__in=member_ids) | Q(away_team_id__in=member_ids)).select_related(
            'home_team__conference', 'away_team__conference').order_by('date', 'pk'))
    games = [game for game in candidates if not (
        {game.home_team_id, game.away_team_id} & sample_ids or
        any(team.conference and team.conference.is_sample for team in (game.home_team, game.away_team)))]
    excluded_samples = len(candidates) - len(games)
    available = len(games)
    if limit is not None:
        games = games[:limit]
    by_id = {game.pk: game for game in games}
    totals = defaultdict(lambda: {'rows': 0, **dict.fromkeys(FIELDS, 0)})
    invalid = defaultdict(list)
    for kind, model in [('hitting', HittingGameLog), ('pitching', PitchingGameLog)]:
        for row in model.objects.filter(game_id__in=by_id).values(
                'id', 'game_id', 'player__real_team_id', 'player__season', 'player__real_team__sport', *FIELDS).iterator():
            game = by_id[row['game_id']]
            if (row['player__season'] != season or row['player__real_team_id'] not in
                    {game.home_team_id, game.away_team_id} or
                    row['player__real_team__sport'] != game.home_team.sport):
                invalid[game.pk].append({'kind': kind, 'log_id': row['id'], 'code': 'log_identity_scope'})
                continue
            value = totals[(game.pk, row['player__real_team_id'], kind)]
            value['rows'] += 1
            for field in FIELDS:
                value[field] += row[field]
    report = {'schema': 1, 'season': season, 'sport': sport, 'conferences': sorted(requested),
        'limit': limit, 'available_games': available, 'games_scoped': len(games),
        'sample_games_excluded': excluded_samples, 'truncated': len(games) < available,
        'checked_fields': list(FIELDS), 'checked_opposing_pairs': 0, 'field_comparisons': 0,
        'conflicting_opposing_pairs': 0, 'field_difference_count': 0, 'review_count': 0,
        'review_only': True, 'automatic_actions': 0, 'review_items': [], 'missing_sides': [],
        'skipped_games': [], 'source_linkage_limitation': SOURCE_LIMITATION,
        'completeness_limit': 'Complete stored sides means both hitting and pitching rows exist for each '
            'participant with the requested season and sport. It does not prove every official player appearance was imported.'}
    findings = []
    for game in games:
        if game.home_team.sport != game.away_team.sport or game.home_team_id == game.away_team_id:
            report['skipped_games'].append({**_game_details(game), 'code': 'participant_sport_or_identity'})
            continue
        if invalid[game.pk]:
            report['skipped_games'].append({**_game_details(game), 'code': 'invalid_log_identity', 'logs': invalid[game.pk]})
            continue
        missing = [{'team_id': team.pk, 'team': team.name, 'missing_kinds': kinds}
            for team in (game.home_team, game.away_team)
            if (kinds := [kind for kind in ('hitting', 'pitching') if not totals[(game.pk, team.pk, kind)]['rows']])]
        if missing:
            report['missing_sides'].append({**_game_details(game), 'program_sides': missing})
            continue
        pairs = []
        for offense, defense in ((game.home_team, game.away_team), (game.away_team, game.home_team)):
            hitting, pitching = totals[(game.pk, offense.pk, 'hitting')], totals[(game.pk, defense.pk, 'pitching')]
            report['checked_opposing_pairs'] += 1
            differences = [{'field': field, 'hitting': hitting[field], 'opposing_pitching': pitching[field],
                            'delta': hitting[field] - pitching[field]}
                           for field in FIELDS if hitting[field] != pitching[field]]
            if differences:
                pairs.append({'offense_team_id': offense.pk, 'offense_team': offense.name,
                    'defense_team_id': defense.pk, 'defense_team': defense.name, 'differences': differences})
                report['conflicting_opposing_pairs'] += 1
                report['field_difference_count'] += len(differences)
        if pairs:
            findings.append(game)
            report['review_items'].append({**_game_details(game), 'code': 'opposing_statistics_disagree',
                'opposing_pairs': pairs, 'review_only': True,
                'instruction': 'Review complete official publisher versions. Do not select a correction from totals alone.'})
    schedules = list(ScheduledGame.objects.filter(date__in={game.date for game in findings}, sport__in=sports,
        status='FINAL').order_by('source_event_id')) if findings else []
    resolver = lru_cache(maxsize=None)(resolve_team)
    for game, item in zip(findings, report['review_items']):
        item['source_evidence'] = _calendar_evidence(game, schedules, resolver)
    report['review_count'] = len(report['review_items'])
    report['missing_side_games'] = len(report['missing_sides'])
    report['missing_program_sides'] = sum(len(item['program_sides']) for item in report['missing_sides'])
    report['skipped_game_count'] = len(report['skipped_games'])
    report['complete_side_games_checked'] = report['checked_opposing_pairs'] // 2
    report['field_comparisons'] = report['checked_opposing_pairs'] * len(FIELDS)
    report['status'] = 'review' if report['review_count'] else 'no_conflicts_observed'
    return report
