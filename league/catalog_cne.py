"""Conference of New England membership verified in separate official 2026 standings.

Baseball: https://cnesports.org/standings.aspx?path=baseball&standings=308
Softball: https://cnesports.org/standings.aspx?path=softball&standings=309
Johnson & Wales is the Providence program; UNE appears only in softball.
"""

CNE_VERIFIED_SEASON = 2026

_BASEBALL = [
    ('Endicott College', 'CNEENDI', 'ecgulls.com'),
    ('University of Hartford', 'CNEHART', 'hartfordhawks.com'),
    ('Western New England University', 'CNEWNE', 'wnegoldenbears.com'),
    ('Nichols College', 'CNENICH', 'nicholsathletics.com'),
    ('Roger Williams University', 'CNERWU', 'rwuhawks.com'),
    ('Wentworth Institute of Technology', 'CNEWENT', 'wentworthathletics.com'),
    ('Johnson & Wales University (Providence)', 'CNEJWU', 'providence.jwuathletics.com'),
    ('Gordon College', 'CNEGORD', 'athletics.gordon.edu'),
    ('Suffolk University', 'CNESUFF', 'gosuffolkrams.com'),
    ('Curry College', 'CNECURR', 'curryathletics.com'),
]

CNE_CONFERENCES = {
    'cne': {
        'name': 'Conference of New England',
        'website_url': 'https://cnesports.org',
        'membership_sources': {
            ('baseball', 2026): 'https://cnesports.org/standings.aspx?path=baseball&standings=308',
            ('softball', 2026): 'https://cnesports.org/standings.aspx?path=softball&standings=309',
        },
        'teams': _BASEBALL,
        'softball_teams': [*_BASEBALL, ('University of New England', 'CNEUNE', 'athletics.une.edu')],
    },
}

CNE_TEAM_ALIASES = {
    'CNEENDI': ['Endicott'],
    'CNEHART': ['Hartford', 'Univ. of Hartford'],
    'CNEWNE': ['Western New England', 'Western New Eng.', 'WNE'],
    'CNENICH': ['Nichols'],
    'CNERWU': ['Roger Williams', 'RWU'],
    'CNEWENT': ['Wentworth'],
    'CNEJWU': ['Johnson & Wales University', 'Johnson & Wales', 'Johnson & Wales (Providence)',
               'JWU (Providence)', 'Johnson & Wales University (RI)', 'Johnson & Wales (RI)', 'Johnson & Wales (Rhode Island)'],
    'CNEGORD': ['Gordon'],
    'CNESUFF': ['Suffolk'],
    'CNECURR': ['Curry'],
    'CNEUNE': ['UNE', 'Univ. of New England'],
}

# These display names belong only to the explicitly supplied official school
# host. They never identify the Charlotte or North Carolina JWU program.
CNE_SOURCE_HOST_ALIASES = {
    'jwuathletics.com': ['Johnson & Wales University', 'Johnson & Wales', 'Johnson & Wales University (Providence)',
                         'Johnson & Wales (Providence)', 'JWU (Providence)'],
    'providence.jwuathletics.com': ['Johnson & Wales University', 'Johnson & Wales', 'Johnson & Wales University (Providence)',
                                    'Johnson & Wales (Providence)', 'Johnson & Wales University (RI)', 'JWU (Providence)'],
    'ecgulls.com': ['Endicott College', 'Endicott'],
    'hartfordhawks.com': ['University of Hartford', 'Hartford', 'Univ. of Hartford'],
    'athletics.une.edu': ['University of New England', 'UNE', 'Univ. of New England'],
}

# Populated only with roster routes whose displayed requested-season headings
# have been checked against the captured primary school source.
CNE_ROSTER_SOURCE_OVERRIDES = {
    (host, sport, 2026): f'https://{host}/sports/{code}/2025-26/roster'
    for host in ('ecgulls.com', 'curryathletics.com', 'gosuffolkrams.com', 'wentworthathletics.com')
    for sport, code in (('baseball', 'bsb'), ('softball', 'sball'))
}
def cne_roster_source_url(url, *, season, sport):
    """Correct only verified 2026 default routes, preserving configured custom URLs."""
    from urllib.parse import urlsplit
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower().removeprefix('www.')
    if parsed.path.rstrip('/') == f'/sports/{sport}/roster/{season}' and not parsed.query:
        return CNE_ROSTER_SOURCE_OVERRIDES.get((host, sport, season), url)
    return url
