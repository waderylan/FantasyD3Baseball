import datetime

from django import forms

from league.catalog_sources import CONFERENCES


class SetupForm(forms.Form):
    start_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    end_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    sports = forms.MultipleChoiceField(choices=[('baseball', 'Baseball'), ('softball', 'Softball')],
                                      widget=forms.CheckboxSelectMultiple)
    conferences = forms.MultipleChoiceField(choices=[(key, value['name']) for key, value in CONFERENCES.items()],
                                            widget=forms.CheckboxSelectMultiple)
    teams_per_league = forms.IntegerField(min_value=2, max_value=12, initial=4)
    roster_size = forms.IntegerField(min_value=1, max_value=18, initial=18, label='Players per team')
    seed = forms.IntegerField(min_value=0, max_value=2147483647, initial=2026)
    first_week_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}), label='First scoring Monday')
    regular_weeks = forms.IntegerField(min_value=1, max_value=40, initial=16)
    allow_partial_sources = forms.BooleanField(required=False, label='Continue with available rosters when a source fails')
    allow_unknown_positions = forms.BooleanField(required=False, label='Keep players with unlisted positions',
        help_text='These players stay unavailable for drafting.')
    include_roster_bios = forms.BooleanField(required=False, label='Read player biographies',
        help_text='Fetch individual player pages during roster discovery. This takes longer.')

    def __init__(self, *args, season=2026, **kwargs):
        self.season = season
        super().__init__(*args, **kwargs)

    def clean(self):
        data = super().clean()
        start, end, first = (data.get(key) for key in ('start_date', 'end_date', 'first_week_date'))
        if start and end and (start.year != self.season or end.year != self.season or start > end):
            raise forms.ValidationError(f'Choose ordered dates within {self.season}.')
        if first and (first.year != self.season or first.weekday() != 0 or (start and first <= start)):
            self.add_error('first_week_date', 'Choose a Monday after the draft date, within this season.')
        if first and data.get('regular_weeks') and (first + datetime.timedelta(weeks=data['regular_weeks'] + 1)).year != self.season:
            self.add_error('regular_weeks', 'Keep the scoring schedule within this season.')
        if not self.errors:
            from .workspaces import validate_config
            validate_config(season=self.season, **data)
        return data


class AdvanceForm(forms.Form):
    until = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}), label='Run through')


class ViewAsForm(forms.Form):
    user_id = forms.IntegerField(min_value=1, label='Manager')
