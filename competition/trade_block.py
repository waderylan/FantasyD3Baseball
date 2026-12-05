"""Managers advertise their own players and position needs within a league."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from . import operations, services
from .community_models import TradeListing, TradeNeed
from .models import Activity, RosterEntry, Team

POSITIONS = ('C', 'IF', 'OF', 'P')


def _owner(team, actor):
    services._member(team.league, actor)
    if team.owner_id != actor.pk:
        raise PermissionDenied('Only the team manager can edit their trade block.')
    operations.check_writable(team.league, actor, feature='trade_block')
    operations.check_writable(team.league, actor, feature='trades')
    if team.league.status != 'active':
        raise ValidationError('The trade block opens after the draft.')


def listings(league):
    live = RosterEntry.objects.filter(league=league, team_id=OuterRef('team_id'),
        player_id=OuterRef('player_id'), released_at__isnull=True)
    return TradeListing.objects.filter(league=league, team__league=league, active=True).annotate(
        still_owned=Exists(live)).filter(still_owned=True).select_related('player__real_team', 'team')


@transaction.atomic
def list_player(team, player, *, actor, note=''):
    league = services._lock(team.league)
    team = Team.objects.select_related('league').get(pk=team.pk, league=league)
    team.league = league
    _owner(team, actor)
    if not team.roster.filter(league=league, player=player, released_at__isnull=True).exists():
        raise ValidationError('Only players on your current roster can be listed.')
    if not isinstance(note, str) or len(note.strip()) > 280:
        raise ValidationError('Trade notes must be 280 characters or fewer.')
    listing, _ = TradeListing.objects.update_or_create(team=team, player=player,
        defaults={'league': league, 'note': note.strip(), 'active': True, 'updated_at': domain_clock.now()})
    Activity.objects.create(league=league, team=team, actor=actor, kind='trade_listing',
        description=f'{team.name} listed {player.first_name} {player.last_name} on the trade block.')
    return listing


@transaction.atomic
def withdraw(team, player_id, *, actor):
    league = services._lock(team.league)
    team = Team.objects.select_related('league').get(pk=team.pk, league=league)
    team.league = league
    _owner(team, actor)
    if type(player_id) is not int:
        raise ValidationError('Choose a listed player.')
    return TradeListing.objects.filter(league=league, team=team, player_id=player_id).update(active=False)


@transaction.atomic
def update_needs(team, *, actor, positions, note=''):
    league = services._lock(team.league)
    team = Team.objects.select_related('league').get(pk=team.pk, league=league)
    team.league = league
    _owner(team, actor)
    if not isinstance(positions, list) or len(positions) > 4 or any(pos not in POSITIONS for pos in positions) or len(set(positions)) != len(positions):
        raise ValidationError('Choose valid positions without repeats.')
    if not isinstance(note, str) or len(note.strip()) > 280:
        raise ValidationError('Trade notes must be 280 characters or fewer.')
    return TradeNeed.objects.update_or_create(team=team,
        defaults={'positions': positions, 'note': note.strip(), 'updated_at': domain_clock.now()})[0]
