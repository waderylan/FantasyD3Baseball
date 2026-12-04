"""Preserve the original competition before retiring its global ownership tables.

The source rows are archived separately from converted records. Unsupported data
remains inspectable without changing shared statistics or inventing past lineups.
Password hashes move only to auth users and never enter the audit payload.
"""
import datetime
import json
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import migrations
from django.utils import timezone


SOURCE_MODELS = (
    'FantasyTeam', 'PointSettings', 'Week', 'RosterSlot', 'Transaction',
    'Matchup', 'PendingRequest', 'LeagueSettings', 'ActivityEntry', 'Trade',
    'TradeItem', 'WeeklyLineupSlot', 'ExcludedDay',
)
SLOTS = {'C': 1, 'IF': 4, 'OF': 3, 'DH': 1, 'P': 5, 'BN': 4}
ELIGIBLE = {'C': {'C'}, 'IF': {'IF'}, 'OF': {'OF'}, 'DH': {'C', 'IF', 'OF'},
            'P': {'P'}, 'BN': {'C', 'IF', 'OF', 'P'}}
POINT_FIELDS = (
    'single', 'double', 'triple', 'hr', 'rbi', 'run', 'bb', 'sb', 'cs',
    'hbp', 'so_hitting', 'ip_out', 'so_pitching', 'win', 'loss', 'save_pts',
    'er', 'hit_against', 'bb_pitching', 'coach_win',
)


def import_competition(apps, schema_editor):
    alias = schema_editor.connection.alias

    def model(app, name):
        return apps.get_model(app, name).objects.using(alias)

    old_teams = list(model('league', 'FantasyTeam').order_by('pk'))
    if not old_teams:
        return

    observed_at = timezone.now()
    issues = []
    Audit = model('competition', 'SiteAudit')
    source = {}
    for name in SOURCE_MODELS:
        fields = [field.attname for field in apps.get_model('league', name)._meta.fields
                  if field.name != 'password_hash']
        source[name] = list(model('league', name).order_by('pk').values(*fields))
    for name in ('Player', 'Coach'):
        source[name] = list(model('league', name).order_by('pk').values(
            *[field.attname for field in apps.get_model('league', name)._meta.fields
              if field.name == 'id' or field.name.startswith(('fantasy_', 'cached_'))]))
    for name in ('HittingGameLog', 'PitchingGameLog'):
        source[name] = list(model('league', name).filter(entered_by__isnull=False)
                            .order_by('pk').values('id', 'entered_by_id'))

    # Existing users are never linked by name: that could transfer private data
    # or replace credentials on an unrelated account.
    user_app, user_name = settings.AUTH_USER_MODEL.split('.')
    User = model(user_app, user_name)
    users = {}
    for old in old_teams:
        username = old.name
        suffix = f'-import-{old.pk}'
        candidate = username[:150]
        counter = 0
        while User.filter(username__iexact=candidate).exists():
            counter += 1
            tail = suffix + (f'-{counter}' if counter > 1 else '')
            candidate = username[:150 - len(tail)] + tail
        users[old.pk] = User.create(
            username=candidate, password=old.password_hash or '!missing-import-password',
            is_staff=False, is_superuser=False, is_active=True,
            date_joined=observed_at,
        )
        if candidate != old.name:
            issues.append(f'FantasyTeam {old.pk}: username collision; imported as {candidate}.')

    old_weeks = list(model('league', 'Week').order_by('week_number', 'pk'))
    years = sorted({week.start_date.year for week in old_weeks})
    if not years:
        years = sorted(set(model('league', 'RealGame').values_list('date__year', flat=True)))
    if not years:
        years = sorted(set(model('league', 'Player').values_list('season', flat=True)))
    # The original Player schema explicitly used this season as its default.
    season = years[-1] if years else 2026
    if len(years) != 1:
        issues.append(f'Season candidates {years}; imported competition uses {season}, '
                      'from latest source evidence or the original schema default.')
    commissioner = next((team for team in old_teams if team.is_commissioner), old_teams[0])
    if not commissioner.is_commissioner:
        issues.append(f'No commissioner recorded; FantasyTeam {commissioner.pk} owns the imported league.')
    weights = model('league', 'PointSettings').order_by('pk').first()
    league_values = dict(name='Imported fantasy league', sport='baseball', season=season,
                         commissioner_id=users[commissioner.pk].pk,
                         status='active', created_at=observed_at)
    if weights:
        league_values['scoring'] = {field: str(getattr(weights, field)) for field in POINT_FIELDS}
    imported = model('competition', 'League').create(**league_values)
    # Use memberships for this season; current conference pointers cannot prove
    # which conference a program belonged to in the imported season.
    conferences = set(model('league', 'ConferenceMembership').filter(
        season=season, sport='baseball').values_list('conference_id', flat=True))
    imported.conferences.add(*sorted(conferences))
    policy = model('league', 'LeagueSettings').order_by('pk').first()
    locked = bool(policy and (policy.normal_mode or policy.manual_locked))
    model('competition', 'LeaguePolicy').create(league_id=imported.pk, roster_locked=locked)
    if policy and policy.normal_mode:
        issues.append('Automatic weekly locking converted to a locked league policy; '
                      'commissioner must explicitly unlock roster changes.')

    teams = {}
    used_names = set()
    for old in old_teams:
        participates = (not old.is_commissioner or
                        model('league', 'Player').filter(fantasy_team_id=old.pk).exists() or
                        model('league', 'Coach').filter(fantasy_team_id=old.pk).exists() or
                        model('league', 'WeeklyLineupSlot').filter(fantasy_team_id=old.pk).exists() or
                        model('league', 'Matchup').filter(team_1_id=old.pk).exists() or
                        model('league', 'Matchup').filter(team_2_id=old.pk).exists())
        if not participates:
            continue
        name = old.display_name or old.name
        if name in used_names:
            tail = f' ({old.pk})'
            name = name[:100-len(tail)] + tail
        used_names.add(name)
        teams[old.pk] = model('competition', 'Team').create(
            league_id=imported.pk, owner_id=users[old.pk].pk,
            name=name, created_at=observed_at)

    def acquired(subject, kind):
        if subject.fantasy_team_since:
            return datetime.datetime.combine(subject.fantasy_team_since, datetime.time.min,
                                             tzinfo=ZoneInfo(settings.TIME_ZONE))
        issues.append(f'{kind} {subject.pk}: acquisition date unknown; '
                      'acquired_at records current ownership observed at import.')
        return observed_at

    occupied = {team.pk: set() for team in teams.values()}
    current_players = list(model('league', 'Player').filter(fantasy_team__isnull=False).order_by('pk'))
    # Import explicit slots first so a player lacking slot evidence cannot take
    # an established teammate's slot just because their primary key is lower.
    explicit_slots = {slot.player_id: slot for slot in model('league', 'RosterSlot')
                      .filter(player__isnull=False).order_by('pk')}
    current_players.sort(key=lambda player: (player.pk not in explicit_slots, player.pk))
    for player in current_players:
        team = teams.get(player.fantasy_team_id)
        if team is None:
            issues.append(f'Player {player.pk}: missing participating fantasy team; archived only.')
            continue
        slot = explicit_slots.get(player.pk)
        if slot and slot.fantasy_team_id != player.fantasy_team_id:
            slot = None
        desired = (slot.slot_type, slot.slot_number) if slot else None
        candidates = [desired] if desired else []
        candidates += [(kind, number) for kind, limit in SLOTS.items()
                       for number in range(1, limit + 1)]
        chosen = next((candidate for candidate in candidates if candidate and
                       candidate[0] in ELIGIBLE and
                       # Preserve a recorded slot even when the player's current
                       # catalog position has changed. Reassigning that evidence
                       # can displace another owner's player from a full roster.
                       (candidate == desired or player.position in ELIGIBLE[candidate[0]]) and
                       1 <= candidate[1] <= SLOTS[candidate[0]] and
                       candidate not in occupied[team.pk]), None)
        if chosen is None:
            issues.append(f'Player {player.pk}: no compatible available slot; ownership archived only.')
            continue
        if desired != chosen:
            issues.append(f'Player {player.pk}: source slot {desired} unavailable; '
                          f'current ownership assigned to {chosen}. Historical snapshots unchanged.')
        elif player.position not in ELIGIBLE[chosen[0]]:
            issues.append(f'Player {player.pk}: source slot {chosen} retained despite current '
                          f'position {player.position}; commissioner must review eligibility.')
        occupied[team.pk].add(chosen)
        model('competition', 'RosterEntry').create(
            league_id=imported.pk, team_id=team.pk, player_id=player.pk,
            slot_type=chosen[0], slot_number=chosen[1], acquired_at=acquired(player, 'Player'))
    for coach in model('league', 'Coach').filter(fantasy_team__isnull=False).order_by('pk'):
        team = teams.get(coach.fantasy_team_id)
        if team is None or model('competition', 'CoachRosterEntry').filter(team_id=team.pk).exists():
            issues.append(f'Coach {coach.pk}: current ownership cannot fit one-coach roster; archived only.')
            continue
        model('competition', 'CoachRosterEntry').create(
            league_id=imported.pk, team_id=team.pk, coach_id=coach.pk,
            acquired_at=acquired(coach, 'Coach'))

    weeks = {}
    for old in old_weeks:
        if old.end_date < old.start_date:
            issues.append(f'Week {old.pk}: invalid date interval; archived only.')
            continue
        # Mark elapsed weeks frozen even when they had no saved lineup. Missing
        # historical evidence must never be synthesized from today's roster.
        has_snapshots = model('league', 'WeeklyLineupSlot').filter(week_id=old.pk).exists()
        week = model('competition', 'Week').create(
            league_id=imported.pk, number=old.week_number,
            start_date=old.start_date, end_date=old.end_date,
            locked_at=observed_at if has_snapshots or old.start_date <= observed_at.date() else None,
            excluded_dates=[str(day) for day in model('league', 'ExcludedDay').filter(
                week_id=old.pk).order_by('date').values_list('date', flat=True)])
        weeks[old.pk] = week
        if not has_snapshots and week.locked_at:
            issues.append(f'Week {old.pk}: no historical lineup evidence; frozen empty.')
    seen_players = set()
    for old in model('league', 'WeeklyLineupSlot').order_by('pk'):
        team, week = teams.get(old.fantasy_team_id), weeks.get(old.week_id)
        key = (old.fantasy_team_id, old.week_id, old.player_id)
        valid_slot = old.slot_type in SLOTS and 1 <= old.slot_number <= SLOTS.get(old.slot_type, 0)
        if team is None or week is None or not valid_slot or (old.player_id and key in seen_players):
            issues.append(f'WeeklyLineupSlot {old.pk}: incompatible or duplicate snapshot; archived only.')
            continue
        if old.player_id:
            seen_players.add(key)
        model('competition', 'Lineup').create(
            team_id=team.pk, week_id=week.pk, player_id=old.player_id,
            slot_type=old.slot_type, slot_number=old.slot_number, frozen=True)
    scheduled = set()
    for old in model('league', 'Matchup').order_by('pk'):
        home, away, week = teams.get(old.team_1_id), teams.get(old.team_2_id), weeks.get(old.week_id)
        involved = [(old.week_id, old.team_1_id)] + ([(old.week_id, old.team_2_id)] if old.team_2_id else [])
        if (not home or not week or (old.team_2_id and not away) or
                old.team_1_id == old.team_2_id or any(key in scheduled for key in involved)):
            issues.append(f'Matchup {old.pk}: duplicate or incompatible participants; archived only.')
            continue
        model('competition', 'Matchup').create(
            week_id=week.pk, home_id=home.pk, away_id=away.pk if away else None)
        scheduled.update(involved)
    for old in model('league', 'ActivityEntry').order_by('pk'):
        team = teams.get(old.fantasy_team_id)
        model('competition', 'Activity').create(
            league_id=imported.pk, team_id=team.pk if team else None,
            actor_id=users[old.fantasy_team_id].pk if old.fantasy_team_id in users else None,
            kind=old.entry_type, description=old.description, created_at=old.created_at)

    # Archive unconverted requests, trades, transactions, caches and provenance
    # too. These rows can contain semantics absent from the new application.
    for name, rows in source.items():
        if rows:
            Audit.create(league_id=imported.pk, actor_id=None,
                         action='migration_archive', reason=f'Original league.{name} records',
                         before=json.loads(json.dumps({'model': name, 'rows': rows}, cls=DjangoJSONEncoder)),
                         after={}, created_at=observed_at)
    Audit.create(league_id=imported.pk, actor_id=None, action='migration_import',
                 reason='Imported original fantasy competition; source catalog and statistics unchanged.',
                 before={}, after={
                     'users': {str(key): value.pk for key, value in users.items()},
                     'teams': {str(key): value.pk for key, value in teams.items()},
                     'weeks': {str(key): value.pk for key, value in weeks.items()},
                     'issues': issues,
                     'ownership_observed_at': observed_at.isoformat(),
                     'unsupported_history': ['Transactions, trades and requests retained in migration archives.',
                                             'Coach weekly ownership was never snapshotted; no historical coach lineups inferred.'],
                 }, created_at=observed_at)


class Migration(migrations.Migration):
    atomic = True
    dependencies = [
        ('competition', '0005_draft_preparation'),
        ('league', '0030_sample_catalog_marker'),
    ]
    # Deliberately irreversible: reversing must not delete the imported private
    # competition or pretend the archived global schema was reconstructed.
    operations = [migrations.RunPython(import_competition)]
