"""Plain waiver forms with explicit local-time conversion."""
import re
from datetime import timezone as datetime_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django import forms
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from league.models import Player
from .waiver_models import WaiverSettings


class WaiverDeadlineForm(forms.Form):
    mode = forms.ChoiceField(choices=WaiverSettings._meta.get_field('mode').choices, label='Method')
    initial_budget = forms.IntegerField(min_value=0, max_value=1000000, initial=100, label='Season budget (credits)')
    timezone_name = forms.CharField(max_length=64, initial='America/New_York', label='Timezone', help_text='IANA name, such as America/New_York.')
    closes_at = forms.CharField(label='Deadline', help_text='Local date and time: YYYY-MM-DD HH:MM. Include a UTC offset during a clock change.')

    def clean(self):
        data = super().clean()
        if not all(key in data for key in ('timezone_name', 'closes_at')):
            return data
        try:
            zone = ZoneInfo(data['timezone_name'])
        except (ZoneInfoNotFoundError, ValueError):
            self.add_error('timezone_name', 'Enter a valid IANA timezone.')
            return data
        raw = data['closes_at']
        try:
            deadline = parse_datetime(raw) if re.match(r'^\d{4}-\d\d-\d\d[T ]\d\d:\d\d', raw) else None
        except ValueError:
            deadline = None
        if deadline is None:
            self.add_error('closes_at', 'Enter a valid date and time: YYYY-MM-DD HH:MM.')
            return data
        if timezone.is_naive(deadline):
            first, second = deadline.replace(tzinfo=zone, fold=0), deadline.replace(tzinfo=zone, fold=1)
            if first.utcoffset() != second.utcoffset():
                self.add_error('closes_at', 'This local time is ambiguous or skipped. Include an explicit UTC offset.')
                return data
            deadline = first
        data['closes_at'] = deadline.astimezone(datetime_timezone.utc)
        return data


class WaiverClaimForm(forms.Form):
    player_id = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    bid = forms.IntegerField(min_value=0, initial=0, label='Bid (credits)')
    drop_player = forms.ModelChoiceField(queryset=Player.objects.none(), required=False, empty_label='Keep every player', label='Drop if claim succeeds')

    def __init__(self, *args, team, round, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['drop_player'].queryset = Player.objects.filter(competition_rosters__team=team, competition_rosters__released_at__isnull=True).order_by('last_name', 'first_name')
        if round.mode == 'rolling':
            self.fields['bid'].widget = forms.HiddenInput()
