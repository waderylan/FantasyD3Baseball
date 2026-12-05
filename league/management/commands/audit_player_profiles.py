"""Audit source evidence and report optional roster metadata coverage."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db.models import F

from league.models import ConferenceMembership, Player
from league.profile_storage import PROFILE_FIELDS, validate_player_profile
from league.sources import SourceError


class Command(BaseCommand):
    help = 'Read-only audit of season-specific player profile evidence and field coverage.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], default='all')
        parser.add_argument('--conference', action='append')
        parser.add_argument('--report')

    def handle(self, *args, **options):
        season = options['season']
        if not 2000 <= season <= 2100:
            raise CommandError('Season must be between 2000 and 2100.')
        memberships = ConferenceMembership.objects.filter(season=season,
            conference__is_sample=False, sport=F('team__sport')).exclude(team__conference__is_sample=True)
        if options['sport'] != 'all':
            memberships = memberships.filter(sport=options['sport'])
        if options['conference']:
            memberships = memberships.filter(conference__slug__in=options['conference'])
        membership_map = {item['team_id']: item for item in memberships.values(
            'team_id', 'sport', 'conference__slug')}
        players = Player.objects.filter(season=season, real_team_id__in=membership_map).select_related('real_team', 'profile')
        groups = {}
        errors = []
        totals = {'players': 0, 'profiles': 0, **dict.fromkeys(PROFILE_FIELDS, 0)}
        for player in players.iterator():
            membership = membership_map[player.real_team_id]
            key = (membership['conference__slug'], membership['sport'])
            group = groups.setdefault(key, {'conference': key[0], 'sport': key[1],
                'players': 0, 'profiles': 0, **dict.fromkeys(PROFILE_FIELDS, 0)})
            for counts in (totals, group):
                counts['players'] += 1
            profile = getattr(player, 'profile', None)
            if profile is None:
                continue
            for counts in (totals, group):
                counts['profiles'] += 1
                for field in PROFILE_FIELDS:
                    counts[field] += getattr(profile, field) not in (None, '')
            values = {field: getattr(profile, field) for field in PROFILE_FIELDS}
            values.update(source_url=profile.source_url, source_sha256=profile.source_sha256,
                source_fields=profile.source_fields, retrieved_at=profile.retrieved_at)
            try:
                if validate_player_profile(player, values) is None:
                    raise SourceError('Stored profile has no evidenced fields.')
                profile.full_clean()
            except Exception as exc:
                # Auditing must report malformed stored evidence rather than stop
                # at the first row; this command never changes source facts.
                errors.append({'player_id': player.pk, 'error': str(exc)})
        report = {'schema': 1, 'season': season, 'sport': options['sport'],
            'conferences': options['conference'] or [], 'status': 'failed' if errors else 'passed',
            'counts': totals, 'coverage': [groups[key] for key in sorted(groups)],
            'error_count': len(errors), 'errors': errors}
        payload = json.dumps(report, indent=2, sort_keys=True) + '\n'
        if options['report']:
            path = Path(options['report'])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(payload, encoding='utf-8')
        self.stdout.write(payload)
        if errors:
            raise CommandError(f'{len(errors)} invalid player profile(s); see audit report.')
