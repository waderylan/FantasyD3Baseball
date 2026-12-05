"""Actual two-client draft checks. Run with manage.py test competition.browser_tests.draft_room."""
import datetime as dt
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

from competition import services
from competition.models import LeaguePolicy, Team
from competition.operations_models import default_features
from league.models import Conference, ConferenceMembership, HittingGameLog, Player, PlayerCareerSeason, RealGame, RealTeam


@override_settings(ALLOWED_HOSTS=['localhost', '127.0.0.1', 'testserver'], DEBUG=True)
class LiveDraftBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        users = get_user_model()
        self.owner = users.objects.create_user(username='browser-owner')
        self.friend = users.objects.create_user(username='browser-friend')
        conference = Conference.objects.create(name='Browser conference', slug='browser')
        school = RealTeam.objects.create(name='Browser college', abbreviation='BROW', conference=conference)
        opponent = RealTeam.objects.create(name='Browser opponent', abbreviation='OPP')
        ConferenceMembership.objects.create(team=school, conference=conference, season=2026, sport='baseball')
        self.players = [Player.objects.create(real_team=school, season=2026, first_name=f'Browser{index}',
            last_name='Player', position='IF') for index in range(8)]
        game = RealGame.objects.create(home_team=school, away_team=opponent, date=dt.date(2026, 3, 1))
        for index, player in enumerate(self.players[:3]):
            HittingGameLog.objects.create(player=player, game=game, ab=4, hits=index + 1, sac_flies=0, sac_bunts=0)
        PlayerCareerSeason.objects.create(player=self.players[6], season=2025, source_player_id='browser-2025',
            publisher='sidearm', school_name=school.name,
            hitting={'games': 1, 'ab': 10, 'hits': 6, 'doubles': 0, 'triples': 0, 'hr': 0,
                     'runs': 0, 'rbi': 0, 'bb': 0, 'so': 0, 'hbp': 0, 'sb': 0, 'cs': 0, 'sac_flies': 0, 'sac_bunts': 0},
            source_url='https://school.example/services/career', bio_source_url='https://school.example/roster/browser',
            source_sha256='a' * 64, bio_sha256='b' * 64, retrieved_at=timezone.now())
        self.league = services.create_league(actor=self.owner, name='Browser league', season=2026,
            conference_ids=[conference.pk], team_name='Browser home', roster_size=2)
        Team.objects.create(league=self.league, owner=self.friend, name='Browser away')
        LeaguePolicy.objects.create(league=self.league, features=default_features())
        services.start_draft(self.league, actor=self.owner, rounds=2)
        self.cookies = []
        for user in (self.owner, self.friend):
            client = Client(); client.force_login(user)
            self.cookies.append({'name': settings.SESSION_COOKIE_NAME,
                'value': client.cookies[settings.SESSION_COOKIE_NAME].value, 'url': self.live_server_url})

    def test_two_managers_reconnect_research_focus_and_responsive_themes(self):
        screenshots = Path(settings.BASE_DIR) / '.local' / 'draft-review'
        screenshots.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='chrome', headless=True)
            contexts = [browser.new_context(viewport={'width': 1440, 'height': 1000}) for _ in range(2)]
            errors = []
            try:
                for context, cookie in zip(contexts, self.cookies):
                    context.add_cookies([cookie])
                owner, friend = [context.new_page() for context in contexts]
                for page in (owner, friend):
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.goto(self.live_server_url + reverse('competition:draft', args=[self.league.pk]) + '?stats=current')
                    expect(page.locator('[data-draft-connection]')).to_have_text('Connected')
                first_id, second_id = self.players[0].pk, self.players[1].pk
                owner.locator(f'[data-player-row="{first_id}"] button:has-text("Queue")').click()
                expect(owner.locator(f'[data-queue-player="{first_id}"]')).to_be_visible()
                expect(friend.locator(f'[data-queue-player="{first_id}"]')).to_have_count(0)
                owner.locator(f'[data-research-player="{first_id}"]').click()
                expect(owner.locator('[data-draft-dialog]')).to_be_visible()
                # Force a room update while the modal is open; Escape must find
                # the replacement Stats button instead of dropping focus.
                friend.locator(f'[data-player-row="{second_id}"] button:has-text("Queue")').click()
                owner.wait_for_timeout(2400)
                owner.keyboard.press('Escape')
                expect(owner.locator(f'[data-research-player="{first_id}"]')).to_be_focused()
                friend.locator('#draft-q').fill('Browser')
                owner.locator(f'[data-player-row="{first_id}"] button').filter(has_text='Draft').click()
                expect(friend.locator('[data-turn-notice]')).to_be_visible(timeout=10000)
                expect(friend.locator(f'[data-player-row="{first_id}"]')).to_have_count(0)
                expect(friend.locator('#draft-q')).to_have_value('Browser')
                expect(owner.locator('.draft-roster')).to_contain_text('Browser0 Player')
                owner.get_by_role('button', name='Pause draft', exact=True).click()
                expect(friend.locator('[data-draft-section="status"]')).to_contain_text('Paused', timeout=10000)
                owner.get_by_role('button', name='Resume draft', exact=True).click()
                expect(friend.locator('[data-draft-section="status"]')).to_contain_text('Live', timeout=10000)
                contexts[1].set_offline(True)
                owner.locator(f'[data-player-row="{second_id}"] button').filter(has_text='Draft').click()
                contexts[1].set_offline(False)
                expect(friend.locator('[data-draft-section="status"]')).to_contain_text('Pick 3', timeout=12000)
                expect(friend.locator(f'[data-player-row="{second_id}"]')).to_have_count(0)
                owner.select_option('#draft-stats', 'previous')
                expect(owner.locator(f'[data-player-row="{self.players[6].pk}"]')).to_contain_text('0.600')
                expect(owner.locator('.draft-coverage')).to_contain_text('2025 imported stats')
                for width in (1440, 390):
                    owner.set_viewport_size({'width': width, 'height': 1000})
                    for theme in ('light', 'dark'):
                        owner.locator('html').evaluate('(element, theme) => element.dataset.theme = theme', theme)
                        self.assertTrue(owner.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'))
                        owner.screenshot(path=str(screenshots / f'draft-{width}-{theme}.png'), full_page=True)
                self.assertEqual(errors, [])
            finally:
                for context in contexts:
                    context.close()
                browser.close()
