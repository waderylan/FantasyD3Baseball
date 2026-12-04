"""Commissioner timer settings. Viewing the draft never processes a turn."""
from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from .draft_clock import configure_clock, enabled
from .models import DraftClock
from .views import commissioner, member


class ClockForm(forms.Form):
    timeout_seconds = forms.IntegerField(min_value=0, max_value=3600, label='Seconds per pick',
        help_text='Use 0 for no timer, or 15-3600 seconds. Saving gives the current pick a fresh timer.')

    def clean_timeout_seconds(self):
        value = self.cleaned_data['timeout_seconds']
        if 0 < value < 15:
            raise forms.ValidationError('Use 0 or at least 15 seconds.')
        return value


def clock_context(league):
    clock = DraftClock.objects.filter(league=league).first()
    return {'pick_clock': clock, 'clock_enabled': enabled(league),
            'clock_form': ClockForm(initial={'timeout_seconds': clock.timeout_seconds if clock else 0})}


@require_POST
@member
def clock_settings(request, league):
    commissioner(request, league)
    form = ClockForm(request.POST)
    if form.is_valid():
        try:
            configure_clock(league, actor=request.user, **form.cleaned_data)
            messages.success(request, 'Draft timer saved.')
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
    else:
        messages.error(request, ' '.join(str(error) for errors in form.errors.values() for error in errors))
    return redirect('competition:draft', league_id=league.pk)
