"""Read-only expectations derived from raw source lines and frozen ownership."""
import hashlib
import json
from collections import defaultdict
from decimal import Decimal

from fantasy_baseball import clock
from competition.models import (CoachLineup, CoachRosterEntry, League, Lineup,
    RosterEntry, SLOT_ELIGIBLE, SLOT_LIMITS, StatOverride)
from league.models import HittingGameLog, PitchingGameLog, RealGame


def _raw_points(log, weights, pitching=False):
    """Independent category expansion; no application scoring helper is used."""
    if pitching:
        values = {'ip_out': log.outs, 'so_pitching': log.so, 'er': log.er,
            'hit_against': log.hits, 'bb_pitching': log.bb, 'win': int(log.win),
            'loss': int(log.loss), 'save_pts': int(log.save_game)}
    else:
        values = {'single': log.hits - log.doubles - log.triples - log.hr,
            'double': log.doubles, 'triple': log.triples, 'hr': log.hr,
            'rbi': log.rbi, 'run': log.runs, 'bb': log.bb, 'sb': log.sb,
            'cs': log.cs, 'hbp': log.hbp, 'so_hitting': log.so}
    return sum((Decimal(value) * Decimal(str(weights[key])) for key, value in values.items()), Decimal(0))


def _league_records(league, date):
    """Rebuild regular-season records from raw logs and immutable lineup IDs."""
    records = {team.pk: {'team_id': team.pk, 'name': team.name, 'wins': 0, 'losses': 0,
        'ties': 0, 'points_for': Decimal(0), 'points_against': Decimal(0), 'pct': Decimal(0)}
        for team in league.teams.all()}
    weeks = list(league.weeks.filter(end_date__lt=date, playoff_round__isnull=True).prefetch_related('matchups'))
    weeks = [week for week in weeks if any(m.home_id in records for m in week.matchups.all())]
    entries = list(Lineup.objects.filter(week__in=weeks, team_id__in=records,
        player__season=league.season, player__real_team__sport=league.sport)
        .exclude(slot_type='BN').values_list('week_id', 'team_id', 'player_id'))
    player_ids = {entry[2] for entry in entries}
    days = defaultdict(list)
    for model, pitching in ((HittingGameLog, False), (PitchingGameLog, True)):
        for log in model.objects.filter(player_id__in=player_ids, game__date__year=league.season,
                                        game__date__lt=date).select_related('game'):
            days[log.player_id].append((log.game.date, _raw_points(log, league.scoring, pitching)))
    coaches = list(CoachLineup.objects.filter(week__in=weeks, team_id__in=records,
        coach__real_team__sport=league.sport).values_list('week_id', 'team_id', 'coach__real_team_id'))
    wins = defaultdict(list)
    for school, played in RealGame.objects.filter(winner_id__in={row[2] for row in coaches},
        date__year=league.season, date__lt=date).values_list('winner_id', 'date'):
        wins[school].append(played)
    periods = {week.pk: week for week in weeks}
    totals = defaultdict(lambda: Decimal(0))

    def included(week, played):
        return week.start_date <= played <= week.end_date and played.isoformat() not in week.excluded_dates

    for week_id, team_id, player_id in entries:
        totals[week_id, team_id] += sum((points for played, points in days[player_id]
            if included(periods[week_id], played)), Decimal(0))
    for week_id, team_id, school in coaches:
        totals[week_id, team_id] += Decimal(sum(included(periods[week_id], played)
            for played in wins[school])) * Decimal(str(league.scoring['coach_win']))
    for week in weeks:
        for match in week.matchups.all():
            if match.home_id not in records:
                continue
            home, away = records[match.home_id], records.get(match.away_id)
            hp, ap = totals[week.pk, match.home_id], totals[week.pk, match.away_id]
            home['points_for'] += hp
            if away is None:
                continue
            away['points_for'] += ap
            home['points_against'] += ap
            away['points_against'] += hp
            if hp == ap:
                home['ties'] += 1
                away['ties'] += 1
            else:
                winner, loser = (home, away) if hp > ap else (away, home)
                winner['wins'] += 1
                loser['losses'] += 1
    for record in records.values():
        played = record['wins'] + record['losses'] + record['ties']
        if played:
            record['pct'] = (Decimal(record['wins']) + Decimal(record['ties']) / 2) / played
    return sorted(records.values(), key=lambda row: (-row['pct'], -row['points_for'], row['name']))


def check_run(run, date):
    """Report application invariants separately from incomplete official sources."""
    from competition.scoring import standings
    from competition.community_models import Notification, NotificationPreference, TradeListing
    from competition.models import Trade
    from competition.waiver_models import WaiverClaim
    failures, gaps, summaries, snapshots = [], [], [], {}

    def fail(code, **details):
        failures.append({'code': code, **details})

    league_ids = [item['id'] for item in run.manager_summary.get('leagues', [])]
    actor_ids = {item['id'] for item in run.manager_summary.get('actors', [])}
    leagues = list(League.objects.filter(pk__in=league_ids).prefetch_related('teams', 'conferences'))
    if len(leagues) != len(set(league_ids)):
        fail('missing_league')
    future = RealGame.objects.filter(date__gt=date).count()
    if future:
        fail('future_game_rows', count=future)
    if RealGame.objects.exclude(date__year=run.season).exists():
        fail('wrong_season_game_rows')
    if StatOverride.objects.filter(league_id__in=league_ids).exists():
        fail('manufactured_stat_override')
    prior = run.check_summary.get('frozen_snapshots', {})
    for league in leagues:
        if league.season != run.season or league.sport not in run.config['sports']:
            fail('league_scope', league_id=league.pk)
        requested = run.config['conferences']
        actual = set(league.conferences.values_list('slug', flat=True))
        if league.conferences.filter(is_sample=True).exists() or (requested != ['all'] and actual != set(requested)):
            fail('conference_scope', league_id=league.pk)
        teams = {team.pk: team for team in league.teams.all()}
        if any(team.owner_id not in actor_ids for team in teams.values()):
            fail('foreign_team_owner', league_id=league.pk)
        owners = {team.owner_id for team in teams.values()} | {league.commissioner_id}
        if Notification.objects.filter(league=league).exclude(recipient_id__in=owners).exists() or NotificationPreference.objects.filter(league=league).exclude(owner_id__in=owners).exists():
            fail('notification_recipient_boundary', league_id=league.pk)
        for trade in Trade.objects.filter(league=league):
            if trade.sender_id not in teams or trade.receiver_id not in teams:
                fail('trade_league_boundary', trade_id=trade.pk)
        for claim in WaiverClaim.objects.filter(league=league).select_related('round', 'team'):
            if claim.team_id not in teams or claim.round.league_id != league.pk or claim.submitted_by_id != claim.team.owner_id:
                fail('waiver_owner_boundary', claim_id=claim.pk)
        for listing in TradeListing.objects.filter(league=league):
            if listing.team_id not in teams:
                fail('trade_listing_boundary', listing_id=listing.pk)
        active = list(RosterEntry.objects.filter(league=league, released_at__isnull=True).select_related('player__real_team', 'team'))
        owned, slots, sizes = set(), set(), defaultdict(int)
        for entry in active:
            if entry.team_id not in teams or entry.team.league_id != league.pk:
                fail('roster_league_boundary', entry_id=entry.pk)
            if entry.player_id in owned:
                fail('duplicate_ownership', entry_id=entry.pk)
            owned.add(entry.player_id)
            slot = (entry.team_id, entry.slot_type, entry.slot_number)
            if slot in slots:
                fail('duplicate_roster_slot', entry_id=entry.pk)
            slots.add(slot)
            sizes[entry.team_id] += 1
            if entry.player.position not in SLOT_ELIGIBLE.get(entry.slot_type, ()) or not 1 <= entry.slot_number <= SLOT_LIMITS.get(entry.slot_type, 0):
                fail('illegal_roster_slot', entry_id=entry.pk)
            if entry.player.season != league.season or entry.player.real_team.sport != league.sport:
                fail('roster_season_sport', entry_id=entry.pk)
        if any(size > league.roster_size for size in sizes.values()):
            fail('roster_capacity', league_id=league.pk)
        coach_schools, coach_teams = set(), set()
        for entry in CoachRosterEntry.objects.filter(league=league, released_at__isnull=True).select_related('coach__real_team', 'team'):
            if entry.team_id not in teams or entry.team.league_id != league.pk or entry.coach.real_team.sport != league.sport:
                fail('coach_scope', entry_id=entry.pk)
            if entry.coach.real_team_id in coach_schools or entry.team_id in coach_teams:
                fail('duplicate_coach_school', entry_id=entry.pk)
            coach_schools.add(entry.coach.real_team_id)
            coach_teams.add(entry.team_id)
        due_unlocked = list(league.weeks.filter(start_date__lte=date, locked_at__isnull=True).values_list('pk', flat=True))
        if due_unlocked:
            fail('due_week_not_locked', league_id=league.pk, week_ids=due_unlocked)
        for week in league.weeks.filter(locked_at__isnull=False):
            rows = list(Lineup.objects.filter(week=week).order_by('pk').values_list(
                'pk', 'team_id', 'player_id', 'slot_type', 'slot_number', 'frozen'))
            coach_rows = list(CoachLineup.objects.filter(week=week).order_by('pk').values_list('pk', 'team_id', 'coach_id'))
            if any(row[1] not in teams for row in rows + coach_rows):
                fail('snapshot_league_boundary', week_id=week.pk)
            digest = hashlib.sha256(json.dumps([rows, coach_rows], separators=(',', ':')).encode()).hexdigest()
            snapshots[str(week.pk)] = digest
            if str(week.pk) in prior and prior[str(week.pk)] != digest:
                fail('historical_snapshot_changed', week_id=week.pk)
        expected = _league_records(league, date)
        if not due_unlocked:  # standings must not implicitly freeze in a read-only check.
            with clock.bind(run.current_at):
                observed = standings(league)
            keys = ('wins', 'losses', 'ties', 'points_for', 'points_against', 'pct')
            if [row['team_id'] for row in expected] != [row['team'].pk for row in observed] or any(
                    any(a[key] != b[key] for key in keys) for a, b in zip(expected, observed)):
                fail('standings_raw_log_mismatch', league_id=league.pk)
        summaries.append({'league_id': league.pk, 'teams': [{key: str(value) if isinstance(value, Decimal) else value
            for key, value in row.items()} for row in expected]})
    for key in prior.keys() - snapshots.keys():
        fail('historical_snapshot_removed', week_id=int(key))
    day = run.days.filter(date=date).first()
    sources = [('bootstrap', {key: value for key, value in run.source_summary.items() if key != 'last_day'})]
    if day and day.source_summary:
        sources.append(('day', day.source_summary))
    for phase, source in sources:
        if source.get('status') == 'failed' or any(error.get('kind') in ('application', 'invariant') for error in source.get('errors', []) if isinstance(error, dict)):
            fail('source_application_or_invariant_failure', phase=phase, date=date.isoformat(), source_summary=source)
        if source.get('partial') or source.get('errors') or source.get('failed') or source.get('status') in ('partial', 'failed'):
            gaps.append({'phase': phase, 'date': date.isoformat(), 'source_summary': source})
    return {'ok': not failures, 'status': 'failed' if failures else 'passed', 'failures': failures,
        'source_gaps': gaps, 'standings': summaries, 'frozen_snapshots': snapshots,
        'counts': {'leagues': len(leagues), 'games': RealGame.objects.count(),
            'hitting_lines': HittingGameLog.objects.count(), 'pitching_lines': PitchingGameLog.objects.count(),
            'expected_denials': run.actions.filter(result__expected_denial=True).count(),
            'source_deferred_actions': run.actions.filter(result__deferred=True).count()}}
