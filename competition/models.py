import secrets
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone
from fantasy_baseball import clock as domain_clock


SLOT_LIMITS = {'C': 1, 'IF': 4, 'OF': 3, 'DH': 1, 'P': 5, 'BN': 4}
SLOT_ELIGIBLE = {'C': {'C'}, 'IF': {'IF'}, 'OF': {'OF'}, 'DH': {'C', 'IF', 'OF'}, 'P': {'P'}, 'BN': {'C', 'IF', 'OF', 'P'}}
SLOT_CHOICES = [(key, key) for key in SLOT_LIMITS]


def default_scoring():
    return {'single': '1', 'double': '2', 'triple': '3', 'hr': '4', 'rbi': '1',
            'run': '1', 'bb': '1', 'sb': '2', 'cs': '-1', 'hbp': '1',
            'so_hitting': '-0.5', 'ip_out': '1', 'so_pitching': '2',
            'win': '5', 'loss': '-3', 'save_pts': '5', 'er': '-1',
            'hit_against': '-0.5', 'bb_pitching': '-0.5', 'coach_win': '5'}


def validate_scoring(value):
    if not isinstance(value, dict) or set(value) != set(default_scoring()):
        raise ValidationError('Provide a point value for each scoring category.')
    for key, raw in value.items():
        try:
            points = Decimal(str(raw))
        except (InvalidOperation, ValueError, TypeError):
            raise ValidationError(f'Invalid point value for {key}.')
        if not points.is_finite() or abs(points) > 1000 or points.as_tuple().exponent < -2:
            raise ValidationError(f'{key} must be between -1000 and 1000 with at most two decimal places.')


def invitation_token():
    return secrets.token_urlsafe(32)


class LoginThrottle(models.Model):
    key = models.CharField(max_length=64, unique=True)
    failures = models.PositiveIntegerField(default=0)
    window_started = models.DateTimeField(default=timezone.now)


class League(models.Model):
    STATUS_CHOICES = [('setup', 'Setup'), ('drafting', 'Drafting'), ('active', 'Active')]
    VISIBILITY_CHOICES = [('private', 'Private'), ('public', 'Public')]
    name = models.CharField(max_length=100)
    sport = models.CharField(max_length=10, choices=[('baseball', 'Baseball'), ('softball', 'Softball')], default='baseball')
    season = models.PositiveSmallIntegerField(validators=[MinValueValidator(2000), MaxValueValidator(2100)])
    commissioner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='commissioned_leagues')
    conferences = models.ManyToManyField('league.Conference', related_name='fantasy_leagues')
    roster_size = models.PositiveSmallIntegerField(default=18, validators=[MinValueValidator(1), MaxValueValidator(18)])
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='setup')
    visibility = models.CharField(max_length=7, choices=VISIBILITY_CHOICES, default='private', db_index=True)
    max_teams = models.PositiveSmallIntegerField(default=12, validators=[MinValueValidator(2), MaxValueValidator(32)])
    scoring = models.JSONField(default=default_scoring, validators=[validate_scoring])
    revision = models.PositiveIntegerField(default=0, editable=False)
    created_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        ordering = ['name', 'pk']
        constraints = [models.CheckConstraint(condition=Q(roster_size__gte=1, roster_size__lte=18), name='competition_valid_roster_size'),
                       models.CheckConstraint(condition=Q(max_teams__gte=2, max_teams__lte=32), name='competition_valid_team_capacity'),
                       models.CheckConstraint(condition=Q(visibility__in=['private', 'public']), name='competition_valid_visibility')]

    def __str__(self):
        return self.name


class Team(models.Model):
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='teams')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='fantasy_teams')
    name = models.CharField(max_length=100)
    created_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        ordering = ['name', 'pk']
        constraints = [models.UniqueConstraint(fields=['league', 'owner'], name='competition_one_team_per_user'),
                       models.UniqueConstraint(fields=['league', 'name'], name='competition_unique_team_name')]

    def __str__(self):
        return self.name


class Invitation(models.Model):
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='invitations')
    token = models.CharField(max_length=64, default=invitation_token, unique=True)
    expires_at = models.DateTimeField()
    max_uses = models.PositiveSmallIntegerField(default=1, null=True, blank=True)
    uses = models.PositiveSmallIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.CheckConstraint(condition=Q(max_uses__isnull=True) | (Q(max_uses__gte=1) & Q(uses__lte=models.F('max_uses'))), name='competition_invitation_uses')]

    @property
    def is_valid(self):
        return self.expires_at > domain_clock.now() and (self.max_uses is None or self.uses < self.max_uses)


class RosterEntry(models.Model):
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='roster_entries')
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='roster')
    player = models.ForeignKey('league.Player', on_delete=models.PROTECT, related_name='competition_rosters')
    slot_type = models.CharField(max_length=3, choices=SLOT_CHOICES)
    slot_number = models.PositiveSmallIntegerField(default=1)
    acquired_at = models.DateTimeField(default=domain_clock.now)
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['slot_type', 'slot_number', 'pk']
        constraints = [models.UniqueConstraint(fields=['league', 'player'], condition=Q(released_at__isnull=True), name='competition_player_owned_once'),
                       models.UniqueConstraint(fields=['team', 'slot_type', 'slot_number'], condition=Q(released_at__isnull=True), name='competition_unique_live_slot'),
                       models.CheckConstraint(condition=Q(released_at__isnull=True) | Q(released_at__gte=models.F('acquired_at')), name='competition_roster_dates')]

    @property
    def slot_label(self):
        return self.slot_type if self.slot_type in ('C', 'DH') else f'{self.slot_type}{self.slot_number}'

    def clean(self):
        if self.team_id and self.league_id != self.team.league_id:
            raise ValidationError('Roster team must belong to this league.')
        if self.player_id and self.slot_type not in SLOT_ELIGIBLE:
            raise ValidationError('Invalid roster slot.')
        if self.player_id and self.player.position not in SLOT_ELIGIBLE.get(self.slot_type, set()):
            raise ValidationError('This player is not eligible for that slot.')
        if self.slot_number < 1 or self.slot_number > SLOT_LIMITS.get(self.slot_type, 0):
            raise ValidationError('Invalid roster slot number.')


class Draft(models.Model):
    STATUS_CHOICES = [('pending', 'Pending'), ('live', 'Live'), ('paused', 'Paused'), ('complete', 'Complete')]
    league = models.OneToOneField(League, on_delete=models.CASCADE, related_name='draft')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    rounds = models.PositiveSmallIntegerField(default=18)
    current_pick = models.PositiveIntegerField(default=1)
    order = models.JSONField(default=list)
    started_at = models.DateTimeField(null=True, blank=True)

    @property
    def on_clock_team_id(self):
        if not self.order or self.status == 'complete':
            return None
        round_index, position = divmod(self.current_pick - 1, len(self.order))
        return self.order[position if round_index % 2 == 0 else len(self.order) - 1 - position]

    @property
    def round_number(self):
        return (self.current_pick - 1) // len(self.order) + 1 if self.order else 1


class DraftPick(models.Model):
    draft = models.ForeignKey(Draft, on_delete=models.CASCADE, related_name='picks')
    number = models.PositiveIntegerField()
    round_number = models.PositiveSmallIntegerField()
    team = models.ForeignKey(Team, on_delete=models.PROTECT, related_name='draft_picks')
    player = models.ForeignKey('league.Player', on_delete=models.PROTECT, related_name='competition_draft_picks')
    created_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        ordering = ['number']
        constraints = [models.UniqueConstraint(fields=['draft', 'number'], name='competition_unique_draft_pick'),
                       models.UniqueConstraint(fields=['draft', 'player'], name='competition_unique_draft_player')]


class Week(models.Model):
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='weeks')
    number = models.PositiveSmallIntegerField()
    start_date = models.DateField()
    end_date = models.DateField()
    locked_at = models.DateTimeField(null=True, blank=True)
    excluded_dates = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ['number']
        constraints = [models.UniqueConstraint(fields=['league', 'number'], name='competition_unique_week'),
                       models.CheckConstraint(condition=Q(end_date__gte=models.F('start_date')), name='competition_week_dates')]

    def __str__(self):
        return f'Week {self.number}'


class Lineup(models.Model):
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='lineups')
    week = models.ForeignKey(Week, on_delete=models.CASCADE, related_name='lineups')
    player = models.ForeignKey('league.Player', on_delete=models.PROTECT, null=True, blank=True)
    slot_type = models.CharField(max_length=3, choices=SLOT_CHOICES)
    slot_number = models.PositiveSmallIntegerField()
    frozen = models.BooleanField(default=True)

    class Meta:
        ordering = ['slot_type', 'slot_number']
        constraints = [models.UniqueConstraint(fields=['team', 'week', 'slot_type', 'slot_number'], name='competition_unique_snapshot_slot'),
                       models.UniqueConstraint(fields=['team', 'week', 'player'], condition=Q(player__isnull=False), name='competition_unique_snapshot_player')]


class Matchup(models.Model):
    week = models.ForeignKey(Week, on_delete=models.CASCADE, related_name='matchups')
    home = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='home_matchups')
    away = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='away_matchups', null=True, blank=True)

    class Meta:
        ordering = ['week__number', 'pk']
        constraints = [models.UniqueConstraint(fields=['week', 'home'], name='competition_unique_home_matchup'),
                       models.UniqueConstraint(fields=['week', 'away'], condition=Q(away__isnull=False), name='competition_unique_away_matchup'),
                       models.CheckConstraint(condition=~Q(home=models.F('away')), name='competition_no_self_matchup')]


class Activity(models.Model):
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='activity')
    team = models.ForeignKey(Team, on_delete=models.SET_NULL, null=True, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    kind = models.CharField(max_length=30)
    description = models.TextField()
    created_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        ordering = ['-created_at', '-pk']


class Trade(models.Model):
    STATUS_CHOICES = [('pending', 'Pending'), ('accepted', 'Accepted'), ('denied', 'Denied'), ('cancelled', 'Cancelled')]
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='trades')
    sender = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='sent_trades')
    receiver = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='received_trades')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.CheckConstraint(condition=~Q(sender=models.F('receiver')), name='competition_no_self_trade')]


class TradeItem(models.Model):
    trade = models.ForeignKey(Trade, on_delete=models.CASCADE, related_name='items')
    player = models.ForeignKey('league.Player', on_delete=models.PROTECT, related_name='competition_trade_items')
    direction = models.CharField(max_length=7, choices=[('give', 'Give'), ('receive', 'Receive')])

    class Meta:
        constraints = [models.UniqueConstraint(fields=['trade', 'player'], name='competition_unique_trade_player')]


class StatDispute(models.Model):
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='disputes')
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='disputes')
    player = models.ForeignKey('league.Player', on_delete=models.PROTECT)
    game = models.ForeignKey('league.RealGame', on_delete=models.PROTECT)
    stat_type = models.CharField(max_length=10, choices=[('hitting', 'Hitting'), ('pitching', 'Pitching'), ('missing', 'Missing game')])
    proposed_data = models.JSONField(default=dict)
    message = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=[('pending', 'Pending'), ('approved', 'Approved'), ('denied', 'Denied'), ('cancelled', 'Cancelled')], default='pending')
    commissioner_note = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=domain_clock.now)

    class Meta:
        ordering = ['-created_at']


class StatOverride(models.Model):
    """League-local correction; source catalog remains shared and immutable here."""
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='stat_overrides')
    player = models.ForeignKey('league.Player', on_delete=models.PROTECT)
    game = models.ForeignKey('league.RealGame', on_delete=models.PROTECT)
    stat_type = models.CharField(max_length=10, choices=[('hitting', 'Hitting'), ('pitching', 'Pitching')])
    data = models.JSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['league', 'player', 'game', 'stat_type'], name='competition_unique_stat_override')]


class CoachRosterEntry(models.Model):
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='coach_roster_entries')
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='coach_roster')
    coach = models.ForeignKey('league.Coach', on_delete=models.PROTECT, related_name='competition_rosters')
    acquired_at = models.DateTimeField(default=domain_clock.now)
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['league', 'coach'], condition=Q(released_at__isnull=True), name='competition_coach_owned_once'),
                       models.UniqueConstraint(fields=['team'], condition=Q(released_at__isnull=True), name='competition_one_coach_per_team')]


class CoachLineup(models.Model):
    team = models.ForeignKey(Team, on_delete=models.CASCADE)
    week = models.ForeignKey(Week, on_delete=models.CASCADE, related_name='coach_lineups')
    coach = models.ForeignKey('league.Coach', on_delete=models.PROTECT, null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['team', 'week'], name='competition_unique_coach_snapshot')]


from .operations_models import LeaguePolicy, SiteAudit  # noqa: E402,F401
from .preparation import DraftQueueItem, WatchedPlayer  # noqa: E402,F401
from .catalog_requests import CatalogIssue  # noqa: E402,F401
from .community_models import Announcement, Notification, NotificationPreference, TradeListing, TradeNeed  # noqa: E402,F401
from .draft_clock_models import DraftClock  # noqa: E402,F401
from .waiver_models import WaiverSettings, WaiverAccount, WaiverRound, WaiverClaim  # noqa: E402,F401
from .playoff_models import PlayoffConfig, PlayoffTournament, PlayoffRound, PlayoffMatch  # noqa: E402,F401
from .stat_feed_models import SavedStatSearch, StatFeedAlert, StatFollow  # noqa: E402,F401
