"""Official source registry. Membership is explicitly seeded for the stated season.

Standings are the membership authority; NCSA is a discovery directory only.
URLs containing ``{season}`` are expanded by the catalog commands.
"""

DIRECTORY_URL = 'https://www.ncsasports.org/baseball/division-3-colleges'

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


def conference_defaults(slug):
    row = CONFERENCES[slug]
    base = row['website_url']
    return {
        'name': row['name'], 'website_url': base,
        'calendar_url': base + '/calendar.aspx?path=baseball',
        'roster_directory_url': base + '/standings.aspx?path=baseball',
        'adapter': 'sidearm',
    }
