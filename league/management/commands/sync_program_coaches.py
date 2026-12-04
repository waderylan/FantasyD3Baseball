"""Create coaching slots from the explicit annual source catalog, without HTTP."""
from django.core.management.base import BaseCommand, CommandError

from league.models import Conference
from league.program_coaches import sync_program_coaches


class Command(BaseCommand):
    help = 'Ensure one school coaching slot for verified annual programs; named coaches and fantasy history stay unchanged.'

    def add_arguments(self, parser):
        parser.add_argument('--season', required=True, type=int)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], default='all')
        parser.add_argument('--conference', action='append')

    def handle(self, *args, **options):
        if not 1900 <= options['season'] <= 2200:
            raise CommandError('Season must be between 1900 and 2200.')
        slugs = options['conference'] or ['all']
        if 'all' in slugs and slugs != ['all']:
            raise CommandError('--conference all cannot be combined with individual conference slugs.')
        conferences = Conference.objects.filter(is_sample=False)
        if slugs != ['all']:
            conferences = conferences.filter(slug__in=slugs)
            if set(conferences.values_list('slug', flat=True)) != set(slugs):
                raise CommandError('Choose existing non-sample conferences.')
        result = sync_program_coaches(season=options['season'],
            sport=None if options['sport'] == 'all' else options['sport'], conferences=conferences)
        if not result['programs']:
            raise CommandError('No verified program memberships in this season and sport scope.')
        self.stdout.write(f'{result["programs"]} school coaching slots; {result["created"]} created, {result["existing"]} already present.')
