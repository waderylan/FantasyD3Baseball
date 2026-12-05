import csv
import datetime as dt
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from fantasy_baseball import clock
from league.models import Conference, ConferenceMembership, HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam
from . import research


class ResearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user('reader')
        cls.conference = Conference.objects.create(name='Research conference', slug='research')
        cls.school = RealTeam.objects.create(name='Research school', abbreviation='RSC')
        cls.opponent = RealTeam.objects.create(name='Opponent school', abbreviation='RSO')
        for team in (cls.school, cls.opponent):
            ConferenceMembership.objects.create(team=team, conference=cls.conference, season=2026)
        cls.players = [Player.objects.create(real_team=cls.school, season=2026,
            first_name=name, last_name='Batter', position='IF', class_year='SO') for name in ('Alice', 'Bea', '=Formula')]
        for number in range(1, 15):
            game = RealGame.objects.create(date=dt.date(2026, 3, number), home_team=cls.school, away_team=cls.opponent)
            for index, player in enumerate(cls.players):
                hits = (1 if number <= 7 else 3) if index == 0 else (2 if index == 1 else 0)
                HittingGameLog.objects.create(player=player, game=game, ab=4, hits=hits, bb=1,
                    doubles=int(hits > 0), sac_flies=0, plate_appearances=5)
                PitchingGameLog.objects.create(player=player, game=game, outs=6, hits=index + 1,
                    er=index, so=4 - index, bb=1, batters_faced=10)

    def setUp(self):
        self.client.force_login(self.user)
        binding = clock.bind(dt.datetime(2026, 3, 15, 12, tzinfo=dt.timezone.utc))
        binding.__enter__()
        self.addCleanup(binding.__exit__, None, None, None)

    def params(self, **kwargs):
        return {'sport': 'baseball', 'season': 2026, 'min_ab': 1, **kwargs}

    def test_reader_without_a_league_can_search_sort_and_export_raw_statistics(self):
        response = self.client.get('/stats/', self.params())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Alice Batter')
        self.assertContains(response, 'Compare selected')
        self.assertContains(response, 'Export CSV')
        rows = list(response.context['page'])
        self.assertEqual(rows[0]['player'], self.players[0])
        self.assertEqual(rows[0]['stats']['ab'], 56)
        csv_response = self.client.get('/stats/', self.params(format='csv'))
        self.assertEqual(csv_response['Content-Type'], 'text/csv; charset=utf-8')
        parsed = list(csv.reader(io.StringIO(csv_response.content.decode())))
        self.assertIn("'=Formula Batter", [row[0] for row in parsed])

    def test_hot_cold_compare_periods_with_qualification(self):
        response = self.client.get('/stats/', self.params(mode='hot', range='custom', start='2026-03-08', end='2026-03-14', metric='average'))
        self.assertEqual(response.status_code, 200)
        rows = list(response.context['page'])
        self.assertEqual(rows[0]['player'], self.players[0])
        self.assertEqual(rows[0]['change'], Decimal('0.5'))
        cold = self.client.get('/stats/', self.params(mode='cold', range='custom', start='2026-03-08', end='2026-03-14', metric='average'))
        self.assertFalse(list(cold.context['page']))

    def test_weekly_archive_and_previous_period_changes(self):
        response = self.client.get('/stats/weekly/', self.params(week='2026-03-09', metric='average'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Best of the week')
        self.assertContains(response, 'Worst of the week')
        self.assertContains(response, 'Most improved')
        self.assertContains(response, 'Standout games')
        self.assertEqual(response.context['best'][0]['player'], self.players[0])
        self.assertEqual(response.context['start_date'], dt.date(2026, 3, 9))
        self.assertTrue(response.context['standouts'])
        self.assertIsInstance(response.context['standouts'][0]['game_id'], int)

    def test_analysis_renders_chart_links_and_splits(self):
        with self.assertNumQueries(11):
            response = self.client.get(reverse('competition:player_analysis', args=[self.players[0].pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'player-trend-data')
        self.assertContains(response, 'Conference opponents')
        self.assertContains(response, 'Listed home')
        self.assertContains(response, 'By month')
        self.assertContains(response, 'Stat coverage')
        self.assertEqual(response.context['research']['totals']['hitting']['hits'], 28)

    def test_comparison_percentiles_and_similar_players(self):
        response = self.client.get('/stats/compare/', self.params(players=f'{self.players[0].pk},{self.players[1].pk}'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'percentile')
        self.assertEqual(len(response.context['selected']), 2)
        self.assertEqual(response.context['similar'], [self.players[2]])

    def test_invalid_parameters_and_unrelated_seasons_are_rejected(self):
        self.assertEqual(self.client.get('/stats/', self.params(start='bad', range='custom')).status_code, 400)
        self.assertEqual(self.client.get('/stats/compare/', self.params(players='1,2,3,4,5')).status_code, 400)
        self.assertEqual(self.client.get('/stats/compare/', self.params(players=str(self.players[0].pk), season=2025)).status_code, 404)
        self.client.logout()
        for path in ('/stats/', '/stats/weekly/', '/stats/compare/', f'/players/{self.players[0].pk}/analysis/'):
            self.assertEqual(self.client.get(path).status_code, 302)

    def test_filter_thresholds_and_future_games(self):
        future = RealGame.objects.create(date=dt.date(2026, 3, 20), home_team=self.school, away_team=self.opponent)
        HittingGameLog.objects.create(player=self.players[0], game=future, ab=100, hits=100)
        response = self.client.get('/stats/', self.params(kind='pitching', min_ip=15, max_whip='1.2', min_k_bb=3))
        self.assertEqual(response.status_code, 200)
        rows = list(response.context['page'])
        self.assertEqual([row['player'] for row in rows], [self.players[0]])
        self.assertEqual(research.profile_research(self.players[0])['totals']['hitting']['ab'], 56)

    def test_minimum_innings_uses_baseball_out_notation(self):
        form = research.ResearchForm(self.params(kind='pitching', min_ip='3.2'))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(research.qualified({'games': 2, 'outs': 10}, form.cleaned_data))
        self.assertTrue(research.qualified({'games': 2, 'outs': 11}, form.cleaned_data))
        form = research.ResearchForm(self.params(kind='pitching', min_ip='3.3'))
        self.assertFalse(form.is_valid())
        self.assertIn('min_ip', form.errors)

    def test_verified_annual_summaries_have_career_rows_without_invented_game_points(self):
        from league.models import PlayerCareerSeason
        from django.utils import timezone
        PlayerCareerSeason.objects.create(player=self.players[0], season=2025, source_player_id='prior-official-id',
            publisher='sidearm', school_name=self.school.name,
            hitting={'games': 20, 'ab': 80, 'hits': 24, 'doubles': 5, 'triples': 0, 'hr': 2,
                'bb': 8, 'hbp': 1, 'sac_flies': 0}, source_url='https://school.example/career',
            bio_source_url='https://school.example/bio', source_sha256='a' * 64, bio_sha256='b' * 64,
            retrieved_at=timezone.now())
        response = self.client.get(reverse('competition:player_analysis', args=[self.players[0].pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'career-trend-data')
        self.assertContains(response, 'Official season totals')
        self.assertContains(response, '2025')
        self.assertEqual(response.context['research']['totals']['hitting']['games'], 14)
        self.assertEqual(response.context['research']['career_rows'][1]['hitting']['games'], 20)

    def test_sort_headers_reuse_metric_and_links_preserve_research_scope(self):
        from bs4 import BeautifulSoup
        from urllib.parse import parse_qs, urlsplit
        response = self.client.get('/stats/', self.params(conference=self.conference.slug, metric='slugging', min_ab=20))
        soup = BeautifulSoup(response.content, 'html.parser')
        self.assertEqual(len([th for th in soup.select('.research-table thead th') if th.get_text(strip=True) == 'SLG']), 1)
        selected = soup.select_one('.research-table th[aria-sort]')
        self.assertEqual(selected['aria-sort'], 'descending')
        query = parse_qs(urlsplit(selected.a['href']).query)
        self.assertEqual(query['conference'], [self.conference.slug])
        self.assertEqual(query['order'], ['worst'])
        self.assertEqual(query['min_ab'], ['20'])
        week = soup.select_one('nav[aria-label="Statistics"] a[href^="/stats/weekly/"]')
        self.assertEqual(parse_qs(urlsplit(week['href']).query)['conference'], [self.conference.slug])
        compare = soup.select_one('form[data-player-comparison]')
        self.assertEqual(compare.select_one('input[name="conference"]')['value'], self.conference.slug)

    def test_column_choices_are_whitelisted_preserved_and_exported(self):
        from bs4 import BeautifulSoup
        response = self.client.get('/stats/', self.params(columns=['sac_flies', 'plate_appearances']))
        self.assertEqual(response.status_code, 200)
        self.assertEqual([column['key'] for column in response.context['columns']], ['sac_flies', 'plate_appearances', 'slugging'])
        soup = BeautifulSoup(response.content, 'html.parser')
        self.assertEqual(soup.select_one('.research-table th a[href*="metric=sac_flies"]').get_text(), 'SF')
        exported = self.client.get('/stats/', self.params(columns=['sac_flies', 'plate_appearances'], format='csv'))
        header = next(csv.reader(io.StringIO(exported.content.decode())))
        self.assertIn('sac_flies', header)
        self.assertIn('plate_appearances', header)
        self.assertNotIn('hr', header)
        self.assertIn('columns=sac_flies', response.context['query'])
        invalid = self.client.get('/stats/', self.params(columns=['private_points']))
        self.assertEqual(invalid.status_code, 400)
        self.assertIn('columns', invalid.context['form'].errors)

    def test_percentiles_respect_the_selected_position_cohort(self):
        outsider = Player.objects.create(real_team=self.school, season=2026, first_name='Outfield', last_name='Leader', position='OF')
        for game in RealGame.objects.all():
            HittingGameLog.objects.create(player=outsider, game=game, ab=4, hits=4, sac_flies=0)
        response = self.client.get('/stats/compare/', self.params(players=str(self.players[0].pk), position='IF'))
        self.assertEqual(response.status_code, 200)
        slugging = next(row for row in response.context['comparisons'] if row['label'] == 'SLG')
        self.assertEqual(slugging['cells'][0]['percentile'], 100)
        self.assertEqual(slugging['cells'][0]['samples'], 3)
        unfiltered = self.client.get('/stats/compare/', self.params(players=str(self.players[0].pk)))
        slugging = next(row for row in unfiltered.context['comparisons'] if row['label'] == 'SLG')
        self.assertEqual(slugging['cells'][0]['percentile'], 75)

    def test_rate_display_rounds_half_up_without_changing_calculations(self):
        average = Decimal(81) / 400
        self.assertEqual(research.formatted(average, 'average'), '0.203')
        self.assertEqual(research.formatted(Decimal('1.225'), 'era'), '1.23')
        self.assertEqual(research.formatted(Decimal('-1.225'), 'k_bb_pct'), '-1.23')
        self.assertEqual(average, Decimal('0.2025'))

    def test_career_pitching_without_a_published_game_count_is_still_visible(self):
        from league.models import PlayerCareerSeason
        from django.utils import timezone
        from bs4 import BeautifulSoup
        PlayerCareerSeason.objects.create(player=self.players[0], season=2025, source_player_id='partial-prior',
            publisher='sidearm', school_name=self.school.name, pitching={'outs': 18, 'so': 5, 'er': 1, 'bb': 2, 'hits': 3},
            source_url='https://school.example/career', bio_source_url='https://school.example/bio',
            source_sha256='a' * 64, bio_sha256='b' * 64, retrieved_at=timezone.now())
        response = self.client.get(reverse('competition:player_analysis', args=[self.players[0].pk]))
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.content, 'html.parser')
        table = next(table for table in soup.select('.research-career') if 'pitching' in table.caption.get_text())
        row = next(row for row in table.select('tbody tr') if row.th.get_text(strip=True) == '2025')
        cells = [cell.get_text(strip=True) for cell in row.select('td')]
        self.assertEqual(cells[1], '—')
        self.assertEqual(cells[2], '6.0')
        self.assertEqual(cells[3], '5')

    def test_research_tables_have_named_keyboard_scroll_regions_without_javascript(self):
        from bs4 import BeautifulSoup
        for path in ('/stats/', '/stats/weekly/?week=2026-03-09', '/stats/compare/',
                     reverse('competition:player_analysis', args=[self.players[0].pk])):
            response = self.client.get(path, self.params())
            self.assertEqual(response.status_code, 200)
            soup = BeautifulSoup(response.content, 'html.parser')
            for region in soup.select('.table-wrap'):
                self.assertEqual(region.get('role'), 'region', path)
                self.assertEqual(region.get('tabindex'), '0', path)
                self.assertTrue(region.get('aria-label') or region.get('aria-labelledby'), path)

    def test_changing_a_saved_search_kind_clears_only_inactive_thresholds(self):
        from .stat_feed import canonical_filters
        filters, _ = canonical_filters(self.params(min_slg='0.5', min_ops='0.8'))
        changed = {**filters, 'kind': 'pitching', 'metric': 'era', 'max_whip': '1.2'}
        changed.pop('columns', None)
        canonical, form = canonical_filters(changed)
        self.assertNotIn('min_slg', canonical)
        self.assertNotIn('min_ops', canonical)
        self.assertEqual(canonical['max_whip'], '1.2')
        self.assertTrue(research.qualified({'games': 3, 'outs': 12, 'whip': Decimal('1')}, form.cleaned_data))
        unchanged, _ = canonical_filters(canonical)
        self.assertEqual(unchanged['max_whip'], '1.2')
        response = self.client.get('/stats/', self.params(max_whip='1.2'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="id_max_whip"')
