"""SCIAC programs verified separately in the official 2026 sport standings.

Baseball: https://thesciac.org/standings.aspx?path=baseball
Softball: https://thesciac.org/standings.aspx?path=softball
Caltech plays baseball; it is absent from the 2026 softball standings.
"""

SCIAC_VERIFIED_SEASON = 2026

SCIAC_CONFERENCES = {
    'sciac': {
        'name': 'Southern California Intercollegiate Athletic Conference',
        'website_url': 'https://thesciac.org',
        'teams': [
            ('Claremont-Mudd-Scripps', 'SCICMS', 'cmsathletics.org'),
            ('Pomona-Pitzer', 'SCIPP', 'sagehens.com'),
            ('University of Redlands', 'SCIRED', 'goredlands.com'),
            ('Chapman University', 'SCICHAP', 'athletics.chapman.edu'),
            ('University of La Verne', 'SCILV', 'leopardathletics.com'),
            ('California Lutheran University', 'SCICLU', 'clusports.com'),
            ('Whittier College', 'SCIWHIT', 'wcpoets.com'),
            ('Occidental College', 'SCIOXY', 'oxyathletics.com'),
            ('California Institute of Technology', 'SCICALTECH', 'gocaltech.com'),
        ],
        'softball_teams': [
            ('University of Redlands', 'SCIRED', 'goredlands.com'),
            ('Chapman University', 'SCICHAP', 'athletics.chapman.edu'),
            ('University of La Verne', 'SCILV', 'leopardathletics.com'),
            ('Whittier College', 'SCIWHIT', 'wcpoets.com'),
            ('Claremont-Mudd-Scripps', 'SCICMS', 'cmsathletics.org'),
            ('Pomona-Pitzer', 'SCIPP', 'sagehens.com'),
            ('California Lutheran University', 'SCICLU', 'clusports.com'),
            ('Occidental College', 'SCIOXY', 'oxyathletics.com'),
        ],
    },
}

SCIAC_TEAM_ALIASES = {
    'SCICMS': ['Claremont-Mudd-Scripps Colleges', 'Claremont-M-S', 'CMS'],
    'SCIPP': ['Pomona-Pitzer', 'Pomona Pitzer'],
    'SCIRED': ['Redlands'],
    'SCICHAP': ['Chapman'],
    'SCILV': ['La Verne'],
    'SCICLU': ['California Lutheran', 'Cal Lutheran', 'Cal. Lutheran'],
    'SCIWHIT': ['Whittier'],
    'SCIOXY': ['Occidental', 'Oxy'],
    'SCICALTECH': ['Caltech', 'Cal Tech'],
}

# Official SCIAC event school metadata and the linked box-score captions use
# these spellings for the same host. They apply only to that supplied host.
SCIAC_SOURCE_HOST_ALIASES = {
    'bethesdaathletics.com': ['Bethesda University', 'Bethesda University of California'],
    'gustavus.edu': ['Gustavus Adolphus', 'Gust. Adolphus'],
}
