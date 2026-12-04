"""Private league inboxes and member-visible trade advertisements."""
from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import redirect
from django.views.decorators.http import require_POST, require_http_methods

from league.models import Player
from . import notifications, operations, trade_block
from .community_models import Announcement, Notification, NotificationPreference, TradeNeed
from .views import commissioner, error_message, member, posted_id, render_league


class PreferencesForm(forms.Form):
    draft = forms.BooleanField(required=False, label='Draft turns')
    trade = forms.BooleanField(required=False, label='Trade offers and results')
    lineup = forms.BooleanField(required=False, label='Lineup locks')
    announcement = forms.BooleanField(required=False, label='Commissioner announcements')


class AnnouncementForm(forms.Form):
    title = forms.CharField(max_length=120)
    body = forms.CharField(max_length=4000, widget=forms.Textarea, label='Announcement')


class ListingForm(forms.Form):
    player = forms.ModelChoiceField(queryset=Player.objects.none())
    note = forms.CharField(max_length=280, required=False, label='Trade note')

    def __init__(self, *args, team, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['player'].queryset = Player.objects.filter(
            competition_rosters__team=team, competition_rosters__league=team.league,
            competition_rosters__released_at__isnull=True).order_by('last_name', 'first_name')


class NeedForm(forms.Form):
    positions = forms.MultipleChoiceField(choices=[(pos, pos) for pos in trade_block.POSITIONS],
        required=False, widget=forms.CheckboxSelectMultiple, label='Positions wanted')
    note = forms.CharField(max_length=280, required=False, label='What are you looking for?')


@member
@require_http_methods(['GET', 'HEAD', 'POST'])
def inbox(request, league):
    if not operations.feature_enabled(league, 'notifications'):
        raise Http404('Notifications are disabled.')
    if getattr(request, 'demo_mode', False):
        return render_league(request, 'inbox', page=Notification.objects.filter(league=league, recipient=request.team.owner),
            announcements=Announcement.objects.filter(league=league), readonly=True)
    if request.team is None:
        raise Http404('Join this league to use its inbox.')
    preference = NotificationPreference.objects.filter(league=league, owner=request.user).first()
    preference_values = {key: getattr(preference, key, True) for key, _ in Notification.KINDS}
    preference_form = PreferencesForm(request.POST if request.POST.get('action') == 'preferences' else None,
                                     initial=preference_values)
    announcement_form = AnnouncementForm(request.POST if request.POST.get('action') == 'announce' else None)
    if request.method == 'POST':
        action = request.POST.get('action')
        try:
            if action == 'preferences' and preference_form.is_valid():
                notifications.update_preferences(league, actor=request.user, values=preference_form.cleaned_data)
                messages.success(request, 'Notification settings saved.')
                return redirect('competition:inbox', league_id=league.pk)
            elif action == 'announce':
                commissioner(request, league)
                if announcement_form.is_valid():
                    notifications.announce(league, actor=request.user, **announcement_form.cleaned_data)
                    messages.success(request, 'Announcement posted.')
                    return redirect('competition:inbox', league_id=league.pk)
            elif action not in {'preferences', 'announce'}:
                raise Http404
        except ValidationError as exc:
            error_message(request, exc)
    items = notifications.inbox_for(league, request.user)
    if request.GET.get('unread') == '1':
        items = items.filter(read_at__isnull=True)
    return render_league(request, 'inbox', page=Paginator(items, 30).get_page(request.GET.get('page')),
        unread_only=request.GET.get('unread') == '1', preferences_form=preference_form,
        announcement_form=announcement_form, announcements=Announcement.objects.filter(league=league)[:20])


@require_POST
@member
def read_notifications(request, league):
    notification_id = posted_id(request, 'notification_id') if request.POST.get('notification_id') else None
    try:
        notifications.mark_read(league, actor=request.user, notification_id=notification_id)
    except ValidationError as exc:
        error_message(request, exc)
    return redirect('competition:inbox', league_id=league.pk)


@member
@require_http_methods(['GET', 'HEAD', 'POST'])
def trade_board(request, league):
    if not operations.feature_enabled(league, 'trade_block') or not operations.feature_enabled(league, 'trades'):
        raise Http404('The trade block is disabled.')
    form = ListingForm(request.POST if request.POST.get('action') == 'list' else None, team=request.team) if request.team else None
    need = TradeNeed.objects.filter(team=request.team).first() if request.team else None
    need_form = NeedForm(request.POST if request.POST.get('action') == 'needs' else None,
        initial={'positions': need.positions if need else [], 'note': need.note if need else ''})
    if request.method == 'POST':
        if request.team is None:
            raise Http404
        action = request.POST.get('action')
        try:
            if action == 'list' and form.is_valid():
                trade_block.list_player(request.team, actor=request.user, **form.cleaned_data)
            elif action == 'needs' and need_form.is_valid():
                trade_block.update_needs(request.team, actor=request.user, **need_form.cleaned_data)
            elif action == 'withdraw':
                trade_block.withdraw(request.team, posted_id(request, 'player_id'), actor=request.user)
            elif action not in {'list', 'needs'}:
                raise Http404
            else:
                return render_league(request, 'trade_block', form=form, need_form=need_form,
                    listings=trade_block.listings(league), needs=TradeNeed.objects.filter(team__league=league).select_related('team'))
            messages.success(request, 'Trade block updated.')
            return redirect('competition:trade_block', league_id=league.pk)
        except ValidationError as exc:
            error_message(request, exc)
    return render_league(request, 'trade_block', form=form, need_form=need_form,
        listings=trade_block.listings(league), needs=TradeNeed.objects.filter(team__league=league).select_related('team'))
