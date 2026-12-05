"""Serialized waiver claims; failed claims never spend credits or release players."""
from datetime import timezone as datetime_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from . import services
from .models import RosterEntry, Team, SiteAudit
from .operations import check_writable, _audit, feature_enabled, policy_for
from .waiver_models import WaiverAccount, WaiverClaim, WaiverRound, WaiverSettings


def _enabled(league, actor):
    check_writable(league, actor, feature='waivers', roster=True)
    if league.status != 'active':
        raise ValidationError('Waivers are available after the league starts.')


def _owner(team, actor):
    services._authenticated(actor)
    services._member(team.league, actor)
    if team.owner_id != actor.pk:
        raise PermissionDenied('Only the team owner can change private waiver claims.')


def pending_round(league):
    return WaiverRound.objects.filter(league=league, processed_at__isnull=True).first()


def require_free_add(league):
    if feature_enabled(league, 'waivers') and pending_round(league):
        raise ValidationError('Submit a waiver claim until this deadline has been processed.')


def _accounts(league, config):
    maximum = max(WaiverAccount.objects.filter(league=league).values_list('priority', flat=True), default=0)
    for team in league.teams.order_by('created_at', 'pk'):
        if not WaiverAccount.objects.filter(team=team).exists():
            maximum += 1
            WaiverAccount.objects.create(league=league, team=team, priority=maximum, remaining=config.initial_budget)
    return {row.team_id: row for row in WaiverAccount.objects.filter(league=league)}


@transaction.atomic
def open_round(league, *, actor, closes_at, mode='rolling', initial_budget=100, timezone_name='America/New_York', reason='Opened a waiver deadline.'):
    league = services._lock(league)
    services._commissioner(league, actor)
    _enabled(league, actor)
    if mode not in {'rolling', 'faab'} or type(initial_budget) is not int or not 0 <= initial_budget <= 1000000:
        raise ValidationError('Choose rolling priority or FAAB and a whole-credit budget from 0 to 1000000.')
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise ValidationError('Enter a valid IANA timezone, such as America/New_York.')
    if not hasattr(closes_at, 'utcoffset') or timezone.is_naive(closes_at) or closes_at <= domain_clock.now():
        raise ValidationError('Choose a future deadline with a timezone.')
    if pending_round(league):
        raise ValidationError('Process or cancel the current deadline before opening another.')
    config, _ = WaiverSettings.objects.get_or_create(league=league)
    if league.waiver_claims.exists() and (config.mode != mode or config.initial_budget != initial_budget):
        raise ValidationError('The waiver method and season budget cannot change after claims have been submitted.')
    config.mode, config.initial_budget, config.timezone_name = mode, initial_budget, timezone_name
    config.save()
    accounts = _accounts(league, config)
    if not league.waiver_claims.exists():
        WaiverAccount.objects.filter(league=league).update(remaining=initial_budget)
    round = WaiverRound.objects.create(league=league, closes_at=closes_at.astimezone(datetime_timezone.utc), mode=mode)
    _audit(league, actor, 'waiver_deadline', reason, after={'round': round.pk, 'closes_at': round.closes_at.isoformat(), 'mode': mode})
    return round


def _validate_claim(team, player, drop_player=None):
    services._validate_player(team.league, player)
    if RosterEntry.objects.filter(league=team.league, player=player, released_at__isnull=True).exists():
        raise ValidationError('This player is already rostered in this league.')
    if drop_player:
        if drop_player.pk == player.pk or not team.roster.filter(player=drop_player, released_at__isnull=True).exists():
            raise ValidationError('The optional drop must be a player currently on your roster.')
    services._slot(team, player, exclude_player=drop_player)


@transaction.atomic
def submit_claim(team, player, *, actor, bid=0, drop_player=None):
    league = services._lock(team.league)
    team = Team.objects.select_related('league').get(pk=team.pk, league=league)
    _owner(team, actor)
    _enabled(league, actor)
    round = pending_round(league)
    if round is None or round.closes_at <= domain_clock.now():
        raise ValidationError('There is no open waiver deadline.')
    config = WaiverSettings.objects.get(league=league)
    account = _accounts(league, config)[team.pk]
    if type(bid) is not int or bid < 0 or bid > account.remaining or (round.mode == 'rolling' and bid != 0):
        raise ValidationError('Enter a whole-credit bid within your remaining budget; rolling claims use zero.')
    _validate_claim(team, player, drop_player)
    existing = round.claims.filter(team=team, player=player, submitted_by=actor).first()
    if existing:
        if existing.submitted_by_id != actor.pk or existing.status not in {'pending', 'cancelled'}:
            raise ValidationError('This claim belongs to an earlier owner or has already been resolved.')
        existing.bid, existing.drop_player = bid, drop_player
        existing.status, existing.reason, existing.resolved_at = 'pending', '', None
        existing.created_at = domain_clock.now()
        existing.full_clean()
        existing.save(update_fields=['bid', 'drop_player', 'status', 'reason', 'resolved_at', 'created_at'])
        return existing
    if round.claims.filter(team=team).count() >= 100:
        raise ValidationError('A team may submit at most 100 claims per deadline.')
    rank = max(round.claims.filter(team=team).values_list('rank', flat=True), default=0) + 1
    claim = WaiverClaim(league=league, round=round, team=team, submitted_by=actor, player=player,
                        drop_player=drop_player, bid=bid, rank=rank)
    claim.full_clean()
    claim.save()
    return claim


@transaction.atomic
def change_claim(claim, *, actor, action):
    league = services._lock(claim.league)
    claim = WaiverClaim.objects.select_related('round', 'team__league').get(pk=claim.pk, league=league)
    _owner(claim.team, actor)
    _enabled(league, actor)
    if claim.submitted_by_id != actor.pk or claim.status != 'pending' or claim.round.processed_at or claim.round.closes_at <= domain_clock.now():
        raise ValidationError('This claim can no longer be changed.')
    if action == 'cancel':
        claim.status, claim.reason, claim.resolved_at = 'cancelled', 'Cancelled by the owner.', domain_clock.now()
        claim.save(update_fields=['status', 'reason', 'resolved_at'])
    elif action in {'up', 'down'}:
        peers = list(claim.round.claims.filter(team=claim.team, status='pending').order_by('rank', 'pk'))
        index = next(i for i, row in enumerate(peers) if row.pk == claim.pk)
        target = index + (-1 if action == 'up' else 1)
        if 0 <= target < len(peers):
            other = peers[target]
            previous = claim.rank
            temporary = max(claim.round.claims.filter(team=claim.team).values_list('rank', flat=True)) + 1
            WaiverClaim.objects.filter(pk=claim.pk).update(rank=temporary)
            WaiverClaim.objects.filter(pk=other.pk).update(rank=previous)
            WaiverClaim.objects.filter(pk=claim.pk).update(rank=other.rank)
    else:
        raise ValidationError('Choose a valid claim action.')


def cancel_pending_waivers(league, reason='Waivers were disabled.'):
    """Called under the league mutation lock when its policy is disabled."""
    now = domain_clock.now()
    WaiverClaim.objects.filter(league=league, status='pending').update(status='cancelled', reason=reason, resolved_at=now)
    WaiverRound.objects.filter(league=league, processed_at__isnull=True).update(processed_at=now)


@transaction.atomic
def cancel_round(round, *, actor, reason='Cancelled the waiver deadline.'):
    league = services._lock(round.league)
    services._commissioner(league, actor)
    check_writable(league, actor)
    round = WaiverRound.objects.get(pk=round.pk, league=league)
    if round.processed_at:
        return
    now = domain_clock.now()
    round.claims.filter(status='pending').update(status='cancelled', reason=reason, resolved_at=now)
    round.processed_at = now
    round.save(update_fields=['processed_at'])
    _audit(league, actor, 'waiver_cancelled', reason)


@transaction.atomic
def process_round(round, *, actor):
    league = services._lock(round.league)
    services._commissioner(league, actor)
    _enabled(league, actor)
    round = WaiverRound.objects.get(pk=round.pk, league=league)
    if round.processed_at:
        return {'succeeded': 0, 'failed': 0, 'already_processed': True}
    if round.closes_at > domain_clock.now():
        raise ValidationError('This waiver deadline has not passed.')
    return _execute_round(league, round, actor=actor, now=domain_clock.now())


@transaction.atomic
def process_due_round(round_id, *, now=None):
    """System entry point: no manager is impersonated and all state is fresh."""
    now = now or domain_clock.now()
    if not hasattr(now, 'utcoffset') or timezone.is_naive(now):
        raise ValidationError('The processing time must include a timezone.')
    candidate = WaiverRound.objects.select_related('league').filter(pk=round_id).first()
    if candidate is None:
        return {'succeeded': 0, 'failed': 0, 'already_processed': True}
    league = services._lock(candidate.league)
    round = WaiverRound.objects.get(pk=round_id, league=league)
    if round.processed_at:
        transaction.set_rollback(True)
        return {'succeeded': 0, 'failed': 0, 'already_processed': True}
    if round.closes_at > now:
        transaction.set_rollback(True)
        return {'succeeded': 0, 'failed': 0, 'already_processed': False, 'not_due': True}
    policy = policy_for(league)
    if league.status != 'active' or not feature_enabled(league, 'waivers'):
        raise ValidationError('Automatic waivers are disabled for this league.')
    if policy and (policy.is_demo or policy.archived_at or policy.suspended_at or policy.roster_locked):
        raise ValidationError('Automatic waivers are paused by league controls.')
    if not get_user_model().objects.filter(pk=league.commissioner_id, is_active=True).exists():
        raise ValidationError('Automatic waivers require an active commissioner.')
    return _execute_round(league, round, actor=None, now=now)


def _execute_round(league, round, *, actor, now):
    """Called only after authorization and under the league mutation lock."""
    config = WaiverSettings.objects.get(league=league)
    if round.mode not in {'rolling', 'faab'} or round.mode != config.mode:
        raise ValidationError('The waiver deadline method differs from its league settings.')
    accounts = _accounts(league, config)
    services._freeze_started(league)
    pending = list(round.claims.filter(status='pending').select_related('team__league', 'team__owner', 'player', 'drop_player'))
    result = {'succeeded': 0, 'failed': 0, 'already_processed': False}
    while pending:
        pending.sort(key=lambda claim: ((-claim.bid,) if round.mode == 'faab' else ()) +
                     (accounts[claim.team_id].priority, claim.rank, claim.created_at, claim.pk))
        claim = pending.pop(0)
        account = accounts[claim.team_id]
        try:
            with transaction.atomic():
                if claim.team.owner_id != claim.submitted_by_id:
                    raise ValidationError('Team ownership changed after this claim was submitted.')
                if not claim.team.owner.is_active:
                    raise ValidationError('The submitting manager account is inactive.')
                if claim.bid > account.remaining:
                    raise ValidationError('The remaining budget is below this bid.')
                _validate_claim(claim.team, claim.player, claim.drop_player)
                if claim.drop_player_id:
                    entry = claim.team.roster.get(player_id=claim.drop_player_id, released_at__isnull=True)
                    entry.released_at = now
                    entry.save(update_fields=['released_at'])
                services._acquire(claim.team, claim.player)
        except ValidationError as exc:
            claim.status, claim.reason = 'failed', ' '.join(exc.messages)[:300]
            result['failed'] += 1
        else:
            claim.status = 'succeeded'
            account.remaining -= claim.bid
            account.priority = max(row.priority for row in accounts.values()) + 1
            account.save(update_fields=['remaining', 'priority'])
            services._activity(league, actor, 'waiver_add', f'{claim.team.name} added {claim.player.first_name} {claim.player.last_name} through waivers.', claim.team)
            result['succeeded'] += 1
        claim.resolved_at = now
        claim.save(update_fields=['status', 'reason', 'resolved_at'])
    for priority, account in enumerate(sorted(accounts.values(), key=lambda row: (row.priority, row.team_id)), 1):
        account.priority = priority
    WaiverAccount.objects.bulk_update(list(accounts.values()), ['priority'])
    round.processed_at = now
    round.save(update_fields=['processed_at'])
    if actor is None:
        SiteAudit.objects.create(league=league, actor=None, action='waiver_processed',
            reason='Automatically processed the due waiver deadline.', after={'round': round.pk, **result})
        services._activity(league, None, 'waiver_processed', 'Automatically processed the due waiver deadline.')
    else:
        _audit(league, actor, 'waiver_processed', 'Processed the waiver deadline.', after={'round': round.pk, **result})
    return result
