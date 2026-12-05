"""Seed official conference sources and season membership without touching fantasy data."""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from league.catalog_sources import (CONFERENCES, conference_defaults, school_aliases, conference_teams,
                                    conference_membership_source)
from league.models import Conference, ConferenceMembership
from league.program_onboarding import resolve_program
from league.sources import SourceError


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
                try:
                    self._seed_programs(conference, slug, sport, season)
                except SourceError as exc:
                    raise CommandError(str(exc)) from exc

    def _seed_programs(self, conference, slug, sport, season):
        count = 0
        for name, abbreviation, domain in conference_teams(slug, sport):
            team = resolve_program(name=name, abbreviation=abbreviation, sport=sport, season=season,
                conference=conference, athletics_url='https://' + domain, aliases=school_aliases(name, abbreviation))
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
                          'source_url': conference_membership_source(slug, sport, season)},
            )
            if not created and (membership.conference_id != conference.pk or membership.sport != sport):
                raise CommandError(f'{team} already has conflicting conference or sport membership in {season}.')
            count += 1
        self.stdout.write(f'{conference.name}: {count} {sport} programs configured for {season}.')
        from league.program_coaches import sync_program_coaches
        sync_program_coaches(season=season, sport=sport, conferences=[conference])
