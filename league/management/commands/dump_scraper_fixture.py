import json
from pathlib import Path

from django.core import serializers
from django.core.management.base import BaseCommand

from league.models import Conference, ConferenceMembership, RealTeam, Player


class Command(BaseCommand):
    help = 'Export only shared conference, team, and season-roster catalog records.'

    def add_arguments(self, parser):
        parser.add_argument('--output', default='.local/catalog-fixture.json')
        parser.add_argument('--season', type=int)

    def handle(self, *args, **options):
        records = []
        selections = [
            (Conference.objects.filter(is_sample=False).order_by('pk'), ('name', 'slug', 'website_url', 'calendar_url', 'softball_calendar_url', 'roster_directory_url', 'adapter', 'is_sample')),
            (RealTeam.objects.exclude(conference__is_sample=True).order_by('pk'), ('name', 'abbreviation', 'sport', 'conference', 'roster_url', 'logo_url', 'aliases')),
            (ConferenceMembership.objects.filter(conference__is_sample=False).order_by('pk'), ('conference', 'team', 'season', 'sport', 'source_url')),
            (Player.objects.exclude(real_team__conference__is_sample=True).order_by('pk'), ('first_name', 'last_name', 'position', 'class_year', 'real_team', 'season', 'source_id', 'source_url', 'photo_url')),
        ]
        for queryset, desired in selections:
            if queryset.model in (Player, ConferenceMembership) and options['season']:
                queryset = queryset.filter(season=options['season'])
            known = {field.name for field in queryset.model._meta.fields}
            records.extend(json.loads(serializers.serialize('json', queryset, fields=[field for field in desired if field in known])))
        output = Path(options['output'])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(records, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        self.stdout.write(self.style.SUCCESS(f'Wrote {len(records)} catalog records to {output}.'))
