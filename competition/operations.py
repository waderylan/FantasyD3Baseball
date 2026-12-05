"""Privileged, league-scoped operations. All mutations require an audit reason."""
import datetime

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from .models import (Activity, CoachRosterEntry, Draft, DraftPick, Invitation,
                     League, LeaguePolicy, Lineup, Matchup, RosterEntry, SiteAudit,
                     SLOT_ELIGIBLE, SLOT_LIMITS, Team, Trade, Week)
from . import services
from .operations_models import default_features


def policy_for(league):
    return LeaguePolicy.objects.filter(league=league).first()


def feature_enabled(league, feature):
    policy = policy_for(league)
    return {**default_features(), **(policy.features if policy else {})}.get(feature, False)


def check_writable(league, actor, *, feature=None, roster=False):
    """Called inside the league mutation transaction by public services."""
    policy = policy_for(league)
    if policy:
        if policy.is_demo:
            raise PermissionDenied('Demo leagues are read-only.')
        if policy.suspended_at or policy.archived_at:
            raise ValidationError('This league is closed for changes.')
        if roster and policy.roster_locked and actor.pk != league.commissioner_id:
            raise ValidationError('The commissioner has locked roster changes.')
    if feature and not feature_enabled(league, feature):
        raise ValidationError('This feature is disabled in this league.')


def _reason(reason):
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
        raise ValidationError('Enter a reason of 1–2000 characters.')
    return reason.strip()


def _admin(league, actor):
    services._authenticated(actor)
    fresh = League.objects.get(pk=league.pk)
    if fresh.commissioner_id != actor.pk:
        raise PermissionDenied('Only the commissioner can do this.')
    return fresh


def _site_admin(actor):
    if actor is None or not actor.is_authenticated or not get_user_model().objects.filter(pk=actor.pk, is_active=True, is_staff=True, is_superuser=True).exists():
        raise PermissionDenied('Only the site administrator can do this.')


def _audit(league, actor, action, reason, before=None, after=None):
    SiteAudit.objects.create(league=league, actor=actor, action=action, reason=_reason(reason), before=before or {}, after=after or {})
    Activity.objects.create(league=league, actor=actor, kind=action[:30], description=f'{actor.get_username()}: {reason.strip()}')


@transaction.atomic
def update_policy(league, *, actor, roster_locked, features, reason):
    league = services._lock(league)
    _admin(league, actor)
    check_writable(league, actor)
    if type(roster_locked) is not bool or not isinstance(features, dict) or set(features) != set(default_features()) or any(type(v) is not bool for v in features.values()):
        raise ValidationError('Provide a valid value for each league option.')
    policy, _ = LeaguePolicy.objects.get_or_create(league=league)
    before = {'roster_locked': policy.roster_locked, 'features': policy.features}
    if policy.features.get('coaches', True) and not features['coaches']:
        services._freeze_started(league)
        released_coaches = list(CoachRosterEntry.objects.filter(league=league, released_at__isnull=True).values_list('pk', flat=True))
        CoachRosterEntry.objects.filter(pk__in=released_coaches).update(released_at=domain_clock.now())
        before['released_coach_entries'] = released_coaches
    policy.roster_locked, policy.features = roster_locked, features
    policy.save(update_fields=['roster_locked', 'features'])
    if before['features'].get('waivers', False) and not features['waivers']:
        from .waivers import cancel_pending_waivers
        cancel_pending_waivers(league)
    if before['features'].get('draft_clock', False) != features.get('draft_clock', False):
        from .draft_clock import sync_turn
        draft = Draft.objects.filter(league=league).first()
        if draft:
            sync_turn(league, draft, action='configure')
    _audit(league, actor, 'league_options', reason, before, {'roster_locked': roster_locked, 'features': features})
    return policy


@transaction.atomic
def rename_league(league, name, *, actor, reason):
    league = services._lock(league)
    _admin(league, actor)
    check_writable(league, actor)
    name = services._text(name, 'League name')
    before = {'name': league.name}
    league.name = name
    league.save(update_fields=['name'])
    _audit(league, actor, 'league_renamed', reason, before, {'name': name})
    return league


@transaction.atomic
def configure_discovery(league, *, actor, visibility, max_teams, reason='Updated league visibility and team limit.'):
    league = services._lock(league)
    _admin(league, actor)
    check_writable(league, actor)
    services._discovery_values(visibility, max_teams)
    if max_teams < league.teams.count():
        raise ValidationError('The team limit cannot be lower than the current number of teams.')
    before = {'visibility': league.visibility, 'max_teams': league.max_teams}
    league.visibility, league.max_teams = visibility, max_teams
    league.save(update_fields=['visibility', 'max_teams'])
    _audit(league, actor, 'league_discovery', reason, before, {'visibility': visibility, 'max_teams': max_teams})
    return league


@transaction.atomic
def activate_without_draft(league, *, actor, reason):
    league = services._lock(league)
    _admin(league, actor)
    check_writable(league, actor)
    if league.status != 'setup' or Draft.objects.filter(league=league).exists():
        raise ValidationError('Only a league in setup can start without a draft.')
    if league.teams.count() < 2:
        raise ValidationError('Invite at least one other team before starting play.')
    for entry in league.roster_entries.filter(released_at__isnull=True).select_related('team', 'player'):
        entry.full_clean()
    league.status = 'active'
    league.save(update_fields=['status'])
    _audit(league, actor, 'manual_start', reason, {'status': 'setup'}, {'status': 'active'})
    return league


@transaction.atomic
def transfer_commissioner(league, new_commissioner, *, actor, reason):
    league = services._lock(league)
    _admin(league, actor)
    check_writable(league, actor)
    if not league.teams.filter(owner=new_commissioner, owner__is_active=True).exists():
        raise ValidationError('Choose an active member of this league.')
    before = {'commissioner_id': league.commissioner_id}
    league.commissioner = new_commissioner
    league.save(update_fields=['commissioner'])
    _audit(league, actor, 'commissioner_transferred', reason, before, {'commissioner_id': new_commissioner.pk})
    return league


@transaction.atomic
def reassign_team(team, owner, *, actor, reason):
    league = services._lock(team.league)
    _admin(league, actor)
    check_writable(league, actor)
    team.refresh_from_db()
    if not get_user_model().objects.filter(pk=owner.pk, is_active=True).exists() or league.teams.filter(owner=owner).exclude(pk=team.pk).exists():
        raise ValidationError('Choose an active account without a team in this league.')
    before = {'team_id': team.pk, 'owner_id': team.owner_id}
    team.owner = owner
    team.save(update_fields=['owner'])
    if before['owner_id'] != owner.pk:
        from .waiver_models import WaiverClaim
        from .preparation import DraftQueueItem
        WaiverClaim.objects.filter(league=league, team=team, status='pending').update(
            status='cancelled', reason='Team manager changed.', resolved_at=domain_clock.now())
        DraftQueueItem.objects.filter(team=team).delete()
        from .notifications import draft_turn, trade_event
        draft = Draft.objects.filter(league=league, status='live').first()
        if draft and draft.on_clock_team_id == team.pk:
            draft_turn(draft)
        for trade in Trade.objects.filter(league=league, receiver=team, status='pending'):
            trade_event(trade)
    _audit(league, actor, 'team_reassigned', reason, before, {'team_id': team.pk, 'owner_id': owner.pk})
    return team


@transaction.atomic
def remove_team(team, *, actor, reason):
    league = services._lock(team.league)
    _admin(league, actor)
    check_writable(league, actor)
    team.refresh_from_db()
    if team.owner_id == league.commissioner_id:
        raise ValidationError('Transfer the commissioner role before removing your team.')
    if league.status != 'setup' or league.weeks.exists() or team.draft_picks.exists():
        raise ValidationError('Teams can be removed before the draft and schedule are created. Reassign the manager to replace a team later.')
    before = {'team_id': team.pk, 'name': team.name, 'owner_id': team.owner_id}
    RosterEntry.objects.filter(team=team).delete()
    CoachRosterEntry.objects.filter(team=team).delete()
    team.delete()
    _audit(league, actor, 'team_removed', reason, before)


@transaction.atomic
def undo_pick(league, *, actor, expected_pick, reason):
    league = services._lock(league)
    _admin(league, actor)
    check_writable(league, actor)
    draft = Draft.objects.select_for_update().filter(league=league).first()
    if type(expected_pick) is not int or draft is None or draft.current_pick != expected_pick or draft.status not in {'live', 'paused', 'complete'}:
        raise ValidationError('Refresh the draft before undoing a pick.')
    if league.weeks.filter(Q(locked_at__isnull=False) | Q(start_date__lte=domain_clock.localdate())).exists():
        raise ValidationError('A scoring week has locked. Picks cannot be undone.')
    pick = draft.picks.order_by('-number').first()
    if pick is None:
        raise ValidationError('There are no picks to undo.')
    entry = RosterEntry.objects.filter(league=league, team=pick.team, player=pick.player, released_at__isnull=True).first()
    if entry is None:
        raise ValidationError('This player has moved since the pick. Correct the roster instead.')
    before = {'pick': pick.number, 'team_id': pick.team_id, 'player_id': pick.player_id}
    entry.released_at = domain_clock.now()
    entry.save(update_fields=['released_at'])
    draft.current_pick, draft.status = pick.number, 'paused'
    draft.save(update_fields=['current_pick', 'status'])
    league.status = 'drafting'
    league.save(update_fields=['status'])
    pick.delete()
    from .draft_clock import sync_turn
    sync_turn(league, draft, action='undo')
    _audit(league, actor, 'draft_undo', reason, before, {'current_pick': draft.current_pick, 'status': draft.status})
    return draft


@transaction.atomic
def reset_competition(league, *, actor, confirmation, reason):
    league = services._lock(league)
    _admin(league, actor)
    check_writable(league, actor)
    if confirmation != league.name:
        raise ValidationError('Type the league name exactly to reset it.')
    reason = _reason(reason)
    before = {'weeks': league.weeks.count(), 'players': league.roster_entries.filter(released_at__isnull=True).count(), 'status': league.status}
    from .playoffs import clear_playoffs_for_reset
    from .waiver_models import WaiverAccount, WaiverRound, WaiverSettings
    from .community_models import TradeListing, TradeNeed
    before['playoffs'] = clear_playoffs_for_reset(league)
    before['waiver_rounds'] = WaiverRound.objects.filter(league=league).count()
    WaiverRound.objects.filter(league=league).delete()
    WaiverAccount.objects.filter(league=league).delete()
    WaiverSettings.objects.filter(league=league).delete()
    TradeListing.objects.filter(league=league).delete()
    TradeNeed.objects.filter(team__league=league).delete()
    # Deliberate commissioner reset: retain members, source data, and audit trail.
    league.weeks.all().delete()
    Trade.objects.filter(league=league).delete()
    Draft.objects.filter(league=league).delete()
    now = domain_clock.now()
    league.roster_entries.filter(released_at__isnull=True).update(released_at=now)
    league.coach_roster_entries.filter(released_at__isnull=True).update(released_at=now)
    league.invitations.update(expires_at=now)
    league.status = 'setup'
    league.save(update_fields=['status'])
    _audit(league, actor, 'league_reset', reason, before, {'status': 'setup'})


@transaction.atomic
def correct_lineup(team, week, assignments, *, actor, reason):
    league = services._lock(team.league)
    _admin(league, actor)
    check_writable(league, actor)
    if week.league_id != league.pk or not isinstance(assignments, list):
        raise ValidationError('Choose a team and week in this league.')
    week.refresh_from_db()
    if week.league_id != league.pk:
        raise ValidationError('Choose a team and week in this league.')
    services._freeze(week)
    players, slots, values = set(), set(), []
    for item in assignments:
        if not isinstance(item, dict):
            raise ValidationError('Provide a valid lineup assignment.')
        kind, number, player_id = item.get('slot_type'), item.get('slot_number'), item.get('player_id')
        if not isinstance(kind, str) or kind not in SLOT_LIMITS or type(number) is not int or not 1 <= number <= SLOT_LIMITS[kind] or (kind, number) in slots:
            raise ValidationError('Choose valid, unique lineup slots.')
        if player_id is not None and (type(player_id) is not int or player_id < 1):
            raise ValidationError('Choose a valid player or an empty slot.')
        slots.add((kind, number))
        player = services.eligible_players(league).filter(pk=player_id).first() if player_id else None
        if player_id:
            if player is None or player.pk in players or player.position not in SLOT_ELIGIBLE[kind]:
                raise ValidationError('Choose unique players eligible for their lineup slots.')
            if Lineup.objects.filter(week=week, player=player).exclude(team=team).exists():
                raise ValidationError('A player is already in another team’s lineup for this week.')
            players.add(player.pk)
        values.append(Lineup(team=team, week=week, slot_type=kind, slot_number=number, player=player, frozen=True))
    if len(players) > league.roster_size:
        raise ValidationError('This lineup exceeds the roster limit.')
    before = list(Lineup.objects.filter(team=team, week=week).values('slot_type', 'slot_number', 'player_id'))
    Lineup.objects.filter(team=team, week=week).delete()
    Lineup.objects.bulk_create(values)
    _audit(league, actor, 'lineup_corrected', reason, {'team_id': team.pk, 'week_id': week.pk, 'slots': before}, {'slots': assignments})


@transaction.atomic
def resolve_trade(trade, action, *, actor, reason):
    league = services._lock(trade.league)
    _admin(league, actor)
    check_writable(league, actor)
    reason = _reason(reason)
    trade.refresh_from_db()
    before = {'trade_id': trade.pk, 'sender_id': trade.sender_id, 'receiver_id': trade.receiver_id,
              'status': trade.status, 'items': list(trade.items.values('player_id', 'direction'))}
    trade = services._respond_trade(trade, action, actor=actor, commissioner_override=True)
    _audit(league, actor, 'commissioner_trade', reason, before, {'trade_id': trade.pk, 'status': trade.status})
    return trade


@transaction.atomic
def archive_league(league, archived, *, actor, reason):
    league = services._lock(league)
    _admin(league, actor)
    if type(archived) is not bool:
        raise ValidationError('Choose whether to archive this league.')
    policy, _ = LeaguePolicy.objects.get_or_create(league=league)
    if policy.is_demo or policy.suspended_at:
        raise PermissionDenied('This league cannot be changed.')
    before = {'archived': bool(policy.archived_at)}
    policy.archived_at = domain_clock.now() if archived else None
    policy.save(update_fields=['archived_at'])
    _audit(league, actor, 'league_archived' if archived else 'league_unarchived', reason, before, {'archived': archived})


@transaction.atomic
def site_league_control(league, action, *, actor, reason, new_commissioner=None):
    _site_admin(actor)
    league = services._lock(league)
    policy, _ = LeaguePolicy.objects.get_or_create(league=league)
    before = {'suspended': bool(policy.suspended_at), 'archived': bool(policy.archived_at), 'commissioner_id': league.commissioner_id}
    if action == 'suspend':
        policy.suspended_at, policy.suspension_reason = domain_clock.now(), _reason(reason)
    elif action == 'restore':
        policy.suspended_at, policy.suspension_reason = None, ''
    elif action == 'archive':
        policy.archived_at = domain_clock.now()
    elif action == 'unarchive':
        policy.archived_at = None
    elif action == 'recover_commissioner':
        if new_commissioner is None or not league.teams.filter(owner=new_commissioner, owner__is_active=True).exists():
            raise ValidationError('Choose an active manager of this league.')
        league.commissioner = new_commissioner
        league.save(update_fields=['commissioner'])
    else:
        raise ValidationError('Choose a valid administrator action.')
    policy.save()
    _audit(league, actor, f'site_{action}', reason, before, {'suspended': bool(policy.suspended_at), 'archived': bool(policy.archived_at), 'commissioner_id': league.commissioner_id})
    return policy
