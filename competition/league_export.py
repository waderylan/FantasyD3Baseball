"""Export league-visible feature state without other managers' preparation."""
from . import operations, trade_block
from .models import CoachLineup, CoachRosterEntry, Draft, DraftPick, DraftClock, StatOverride
from .community_models import Announcement, TradeNeed
from .operations_models import default_features
from .playoff_models import PlayoffConfig, PlayoffMatch, PlayoffRound, PlayoffTournament
from .waiver_models import WaiverAccount, WaiverClaim, WaiverRound, WaiverSettings


def _coach_rows(queryset, fields):
    rows = []
    for item in queryset.select_related('coach__real_team'):
        row = {field: getattr(item, field) for field in fields}
        coach = item.coach
        row.update(coach_kind=coach.kind if coach else None, coach_display_name=coach.display_name if coach else None,
                   school_id=coach.real_team_id if coach else None, school_name=coach.real_team.name if coach else None)
        rows.append(row)
    return rows


def feature_state(league, *, actor):
    """The caller must already require commissioner access to this league."""
    policy = operations.policy_for(league)
    return {
        'status': league.status, 'roster_size': league.roster_size,
        'features': {**default_features(), **(policy.features if policy else {})},
        'draft': Draft.objects.filter(league=league).values('status', 'rounds', 'current_pick', 'order', 'started_at').first(),
        'draft_picks': list(DraftPick.objects.filter(draft__league=league).values('number', 'round_number', 'team_id', 'player_id', 'created_at')),
        'draft_clock': DraftClock.objects.filter(league=league).values('timeout_seconds', 'deadline', 'remaining_seconds', 'pick_number').first(),
        'coaches': _coach_rows(CoachRosterEntry.objects.filter(league=league), ('team_id', 'coach_id', 'acquired_at', 'released_at')),
        'coach_lineups': _coach_rows(CoachLineup.objects.filter(week__league=league), ('team_id', 'week_id', 'coach_id')),
        'stat_overrides': list(StatOverride.objects.filter(league=league).values('player_id', 'game_id', 'stat_type', 'data')),
        'playoffs': {
            'configuration': PlayoffConfig.objects.filter(league=league).values('size', 'regular_end_id', 'start_date', 'tiebreakers').first(),
            'tournaments': list(PlayoffTournament.objects.filter(league=league).values('id', 'season', 'size', 'seeding', 'standings_snapshot', 'rules', 'champion_id', 'completed_at')),
            'rounds': list(PlayoffRound.objects.filter(tournament__league=league).values('id', 'tournament_id', 'number', 'week_id')),
            'matches': list(PlayoffMatch.objects.filter(round__tournament__league=league).values('round_id', 'position', 'home_id', 'away_id', 'winner_id', 'state', 'home_points', 'away_points', 'frozen_at', 'score_snapshot', 'resolution_reason')),
        },
        'waivers': {
            'configuration': WaiverSettings.objects.filter(league=league).values('mode', 'initial_budget', 'timezone_name').first(),
            'rounds': list(WaiverRound.objects.filter(league=league).values('id', 'mode', 'closes_at', 'processed_at')),
            'priorities': list(WaiverAccount.objects.filter(league=league).values('team_id', 'priority')),
            'my_account': WaiverAccount.objects.filter(league=league, team__owner=actor).values('team_id', 'priority', 'remaining').first(),
            'my_claims': list(WaiverClaim.objects.filter(league=league, team__owner=actor, submitted_by=actor).values(
                'round_id', 'team_id', 'player_id', 'drop_player_id', 'rank', 'bid', 'status', 'reason', 'resolved_at')),
        },
        'trade_block': list(trade_block.listings(league).values('team_id', 'player_id', 'note', 'updated_at')),
        'trade_needs': list(TradeNeed.objects.filter(team__league=league).values('team_id', 'positions', 'note')),
        'announcements': list(Announcement.objects.filter(league=league).values('title', 'body', 'created_at')),
    }
