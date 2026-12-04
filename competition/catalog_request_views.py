"""League-private data reports and the site administrator review queue."""
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from . import catalog_requests, services
from .catalog_requests import CatalogIssue, validate_source_url
from .management_views import site_admin
from .operations import policy_for
from .views import member, posted_id, render_league


class CatalogIssueForm(forms.Form):
    kind = forms.ChoiceField(choices=CatalogIssue.KIND_CHOICES, label='Issue type')
    source_url = forms.URLField(max_length=2000, validators=[validate_source_url], label='Official source URL', assume_scheme='https')
    message = forms.CharField(max_length=4000, widget=forms.Textarea, label='What is missing or incorrect?')


@member
@require_http_methods(['GET', 'POST'])
def catalog_issues(request, league):
    services._authenticated(request.user)
    policy = policy_for(league)
    if policy and policy.is_demo:
        raise PermissionDenied('Data reports are private to league members.')
    is_member = league.commissioner_id == request.user.pk or league.teams.filter(owner=request.user).exists()
    if not is_member:
        from .operations import _site_admin
        _site_admin(request.user)
    can_write = is_member and not (policy and (policy.archived_at or policy.suspended_at))
    form = CatalogIssueForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST':
        if not is_member:
            raise PermissionDenied('Inspection is read-only.')
        action = request.POST.get('action')
        if action == 'cancel':
            issue = get_object_or_404(CatalogIssue, league=league, pk=posted_id(request, 'issue_id'))
            try:
                catalog_requests.cancel_catalog_issue(issue, actor=request.user)
                messages.success(request, 'Data issue cancelled.')
            except ValidationError as exc:
                messages.error(request, ' '.join(exc.messages))
            return redirect('competition:catalog_issues', league_id=league.pk)
        if action != 'submit':
            from django.http import Http404
            raise Http404
        if form.is_valid():
            try:
                catalog_requests.submit_catalog_issue(league, actor=request.user, **form.cleaned_data)
                messages.success(request, 'Data issue reported.')
                return redirect('competition:catalog_issues', league_id=league.pk)
            except ValidationError as exc:
                form.add_error(None, exc)
    page = Paginator(CatalogIssue.objects.filter(league=league).select_related('submitted_by', 'team', 'reviewed_by'), 30).get_page(request.GET.get('page'))
    return render_league(request, 'catalog_issues', form=form, page=page, can_report=can_write)


@never_cache
@site_admin
@require_http_methods(['GET', 'POST'])
def catalog_issue_queue(request):
    if request.method == 'POST':
        issue = get_object_or_404(CatalogIssue.objects.select_related('league'), pk=posted_id(request, 'issue_id'))
        try:
            catalog_requests.review_catalog_issue(issue, actor=request.user, status=request.POST.get('status'), note=request.POST.get('note', ''))
            messages.success(request, 'Data issue reviewed.')
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
        return redirect('competition:catalog_issue_queue')
    status = request.GET.get('status', 'pending')
    if status not in dict(CatalogIssue.STATUS_CHOICES):
        status = 'pending'
    page = Paginator(CatalogIssue.objects.filter(status=status).select_related('league', 'submitted_by', 'reviewed_by'), 30).get_page(request.GET.get('page'))
    return render(request, 'competition/catalog_issue_queue.html', {'page': page, 'selected_status': status, 'statuses': CatalogIssue.STATUS_CHOICES, 'query': f'status={status}'})
