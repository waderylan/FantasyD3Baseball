from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Describe scoring calculation behavior.'

    def handle(self, *args, **options):
        self.stdout.write('Points are calculated from game logs using each league\'s scoring settings. No shared point cache is maintained.')
