"""Catalog reports retain league privacy and require audited meta review."""
import datetime
import io
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import include, path, reverse
from django.utils import timezone

from league.models import Conference, Player, RealGame, RealTeam
from . import catalog_requests as reports
from .catalog_request_urls import urlpatterns as report_patterns
from .models import Activity, CatalogIssue, League, LeaguePolicy, SiteAudit, Team
from .urls import urlpatterns as competition_patterns

urlpatterns = [path('', include((competition_patterns + report_patterns, 'competition'), namespace='competition'))]


@override_settings(ROOT_URLCONF=__name__)
class CatalogIssueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='commissioner')
        cls.member = users.objects.create_user(username='manager')
        cls.stranger = users.objects.create_user(username='outsider')
        cls.admin = users.objects.create_superuser(username='rwade', email='rwade@example.com', password='local-test')
        cls.staff = users.objects.create_user(username='staff', is_staff=True)
        cls.league = League.objects.create(name='Private league', season=2026, commissioner=cls.owner)
        cls.team = Team.objects.create(league=cls.league, owner=cls.member, name='Managers')
        cls.other = League.objects.create(name='Other league', season=2026, commissioner=cls.stranger)

    def submit(self, **kwargs):
        values = {'actor': self.member, 'kind': 'missing_game', 'source_url': 'https://athletics.example.edu/schedule', 'message': 'March 8 game is missing.'}
        values.update(kwargs)
        return reports.submit_catalog_issue(self.league, **values)

    def url(self, league=None):
        return reverse('competition:catalog_issues', args=[(league or self.league).pk])

    def test_member_and_commissioner_without_team_can_report_missing_games(self):
        with patch('socket.getaddrinfo', side_effect=AssertionError('No DNS in a report request')), patch('urllib.request.urlopen', side_effect=AssertionError('No fetch in a report request')):
            issue = self.submit()
            commissioner_issue = self.submit(actor=self.owner, kind='roster')
        self.assertEqual(issue.team, self.team)
        self.assertEqual(issue.submitted_by, self.member)
        self.assertIsNone(commissioner_issue.team)
        self.assertEqual(RealGame.objects.count(), 0)
        self.assertEqual(Activity.objects.count(), 0)

    def test_outsider_or_inspecting_superuser_cannot_submit(self):
        for actor in (self.stranger, self.staff, self.admin, None):
            with self.subTest(actor=actor), self.assertRaises(PermissionDenied):
                self.submit(actor=actor)
        self.assertFalse(CatalogIssue.objects.exists())

    def test_fresh_inactive_accounts_are_rejected(self):
        get_user_model().objects.filter(pk=self.member.pk).update(is_active=False)
        with self.assertRaises(PermissionDenied):
            self.submit()

    def test_invalid_payloads_do_not_create_reports(self):
        for values in ({'kind': 'invented'}, {'message': ''}, {'message': 'x' * 4001}, {'source_url': 'x' * 2001}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                self.submit(**values)
        self.assertFalse(CatalogIssue.objects.exists())

    def test_source_urls_reject_private_addresses_credentials_and_non_http(self):
        urls = ['file:///etc/passwd', 'https://localhost/a', 'http://127.0.0.1/a', 'http://10.0.0.2/a', 'http://169.254.169.254/a',
                'http://[::1]/a', 'https://user:secret@example.edu/a', 'https://server.local/a', 'https://example.edu:99999/a',
                'https://example.edu/ bad', 'javascript:alert(1)']
        for url in urls:
            with self.subTest(url=url), self.assertRaises(ValidationError):
                self.submit(source_url=url)
        self.assertFalse(CatalogIssue.objects.exists())
        self.assertEqual(self.submit(source_url='https://athletics.example.edu:8443/schedule').status, 'pending')

    def test_duplicate_pending_reports_are_prevented_and_terminal_report_can_be_resubmitted(self):
        first = self.submit(message='  Same source problem.  ')
        with self.assertRaises(ValidationError):
            self.submit(actor=self.owner, message='Same source problem.')
        with self.assertRaises(IntegrityError), transaction.atomic():
            CatalogIssue.objects.create(league=self.league, submitted_by=self.member, kind=first.kind, source_url=first.source_url,
                                        message=first.message, fingerprint=first.fingerprint)
        reports.cancel_catalog_issue(first, actor=self.member)
        self.assertEqual(self.submit(message='Same source problem.').status, 'pending')

    def test_only_reporter_can_cancel_pending_report(self):
        issue = self.submit()
        for actor in (self.owner, self.admin, self.stranger):
            with self.subTest(actor=actor), self.assertRaises(PermissionDenied):
                reports.cancel_catalog_issue(issue, actor=actor)
        reports.cancel_catalog_issue(issue, actor=self.member)
        with self.assertRaises(ValidationError):
            reports.cancel_catalog_issue(issue, actor=self.member)

    def test_member_writes_respect_demo_archive_and_suspension(self):
        issue = self.submit()
        for fields, error in (({'is_demo': True}, PermissionDenied), ({'archived_at': timezone.now()}, ValidationError), ({'suspended_at': timezone.now()}, ValidationError)):
            with self.subTest(fields=fields):
                policy = LeaguePolicy.objects.create(league=self.league, **fields)
                with self.assertRaises(error):
                    self.submit(kind='roster')
                with self.assertRaises(error):
                    reports.cancel_catalog_issue(issue, actor=self.member)
                policy.delete()

    def test_only_fresh_active_superuser_can_review(self):
        issue = self.submit()
        for actor in (self.member, self.owner, self.staff, self.stranger, None):
            with self.subTest(actor=actor), self.assertRaises(PermissionDenied):
                reports.review_catalog_issue(issue, actor=actor, status='resolved', note='Verified official source.')
        get_user_model().objects.filter(pk=self.admin.pk).update(is_superuser=False)
        with self.assertRaises(PermissionDenied):
            reports.review_catalog_issue(issue, actor=self.admin, status='resolved', note='Verified.')

    def test_review_requires_note_is_atomic_and_does_not_change_source_data(self):
        conference = Conference.objects.create(name='Official', slug='official')
        home = RealTeam.objects.create(name='School', abbreviation='SCH', conference=conference)
        away = RealTeam.objects.create(name='Visitor', abbreviation='VIS')
        player = Player.objects.create(real_team=home, first_name='Pat', last_name='Batter', position='OF', season=2026)
        game = RealGame.objects.create(home_team=home, away_team=away, date=datetime.date(2026, 3, 8))
        issue = self.submit()
        for status, note in (('approved', 'Wrong status'), ('resolved', ''), ('resolved', 'x' * 2001)):
            with self.subTest(status=status, note=note), self.assertRaises(ValidationError):
                reports.review_catalog_issue(issue, actor=self.admin, status=status, note=note)
        with patch.object(SiteAudit.objects, 'create', side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError):
                reports.review_catalog_issue(issue, actor=self.admin, status='resolved', note='Verified official source.')
        issue.refresh_from_db()
        self.assertEqual(issue.status, 'pending')
        reviewed = reports.review_catalog_issue(issue, actor=self.admin, status='resolved', note='Verified official source.')
        self.assertEqual(reviewed.reviewed_by, self.admin)
        self.assertIsNotNone(reviewed.reviewed_at)
        audit = SiteAudit.objects.get()
        self.assertEqual(audit.reason, 'Verified official source.')
        self.assertEqual(audit.before['status'], 'pending')
        self.assertEqual(audit.after['status'], 'resolved')
        self.assertEqual(RealGame.objects.get(pk=game.pk).date, game.date)
        self.assertEqual(Player.objects.get(pk=player.pk).position, 'OF')
        self.assertEqual(Activity.objects.count(), 0)
        with self.assertRaises(ValidationError):
            reports.review_catalog_issue(issue, actor=self.admin, status='denied', note='Repeated review.')

    def test_meta_can_review_suspended_or_archived_reports(self):
        issue = self.submit()
        LeaguePolicy.objects.create(league=self.league, archived_at=timezone.now(), suspended_at=timezone.now())
        reports.review_catalog_issue(issue, actor=self.admin, status='denied', note='The cited page describes another season.')
        issue.refresh_from_db()
        self.assertEqual(issue.status, 'denied')

    def test_team_reference_must_be_in_the_report_league(self):
        issue = self.submit()
        issue.team = Team.objects.create(league=self.other, owner=self.stranger, name='Other team')
        with self.assertRaises(ValidationError):
            issue.full_clean()

    def test_demo_report_page_never_exposes_private_reports(self):
        self.submit(message='Private demo report')
        LeaguePolicy.objects.create(league=self.league, is_demo=True)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url()).status_code, 403)

    def test_archived_league_reports_remain_readable_without_member_controls(self):
        self.submit(message='Private archived report')
        LeaguePolicy.objects.create(league=self.league, archived_at=timezone.now())
        self.client.force_login(self.member)
        response = self.client.get(self.url())
        self.assertContains(response, 'Private archived report')
        self.assertNotContains(response, 'Submit report')
        self.assertNotContains(response, 'Cancel report')

    def test_http_queues_are_private_and_member_cannot_review(self):
        issue = self.submit(message='Private report content')
        self.assertEqual(self.client.get(self.url()).status_code, 302)
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertNotContains(self.client.get(self.url(self.other)), 'Private report content')
        self.client.force_login(self.member)
        response = self.client.get(self.url())
        self.assertContains(response, 'Private report content')
        self.assertIn('no-cache', response['Cache-Control'])
        self.assertEqual(self.client.post(reverse('competition:catalog_issue_queue'), {'issue_id': issue.pk, 'status': 'resolved', 'note': 'Forged'}).status_code, 403)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse('competition:catalog_issue_queue')).status_code, 403)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('competition:catalog_issue_queue')), 'Private report content')
        self.assertContains(self.client.get(self.url()), 'Private report content')
        self.assertNotContains(self.client.get(self.url()), 'Submit report')
        self.assertEqual(self.client.post(self.url(), {'action': 'submit'}).status_code, 403)

    def test_http_submit_cancel_scope_validation_and_csrf(self):
        self.client.force_login(self.member)
        payload = {'action': 'submit', 'kind': 'roster', 'source_url': 'https://athletics.example.edu/roster', 'message': 'A player is missing.'}
        response = self.client.post(self.url(), payload)
        self.assertRedirects(response, self.url())
        issue = CatalogIssue.objects.get()
        self.assertContains(self.client.post(self.url(), payload), 'already pending')
        self.assertEqual(self.client.post(self.url(self.other), {'action': 'cancel', 'issue_id': issue.pk}).status_code, 404)
        for value in ('0', '-1', '9' * 100, 'abc'):
            self.assertEqual(self.client.post(self.url(), {'action': 'cancel', 'issue_id': value}).status_code, 404)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.member)
        self.assertEqual(csrf_client.post(self.url(), payload).status_code, 403)
        self.client.post(self.url(), {'action': 'cancel', 'issue_id': issue.pk})
        issue.refresh_from_db()
        self.assertEqual(issue.status, 'cancelled')

    def test_http_review_requires_note_and_records_decision(self):
        issue = self.submit()
        self.client.force_login(self.admin)
        url = reverse('competition:catalog_issue_queue')
        self.client.post(url, {'issue_id': issue.pk, 'status': 'resolved', 'note': ''})
        issue.refresh_from_db()
        self.assertEqual(issue.status, 'pending')
        self.client.post(url, {'issue_id': issue.pk, 'status': 'resolved', 'note': 'Source checked and updated by ingestion.'})
        issue.refresh_from_db()
        self.assertEqual(issue.status, 'resolved')
        self.assertEqual(SiteAudit.objects.count(), 1)

    def test_command_requires_superuser_and_lists_only_report_fields(self):
        issue = self.submit()
        for actor in ('missing-user', 'commissioner', 'staff'):
            with self.subTest(actor=actor), self.assertRaises(CommandError):
                call_command('catalog_issues', '--list', '--actor', actor, stdout=io.StringIO())
        output = io.StringIO()
        call_command('catalog_issues', '--list', '--json', '--actor', 'rwade', stdout=output)
        row = json.loads(output.getvalue())[0]
        self.assertEqual(row['id'], issue.pk)
        self.assertEqual(set(row), {'id', 'league_id', 'submitted_by_id', 'kind', 'source_url', 'message', 'status', 'resolution', 'created_at'})
        self.assertNotIn('password', output.getvalue())
        self.assertNotIn('token', output.getvalue())

    def test_command_resolve_requires_bounded_id_note_and_audits(self):
        issue = self.submit()
        for args in (('--resolve', str(issue.pk)), ('--resolve', '9' * 100, '--note', 'Checked'), ('--resolve', '99999', '--note', 'Checked')):
            with self.subTest(args=args), self.assertRaises(CommandError):
                call_command('catalog_issues', *args, '--actor', 'rwade', stdout=io.StringIO())
        call_command('catalog_issues', '--resolve', str(issue.pk), '--actor', 'rwade', '--note', 'Verified official box score.', stdout=io.StringIO())
        issue.refresh_from_db()
        self.assertEqual(issue.status, 'resolved')
        self.assertEqual(SiteAudit.objects.get().actor, self.admin)
