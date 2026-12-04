"""Explicit commissioner-run postseason processing; no scheduler or network."""
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError

from competition.models import League
from competition.playoffs import process_playoffs


class Command(BaseCommand):
    help = 'Freeze completed playoff scores and advance winners. Repeated processing preserves recorded results.'

    def add_arguments(self, parser):
        parser.add_argument('--league', required=True, type=int)
        parser.add_argument('--actor', required=True, type=int, help='Current commissioner account ID.')
        parser.add_argument('--reason', required=True)

    def handle(self, *args, **options):
        try:
            league = League.objects.get(pk=options['league'])
            actor = get_user_model().objects.get(pk=options['actor'])
            changed = process_playoffs(league, actor=actor, reason=options['reason'])
        except (League.DoesNotExist, get_user_model().DoesNotExist, PermissionDenied, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'{changed} playoff changes; live weeks and unresolved ties remain pending.')
