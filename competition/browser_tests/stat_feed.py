"""Exercise personal research follows, saved searches, alerts, and privacy in Chrome."""
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client, override_settings
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from competition.stat_feed import process_stat_alerts
from competition.stat_feed_models import SavedStatSearch
from league.models import Conference, ConferenceMembership, HittingGameLog, Player, RealGame, RealTeam


@override_settings(ALLOWED_HOSTS=['localhost', '127.0.0.1', 'testserver'], DEBUG=True)
class StatFeedBrowserTests(StaticLiveServerTestCase):
    def db(self, callback):
        # Playwright's synchronous API owns an event loop on this thread.
        # Keep ORM work on a separate synchronous connection instead of
        # disabling Django's async-safety guard.
        with ThreadPoolExecutor(max_workers=1) as executor:
            return executor.submit(callback).result()

    def setUp(self):
        self.reader = get_user_model().objects.create_user(username='feed-reader')
        self.other = get_user_model().objects.create_user(username='feed-other')
        conference = Conference.objects.create(name='Feed conference', slug='feed-conf')
        self.school = RealTeam.objects.create(name='Feed college', abbreviation='FEED', conference=conference)
        self.opponent = RealTeam.objects.create(name='Feed opponent', abbreviation='OPP')
        ConferenceMembership.objects.create(team=self.school, conference=conference, season=2026, sport='baseball')
        self.player = Player.objects.create(real_team=self.school, season=2026, first_name='Followed', last_name='Hitter', position='IF')
        game = RealGame.objects.create(home_team=self.school, away_team=self.opponent, date=dt.date(2026, 3, 1))
        HittingGameLog.objects.create(player=self.player, game=game, ab=4, hits=1, sac_flies=0, sac_bunts=0)
        self.cookies = []
        for user in (self.reader, self.other):
            client = Client(); client.force_login(user)
            self.cookies.append({'name': settings.SESSION_COOKIE_NAME,
                'value': client.cookies[settings.SESSION_COOKIE_NAME].value, 'url': self.live_server_url})

    def test_follow_save_new_source_alerts_read_state_and_another_account(self):
        screenshots = Path(settings.BASE_DIR) / '.local' / 'stat-feed-review'
        screenshots.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='chrome', headless=True)
            contexts = [browser.new_context(viewport={'width': 1440, 'height': 1000}) for _ in range(2)]
            errors = []
            try:
                for context, cookie in zip(contexts, self.cookies):
                    context.add_cookies([cookie])
                reader, other = [context.new_page() for context in contexts]
                for page in (reader, other):
                    page.on('pageerror', lambda error: errors.append(str(error)))
                reader.goto(self.live_server_url + reverse('competition:player_analysis', args=[self.player.pk]))
                reader.get_by_role('button', name='Follow', exact=True).click()
                expect(reader.get_by_role('button', name='Unfollow', exact=True)).to_be_visible()
                query = '?season=2026&sport=baseball&kind=hitting&range=season&metric=slugging&min_ab=4&min_slg=0.5&columns=average&columns=slugging'
                reader.goto(self.live_server_url + reverse('competition:statistics') + query)
                reader.get_by_role('link', name='Save search', exact=True).click()
                reader.locator('#id_name').fill('Contact hitters')
                reader.get_by_role('button', name='Save search', exact=True).click()
                expect(reader.get_by_role('heading', name='My feed', exact=True)).to_be_visible()
                expect(reader.get_by_role('link', name='Contact hitters', exact=True)).to_be_visible()
                self.assertEqual(self.db(lambda: SavedStatSearch.objects.get(owner=self.reader).filters['columns']), ['average', 'slugging'])
                other.goto(self.live_server_url + reverse('competition:stat_feed') + '?season=2026')
                expect(other.get_by_role('link', name='Contact hitters', exact=True)).to_have_count(0)
                expect(other.get_by_role('link', name='Followed Hitter', exact=True)).to_have_count(0)
                def import_game():
                    game = RealGame.objects.create(home_team=self.school, away_team=self.opponent, date=dt.date(2026, 3, 2))
                    HittingGameLog.objects.create(player=self.player, game=game, ab=4, hits=4, sac_flies=0, sac_bunts=0)
                    return process_stat_alerts()
                self.assertEqual(self.db(import_game), {'player_alerts': 1, 'search_alerts': 1})
                reader.reload()
                expect(reader.locator('.stat-alerts')).to_contain_text('new game stats')
                expect(reader.locator('.stat-alerts')).to_contain_text('matches Contact hitters')
                for width in (1440, 390):
                    reader.set_viewport_size({'width': width, 'height': 1000})
                    for theme in ('light', 'dark'):
                        reader.locator('html').evaluate('(element, theme) => element.dataset.theme = theme', theme)
                        self.assertTrue(reader.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'))
                        self.assertLessEqual(reader.get_by_role('button', name='Unfollow', exact=True).bounding_box()['height'], 50)
                        reader.screenshot(path=str(screenshots / f'feed-{width}-{theme}.png'), full_page=True)
                reader.get_by_role('button', name='Mark all read', exact=True).click()
                expect(reader.get_by_role('button', name='Mark all read', exact=True)).to_have_count(0)
                self.assertEqual(errors, [])
            finally:
                for context in contexts:
                    context.close()
                browser.close()
