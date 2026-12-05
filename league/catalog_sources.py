"""Official source registry. Membership is explicitly seeded for the stated season.

Standings are the membership authority; NCSA is a discovery directory only.
URLs containing ``{season}`` are expanded by the catalog commands.
"""

DIRECTORY_URL = 'https://www.ncsasports.org/baseball/division-3-colleges'


def roster_source_url(configured_url, *, season, sport):
    """Expand a configured source, correcting reviewed season-specific routes."""
    from urllib.parse import urlsplit
    url = configured_url.format(season=season)
    parts = urlsplit(url)
    host = (parts.hostname or '').lower().removeprefix('www.')
    # These official pages identify 2026 in their actual roster headings. Sage
    # publishes Presto routes; its default Sidearm-shaped routes return 404.
    # Keep the correction year-specific; later rosters need fresh validation.
    if (host == 'sagegators.com' and season == 2026 and sport in {'baseball', 'softball'}
            and parts.path.rstrip('/') == f'/sports/{sport}/roster/{season}'):
        code = {'baseball': 'bsb', 'softball': 'sball'}[sport]
        return f'https://www.sagegators.com/sports/{code}/2025-26/roster'
    if parsed_route := NORTHWEST_ROSTER_ROUTES.get((host, sport, season)):
        if parts.path.rstrip('/') == f'/sports/{sport}/roster/{season}' and not parts.query:
            return parsed_route
    return cne_roster_source_url(url, season=season, sport=sport)

# Same-institution migrations verified by the captured official 2026 roster
# headers and school source links in roster_audit2026. Redirects outside these
# explicit groups cannot supply another school's roster or statistics facts.
SCHOOL_REDIRECT_HOSTS = [
    {'athletics.sjfc.edu', 'sjfathletics.com'},
    {'ucpioneers.com', 'uticapioneers.com'},
    {'smithpioneers.com', 'gosmithbears.com'},
]

from .catalog_expansion import EXPANDED_CONFERENCES, EXPANSION_TEAM_ALIASES
from .catalog_sciac import SCIAC_CONFERENCES, SCIAC_TEAM_ALIASES, SCIAC_SOURCE_HOST_ALIASES
from .catalog_cne import CNE_CONFERENCES, CNE_TEAM_ALIASES, CNE_SOURCE_HOST_ALIASES, cne_roster_source_url
from .catalog_northwest import (NORTHWEST_CONFERENCES, NORTHWEST_TEAM_ALIASES,
    NORTHWEST_REDIRECT_HOSTS, NORTHWEST_ROSTER_ROUTES, NORTHWEST_POSITION_CORRECTIONS)
from .catalog_sunyac import SUNYAC_CONFERENCES, SUNYAC_TEAM_ALIASES

SCHOOL_REDIRECT_HOSTS.extend(NORTHWEST_REDIRECT_HOSTS)

# Exact school display variants, scoped to the athletics host supplied by the
# official conference feed. They cannot match an unrelated matchup opponent.
SOURCE_HOST_ALIASES = {
    'beaconsathletics.com': ['UMass Boston', 'Mass.-Boston'],
    'blugolds.com': ['UW-Eau Claire', 'Wis.-Eau Claire', 'University of Wisconsin Eau Claire'],
    'uwlathletics.com': ['UW-La Crosse', 'Wis.-La Crosse', 'University of Wisconsin La Crosse'],
    'wnegoldenbears.com': ['Western New England', 'Western New Eng.'],
    'jwuathletics.com': ['Johnson & Wales (Providence)', 'JWU (Providence)',
                         'Johnson & Wales (RI)', 'Johnson & Wales (Rhode Island)'],
    'njcugothicknights.com': ['NJCU', 'New Jersey City'],
    'gonyuathletics.com': ['New York U.', 'New York University', 'NYUW'],
    'sjliathletics.com': ["St. Joseph's (L.I.)", "St. Joseph's University Long Island"],
    'wentworthathletics.com': ['Wentworth', 'Wentworth Institute of Technology'],
    'stevensducks.com': ['Stevens', 'Stevens Tech'],
    'ycpspartans.com': ['York (Pa.)', 'York College of Pennsylvania'],
    'illinoistechathletics.com': ['Illinois Tech', 'Illinois Institute of Technology'],
    'uwsyellowjackets.com': ['Wis.-Superior', 'UW-Superior'],
    'psuduboisathletics.com': ['Penn St.-DuBois', 'Penn State Du Bois'],
    'psuharrisburgsports.com': ['PennState Harrisburg', 'Penn State Harrisburg'],
    'athletics.concordia.edu': ['Concordia (Texas)', 'Concordia University Texas'],
    'gocobbers.com': ["Concordia-M'head", 'Concordia (Minn.)', 'Concordia College Moorhead'],
    'usjbluejays.com': ['Saint Joseph (Conn.)', 'University of Saint Joseph'],
    'sjbkathletics.com': ["St. Joseph's (Brkln)", "St. Joseph's Bkln", "St. Joseph's University Brooklyn"],
    'mmabucs.com': ['Mass. Maritime', 'Massachusetts Maritime Academy'],
    'greenbayphoenix.com': ['Wis.-Green Bay', 'Green Bay'],
    'athletics.northpark.edu': ['North Park Universit', 'North Park University'],
    'vtsuhornets.com': ['Vermont State Lyndon', 'VSU Lyndon', 'VTSU Lyndon'],
    'athletics.sjfc.edu': ['St. John Fisher Cardinals', 'St. John Fisher University'],
    'sjfathletics.com': ['St. John Fisher Cardinals', 'St. John Fisher University'],
    'pittgreensburgathletics.com': ['Pitt.-Greensburg', 'University of Pittsburgh at Greensburg'],
    'centenarycyclones.com': ['Centenary Cyclones', 'Centenary University (New Jersey)',
                            'Centenary (N.J.)', 'Centenary (New Jersey)'],
    'mountieathletics.com': ['Mt. Aloysius Mounties', 'Mount Aloysius'],
    'cuwfalcons.com': ['Concordia Wisconsin', 'Concordia University (Wis.)'],
    'gocolbymules.com': ['Colby Mules', 'Colby'],
    'uscgasports.com': ['United State Coast Guard Academy', 'United States Coast Guard Academy'],
    'wpupioneers.com': ['William Patterson', 'William Paterson'],
    'rmcathletics.com': ['RNDMAC', 'Randolph-Macon'],
    'msoeraiders.com': ['MSOE', 'Milwaukee School of Engineering'],
    'vikings.lawrence.edu': ['Lawrence Univ. Wis.', 'Lawrence University'],
    'athletics.umf.maine.edu': ['Me.-Farmington', 'University of Maine at Farmington'],
    'athletics.uwstout.edu': ['Wis.-Stout', 'UW-Stout'],
    'rpiathletics.com': ['Rensselaer', 'Rensselaer Polytechnic Institute'],
    'jcusports.com': ['John Carroll Blue Streaks', 'John Carroll University'],
    'kohawkathletics.com': ['Coe College Kohawks', 'Coe'],
    'castletonsports.com': ['Castleton', 'Vermont State Castleton', 'VTSU Castleton'],
    'athletics.pittbradford.org': ['Pittsburgh-Bradford', 'Pitt.-Bradford'],
    'msmcknights.com': ["Mount Saint Mary's (N.Y.)", 'Mount Saint Mary', 'Mt. St. Mary (N.Y.)'],
    'sagegators.com': ['Sage', 'Russell Sage'],
    'ncwcsports.com': ['N.C. Wesleyan', 'North Carolina Wesleyan'],
    'corsairathletics.com': ['Mass.-Dartmouth', 'UMass Dartmouth'],
    'cnusports.com': ['Chris. Newport', 'Christopher Newport'],
    'gomonks.com': ["Saint Joseph's (Me.)", "Saint Joseph's College of Maine"],
    'stoutbluedevils.com': ['Wis.-Stout', 'UW-Stout'],
    'uwrfsports.com': ['Wis.-River Falls', 'UW-River Falls'],
    'letsgopioneers.com': ['Wis.-Platteville', 'UW-Platteville', 'UW-Plattville', 'University of Wisconsin Platteville'],
    'gogusties.com': ['Gust. Adolphus', 'Gustavus Adolphus (MN)'],
    'iwusports.com': ['Ill. Wesleyan', 'Illinois Wesleyan'],
    'athletics.uwsp.edu': ['UW-Stevens Point', 'Wis.-Stevens Point', 'University of Wisconsin Stevens Point'],
    'johnjayathletics.com': ['John Jay', 'John Jay College'],
    'charlotte.jwuathletics.com': ['Johnson & Wales (Charlotte)', 'Johnson & Wales (N.C.)'],
    'emuroyals.com': ['East. Mennonite', 'Eastern Mennonite'],
    'unweagles.com': ['Northwestern-St Paul', 'Northwestern (Minn.)'],
    'cmsathletics.org': ['Claremont-M-S', 'Claremont-Mudd-Scripps'],
    'washubears.com': ['Washington (Mo.)', 'Washington University in St. Louis'],
    'cucougars.com': ['Concordia (IL)', 'Concordia Chicago'],
    'stkatesathletics.com': ['St. Catherine', "St. Kate's", "St. Catherine's U"],
    'uwwsports.com': ['Wis.-Whitewater', 'UW-Whitewater', 'University of Wisconsin Whitewater'],
    'tcnjathletics.com': ['TCNJ', 'The College of New Jersey'],
    'owlsathletics.com': ['MUW', 'Mississippi University for Women'],
    'uwoshkoshtitans.com': ['Wis.-Oshkosh', 'UW-Oshkosh'],
}

SOURCE_HOST_ALIASES.update(SCIAC_SOURCE_HOST_ALIASES)
for _host, _aliases in CNE_SOURCE_HOST_ALIASES.items():
    SOURCE_HOST_ALIASES[_host] = list(dict.fromkeys([*SOURCE_HOST_ALIASES.get(_host, []), *_aliases]))

# The official Charlotte schedule identifies the North Carolina campus.
# https://charlotte.jwuathletics.com/sports/softball/schedule/2026
# A few conference entries omit this school's athletics URL entirely.
SOURCE_NAME_ALIASES = {
    'johnsonwalesnc': ['Johnson & Wales (Charlotte)'],
}

# Official roster typo: the Pos. cell contains B/T. The linked 2026 biography
# identifies his pitching appearances. Keep corrections explicit and sourced.
ROSTER_POSITION_CORRECTIONS = {
    ('BAB', 'baseball', 2026): {
        '9498': {'position': 'P', 'source_url': 'https://babsonathletics.com/sports/baseball/roster/graydon-vyse/9498'},
    },
}

# Box-score display names differ from official roster names. Targets use the
# school's own player ID; each alias is limited to one team, sport, and season.
PLAYER_NAME_ALIASES = {
    ('SUNOSW', 'baseball', 2026): {
        'thomasharrington': {'source_id': '22156', 'source_url': 'https://oswegolakers.com/sports/baseball/roster/thomas-j-harrington/22156'},
    },
    ('TRICT', 'baseball', 2026): {
        'timmydomizio': {'source_id': '14224', 'source_url': 'https://bantamsports.com/sports/baseball/roster/timothy-domizio/14224'},
        'quinnsotero': {'source_id': '14243', 'source_url': 'https://bantamsports.com/sports/baseball/roster/quintin-sotero/14243'},
        'aidanpotholm': {'source_id': '14292', 'source_url': 'https://bantamsports.com/sports/baseball/roster/aiden-potholm/14292'},
    },
    ('BATES', 'baseball', 2026): {
        'diegosarabia': {'source_id': '17228', 'source_url': 'https://gobatesbobcats.com/sports/baseball/roster/diego-r-sarabia/17228'},
    },
    ('MID', 'baseball', 2026): {
        'pspielman': {'source_id': '19947', 'source_url': 'https://athletics.middlebury.edu/sports/baseball/roster/pablo-spielman-rodriguez/19947'},
    },
    ('BAB', 'baseball', 2026): {
        'robertchristensen': {'source_id': '9478', 'source_url': 'https://babsonathletics.com/sports/baseball/roster/bobby-christensen/9478'},
    },
    ('SALVE', 'baseball', 2026): {
        'lortiz': {'source_id': '10792', 'source_url': 'https://salveathletics.com/sports/baseball/roster/luis-ortiz-ramirez/10792'},
        'luisortiz': {'source_id': '10792', 'source_url': 'https://salveathletics.com/sports/baseball/roster/luis-ortiz-ramirez/10792'},
    },
    ('EMPBRK', 'baseball', 2026): {
        'brendenpajak': {'source_id': '16245', 'source_url': 'https://gobrockport.com/sports/baseball/roster/brendan-pajak/16245'},
    },
    ('ODAEMU', 'baseball', 2026): {
        'hadybruno': {'source_id': '4295', 'source_url': 'https://emuroyals.com/sports/baseball/roster/hadikell-bruno/4295'},
    },
    ('TRICT', 'softball', 2026): {
        'abbyalper': {'source_id': '14247', 'source_url': 'https://bantamsports.com/sports/softball/roster/abigail-alper/14247'},
    },
    ('AMH', 'softball', 2026): {
        'annapromozic': {'source_id': '18220', 'source_url': 'https://athletics.amherst.edu/sports/softball/roster/anna-primozic/18220'},
    },
    ('DICK', 'baseball', 2026): {
        'jcantalupo': {'source_id': '8895', 'source_url': 'https://dickinsonathletics.com/sports/baseball/roster/glen-cantalupo-jr-/8895'},
    },
    ('CCINPU', 'baseball', 2026): {
        'llee': {'source_id': '7071', 'source_url': 'https://athletics.northpark.edu/sports/baseball/roster/lebaron-lee-jr-/7071'},
    },
    ('LITCASTLET', 'baseball', 2026): {
        'jrraby': {'source_id': '13138', 'source_url': 'https://www.castletonsports.com/sports/baseball/roster/mikey-raby-jr-/13138'},
    },
    ('MCD', 'baseball', 2026): {
        'camsimon': {'source_id': '10693', 'source_url': 'https://mcdanielathletics.com/sports/baseball/roster/cameron-simon/10693'},
    },
    ('HAV', 'softball', 2026): {
        'kamabode': {'source_id': '10742', 'source_url': 'https://haverfordathletics.com/sports/softball/roster/kamaha-o-bode/10742'},
    },
    ('CCIWHEATON', 'baseball', 2026): {
        'seandmyotrowicz': {'source_id': '11788', 'source_url': 'https://athletics.wheaton.edu/sports/baseball/roster/sean-dmytrowicz/11788'},
    },
    ('CCIIWU', 'baseball', 2026): {
        'johnphilliferraro': {'source_id': '21914', 'source_url': 'https://www.iwusports.com/sports/baseball/roster/john-philip-ferraro/21914'},
    },
    ('CCICARROLL', 'baseball', 2026): {
        'gabriellee': {'source_id': '16940', 'source_url': 'https://gopios.com/sports/baseball/roster/gabe-lee/16940'},
        'joshuabell': {'source_id': '16931', 'source_url': 'https://gopios.com/sports/baseball/roster/josh-bell/16931'},
    },
    ('MUHL', 'baseball', 2026): {
        'danbeagleiii': {'source_id': '9261', 'source_url': 'https://muhlenbergsports.com/sports/baseball/roster/daniel-beagle/9261'},
    },
    ('BAB', 'softball', 2026): {
        'lexisealy': {'source_id': '9505', 'source_url': 'https://babsonathletics.com/sports/softball/roster/lexi-sealey/9505'},
    },
    ('WPI', 'softball', 2026): {
        'elizabethjordan': {'source_id': '11531', 'source_url': 'https://athletics.wpi.edu/sports/softball/roster/liz-jordan/11531'},
    },
    ('SPR', 'softball', 2026): {
        'madisontesto': {'source_id': '13393', 'source_url': 'https://springfieldcollegepride.com/sports/softball/roster/madi-testo/13393'},
    },
    ('EMER', 'softball', 2026): {
        'calsheehan': {'source_id': '3765', 'source_url': 'https://emersonlions.com/sports/softball/roster/caleigh-sheehan/3765'},
        'tessaburroso': {'source_id': '3767', 'source_url': 'https://emersonlions.com/sports/softball/roster/tessa-burosso/3767'},
    },
    ('CCICARROLL', 'softball', 2026): {
        'madelyneckl': {'source_id': '17003', 'source_url': 'https://gopios.com/sports/softball/roster/mady-eckl/17003'},
        'jennavieveandler': {'source_id': '16958', 'source_url': 'https://gopios.com/sports/softball/roster/jenna-andler/16958'},
        'abigailcurtis': {'source_id': '16961', 'source_url': 'https://gopios.com/sports/softball/roster/abby-curtis/16961'},
        'valerieosthoff': {'source_id': '16967', 'source_url': 'https://gopios.com/sports/softball/roster/val-osthoff/16967'},
    },
    ('EMPALFRED', 'baseball', 2026): {
        'benjamincroote': {'source_id': '15405', 'source_url': 'https://gosaxons.com/sports/baseball/roster/ben-croote/15405'},
    },
    ('LITWESTCON', 'baseball', 2026): {
        'nicklobouno': {'source_id': '6926', 'source_url': 'https://westconnathletics.com/sports/baseball/roster/nick-lobuono/6926'},
        'billuntiet': {'source_id': '6938', 'source_url': 'https://westconnathletics.com/sports/baseball/roster/billy-untiet/6938'},
    },
    ('EMPELMIRA', 'baseball', 2026): {
        'benjaminintili': {'source_id': '7449', 'source_url': 'https://athletics.elmira.edu/sports/baseball/roster/ben-intili/7449'},
    },
    ('LITSOUTHER', 'baseball', 2026): {
        'hunterbrisette': {'source_id': '14387', 'source_url': 'https://www.southernmainehuskies.com/sports/baseball/roster/hunter-brissette/14387'},
    },
    ('IC', 'softball', 2026): {
        'maddiecollins': {'source_id': '24804', 'source_url': 'https://athletics.ithaca.edu/sports/softball/roster/madison-collins/24804'},
    },
    ('ODARMC', 'baseball', 2026): {
        'peterphillips': {'source_id': '15415', 'source_url': 'https://rmcathletics.com/sports/baseball/roster/peter-philips/15415'},
        'pphillips': {'source_id': '15415', 'source_url': 'https://rmcathletics.com/sports/baseball/roster/peter-philips/15415'},
    },
    ('JHU', 'baseball', 2026): {
        'mikebaturin': {'source_id': '21448', 'source_url': 'https://hopkinssports.com/sports/baseball/roster/michael-baturin/21448'},
    },
    ('UNI', 'baseball', 2026): {
        'benjaminraphael': {'source_id': '18738', 'source_url': 'https://unionathletics.com/sports/baseball/roster/ben-raphael/18738'},
    },
    ('BARD', 'baseball', 2026): {
        'charlielehr': {'source_id': '7948', 'source_url': 'https://bardathletics.com/sports/baseball/roster/charles-lehr/7948'},
        'charlesboucher': {'source_id': '7938', 'source_url': 'https://bardathletics.com/sports/baseball/roster/charles-antoine-boucher/7938'},
    },
    ('IC', 'baseball', 2026): {
        'walkeriii': {'source_id': '24934', 'source_url': 'https://athletics.ithaca.edu/sports/baseball/roster/sheldon-jay-walker-iii/24934'},
    },
}

ROSTER_POSITION_CORRECTIONS.update(NORTHWEST_POSITION_CORRECTIONS)

CONFERENCES = {
    'liberty': {
        'name': 'Liberty League', 'website_url': 'https://libertyleagueathletics.com',
        'teams': [
            ('Bard College', 'BARD', 'bardathletics.com'),
            ('Clarkson University', 'CU', 'clarksonathletics.com'),
            ('Hobart College', 'HOB', 'hwsathletics.com'),
            ('Ithaca College', 'IC', 'athletics.ithaca.edu'),
            ('Rensselaer Polytechnic Institute', 'RPI', 'rpiathletics.com'),
            ('Rochester Institute of Technology', 'RIT', 'ritathletics.com'),
            ('Skidmore College', 'SKI', 'skidmoreathletics.com'),
            ('St. Lawrence University', 'SLU', 'saintsathletics.com'),
            ('Union College', 'UNI', 'unionathletics.com'),
            ('University of Rochester', 'UR', 'uofrathletics.com'),
            ('Vassar College', 'VAS', 'vassarathletics.com'),
        ],
    },
    'nescac': {
        'name': 'NESCAC', 'website_url': 'https://nescac.com',
        'teams': [
            ('Amherst College', 'AMH', 'athletics.amherst.edu'),
            ('Bates College', 'BATES', 'gobatesbobcats.com'),
            ('Bowdoin College', 'BOW', 'athletics.bowdoin.edu'),
            ('Colby College', 'COLBY', 'colbyathletics.com'),
            ('Hamilton College', 'HAM', 'athletics.hamilton.edu'),
            ('Middlebury College', 'MID', 'athletics.middlebury.edu'),
            ('Trinity College (Conn.)', 'TRICT', 'bantamsports.com'),
            ('Tufts University', 'TUFTS', 'gotuftsjumbos.com'),
            ('Wesleyan University', 'WES', 'athletics.wesleyan.edu'),
            ('Williams College', 'WIL', 'ephsports.williams.edu'),
        ],
    },
    'centennial': {
        'name': 'Centennial Conference', 'website_url': 'https://centennial.org',
        'teams': [
            ('Dickinson College', 'DICK', 'dickinsonathletics.com'),
            ('Franklin & Marshall College', 'FANDM', 'godiplomats.com'),
            ('Gettysburg College', 'GET', 'gettysburgsports.com'),
            ('Haverford College', 'HAV', 'haverfordathletics.com'),
            ('Johns Hopkins University', 'JHU', 'hopkinssports.com'),
            ('McDaniel College', 'MCD', 'mcdanielathletics.com'),
            ('Muhlenberg College', 'MUHL', 'muhlenbergsports.com'),
            ('Swarthmore College', 'SWAT', 'swarthmoreathletics.com'),
            ('Ursinus College', 'URS', 'ursinusathletics.com'),
            ('Washington College', 'WAC', 'washcollsports.com'),
        ],
    },
    'newmac': {
        'name': 'NEWMAC', 'website_url': 'https://newmacsports.com',
        'teams': [
            ('Babson College', 'BAB', 'babsonathletics.com'),
            ('Clark University', 'CLARK', 'clarkathletics.com'),
            ('United States Coast Guard Academy', 'CGA', 'coastguardathletics.com'),
            ('Emerson College', 'EMER', 'emersonlions.com'),
            ('Massachusetts Institute of Technology', 'MIT', 'mitathletics.com'),
            ('Salve Regina University', 'SALVE', 'salveathletics.com'),
            ('Springfield College', 'SPR', 'springfieldcollegepride.com'),
            ('Wheaton College (Mass.)', 'WHEATONMA', 'wheatoncollegelyons.com'),
            ('Worcester Polytechnic Institute', 'WPI', 'athletics.wpi.edu'),
        ],
    },
}

CONFERENCES.update(EXPANDED_CONFERENCES)
CONFERENCES.update(SCIAC_CONFERENCES)
CONFERENCES.update(CNE_CONFERENCES)
CONFERENCES.update(NORTHWEST_CONFERENCES)
CONFERENCES.update(SUNYAC_CONFERENCES)

# Verified separately against each official 2026 softball standings page.
SOFTBALL_ABBREVIATIONS = {
    'liberty': {'CU', 'IC', 'RPI', 'RIT', 'SKI', 'SLU', 'UNI', 'UR'},
    'nescac': {'AMH', 'BATES', 'BOW', 'COLBY', 'HAM', 'MID', 'TRICT', 'TUFTS', 'WES', 'WIL'},
    'centennial': {'DICK', 'FANDM', 'GET', 'HAV', 'MCD', 'MUHL', 'SWAT', 'URS', 'WAC'},
    'newmac': {'BAB', 'CLARK', 'CGA', 'EMER', 'MIT', 'SALVE', 'SPR', 'WHEATONMA', 'WPI'},
}
SOFTBALL_EXTRA_TEAMS = {
    'newmac': [('Wellesley College', 'WELL', 'wellesleyblue.com'), ('Smith College', 'SMITH', 'smithpioneers.com')],
}


def conference_teams(slug, sport):
    if sport == 'baseball':
        return CONFERENCES[slug]['teams']
    if 'softball_teams' in CONFERENCES[slug]:
        return CONFERENCES[slug]['softball_teams']
    return [team for team in CONFERENCES[slug]['teams'] if team[1] in SOFTBALL_ABBREVIATIONS[slug]] + SOFTBALL_EXTRA_TEAMS.get(slug, [])


def conference_defaults(slug):
    row = CONFERENCES[slug]
    base = row['website_url']
    return {
        'name': row['name'], 'website_url': base,
        'calendar_url': row.get('calendar_url', base + '/calendar.aspx?path=baseball'),
        'softball_calendar_url': row.get('softball_calendar_url', base + '/calendar.aspx?path=softball'),
        'roster_directory_url': row.get('roster_directory_url', base + '/standings.aspx?path=baseball'),
        'adapter': row.get('adapter', 'sidearm'),
    }


def conference_membership_source(slug, sport, season):
    row = CONFERENCES[slug]
    return row.get('membership_sources', {}).get((sport, season),
        conference_defaults(slug)['roster_directory_url'].replace('path=baseball', f'path={sport}'))


def school_aliases(name, abbreviation):
    import re
    short = re.sub(r'\s+(?:College|University)$', '', name)
    special = {
        'RPI': ['RPI', 'Rensselaer'], 'RIT': ['RIT'], 'UR': ['Rochester'],
        'SLU': ['St. Lawrence', 'St Lawrence'], 'TRICT': ['Trinity', 'Trinity (Conn.)'],
        'MIT': ['MIT'], 'WPI': ['WPI'], 'CGA': ['Coast Guard'],
        'WHEATONMA': ['Wheaton', 'Wheaton (Mass.)'], 'FANDM': ['Franklin & Marshall', 'F&M'],
        'WAC': ['Washington College', 'Washington (Md.)'],
    }
    return list(dict.fromkeys([abbreviation, short, *special.get(abbreviation, []),
                              *EXPANSION_TEAM_ALIASES.get(abbreviation, []),
                              *SCIAC_TEAM_ALIASES.get(abbreviation, []),
                              *CNE_TEAM_ALIASES.get(abbreviation, []),
                              *NORTHWEST_TEAM_ALIASES.get(abbreviation, []),
                              *SUNYAC_TEAM_ALIASES.get(abbreviation, [])]))


for _registry in (NORTHWEST_CONFERENCES, SUNYAC_CONFERENCES):
    for _row in _registry.values():
        for _name, _abbreviation, _domain in [*_row['teams'], *_row['softball_teams']]:
            _host = _domain.lower().removeprefix('www.')
            SOURCE_HOST_ALIASES[_host] = list(dict.fromkeys([
                *SOURCE_HOST_ALIASES.get(_host, []), _name, *school_aliases(_name, _abbreviation)]))
