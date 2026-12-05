"""Record reviewed official evidence for a transfer or another cross-season identity."""
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError

from league.careers import link_career_players
from league.models import Player
from league.sources import SourceError, canonical_url, read_capture


class Command(BaseCommand):
    help = 'Preview a reviewed career identity assertion; record it with --apply after checking its captured official evidence.'

    def add_arguments(self, parser):
        parser.add_argument('--player', type=int, required=True)
        parser.add_argument('--other-player', type=int, required=True)
        parser.add_argument('--capture', required=True, help='Existing checksummed official source metadata file.')
        parser.add_argument('--reason', required=True, help='Explicit published evidence connecting these existing athlete identities.')
        parser.add_argument('--actor', help='Optional active meta commissioner username.')
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        try:
            players = {player.pk: player for player in Player.objects.filter(pk__in=[options['player'], options['other_player']]).select_related('real_team')}
            if len(players) != 2:
                raise CommandError('Select two distinct existing roster identities.')
            _, metadata = read_capture(Path(options['capture']))
            if not options['apply']:
                self.stdout.write(f'Preview: {options["player"]} / {options["other_player"]}; source {canonical_url(metadata["url"])}; SHA-256 {metadata["sha256"]}. No identities changed.')
                return
            actor = None
            if options['actor']:
                actor = get_user_model().objects.filter(username=options['actor'], is_active=True, is_staff=True, is_superuser=True).first()
                if actor is None:
                    raise CommandError('The audit actor must be an active meta commissioner.')
            link = link_career_players(players[options['player']], players[options['other_player']],
                source_url=metadata['url'], source_sha256=metadata['sha256'], evidence=options['reason'], actor=actor)
            self.stdout.write(f'Career link {link.pk} recorded; existing roster and fantasy IDs preserved.')
        except (SourceError, ValidationError, PermissionDenied, OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
