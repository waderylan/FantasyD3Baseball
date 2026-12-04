from django import forms

from .models import Team, Week
from .playoff_models import TIEBREAKERS


class ReasonForm(forms.Form):
    reason = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={'rows': 2}), label='Reason')


class PlayoffConfigForm(ReasonForm):
    size = forms.TypedChoiceField(choices=[(n, f'{n} teams') for n in (2, 4, 6, 8)], coerce=int)
    regular_end = forms.ModelChoiceField(queryset=Week.objects.none(), label='Last regular-season week')
    start_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}), label='First playoff week starts')

    def __init__(self, *args, league, config=None, **kwargs):
        initial = kwargs.setdefault('initial', {})
        if config:
            initial.update(size=config.size, regular_end=config.regular_end_id, start_date=config.start_date)
        super().__init__(*args, **kwargs)
        self.fields['regular_end'].queryset = league.weeks.filter(start_date__year=league.season, playoff_round__isnull=True)
        rules = config.tiebreakers if config else ['points_for', 'head_to_head']
        for position in range(4):
            self.fields[f'tiebreaker_{position + 1}'] = forms.ChoiceField(
                choices=[('', 'No further rule'), *TIEBREAKERS], required=False,
                label=f'Seeding tiebreaker {position + 1}', initial=rules[position] if position < len(rules) else '')

    def clean(self):
        data = super().clean()
        rules = [data.get(f'tiebreaker_{position}') for position in range(1, 5) if data.get(f'tiebreaker_{position}')]
        if len(rules) != len(set(rules)):
            raise forms.ValidationError('Choose each tiebreaker once.')
        data['tiebreakers'] = rules
        return data


class GenerateBracketForm(ReasonForm):
    def __init__(self, *args, league, size, **kwargs):
        super().__init__(*args, **kwargs)
        self.size = size
        for seed in range(1, size + 1):
            self.fields[f'seed_{seed}'] = forms.ModelChoiceField(queryset=league.teams.all(), required=False,
                label=f'Seed {seed}', empty_label='Use the configured ranking')

    def clean(self):
        data = super().clean()
        teams = [data.get(f'seed_{seed}') for seed in range(1, self.size + 1)]
        chosen = [team.pk for team in teams if team]
        if chosen and (len(chosen) != self.size or len(set(chosen)) != self.size):
            raise forms.ValidationError('Choose a different team for every seed, or leave all seeds automatic.')
        data['seed_order'] = chosen or None
        return data


class ResolveTieForm(ReasonForm):
    winner = forms.ModelChoiceField(queryset=Team.objects.none(), label='Advancing team')

    def __init__(self, *args, league, match, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['winner'].queryset = league.teams.filter(pk__in=[match.home_id, match.away_id])
