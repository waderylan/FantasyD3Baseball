"""Public roster metadata and biography identity/year regressions."""
import copy
import io
import json
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from league.models import Conference, ConferenceMembership, Player, PlayerProfile, RealTeam
from league.player_profiles import (enrich_roster_profiles, parse_biography_profile,
                                    parse_height, parse_roster_profiles, parse_weight)
from league.sources import SourceError, capture_source, parse_roster, read_capture


URL = 'https://athletics.example.edu/sports/baseball/roster/2026'
BIO_URL = 'https://athletics.example.edu/sports/baseball/roster/alex-test/123'
RECORD = {'first_name': 'Alex', 'last_name': 'Test', 'source_id': '123', 'source_url': BIO_URL, 'season': 2026}
ROSTER = f'''<h1>2026 Baseball Roster</h1><table><thead><tr><th>Name</th><th>Pos.</th><th>Ht./Wt.</th><th>Hometown / High School</th></tr></thead><tbody><tr><td><a href="{BIO_URL}">Alex Test</a></td><td>RHP/1B</td><td>6-2 / 205 lbs</td><td>Albany, N.Y. / Central</td></tr></tbody></table>'''.encode()
BIO = b'''<title>Alex Test - Baseball</title><h2>2026 Baseball Roster</h2><h2 class="sidearm-roster-player-heading"><span class="sidearm-roster-player-name">Alex Test</span></h2><div class="sidearm-roster-player-fields"><dl><dt>Height:</dt><dd>6-2</dd><dt>Weight:</dt><dd>205</dd><dt>Hometown:</dt><dd>Albany, N.Y.</dd><dt>Position:</dt><dd>Pitcher</dd></dl></div><section class="sidearm-roster-player-bio"><h4>Biography</h4><p>Played varsity baseball.</p><script>unsafe()</script><button>Read Full Bio</button></section>'''


def captured(folder, url):
    for path in (Path(__file__).parent / 'source_fixtures' / folder).glob('*.source.json'):
        if json.loads(path.read_text(encoding='utf-8'))['url'] == url:
            return read_capture(path)[0]
    raise AssertionError(f'Missing captured regression source: {url}')


class ProfileParserTests(SimpleTestCase):
    def test_dimensions_explicit_units_ranges_and_placeholder(self):
        for value, expected in [("5' 11\"", '71.00'), ('6-2', '74.00'), ('6 ft 2.5 in', '74.50'),
                                ('177.8 cm', '70.00'), ('70 in', '70.00')]:
            self.assertEqual(parse_height(value), expected)
        self.assertEqual(parse_weight('90 kg'), '198.42')
        self.assertEqual(parse_weight('205 lbs'), '205.00')
        self.assertIsNone(parse_weight('—'))
        self.assertIsNone(parse_height('-'))
        for invalid in ('6-12', '6-', '70', 'NaN'):
            with self.assertRaises(SourceError):
                parse_height(invalid)
        with self.assertRaises(SourceError):
            parse_weight('0')

    def test_table_combined_measurements_and_hometown_keep_evidence(self):
        original = copy.deepcopy(RECORD)
        result = parse_roster_profiles(ROSTER, source_url=URL, season=2026, sport='baseball', records=[RECORD])[0]
        profile = result['profile']
        self.assertEqual(profile['height_inches'], '74.00')
        self.assertEqual(profile['weight_lbs'], '205.00')
        self.assertEqual(profile['hometown'], 'Albany, N.Y.')
        self.assertEqual(profile['roster_position'], 'RHP/1B')
        self.assertEqual(profile['source_fields']['weight_lbs']['raw_value'], '205 lbs')
        self.assertEqual(profile['source_fields']['height_inches']['season'], 2026)
        self.assertEqual(RECORD, original)

    def test_responsive_roster_labels_are_not_measurements_or_positions(self):
        # Presto roster tables repeat the column label inside each mobile cell.
        content = f'''<h1>2026 Baseball Roster</h1><table><thead><tr>
            <th>Name</th><th>Pos.</th><th>Ht.</th><th>Wt.</th><th>Hometown / High School</th>
            </tr></thead><tbody><tr><td><a href="{BIO_URL}">Alex Test</a></td>
            <td><span class="label">Pos.:</span> RHP/1B</td>
            <td><span class="label">Ht.:</span> 5-11</td>
            <td><span class="label">Wt.:</span> 160</td>
            <td><span class="label">Hometown / High School:</span> Albany / Central</td>
            </tr></tbody></table>'''.encode()
        result = enrich_roster_profiles(content, [RECORD], source_url=URL, season=2026, sport='baseball')
        profile = result['records'][0]['profile']
        self.assertEqual((profile['height_inches'], profile['weight_lbs']), ('71.00', '160.00'))
        self.assertEqual((profile['roster_position'], profile['hometown'], profile['high_school']),
                         ('RHP/1B', 'Albany', 'Central'))
        self.assertEqual(result['warnings'], [])
        self.assertEqual(profile['source_fields']['height_inches']['raw_value'], '5-11')

    def test_presto_thumbnail_links_do_not_replace_the_named_athlete(self):
        content = f'''<h1>2026 Baseball Roster</h1><table><thead><tr>
            <th>Name</th><th>Pos.</th><th>Cl.</th><th>Ht.</th></tr></thead><tbody><tr>
            <td><a class="player-image" href="{BIO_URL}"><img src="/photos/alex.jpg"></a>
            <a href="{BIO_URL}">Alex Test</a></td><td><span class="label">Pos.:</span> RHP</td>
            <td><span class="label">Cl.:</span> So.</td><td><span class="label">Ht.:</span> 5-11</td>
            </tr></tbody></table>'''.encode()
        records = parse_roster(content, source_url=URL, season=2026, sport='baseball')
        self.assertEqual((records[0]['source_id'], records[0]['class_year'], records[0]['position']), ('123', 'SO', 'P'))
        self.assertEqual(records[0]['photo_url'], 'https://athletics.example.edu/photos/alex.jpg')
        enriched = enrich_roster_profiles(content, records, source_url=URL, season=2026, sport='baseball')
        self.assertEqual(enriched['records'][0]['profile']['height_inches'], '71.00')
        self.assertEqual(enriched['warnings'], [])
        background = content.replace(b'<img src="/photos/alex.jpg">',
            b'<span style="background-image:url(\'/photos/alex.jpg?crop=1&amp;width=200\');"></span>')
        records = parse_roster(background, source_url=URL, season=2026, sport='baseball')
        self.assertEqual(records[0]['photo_url'], 'https://athletics.example.edu/photos/alex.jpg?crop=1&width=200')

    def test_name_id_contradiction_fails_not_attached_to_neighbor(self):
        with self.assertRaisesMessage(SourceError, 'source ID and athlete name disagree'):
            parse_roster_profiles(ROSTER.replace(b'Alex Test</a>', b'Other Person</a>'), source_url=URL,
                                  season=2026, sport='baseball', records=[RECORD])

    def test_another_season_or_sport_cannot_supply_details(self):
        for content in (ROSTER.replace(b'2026', b'2027'), ROSTER.replace(b'Baseball', b'Softball')):
            with self.assertRaises(SourceError):
                parse_roster_profiles(content, source_url=URL, season=2026, sport='baseball', records=[RECORD])

    def test_malformed_optional_measurement_is_reported_without_discarding_hometown(self):
        result = enrich_roster_profiles(ROSTER.replace(b'205 lbs', b'0'), [RECORD], source_url=URL,
                                       season=2026, sport='baseball')
        self.assertEqual(result['counts']['weight_lbs'], 0)
        self.assertEqual(result['counts']['height_inches'], 1)
        self.assertEqual(result['records'][0]['profile']['hometown'], 'Albany, N.Y.')
        self.assertEqual(result['warnings'][0]['field'], 'weight_lbs')

    def test_biography_plain_text_labeled_fields_and_identity(self):
        profile = parse_biography_profile(BIO, source_url=BIO_URL, season=2026, sport='baseball', player_name='Alex Test', source_id='123')
        self.assertEqual(profile['bio'], 'Played varsity baseball.')
        self.assertEqual(profile['hometown'], 'Albany, N.Y.')
        self.assertEqual(profile['height_inches'], '74.00')
        with self.assertRaises(SourceError):
            parse_biography_profile(BIO, source_url=BIO_URL, season=2026, sport='baseball', player_name='Other Person', source_id='123')

    def test_current_bio_cannot_borrow_historical_roster_year(self):
        content = BIO.replace(b'2026 Baseball Roster', b'2027 Baseball Roster') + b'<li class="sidearm-roster-player-historical">2026 Pitcher</li>'
        with self.assertRaises(SourceError):
            parse_biography_profile(content, source_url=BIO_URL, season=2026, sport='baseball', player_name='Alex Test', source_id='123')

    def test_biography_requests_are_bounded_without_truncating_roster_metadata(self):
        second = {**RECORD, 'first_name': 'Sam', 'source_id': '456', 'source_url': BIO_URL.replace('123', '456')}
        row = ROSTER.decode().split('<tbody>')[1].split('</tbody>')[0]
        content = ROSTER.replace(b'</tbody>', row.replace('Alex Test', 'Sam Test').replace('/123', '/456').encode() + b'</tbody>')
        with patch('league.player_profiles.fetch_source', return_value=BIO) as fetch:
            result = enrich_roster_profiles(content, [RECORD, second], source_url=URL, season=2026,
                                           sport='baseball', include_bios=True, bio_limit=1)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(result['counts']['height_inches'], 2)
        self.assertEqual(result['counts']['bio'], 1)

    def test_real_2026_chapman_softball_cards_and_decorated_print_names(self):
        url = 'https://athletics.chapman.edu/sports/softball/roster/2026'
        content = captured('sciac_rosters2026', url)
        records = parse_roster(content, source_url=url, season=2026, sport='softball', allow_unknown_positions=True)
        result = enrich_roster_profiles(content, records, source_url=url, season=2026, sport='softball')
        player = next(record for record in result['records'] if record['source_id'] == '9247')
        self.assertEqual(player['first_name'], 'Milla')
        self.assertEqual(player['profile']['height_inches'], '61.00')
        self.assertEqual(player['profile']['hometown'], 'Mililani, Hawaii')
        self.assertEqual(result['counts']['height_inches'], 26)
        self.assertEqual(result['counts']['weight_lbs'], 0)

    def test_real_2026_caltech_baseball_roster_and_carroll_biography(self):
        url = 'https://gocaltech.com/sports/baseball/roster/2026'
        content = captured('sciac_rosters2026', url)
        records = parse_roster(content, source_url=url, season=2026, sport='baseball', allow_unknown_positions=True)
        result = enrich_roster_profiles(content, records, source_url=url, season=2026, sport='baseball')
        first = result['records'][0]['profile']
        self.assertEqual(first['height_inches'], '71.00')
        self.assertEqual(first['hometown'], 'Murrieta, Calif.')
        url = 'https://gopios.com/sports/softball/roster/julia-hupp/17004'
        profile = parse_biography_profile(captured('roster_audit2026', url), source_url=url, season=2026,
                                         sport='softball', player_name='Julia Hupp', source_id='17004')
        self.assertEqual(profile['hometown'], 'Yorkville, Ill.')
        self.assertIn('Appeared in 11 games', profile['bio'])
        self.assertNotIn('Read Full Bio', profile['bio'])

    def test_real_2026_presto_biographies_pin_canonical_academic_season(self):
        for sport, name, identifier, height, hometown in [
            ('baseball', 'Nolan Sniffen', 'sniffen_nolan_wrd6', '72.00', 'Ossining, NY'),
            ('softball', 'Meaghan Finn', 'finn_meghan_dvhw', '67.00', 'Cohoes, NY'),
        ]:
            code = 'bsb' if sport == 'baseball' else 'sball'
            url = f'https://www.sagegators.com/sports/{code}/2025-26/bios/{identifier}'
            content = captured('player_profiles2026', url)
            profile = parse_biography_profile(content, source_url=url, season=2026, sport=sport,
                                             player_name=name, source_id=identifier)
            self.assertEqual(profile['height_inches'], height)
            self.assertEqual(profile['hometown'], hometown)
            self.assertIn('2026', profile['bio'])
            self.assertNotIn('Player statistics', profile['bio'])
            with self.assertRaises(SourceError):
                parse_biography_profile(content.replace(b'2025-26', b'2026-27'), source_url=url, season=2026,
                                         sport=sport, player_name=name, source_id=identifier)
            with self.assertRaises(SourceError):
                parse_biography_profile(content + f'<h2>2027 {sport.title()} Roster</h2>'.encode(), source_url=url,
                                         season=2026, sport=sport, player_name=name, source_id=identifier)

    def test_real_2026_sidearm_biography_section_id_without_class(self):
        url = 'https://hwsathletics.com/sports/baseball/roster/christian-petry/23271'
        profile = parse_biography_profile(captured('player_profiles2026', url), source_url=url,
                                         season=2026, sport='baseball', player_name='Christian Petry', source_id='23271')
        self.assertIn('All-Liberty League second team', profile['bio'])
        self.assertIn('2026:', profile['bio'])
        self.assertNotIn('Biography', profile['bio'])
        self.assertNotIn('Read Full Bio', profile['bio'])

    def test_cache_replay_preserves_actual_retrieval_wall_time(self):
        import hashlib
        with tempfile.TemporaryDirectory() as temp:
            metadata = capture_source(ROSTER, url=URL, directory=temp)
            metadata['fetched_at'] = '2026-02-01T12:00:00+00:00'
            (Path(temp) / metadata['metadata_file']).write_text(json.dumps(metadata))
            index = Path(temp) / ('url-' + hashlib.sha256(URL.encode()).hexdigest() + '.index.json')
            index.write_text(json.dumps({'metadata': metadata['metadata_file']}))
            result = enrich_roster_profiles(ROSTER, [RECORD], source_url=URL, season=2026, sport='baseball', capture_dir=temp)
            profile = result['records'][0]['profile']
            self.assertEqual(profile['retrieved_at'], metadata['fetched_at'])
            self.assertEqual(profile['source_fields']['height_inches']['retrieved_at'], metadata['fetched_at'])


class ProfileCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.conference = Conference.objects.create(name='Official', slug='official', calendar_url='https://conference.example.edu/calendar')
        cls.team = RealTeam.objects.create(name='School', abbreviation='SCHOOL', sport='baseball', conference=cls.conference,
                                          roster_url='https://athletics.example.edu/sports/baseball/roster/{season}')
        ConferenceMembership.objects.create(team=cls.team, conference=cls.conference, season=2026, sport='baseball')
        cls.player = Player.objects.create(real_team=cls.team, first_name='Alex', last_name='Test', season=2026,
                                          position='P', source_id='123', source_url=BIO_URL)

    def test_preview_no_writes_apply_preserves_player_id_and_source_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            report = Path(temp) / 'profile.json'
            args = ['--season', '2026', '--conference', 'official', '--sport', 'baseball', '--report', str(report)]
            with patch('league.management.commands.sync_player_profiles.fetch_source', return_value=ROSTER):
                call_command('sync_player_profiles', *args, stdout=io.StringIO())
                self.assertEqual(PlayerProfile.objects.count(), 0)
                self.assertEqual(json.loads(report.read_text())['field_counts']['hometown'], 1)
                call_command('sync_player_profiles', *args, '--apply', stdout=io.StringIO())
            self.player.refresh_from_db()
            self.assertEqual(self.player.source_id, '123')
            self.assertEqual(self.player.profile.player_id, self.player.pk)
            self.assertEqual(self.player.profile.weight_lbs, Decimal('205.00'))
            self.assertEqual(Player.objects.count(), 1)
