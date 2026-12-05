"""Official Northwest Conference programs verified in the 2026 sport standings.

Baseball and softball memberships are independent. Whitman appears in baseball
only. The conference's responsive calendar supports the shared Sidearm adapter.
"""

NORTHWEST_VERIFIED_SEASON = 2026

NORTHWEST_CONFERENCES = {
    'northwest': {
        'name': 'Northwest Conference',
        'website_url': 'https://nwcsports.com',
        'teams': [
            ('George Fox University', 'NWCGFU', 'athletics.georgefox.edu'),
            ('Lewis & Clark College', 'NWCLC', 'golcathletics.com'),
            ('Linfield University', 'NWCLIN', 'golinfieldwildcats.com'),
            ('Pacific University', 'NWCPAC', 'goboxers.com'),
            ('Pacific Lutheran University', 'NWCPLU', 'golutes.com'),
            ('University of Puget Sound', 'NWCUPS', 'loggerathletics.com'),
            ('Whitman College', 'NWCWHM', 'whitmanblues.com'),
            ('Whitworth University', 'NWCWHW', 'whitworthpirates.com'),
            ('Willamette University', 'NWCWIL', 'wubearcats.com'),
        ],
        'softball_teams': [
            ('George Fox University', 'NWCGFU', 'athletics.georgefox.edu'),
            ('Lewis & Clark College', 'NWCLC', 'golcathletics.com'),
            ('Linfield University', 'NWCLIN', 'golinfieldwildcats.com'),
            ('Pacific University', 'NWCPAC', 'goboxers.com'),
            ('Pacific Lutheran University', 'NWCPLU', 'golutes.com'),
            ('University of Puget Sound', 'NWCUPS', 'loggerathletics.com'),
            ('Whitworth University', 'NWCWHW', 'whitworthpirates.com'),
            ('Willamette University', 'NWCWIL', 'wubearcats.com'),
        ],
    },
}

NORTHWEST_TEAM_ALIASES = {
    'NWCGFU': ['George Fox'],
    'NWCLC': ['Lewis & Clark', 'Lewis and Clark', 'L&C'],
    'NWCLIN': ['Linfield'],
    'NWCPAC': ['Pacific', 'Pacific (Ore.)', 'Pacific (OR)', 'Pacific (Oregon)'],
    'NWCPLU': ['Pacific Lutheran', 'PLU'],
    'NWCUPS': ['Puget Sound'],
    'NWCWHM': ['Whitman'],
    'NWCWHW': ['Whitworth'],
    'NWCWIL': ['Willamette'],
}

# Exact school migrations are corroborated by official-site redirects and the
# requested-season roster identity. These groups never include Carroll's gopios
# domain or Lewis-Clark State's lcwarriors domain: those are different schools.
NORTHWEST_REDIRECT_HOSTS = [
    {'lcpioneers.com', 'golcathletics.com'},
    {'athletics.whitman.edu', 'whitmanblues.com'},
]

NORTHWEST_ROSTER_ROUTES = {
    ('wubearcats.com', 'baseball', 2026): 'https://wubearcats.com/sports/bsb/2025-26/roster',
    ('wubearcats.com', 'softball', 2026): 'https://wubearcats.com/sports/sball/2025-26/roster',
}

# The primary list leaves this athlete's position empty; her exact official
# biography explicitly labels the 2026 position Utility. No game stats are used.
NORTHWEST_POSITION_CORRECTIONS = {
    ('NWCPLU', 'softball', 2026): {
        '15145': {
            'position': 'IF',
            'source_url': 'https://golutes.com/sports/softball/roster/aby-redwine/15145',
            'source_sha256': 'd80987cff0cf0881006b183334b5bfd68327a5bbcbcaf8691eca026b085231b4',
            'season': 2026,
            'player_name': 'Aby Redwine',
            'published_position': 'Utility',
        },
    },
}


def northwest_source_urls(abbreviation, sport, season=2026):
    """Return reviewed 2026 source URLs without inferring another year's pages."""
    if season != NORTHWEST_VERIFIED_SEASON or sport not in {'baseball', 'softball'}:
        raise ValueError('Northwest source routes are verified for the 2026 season only.')
    programs = NORTHWEST_CONFERENCES['northwest']['teams' if sport == 'baseball' else 'softball_teams']
    matches = [host for _, code, host in programs if code == abbreviation]
    if len(matches) != 1:
        raise ValueError('No verified Northwest program for this sport and season.')
    host = matches[0]
    roster = NORTHWEST_ROSTER_ROUTES.get((host, sport, season), f'https://{host}/sports/{sport}/roster/{season}')
    schedule = (f'https://{host}/sports/{"bsb" if sport == "baseball" else "sball"}/2025-26/schedule'
        if host == 'wubearcats.com' else f'https://{host}/sports/{sport}/schedule/{season}')
    return {'roster': roster, 'schedule': schedule,
        'standings': f'https://nwcsports.com/standings.aspx?path={sport}',
        'calendar': f'https://nwcsports.com/calendar.aspx?path={sport}', 'adapter': 'sidearm'}
