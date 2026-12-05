"""Require current calendar evidence before combining cross-publisher games."""
import re

from django.db.models import Q

from league.models import HittingGameLog, PitchingGameLog, RealGame, ScheduledGame
from league.sources import SourceError, canonical_url


def _signature(schedule, *, resolve_team, away, home):
    details = schedule.source_details
    if (schedule.status != 'FINAL' or not schedule.start_time_utc or schedule.home_score is None
            or schedule.away_score is None or not isinstance(details, dict)
            or details.get('identity_quarantine')
            or not re.fullmatch(r'v1:[0-9a-f]{64}', str(details.get('display_fixture_key', '')))):
        return None
    try:
        schedule_away = resolve_team(schedule.away_team_name, sport=schedule.sport)
        schedule_home = resolve_team(schedule.home_team_name, sport=schedule.sport)
    except SourceError:
        return None
    if {schedule_away.pk, schedule_home.pk} != {away.pk, home.pk}:
        return None
    scores = tuple(sorted(((schedule_away.pk, schedule.away_score), (schedule_home.pk, schedule.home_score))))
    return (details['display_fixture_key'], schedule.sport, schedule.date, schedule.game_number,
            schedule.start_time_utc, scores)


def require_mirror_identity(game, game_data, *, away, home, resolve_team):
    """A shared day/opponent pair alone cannot identify a neutral-site fixture."""
    event_id = game_data.get('source_event_id')
    incoming = ScheduledGame.objects.filter(source_event_id=event_id).first() if event_id else None
    expected_scores = tuple(sorted(((away.pk, game_data['away_score']), (home.pk, game_data['home_score']))))
    signature = _signature(incoming, resolve_team=resolve_team, away=away, home=home) if incoming else None
    if (signature is None or incoming.date != game_data['date'] or incoming.game_number != game_data['game_number']
            or incoming.sport != game_data['sport'] or signature[-1] != expected_scores):
        raise SourceError('Alternate box score has no current verified calendar fixture identity; game not combined.')
    previous = ScheduledGame.objects.filter(box_score_url=game.source_url)
    signatures = {_signature(item, resolve_team=resolve_team, away=away, home=home) for item in previous}
    if signatures != {signature}:
        raise SourceError('Alternate box score calendars disagree or lack a unique verified fixture identity; game not combined.')
    return signature[0]


def require_matching_overlap(game, prepared):
    """Alternate publishers may add omitted teams, but cannot revise their lines."""
    team_ids = {player.real_team_id for kind in ('hitting', 'pitching') for player, _ in prepared[kind]}
    for kind, model in (('hitting', HittingGameLog), ('pitching', PitchingGameLog)):
        fields = [field.name for field in model._meta.fields if field.name not in {'id', 'player', 'game', 'entered_at'}]
        defaults = {name: model._meta.get_field(name).get_default() for name in fields}
        for team_id in team_ids:
            actual = {row['player_id']: {name: row[name] for name in fields}
                      for row in model.objects.filter(game=game, player__real_team_id=team_id).values('player_id', *fields)}
            if not actual:
                continue
            expected = {player.pk: {**defaults, **stats} for player, stats in prepared[kind] if player.real_team_id == team_id}
            optional = {field.name for field in model._meta.fields if field.null}
            conflict = set(actual) != set(expected)
            for player_id, values in actual.items():
                incoming = expected.get(player_id, {})
                for name, value in values.items():
                    if name in optional and (value is None or incoming.get(name) is None):
                        continue
                    conflict = conflict or value != incoming.get(name)
            if conflict:
                raise SourceError(f'Alternate box score conflicts with existing {kind} lines; game not combined or overwritten.')


def reject_simultaneous_ordinals(game_data, *, away, home, resolve_team):
    """Quarantine contradictory DH numbering instead of guessing a duplicate.

    Distinct complete stat lines are not fixture identities. Two independently
    numbered records at the exact same verified start, schools, and final score
    require native school evidence before either can be treated as another game.
    """
    incoming = ScheduledGame.objects.filter(source_event_id=game_data.get('source_event_id')).first()
    signature = _signature(incoming, resolve_team=resolve_team, away=away, home=home) if incoming else None
    scores = tuple(sorted(((away.pk, game_data['away_score']), (home.pk, game_data['home_score']))))
    if (signature is None or incoming.date != game_data['date'] or incoming.game_number != game_data['game_number']
            or incoming.sport != game_data['sport'] or signature[-1] != scores):
        return
    prior_urls = RealGame.objects.filter(date=game_data['date']).filter(
        Q(away_team=away, home_team=home) | Q(away_team=home, home_team=away)
    ).exclude(game_number=game_data['game_number']).values_list('source_url', flat=True)
    for previous in ScheduledGame.objects.filter(box_score_url__in=prior_urls,
            start_time_utc=incoming.start_time_utc, sport=incoming.sport, date=incoming.date):
        prior = _signature(previous, resolve_team=resolve_team, away=away, home=home)
        if prior and prior[-1] == scores:
            raise SourceError('Different game numbers share the same verified start, schools and final score; '
                              'official school fixture evidence is required before importing another game.')
