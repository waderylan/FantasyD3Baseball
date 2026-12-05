import datetime
from fantasy_baseball import clock as domain_clock

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth import get_user_model
from django.core.validators import MaxLengthValidator

from league.models import Conference, RealGame, GAME_STATUS_CHOICES


class CollegeGamesFilterForm(forms.Form):
    date_from = forms.DateField(required=False, label='From', widget=forms.DateInput(attrs={'type': 'date'}))
    date_to = forms.DateField(required=False, label='To', widget=forms.DateInput(attrs={'type': 'date'}))
    status = forms.ChoiceField(required=False, choices=[('', 'Current schedule'), *GAME_STATUS_CHOICES])

    def clean(self):
        data = super().clean()
        if data.get('date_from') and data.get('date_to') and data['date_from'] > data['date_to']:
            raise forms.ValidationError('The end date must be on or after the start date.')
        return data


class RegisterForm(UserCreationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('password1', 'password2'):
            self.fields[name].max_length = 4096
            self.fields[name].widget.attrs['maxlength'] = 4096
            self.fields[name].validators.append(MaxLengthValidator(4096))

    class Meta:
        model = get_user_model()
        fields = ('username', 'password1', 'password2')


class LeagueForm(forms.Form):
    name = forms.CharField(max_length=100, label='League name')
    team_name = forms.CharField(max_length=100, label='Your team name')
    sport = forms.ChoiceField(choices=[('baseball', 'Baseball'), ('softball', 'Softball')])
    season = forms.IntegerField(min_value=2020, max_value=2100, initial=domain_clock.current_year)
    conferences = forms.ModelMultipleChoiceField(queryset=Conference.objects.filter(is_sample=False), widget=forms.CheckboxSelectMultiple)
    roster_size = forms.IntegerField(min_value=1, max_value=18, initial=18,
                                    help_text='Up to 18 players: C, 4 IF, 3 OF, DH, 5 P, 4 bench.')
    visibility = forms.ChoiceField(choices=[('private', 'Private'), ('public', 'Public')], initial='private', required=False,
        help_text='Public leagues with open spots appear on the home page.')
    max_teams = forms.IntegerField(min_value=2, max_value=32, initial=12, required=False, label='Team limit')

    def clean_visibility(self):
        return self.cleaned_data['visibility'] or 'private'

    def clean_max_teams(self):
        return self.cleaned_data['max_teams'] or 12


class LeagueListingForm(forms.Form):
    visibility = forms.ChoiceField(choices=[('private', 'Private'), ('public', 'Public')], label='Who can join')
    max_teams = forms.IntegerField(min_value=2, max_value=32, label='Team limit')


class JoinForm(forms.Form):
    team_name = forms.CharField(max_length=100, label='Your team name')


class TeamSettingsForm(forms.Form):
    name = forms.CharField(max_length=100, label='Team name')


class InviteForm(forms.Form):
    max_uses = forms.IntegerField(min_value=1, max_value=100, required=False, label='People who can use this link',
        help_text='Leave blank for a shared link until the league fills up. Use 1 for a single-use invite.')
    days = forms.IntegerField(min_value=1, max_value=30, initial=7, label='Expires after (days)')


class ScheduleForm(forms.Form):
    start_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}), help_text='Monday of the first scoring week.')
    num_weeks = forms.IntegerField(min_value=1, max_value=52, initial=12, label='Weeks')


class DraftStartForm(forms.Form):
    rounds = forms.IntegerField(min_value=1, max_value=18, initial=18)
    order = forms.CharField(required=False, label='Draft order', help_text='Comma-separated team IDs. Leave blank to use the listed order.')

    def clean_order(self):
        raw = self.cleaned_data['order'].strip()
        if not raw:
            return None
        try:
            return [int(item.strip()) for item in raw.split(',')]
        except ValueError:
            raise forms.ValidationError('Enter team IDs separated by commas.')


class ScoringForm(forms.Form):
    def __init__(self, *args, scoring, **kwargs):
        super().__init__(*args, **kwargs)
        for key, value in scoring.items():
            self.fields[key] = forms.DecimalField(max_digits=8, decimal_places=2, min_value=-1000, max_value=1000,
                                                  label=key.replace('_', ' ').capitalize(), initial=value)


class ConferenceForm(forms.Form):
    conferences = forms.ModelMultipleChoiceField(queryset=Conference.objects.filter(is_sample=False), widget=forms.CheckboxSelectMultiple)


class TradeForm(forms.Form):
    receiver = forms.ChoiceField(label='Trade with')
    give = forms.MultipleChoiceField(widget=forms.CheckboxSelectMultiple, label='You send')
    receive = forms.MultipleChoiceField(widget=forms.CheckboxSelectMultiple, label='You receive')

    def __init__(self, *args, team, **kwargs):
        super().__init__(*args, **kwargs)
        others = team.league.teams.exclude(pk=team.pk)
        self.fields['receiver'].choices = [(other.pk, other.name) for other in others]
        self.fields['give'].choices = [(r.player_id, str(r.player)) for r in team.roster.filter(released_at__isnull=True).select_related('player')]
        self.fields['receive'].choices = [(r.player_id, f'{r.player} — {r.team.name}') for r in
            team.league.roster_entries.filter(released_at__isnull=True).exclude(team=team).select_related('player', 'team')]


class DisputeForm(forms.Form):
    player = forms.ModelChoiceField(queryset=None)
    game = forms.ModelChoiceField(queryset=RealGame.objects.none())
    message = forms.CharField(widget=forms.Textarea, max_length=4000, required=False, label='What needs correcting?')

    def __init__(self, *args, league, kind='hitting', **kwargs):
        from .services import eligible_players
        super().__init__(*args, **kwargs)
        self.kind = kind
        self.fields['player'].queryset = eligible_players(league)
        team_ids = eligible_players(league).values('real_team_id')
        from django.db.models import Q
        self.fields['game'].queryset = RealGame.objects.filter(Q(home_team_id__in=team_ids) | Q(away_team_id__in=team_ids), date__year=league.season).select_related('away_team', 'home_team')
        names = ['ab', 'runs', 'hits', 'doubles', 'triples', 'hr', 'rbi', 'bb', 'so', 'sb', 'cs', 'hbp'] if kind == 'hitting' else ['outs', 'hits', 'runs', 'er', 'bb', 'so', 'hr', 'win', 'loss', 'save_game']
        for name in names:
            if name == 'outs':
                self.fields['ip'] = forms.CharField(max_length=8, initial='0.0', label='IP',
                    help_text='Innings pitched. Use 6.2 for six innings and two outs.')
            elif name in {'win', 'loss', 'save_game'}:
                self.fields[name] = forms.BooleanField(required=False, label={'save_game': 'Save'}.get(name, name.capitalize()))
            else:
                self.fields[name] = forms.IntegerField(min_value=0, max_value=1000, initial=0, label=name.upper() if len(name) <= 3 else name.capitalize())

    def clean_ip(self):
        from league.sources import SourceError, parse_outs
        try:
            outs = parse_outs(self.cleaned_data['ip'])
            if outs > 1000:
                raise SourceError('IP exceeds the supported game total.')
            return outs
        except SourceError as exc:
            raise forms.ValidationError(str(exc))

    def stat_data(self):
        data = {key: value for key, value in self.cleaned_data.items() if key not in {'player', 'game', 'message', 'ip'}}
        if self.kind == 'pitching':
            data['outs'] = self.cleaned_data['ip']
        return data
