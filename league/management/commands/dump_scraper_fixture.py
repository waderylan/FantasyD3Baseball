import json
from pathlib import Path

from django.core import serializers
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Exists, OuterRef

from league.models import Conference, ConferenceMembership, RealTeam, Player, PlayerProfile


class Command(BaseCommand):
    help = 'Export only shared conference, team, and season-roster catalog records.'

    def add_arguments(self, parser):
        parser.add_argument('--output', default='.local/catalog-fixture.json')
        parser.add_argument('--season', type=int)

    def handle(self, *args, **options):
        records = []
        annual_profiles = ConferenceMembership.objects.filter(team_id=OuterRef('player__real_team_id'),
            season=OuterRef('player__season'), sport=OuterRef('player__real_team__sport'),
            conference__is_sample=False)
        selections = [
            (Conference.objects.filter(is_sample=False).order_by('pk'), ('name', 'slug', 'website_url', 'calendar_url', 'softball_calendar_url', 'roster_directory_url', 'adapter', 'is_sample')),
            (RealTeam.objects.exclude(conference__is_sample=True).order_by('pk'), ('name', 'abbreviation', 'sport', 'conference', 'roster_url', 'logo_url', 'aliases')),
            (ConferenceMembership.objects.filter(conference__is_sample=False).order_by('pk'), ('conference', 'team', 'season', 'sport', 'source_url')),
            (Player.objects.exclude(real_team__conference__is_sample=True).order_by('pk'), ('first_name', 'last_name', 'position', 'class_year', 'real_team', 'season', 'source_id', 'source_url', 'photo_url')),
            (PlayerProfile.objects.exclude(player__real_team__conference__is_sample=True).filter(Exists(annual_profiles)).order_by('pk'),
                ('player', 'height_inches', 'weight_lbs', 'hometown', 'high_school', 'roster_position', 'bio',
                 'source_url', 'source_sha256', 'source_fields', 'retrieved_at')),
        ]
        for queryset, desired in selections:
            if queryset.model in (Player, ConferenceMembership) and options['season']:
                queryset = queryset.filter(season=options['season'])
            elif queryset.model == PlayerProfile and options['season']:
                queryset = queryset.filter(player__season=options['season'])
            known = {field.name for field in queryset.model._meta.fields}
            relations = {RealTeam: 'conference', ConferenceMembership: 'team', Player: 'real_team',
                         PlayerProfile: 'player__real_team'}
            if queryset.model in relations:
                queryset = queryset.select_related(relations[queryset.model])
            objects = list(queryset)
            identities = set()
            for obj in objects:
                key = obj.natural_key()
                if ((isinstance(obj, Player) and not obj.source_id)
                        or (isinstance(obj, PlayerProfile) and not obj.player.source_id)):
                    key = (*key[:-2], *(value.casefold() for value in key[-2:]))
                if key in identities:
                    raise CommandError(f'Ambiguous {obj._meta.label} identity {key}; reconcile before exporting.')
                identities.add(key)
            records.extend(json.loads(serializers.serialize('json', objects,
                use_natural_foreign_keys=True, use_natural_primary_keys=True,
                fields=[field for field in desired if field in known])))
        output = Path(options['output'])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(records, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        self.stdout.write(self.style.SUCCESS(f'Wrote {len(records)} catalog records to {output}.'))
