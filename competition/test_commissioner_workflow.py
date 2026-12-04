import datetime

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse

from league.models import Conference, ConferenceMembership, Player, RealGame, RealTeam
from . import forms, operations, services
from .models import Draft, SiteAudit, Team


class CommissionerWorkflowTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.owner = users.objects.create_user(username='commissioner-workflow')
        self.friend = users.objects.create_user(username='friend-workflow')
        self.conference = Conference.objects.create(name='Conference', slug='workflow')
        self.school = RealTeam.objects.create(name='School', abbreviation='SCH', conference=self.conference)
        ConferenceMembership.objects.create(team=self.school, conference=self.conference, season=2026, sport='baseball')
        self.player = Player.objects.create(first_name='Real', last_name='Athlete', real_team=self.school, season=2026, position='IF')
        self.league = services.create_league(actor=self.owner, name='League', season=2026, conference_ids=[self.conference.pk], team_name='Owner')
        self.other = Team.objects.create(league=self.league, owner=self.friend, name='Friend')
        self.client.force_login(self.owner)

    def test_commissioner_can_assign_a_free_agent_to_another_team_in_setup(self):
        response = self.client.post(reverse('competition:player_action', args=[self.league.pk, self.player.pk, 'add']), {'team_id': self.other.pk})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.other.roster.get().player_id, self.player.pk)
        operations.activate_without_draft(self.league, actor=self.owner, reason='Use manually assigned rosters')
        self.league.refresh_from_db()
        self.assertEqual(self.league.status, 'active')
        self.assertFalse(Draft.objects.filter(league=self.league).exists())
        self.assertTrue(SiteAudit.objects.filter(league=self.league, action='manual_start').exists())

    def test_ordinary_member_cannot_assign_to_another_team_or_activate(self):
        self.client.force_login(self.friend)
        response = self.client.post(reverse('competition:player_action', args=[self.league.pk, self.player.pk, 'add']), {'team_id': self.league.teams.get(owner=self.owner).pk})
        self.assertEqual(response.status_code, 403)
        with self.assertRaises(PermissionDenied):
            operations.activate_without_draft(self.league, actor=self.friend, reason='Unauthorized')

    def test_empty_audit_reason_rolls_back_manual_start(self):
        with self.assertRaises(ValidationError):
            operations.activate_without_draft(self.league, actor=self.owner, reason='')
        self.league.refresh_from_db()
        self.assertEqual(self.league.status, 'setup')

    def test_pitching_correction_accepts_innings_and_emits_integer_outs(self):
        away = RealTeam.objects.create(name='Opponent', abbreviation='OPP')
        game = RealGame.objects.create(date=datetime.date(2026, 3, 2), home_team=self.school, away_team=away)
        data = {'player': self.player.pk, 'game': game.pk, 'ip': '6.2', 'hits': 2, 'runs': 1, 'er': 1, 'bb': 0, 'so': 9, 'hr': 0}
        form = forms.DisputeForm(data, league=self.league, kind='pitching')
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.stat_data()['outs'], 20)
        self.assertNotIn('ip', form.stat_data())
        form = forms.DisputeForm({**data, 'ip': '6.7'}, league=self.league, kind='pitching')
        self.assertFalse(form.is_valid())
