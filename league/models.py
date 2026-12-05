from django.db import models
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from .catalog_keys import ConferenceManager, MembershipManager, PlayerManager, RealTeamManager


class Conference(models.Model):
    objects = ConferenceManager()
    name = models.CharField(max_length=150, unique=True)
    slug = models.SlugField(unique=True)
    website_url = models.URLField(max_length=500)
    calendar_url = models.URLField(max_length=500, blank=True)
    softball_calendar_url = models.URLField(max_length=500, blank=True)
    roster_directory_url = models.URLField(max_length=500, blank=True)
    adapter = models.CharField(max_length=30, default='sidearm')
    is_sample = models.BooleanField(default=False)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    def natural_key(self):
        return (self.slug,)


class RealTeam(models.Model):
    objects = RealTeamManager()
    name = models.CharField(max_length=100)
    abbreviation = models.CharField(max_length=10)
    sport = models.CharField(max_length=10, choices=[('baseball', 'Baseball'), ('softball', 'Softball')], default='baseball')
    logo_url = models.URLField(max_length=500, blank=True)
    conference = models.ForeignKey(
        Conference, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='teams',
    )
    roster_url = models.URLField(max_length=500, blank=True)
    aliases = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['name', 'sport'], name='real_team_name_per_sport'),
            models.UniqueConstraint(fields=['abbreviation', 'sport'], name='real_team_abbr_per_sport'),
        ]

    def __str__(self):
        return self.name

    def natural_key(self):
        return (self.abbreviation, self.sport)


class ConferenceMembership(models.Model):
    objects = MembershipManager()
    conference = models.ForeignKey(Conference, on_delete=models.CASCADE, related_name='memberships')
    team = models.ForeignKey(RealTeam, on_delete=models.CASCADE, related_name='conference_memberships')
    season = models.PositiveSmallIntegerField(db_index=True)
    sport = models.CharField(max_length=10, choices=[('baseball', 'Baseball'), ('softball', 'Softball')], default='baseball')
    source_url = models.URLField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['team', 'season'], name='team_conference_per_season')]

    def natural_key(self):
        return (*self.team.natural_key(), self.season)


POSITION_CHOICES = [
    ('C',  'Catcher'),
    ('IF', 'Infield'),
    ('OF', 'Outfield'),
    ('P',  'Pitcher'),
    ('UNK', 'Position pending'),
]

CLASS_YEAR_CHOICES = [
    ('FY', 'First Year'),
    ('SO', 'Sophomore'),
    ('JR', 'Junior'),
    ('SR', 'Senior'),
    ('GR', 'Grad'),
    ('N/A', 'N/A'),
]

PITCHING_POSITIONS = {'P'}


class Player(models.Model):
    objects = PlayerManager()
    first_name = models.CharField(max_length=50)
    last_name = models.CharField(max_length=50)
    season = models.PositiveSmallIntegerField(default=2026, db_index=True)
    source_id = models.CharField(max_length=150, blank=True)
    source_url = models.URLField(max_length=500, blank=True)
    photo_url = models.URLField(max_length=500, blank=True)
    position = models.CharField(max_length=10, choices=POSITION_CHOICES)
    class_year = models.CharField(max_length=5, blank=True, default='',
                                  choices=CLASS_YEAR_CHOICES)
    real_team = models.ForeignKey(
        RealTeam, on_delete=models.CASCADE, related_name='players'
    )

    class Meta:
        ordering = ['last_name', 'first_name']
        constraints = [
            models.UniqueConstraint(
                fields=['real_team', 'season', 'source_id'],
                condition=~models.Q(source_id=''),
                name='unique_player_source_per_team_season',
            ),
        ]

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.position})"

    def natural_key(self):
        return (*self.real_team.natural_key(), self.season, self.source_id, self.first_name, self.last_name)

    @property
    def is_pitcher(self):
        return self.position in PITCHING_POSITIONS


class PlayerProfileManager(models.Manager):
    def get_by_natural_key(self, abbreviation, sport, season, source_id, first_name, last_name):
        try:
            player = Player.objects.get_by_natural_key(abbreviation, sport, season, source_id, first_name, last_name)
        except Player.DoesNotExist as exc:
            raise self.model.DoesNotExist from exc
        return self.get(player=player)


class PlayerProfile(models.Model):
    """Published roster details for one stable, school-and-season player record."""

    objects = PlayerProfileManager()
    player = models.OneToOneField(Player, on_delete=models.CASCADE, related_name='profile')
    height_inches = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(36), MaxValueValidator(100)])
    weight_lbs = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(40), MaxValueValidator(600)])
    hometown = models.CharField(max_length=200, blank=True)
    high_school = models.CharField(max_length=200, blank=True)
    roster_position = models.CharField(max_length=80, blank=True)
    bio = models.TextField(blank=True)
    source_url = models.URLField(max_length=500, blank=True)
    source_sha256 = models.CharField(max_length=64, blank=True)
    source_fields = models.JSONField(default=dict, blank=True)
    retrieved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(height_inches__isnull=True) |
                models.Q(height_inches__gte=36, height_inches__lte=100), name='profile_height_range'),
            models.CheckConstraint(condition=models.Q(weight_lbs__isnull=True) |
                models.Q(weight_lbs__gte=40, weight_lbs__lte=600), name='profile_weight_range'),
        ]

    def __str__(self):
        return f'{self.player.first_name} {self.player.last_name} ({self.player.season})'

    def natural_key(self):
        return self.player.natural_key()

    natural_key.dependencies = ['league.player']


class RealGame(models.Model):
    date = models.DateField()
    home_team = models.ForeignKey(
        RealTeam, on_delete=models.CASCADE, related_name='home_games'
    )
    away_team = models.ForeignKey(
        RealTeam, on_delete=models.CASCADE, related_name='away_games'
    )
    game_number = models.PositiveSmallIntegerField(default=1,
        help_text='1 for single game or first game of doubleheader, 2 for second game')
    source_url = models.URLField(max_length=500, null=True, blank=True, unique=True,
        help_text='Box score URL this game was scraped from')
    winner = models.ForeignKey(
        RealTeam, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='wins'
    )

    class Meta:
        ordering = ['-date', 'game_number']
        unique_together = ['date', 'home_team', 'away_team', 'game_number']

    def __str__(self):
        suffix = f' (G{self.game_number})' if self.game_number > 1 else ''
        return f"{self.away_team.abbreviation} @ {self.home_team.abbreviation} ({self.date}){suffix}"


class HittingGameLog(models.Model):
    player = models.ForeignKey(
        Player, on_delete=models.CASCADE, related_name='hitting_logs'
    )
    game = models.ForeignKey(
        RealGame, on_delete=models.CASCADE, related_name='hitting_logs'
    )
    ab = models.PositiveIntegerField(default=0, verbose_name='AB')
    runs = models.PositiveIntegerField(default=0, verbose_name='R')
    hits = models.PositiveIntegerField(default=0, verbose_name='H')
    doubles = models.PositiveIntegerField(default=0, verbose_name='2B')
    triples = models.PositiveIntegerField(default=0, verbose_name='3B')
    hr = models.PositiveIntegerField(default=0, verbose_name='HR')
    rbi = models.PositiveIntegerField(default=0, verbose_name='RBI')
    bb = models.PositiveIntegerField(default=0, verbose_name='BB')
    so = models.PositiveIntegerField(default=0, verbose_name='SO')
    sb = models.PositiveIntegerField(default=0, verbose_name='SB')
    cs = models.PositiveIntegerField(default=0, verbose_name='CS')
    hbp = models.PositiveIntegerField(default=0, verbose_name='HBP')
    # Optional published statistics: NULL means the source did not establish it.
    sac_flies = models.PositiveIntegerField(null=True, blank=True, verbose_name='SF')
    sac_bunts = models.PositiveIntegerField(null=True, blank=True, verbose_name='SH')
    strikeouts_looking = models.PositiveIntegerField(null=True, blank=True, verbose_name='KL')
    grounded_into_double_plays = models.PositiveIntegerField(null=True, blank=True, verbose_name='GDP')
    putouts = models.PositiveIntegerField(null=True, blank=True, verbose_name='PO')
    assists = models.PositiveIntegerField(null=True, blank=True, verbose_name='A')
    errors = models.PositiveIntegerField(null=True, blank=True, verbose_name='E')
    plate_appearances = models.PositiveIntegerField(null=True, blank=True, verbose_name='PA')
    entered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ['player', 'game']
        ordering = ['-game__date']

    def __str__(self):
        return f"{self.player} - {self.game}"

    @property
    def singles(self):
        return self.hits - self.doubles - self.triples - self.hr


class PitchingGameLog(models.Model):
    player = models.ForeignKey(
        Player, on_delete=models.CASCADE, related_name='pitching_logs'
    )
    game = models.ForeignKey(
        RealGame, on_delete=models.CASCADE, related_name='pitching_logs'
    )
    outs = models.PositiveIntegerField(default=0, verbose_name='Outs',
                                       help_text='Total outs recorded (IP stored as outs)')
    hits = models.PositiveIntegerField(default=0, verbose_name='H')
    runs = models.PositiveIntegerField(default=0, verbose_name='R')
    er = models.PositiveIntegerField(default=0, verbose_name='ER')
    bb = models.PositiveIntegerField(default=0, verbose_name='BB')
    so = models.PositiveIntegerField(default=0, verbose_name='SO')
    hr = models.PositiveIntegerField(default=0, verbose_name='HR')
    win = models.BooleanField(default=False, verbose_name='W')
    loss = models.BooleanField(default=False, verbose_name='L')
    save_game = models.BooleanField(default=False, verbose_name='SV')
    batters_faced = models.PositiveIntegerField(null=True, blank=True, verbose_name='BF')
    hit_batters = models.PositiveIntegerField(null=True, blank=True, verbose_name='HBP')
    intentional_walks = models.PositiveIntegerField(null=True, blank=True, verbose_name='IBB')
    wild_pitches = models.PositiveIntegerField(null=True, blank=True, verbose_name='WP')
    balks = models.PositiveIntegerField(null=True, blank=True, verbose_name='BK')
    groundouts = models.PositiveIntegerField(null=True, blank=True, verbose_name='GO')
    flyouts = models.PositiveIntegerField(null=True, blank=True, verbose_name='FO')
    pitches = models.PositiveIntegerField(null=True, blank=True, verbose_name='NP')
    strikes = models.PositiveIntegerField(null=True, blank=True, verbose_name='Strikes')
    entered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ['player', 'game']
        ordering = ['-game__date']

    def __str__(self):
        return f"{self.player} - {self.game}"

    @property
    def ip_display(self):
        full = self.outs // 3
        remainder = self.outs % 3
        return f"{full}.{remainder}"


class Coach(models.Model):
    kind = models.CharField(max_length=7, choices=[('person', 'Person'), ('program', 'Coaching staff')], default='person')
    first_name = models.CharField(max_length=100, blank=True)
    last_name = models.CharField(max_length=100, blank=True)
    real_team = models.ForeignKey(RealTeam, on_delete=models.CASCADE, related_name='coaches')

    class Meta:
        ordering = ['last_name', 'first_name']
        constraints = [
            models.UniqueConstraint(fields=['real_team'], condition=models.Q(kind='program'), name='one_program_coaching_slot'),
            models.CheckConstraint(condition=models.Q(kind__in=['person', 'program']), name='coach_valid_identity_kind'),
            models.CheckConstraint(condition=models.Q(kind='person') | models.Q(first_name='', last_name=''), name='program_coach_has_no_person_name'),
        ]

    @property
    def display_name(self):
        return 'Coaching staff' if self.kind == 'program' else f'{self.first_name} {self.last_name}'.strip()

    def clean(self):
        super().clean()
        if self.kind == 'program' and (self.first_name or self.last_name):
            raise ValidationError('A school coaching slot does not have a person name.')
        if self.kind == 'person' and not (self.first_name.strip() and self.last_name.strip()):
            raise ValidationError('A named coach needs a first and last name.')

    def __str__(self):
        return f'{self.display_name} ({self.real_team})'


GAME_STATUS_CHOICES = [
    ('UPCOMING',  'Upcoming'),
    ('FINAL',     'Final'),
    ('POSTPONED', 'Postponed'),
    ('CANCELLED', 'Cancelled'),
    ('IN_PROGRESS', 'In progress'),
    ('SUSPENDED', 'Suspended'),
    ('REMOVED', 'Removed from source'),
]


class ScheduledGame(models.Model):
    sport = models.CharField(max_length=10, choices=[('baseball', 'Baseball'), ('softball', 'Softball')], default='baseball')
    conference = models.ForeignKey(
        Conference, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='scheduled_games',
    )
    game_number = models.PositiveSmallIntegerField(default=1)
    date            = models.DateField()
    away_team_name  = models.CharField(max_length=150)
    home_team_name  = models.CharField(max_length=150)
    game_time       = models.CharField(max_length=30, blank=True, default='')
    away_score      = models.IntegerField(null=True, blank=True)
    home_score      = models.IntegerField(null=True, blank=True)
    status          = models.CharField(max_length=12, choices=GAME_STATUS_CHOICES, default='UPCOMING')
    source_event_id = models.CharField(max_length=200, unique=True)
    box_score_url   = models.URLField(max_length=500, blank=True, default='')
    source_url = models.URLField(max_length=1200, blank=True, default='')
    source_timezone = models.CharField(max_length=40, blank=True, default='')
    start_time_utc = models.DateTimeField(null=True, blank=True)
    source_details = models.JSONField(default=dict, blank=True)
    last_updated    = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['date', 'game_time', 'id']

    def __str__(self):
        return f"{self.away_team_name} @ {self.home_team_name} ({self.date})"


class PlayerCareerSeason(models.Model):
    """Source-published annual totals; never substitutes for dated game logs."""
    player = models.ForeignKey(Player, on_delete=models.PROTECT, related_name='career_seasons')
    season = models.PositiveSmallIntegerField()
    source_player_id = models.CharField(max_length=150, blank=True)
    publisher = models.CharField(max_length=20)
    school_name = models.CharField(max_length=150, blank=True)
    hitting = models.JSONField(default=dict, blank=True)
    pitching = models.JSONField(default=dict, blank=True)
    fielding = models.JSONField(default=dict, blank=True)
    raw_data = models.JSONField(default=dict)
    identity_evidence = models.JSONField(default=dict)
    source_url = models.URLField(max_length=1000)
    bio_source_url = models.URLField(max_length=1000)
    source_sha256 = models.CharField(max_length=64)
    bio_sha256 = models.CharField(max_length=64)
    retrieved_at = models.DateTimeField()

    class Meta:
        ordering = ['-season', 'player_id']
        constraints = [models.UniqueConstraint(fields=['player', 'season'], name='league_unique_career_season'),
            models.CheckConstraint(condition=models.Q(season__gte=1900, season__lte=2200), name='league_career_season_range')]


class PlayerCareerLink(models.Model):
    """Audited evidence associates existing school/season IDs without replacing them."""
    player = models.ForeignKey(Player, on_delete=models.PROTECT, related_name='career_links_from')
    other_player = models.ForeignKey(Player, on_delete=models.PROTECT, related_name='career_links_to')
    source_url = models.URLField(max_length=1000)
    source_sha256 = models.CharField(max_length=64)
    evidence = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['player', 'other_player'], name='league_unique_career_link'),
            models.CheckConstraint(condition=models.Q(player__lt=models.F('other_player')), name='league_ordered_career_link')]

    def clean(self):
        if self.player_id and self.other_player_id:
            if self.player_id >= self.other_player_id:
                raise ValidationError('Career link IDs must be distinct and ordered.')
            if self.player.real_team.sport != self.other_player.real_team.sport:
                raise ValidationError('Career identities must have the same sport.')
            if self.player.season == self.other_player.season:
                raise ValidationError('A career cannot contain two roster identities for the same season.')
