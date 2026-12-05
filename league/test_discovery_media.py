"""Verified conference media survives program onboarding and URL validation."""
from unittest.mock import patch

from django.test import TestCase

from .catalog_discovery import apply_discovery, discover_conference
from .models import Conference, ConferenceMembership, RealTeam
from .sources import canonical_url


class DiscoveryMediaTests(TestCase):
    def test_calendar_logo_is_retained_when_standings_and_roster_have_no_logo(self):
        conference = Conference.objects.create(name='Example Conference', slug='example', website_url='https://conference.example/')
        team = RealTeam.objects.create(name='Example College', abbreviation='EXAMPLE', sport='baseball',
            logo_url='https://old.example/logo with spaces.png')
        roster = {'url': 'https://athletics.example/sports/baseball/roster/2026', 'players': 1,
            'photos': 0, 'logo_url': '', 'records': [{'first_name': 'Alex', 'last_name': 'Test', 'position': 'P',
            'class_year': 'SO', 'season': 2026, 'source_id': '42',
            'source_url': 'https://athletics.example/sports/baseball/roster/alex-test/42', 'photo_url': ''}]}
        member = {'label': team.name, 'schedule_url': 'https://conference.example/schedule/1', 'logo_url': ''}
        membership = ConferenceMembership.objects.create(team=team, conference=conference, season=2026,
            sport='baseball', source_url='https://conference.example/standings')
        logo = 'https://conference.example/images/Example Primary (1).png'
        game = {'away_team_name': team.name, 'away_source': {'athletics_url': 'https://athletics.example/', 'logo_url': logo, 'aliases': []},
                'home_team_name': 'Other College', 'home_source': {'aliases': []}}
        with patch('league.catalog_discovery.standings_for_season', return_value=('https://conference.example/2026/baseball', [member])), \
             patch('league.catalog_discovery.discover_games', return_value=[game]), \
             patch('league.catalog_discovery.discover_roster_source', return_value=roster):
            report = discover_conference(conference, season=2026, sport='baseball')
        self.assertEqual(report['failures'], 0)
        self.assertEqual(report['members'][0]['logo_url'], 'https://conference.example/images/Example%20Primary%20(1).png')
        apply_discovery(conference, report)
        team.refresh_from_db()
        self.assertEqual(team.logo_url, report['members'][0]['logo_url'])
        self.assertEqual(team.players.get().source_id, '42')
        membership.refresh_from_db()
        self.assertEqual(membership.source_url, 'https://conference.example/2026/baseball')

    def test_path_encoding_keeps_existing_escapes_and_game_identifiers(self):
        url = 'https://example.edu/Logo Primary%20(1).png?id=a%2Fb%2Bc&game=2'
        result = canonical_url(url)
        self.assertIn('/Logo%20Primary%20(1).png', result)
        self.assertIn('id=a%2Fb%2Bc', result)
        self.assertIn('game=2', result)
        self.assertEqual(canonical_url(result), result)
