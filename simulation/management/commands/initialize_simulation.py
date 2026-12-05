from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from simulation.workspaces import initialize_run


class Command(BaseCommand):
    help = 'Initialize the single run in a newly migrated marked simulation instance.'

    def handle(self, *args, **options):
        try:
            run = initialize_run()
        except ValidationError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'Initialized simulation {run.pk}: {run.name}')
