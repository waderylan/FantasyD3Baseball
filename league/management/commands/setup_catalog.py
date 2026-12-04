"""Seed official conference sources and season membership without touching fantasy data."""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from league.catalog_sources import CONFERENCES, conference_defaults, school_aliases, conference_teams
from league.models import Conference, ConferenceMembership, RealTeam


class Command(BaseCommand):
    help = 'Configure official D3 baseball sources and season membership.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], default='baseball')
        parser.add_argument('--sources-only', action='store_true', help='Configure source URLs without asserting annual membership.')
        parser.add_argument('--conference', action='append', choices=[*CONFERENCES, 'all'])

    @transaction.atomic
    def handle(self, *args, **options):
        season = options['season']
        if not 1900 <= season <= 2200:
            raise CommandError('Season must be between 1900 and 2200.')
        if season != 2026 and not options['sources_only']:
            raise CommandError('The bundled membership registry is verified for 2026. Use --sources-only, then discover_catalog for the requested season.')
        slugs = options['conference']
        if slugs and 'all' in slugs and slugs != ['all']:
            raise CommandError('--conference all cannot be combined with individual conference slugs.')
        for slug in CONFERENCES if not slugs or slugs == ['all'] else slugs:
            conference, _ = Conference.objects.update_or_create(slug=slug, defaults=conference_defaults(slug))
            if options['sources_only']:
                self.stdout.write(f'{conference.name}: official sources configured; no season membership assigned.')
                continue
            sports = ['baseball', 'softball'] if options['sport'] == 'all' else [options['sport']]
            for sport in sports:
                self._seed_programs(conference, slug, sport, season)

    def _seed_programs(self, conference, slug, sport, season):
        count = 0
        for name, abbreviation, domain in conference_teams(slug, sport):
            team = RealTeam.objects.filter(abbreviation=abbreviation, sport=sport).first()
            if team is None:
                named = list(RealTeam.objects.filter(name__iexact=name, sport=sport))
                if len(named) > 1:
                    raise CommandError(f'Multiple existing programs match {name}; reconcile their identities first.')
                team = named[0] if named else None
            if team is None:
                team = RealTeam(name=name, abbreviation=abbreviation, sport=sport)
            if RealTeam.objects.filter(name__iexact=name, sport=sport).exclude(pk=team.pk).exists():
                raise CommandError(f'The canonical name and abbreviation for {name} identify different programs.')
            previous_labels = [team.name, team.abbreviation]
            # Keep stable wire identities across independently seeded databases,
            # while retaining the original row and every statistics reference.
            team.name, team.abbreviation, team.conference = name, abbreviation, conference
            team.aliases = list(dict.fromkeys([*team.aliases, *previous_labels, *school_aliases(name, abbreviation)]))
            if not team.roster_url:
                team.roster_url = f'https://{domain}/sports/{sport}/roster/{{season}}'
            team.save()
            membership, created = ConferenceMembership.objects.get_or_create(
                team=team, season=season,
                defaults={'conference': conference, 'sport': sport,
                          'source_url': conference.roster_directory_url.replace('path=baseball', f'path={sport}')},
            )
            if not created and (membership.conference_id != conference.pk or membership.sport != sport):
                raise CommandError(f'{team} already has conflicting conference or sport membership in {season}.')
            count += 1
        self.stdout.write(f'{conference.name}: {count} {sport} programs configured for {season}.')
        from league.program_coaches import sync_program_coaches
        sync_program_coaches(season=season, sport=sport, conferences=[conference])
