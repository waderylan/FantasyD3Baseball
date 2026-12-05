from django.test import SimpleTestCase

from league.catalog_sources import roster_source_url


class RosterSourceRouteTests(SimpleTestCase):
    def test_corrects_only_verified_sage_default_routes_for_2026(self):
        for sport, code in [('baseball', 'bsb'), ('softball', 'sball')]:
            configured = f'https://www.sagegators.com/sports/{sport}/roster/{{season}}'
            self.assertEqual(roster_source_url(configured, season=2026, sport=sport),
                f'https://www.sagegators.com/sports/{code}/2025-26/roster')
            self.assertEqual(roster_source_url(configured, season=2027, sport=sport),
                f'https://www.sagegators.com/sports/{sport}/roster/2027')

    def test_preserves_custom_routes_other_schools_and_other_sports(self):
        for configured in ['https://www.sagegators.com/sports/bsb/2025-26/roster',
                'https://www.sagegators.com/roster.aspx?path=baseball&year={season}',
                'https://other.example/sports/baseball/roster/{season}']:
            self.assertEqual(roster_source_url(configured, season=2026, sport='baseball'),
                configured.format(season=2026))
        self.assertEqual(roster_source_url('https://sagegators.com/sports/soccer/roster/2026',
            season=2026, sport='soccer'), 'https://sagegators.com/sports/soccer/roster/2026')
