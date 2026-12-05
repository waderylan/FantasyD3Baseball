"""Official 2026 SUNYAC membership and school sources, verified per sport."""

SUNYAC_VERIFIED_SEASON = 2026
SUNYAC_PROGRAM_URL = 'https://s3.us-east-2.amazonaws.com/sidearm.nextgen.sites/cortlandreddragons.com/documents/2026/4/16/2026_program_vs._Morrisville_4-18.pdf'
SUNYAC_SOFTBALL_SCHEDULE = 'https://www.cortlandreddragons.com/sports/softball/schedule/2026'

_BASEBALL = [
    ('SUNY Cortland', 'SUNCORT', 'www.cortlandreddragons.com'),
    ('SUNY Oswego', 'SUNOSW', 'oswegolakers.com'),
    ('SUNY New Paltz', 'SUNNP', 'nphawks.com'),
    ('SUNY Oneonta', 'SUNONE', 'oneontaathletics.com'),
    ('SUNY Fredonia', 'SUNFRED', 'fredoniabluedevils.com'),
    ('SUNY Plattsburgh', 'SUNPLAT', 'gocardinalsports.com'),
    ('SUNY Canton', 'SUNCANT', 'rooathletics.com'),
]
SUNYAC_CONFERENCES = {'sunyac': {
    'name': 'State University of New York Athletic Conference',
    'website_url': 'https://sunyacsports.com', 'adapter': 'presto',
    'calendar_url': 'https://sunyacsports.com/sports/bsb/{academic_season}/schedule',
    'softball_calendar_url': 'https://sunyacsports.com/sports/sball/{academic_season}/schedule',
    'roster_directory_url': 'https://sunyacsports.com/sports/bsb/2025-26/standings',
    'membership_sources': {
        ('baseball', 2026): 'https://sunyacsports.com/sports/bsb/2025-26/standings',
        ('softball', 2026): SUNYAC_PROGRAM_URL,
    },
    'teams': _BASEBALL,
    'softball_teams': [*_BASEBALL,
        ('Buffalo State University', 'SUNBUFF', 'buffalostateathletics.com'),
        ('SUNY Morrisville', 'SUNMOR', 'morrisvillemustangs.com'),
        ('SUNY Potsdam', 'SUNPOTS', 'potsdambears.com'),
    ],
}}
SUNYAC_TEAM_ALIASES = {
    'SUNCORT': ['Cortland', 'SUNY Cortland', 'Cortland State'],
    'SUNOSW': ['Oswego', 'Oswego State', 'SUNY Oswego'],
    'SUNNP': ['New Paltz', 'SUNY New Paltz'],
    'SUNONE': ['Oneonta', 'SUNY Oneonta', 'Oneonta State'],
    'SUNFRED': ['Fredonia', 'SUNY Fredonia', 'Fredonia State'],
    'SUNPLAT': ['Plattsburgh', 'SUNY Plattsburgh', 'Plattsburgh State'],
    'SUNCANT': ['Canton', 'SUNY Canton', 'SUNY-Canton'],
    'SUNBUFF': ['Buffalo State', 'Buffalo St.', 'Buffalo State University'],
    'SUNMOR': ['Morrisville', 'Morrisville State', 'SUNY Morrisville'],
    'SUNPOTS': ['Potsdam', 'Potsdam State', 'SUNY Potsdam'],
}
