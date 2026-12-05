"""Private reports about shared catalog data. Reviews never edit source facts."""
import hashlib
import ipaddress
import json
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import URLValidator
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone
from fantasy_baseball import clock as domain_clock


def validate_source_url(value):
    """Validate syntax and literal addresses offline; ingestion rechecks DNS later."""
    error = ValidationError('Enter a public HTTP or HTTPS source URL.')
    if not isinstance(value, str) or not value or len(value) > 2000 or any(c.isspace() or ord(c) < 32 for c in value):
        raise error
    try:
        URLValidator(schemes=['http', 'https'])(value)
        parsed = urlsplit(value)
        host = (parsed.hostname or '').lower().rstrip('.')
        parsed.port  # Reject malformed or out-of-range ports without resolving DNS.
        if parsed.username or parsed.password:
            raise error
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if '.' not in host or host.endswith(('.localhost', '.local', '.internal', '.test', '.invalid', '.example', '.home', '.lan')):
                raise error
        else:
            if not address.is_global:
                raise error
    except (ValueError, ValidationError):
        raise error


class CatalogIssue(models.Model):
    KIND_CHOICES = [('missing_game', 'Missing game'), ('roster', 'Roster'), ('position', 'Position'), ('image', 'Image'), ('source', 'Source')]
    STATUS_CHOICES = [('pending', 'Pending'), ('resolved', 'Resolved'), ('denied', 'Denied'), ('cancelled', 'Cancelled')]
    league = models.ForeignKey('competition.League', on_delete=models.CASCADE, related_name='catalog_issues')
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='catalog_issues')
    team = models.ForeignKey('competition.Team', on_delete=models.SET_NULL, null=True, blank=True, related_name='catalog_issues')
    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    source_url = models.URLField(max_length=2000, validators=[validate_source_url])
    message = models.TextField(max_length=4000)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_catalog_issues')
    resolution = models.TextField(max_length=2000, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=domain_clock.now)
    fingerprint = models.CharField(max_length=64, editable=False)

    class Meta:
        app_label = 'competition'
        ordering = ['-created_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['league', 'fingerprint'], condition=Q(status='pending'), name='competition_unique_pending_catalog_issue')]

    def clean(self):
        if self.team_id and self.team.league_id != self.league_id:
            raise ValidationError('The reporting team must belong to this league.')


@transaction.atomic
def submit_catalog_issue(league, *, actor, kind, source_url, message):
    from . import services
    league = services._lock(league)
    services._member(league, actor)
    if kind not in dict(CatalogIssue.KIND_CHOICES):
        raise ValidationError('Choose a valid issue type.')
    source_url = services._text(source_url, 'Source URL', 2000)
    validate_source_url(source_url)
    message = services._text(message, 'Message', 4000)
    fingerprint = hashlib.sha256(json.dumps([kind, source_url, message], ensure_ascii=False).encode()).hexdigest()
    if CatalogIssue.objects.filter(league=league, fingerprint=fingerprint, status='pending').exists():
        raise ValidationError('This data issue is already pending in your league.')
    issue = CatalogIssue(league=league, submitted_by=actor, team=league.teams.filter(owner=actor).first(), kind=kind,
                         source_url=source_url, message=message, fingerprint=fingerprint)
    issue.full_clean()
    issue.save()
    return issue


@transaction.atomic
def cancel_catalog_issue(issue, *, actor):
    from . import services
    league = services._lock(issue.league)
    services._member(league, actor)
    issue = CatalogIssue.objects.select_for_update().get(pk=issue.pk, league=league)
    if issue.submitted_by_id != actor.pk:
        raise PermissionDenied('Only the reporter can cancel this issue.')
    if issue.status != 'pending':
        raise ValidationError('This issue is no longer pending.')
    issue.status = 'cancelled'
    issue.save(update_fields=['status'])
    return issue


@transaction.atomic
def review_catalog_issue(issue, *, actor, status, note):
    from . import operations, services
    operations._site_admin(actor)
    league = services._lock(issue.league)
    issue = CatalogIssue.objects.select_for_update().get(pk=issue.pk, league=league)
    if status not in {'resolved', 'denied'}:
        raise ValidationError('Choose resolved or denied.')
    note = operations._reason(note)
    if issue.status != 'pending':
        raise ValidationError('This issue is no longer pending.')
    before = {'issue_id': issue.pk, 'status': issue.status}
    issue.status, issue.resolution = status, note
    issue.reviewed_by, issue.reviewed_at = actor, domain_clock.now()
    issue.save(update_fields=['status', 'resolution', 'reviewed_by', 'reviewed_at'])
    # Keep the report and review private; do not copy either into league activity.
    from .models import SiteAudit
    SiteAudit.objects.create(league=league, actor=actor, action='catalog_issue_review', reason=note,
                             before=before, after={'issue_id': issue.pk, 'status': status})
    return issue
