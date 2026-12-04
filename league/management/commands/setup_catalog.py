"""Seed official conference sources and season membership without touching fantasy data."""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from league.catalog_sources import CONFERENCES, conference_defaults
from league.models import Conference, ConferenceMembership, RealTeam


class Command(BaseCommand):
    help = 'Configure official D3 baseball sources and season membership.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--conference', action='append', choices=list(CONFERENCES))

    @transaction.atomic
    def handle(self, *args, **options):
        season = options['season']
        if season != 2026:
            raise CommandError('The bundled membership registry is verified for 2026. Add verified membership for another season in admin.')
        for slug in options['conference'] or CONFERENCES:
            conference, _ = Conference.objects.update_or_create(slug=slug, defaults=conference_defaults(slug))
            count = 0
            for name, abbreviation, domain in CONFERENCES[slug]['teams']:
                team = RealTeam.objects.filter(abbreviation=abbreviation).first()
                if team is None:
                    team = RealTeam.objects.filter(name__iexact=name).first()
                if team is None:
                    team = RealTeam(name=name, abbreviation=abbreviation)
                team.conference = conference
                if not team.roster_url:
                    team.roster_url = f'https://{domain}/sports/baseball/roster/{{season}}'
                team.save()
                membership, created = ConferenceMembership.objects.get_or_create(
                    team=team, season=season,
                    defaults={'conference': conference, 'source_url': conference.roster_directory_url},
                )
                if not created and membership.conference_id != conference.pk:
                    raise CommandError(f'{team} already belongs to another conference in {season}.')
                count += 1
            self.stdout.write(f'{conference.name}: {count} programs configured for {season}.')
