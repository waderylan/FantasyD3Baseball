"""Published high schools remain distinct from previous colleges and hometowns."""
from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.player_profiles import enrich_roster_profiles, parse_biography_profile
from league.sources import SourceError, parse_roster
from league.test_player_profiles import BIO, BIO_URL, RECORD, ROSTER, URL, captured


class HighSchoolParserTests(SimpleTestCase):
    def profile(self, content):
        return enrich_roster_profiles(content, [RECORD], source_url=URL, season=2026, sport='baseball')['records'][0]['profile']

    def test_combined_hometown_high_school_and_previous_college_follow_column_labels(self):
        content = ROSTER.replace(b'Hometown / High School</th>', b'Hometown / High School / Previous School</th>')
        content = content.replace(b'Albany, N.Y. / Central</td>', b'Albany, N.Y. / Central / State University</td>')
        profile = self.profile(content)
        self.assertEqual(profile['hometown'], 'Albany, N.Y.')
        self.assertEqual(profile['high_school'], 'Central')
        self.assertEqual(profile['source_fields']['high_school']['raw_value'], 'Central')
        self.assertEqual(profile['source_fields']['high_school']['season'], 2026)
        self.assertEqual(profile['source_fields']['high_school']['source_url'], URL)

    def test_named_high_school_span_preserves_school_name_with_slash(self):
        content = ROSTER.replace(b'Albany, N.Y. / Central</td>',
            b'<span class="player_hometown">Albany, N.Y.</span> / <span class="player_highschool">Central / Career Academy</span></td>')
        self.assertEqual(self.profile(content)['high_school'], 'Central / Career Academy')

    def test_previous_school_cannot_be_reclassified_by_sidearm_css_class(self):
        card = f'''<li class="sidearm-roster-player"><div class="sidearm-roster-player-name"><a href="{BIO_URL}">Alex Test</a></div><span class="sidearm-roster-player-highschool">State University</span></li>'''.encode()
        content = ROSTER.replace(b'Hometown / High School', b'Previous School').replace(b'Albany, N.Y. / Central', b'State University') + card
        self.assertNotIn('high_school', self.profile(content))
        content = content.replace(b'Previous School', b'Hometown / Last School')
        self.assertNotIn('high_school', self.profile(content))

    def test_combined_previous_school_card_yields_to_labeled_table(self):
        card = f'''<li class="sidearm-roster-player"><div class="sidearm-roster-player-name"><a href="{BIO_URL}">Alex Test</a></div><span class="sidearm-roster-player-highschool">Central / State University</span></li>'''.encode()
        content = ROSTER.replace(b'Hometown / High School</th>', b'Hometown / High School / Previous School</th>')
        content = content.replace(b'Albany, N.Y. / Central</td>', b'Albany, N.Y. / Central / State University</td>') + card
        self.assertEqual(self.profile(content)['high_school'], 'Central')

    def test_unlabeled_missing_combined_part_does_not_become_high_school(self):
        self.assertNotIn('high_school', self.profile(ROSTER.replace(b'Albany, N.Y. / Central', b'Albany, N.Y.')))

    def test_explicit_empty_combined_parts_preserve_remaining_column_positions(self):
        profile = self.profile(ROSTER.replace(b'Albany, N.Y. / Central', b'/ Central/Career Academy'))
        self.assertNotIn('hometown', profile)
        self.assertEqual(profile['high_school'], 'Central/Career Academy')
        profile = self.profile(ROSTER.replace(b'Albany, N.Y. / Central', b'Albany, N.Y. /'))
        self.assertEqual(profile['hometown'], 'Albany, N.Y.')
        self.assertNotIn('high_school', profile)
        content = ROSTER.replace(b'Hometown / High School</th>', b'Hometown / High School / Previous School</th>')
        profile = self.profile(content.replace(b'Albany, N.Y. / Central', b'Albany, N.Y. / / State University'))
        self.assertEqual(profile['hometown'], 'Albany, N.Y.')
        self.assertNotIn('high_school', profile)

    def test_bio_reads_explicit_high_school_without_inference_from_prose_or_previous_college(self):
        content = BIO.replace(b'<dt>Position:</dt>', b'<dt>High School:</dt><dd> Central\n\t High School </dd><dt>Previous School:</dt><dd>State University</dd><dt>Position:</dt>')
        profile = parse_biography_profile(content, source_url=BIO_URL, season=2026, sport='baseball', player_name='Alex Test', source_id='123')
        self.assertEqual(profile['high_school'], 'Central High School')
        plain = parse_biography_profile(BIO.replace(b'Played varsity baseball.', b'Graduated from Central High School.'),
            source_url=BIO_URL, season=2026, sport='baseball', player_name='Alex Test', source_id='123')
        self.assertNotIn('high_school', plain)
        with self.assertRaises(SourceError):
            parse_biography_profile(content.replace(b'2026 Baseball Roster', b'2027 Baseball Roster'), source_url=BIO_URL,
                season=2026, sport='baseball', player_name='Alex Test', source_id='123')

    def test_real_2026_chapman_softball_cards_keep_high_school(self):
        url = 'https://athletics.chapman.edu/sports/softball/roster/2026'
        content = captured('sciac_rosters2026', url)
        records = parse_roster(content, source_url=url, season=2026, sport='softball', allow_unknown_positions=True)
        result = enrich_roster_profiles(content, records, source_url=url, season=2026, sport='softball')
        profile = next(row['profile'] for row in result['records'] if row['source_id'] == '9247')
        self.assertEqual(profile['hometown'], 'Mililani, Hawaii')
        self.assertEqual(profile['high_school'], "'Iolani")
        self.assertEqual(result['counts']['high_school'], 26)

        # The published print table must retain the same fact when the list
        # cards are absent; no bio request or school-name inference is needed.
        table_only = BeautifulSoup(content, 'html.parser')
        for card in table_only.select('li.sidearm-roster-player'):
            card.decompose()
        table_result = enrich_roster_profiles(str(table_only).encode(), records, source_url=url,
                                              season=2026, sport='softball')
        table_profile = next(row['profile'] for row in table_result['records'] if row['source_id'] == '9247')
        self.assertEqual(table_profile['high_school'], "'Iolani")

    def test_real_2026_presto_baseball_and_softball_bio_high_school(self):
        for sport, name, identifier, school in [('baseball', 'Nolan Sniffen', 'sniffen_nolan_wrd6', 'Ossining'),
                ('softball', 'Meaghan Finn', 'finn_meghan_dvhw', 'Catholic Central')]:
            code = 'bsb' if sport == 'baseball' else 'sball'
            url = f'https://www.sagegators.com/sports/{code}/2025-26/bios/{identifier}'
            result = parse_biography_profile(captured('player_profiles2026', url), source_url=url, season=2026,
                sport=sport, player_name=name, source_id=identifier)
            self.assertEqual(result['high_school'], school)

    def test_presto_responsive_labels_are_not_part_of_hometown_or_high_school(self):
        content = ROSTER.replace(b'Albany, N.Y. / Central</td>',
            b'<span class="label fw-bold d-md-none">Hometown/High School:</span>Albany, N.Y. / Central</td>')
        profile = self.profile(content)
        self.assertEqual((profile['hometown'], profile['high_school']), ('Albany, N.Y.', 'Central'))
