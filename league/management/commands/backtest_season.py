"""Compare imported logs against independently published cumulative totals."""
import datetime as dt
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Sum

from league.cumulative_audit import resolve_cumulative_team
from league.ingestion import selected_conferences
from league.models import ConferenceMembership, HittingGameLog, PitchingGameLog
from league.sources import SourceError, fetch_source, parse_season_totals


class Command(BaseCommand):
    help = 'Compare season game logs against official conference cumulative totals; fail on missing games or mismatched stats.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball'], default='baseball')
        parser.add_argument('--conference', action='append')
        parser.add_argument('--capture-dir')
        parser.add_argument('--report', required=True)

    def handle(self, *args, **options):
        season = options['season']
        report = {'schema': 1, 'season': season, 'sport': options['sport'], 'conferences': [], 'failures': 0}
        Path(options['report']).parent.mkdir(parents=True, exist_ok=True)
        try:
            conferences = selected_conferences(options['conference'])
        except SourceError as exc:
            raise CommandError(str(exc)) from exc
        for conference in conferences:
            item = {'conference': conference.slug, 'teams': []}
            url = f'{conference.website_url}/stats.aspx?path={options["sport"]}&year={season}'
            item['source_url'] = url
            try:
                published = parse_season_totals(fetch_source(url, capture_dir=options['capture_dir']), season=season, sport=options['sport'])
                expected_ids = set(ConferenceMembership.objects.filter(conference=conference, season=season, sport=options['sport']).values_list('team_id', flat=True))
                seen_ids = set()
                for team_name in published['hitting']:
                    team = resolve_cumulative_team(team_name, conference=conference, sport=options['sport'], season=season)
                    if team.pk in seen_ids:
                        raise SourceError(f'Multiple cumulative names resolve to {team.abbreviation}.')
                    seen_ids.add(team.pk)
                    entry = {'team': team.abbreviation, 'differences': []}
                    for kind, model in [('hitting', HittingGameLog), ('pitching', PitchingGameLog)]:
                        expected = published[kind][team_name]
                        logs = model.objects.filter(player__real_team=team, player__season=season, game__date__year=season)
                        actual = logs.aggregate(**{field: Sum(field) for field in expected if field != 'games'})
                        actual = {key: value or 0 for key, value in actual.items()}
                        actual['games'] = logs.values('game_id').distinct().count()
                        for field, value in expected.items():
                            if actual[field] != value:
                                entry['differences'].append({'kind': kind, 'stat': field, 'imported': actual[field], 'published': value})
                    entry['status'] = 'failed' if entry['differences'] else 'passed'
                    report['failures'] += bool(entry['differences'])
                    item['teams'].append(entry)
                if expected_ids != seen_ids:
                    raise SourceError(f'Cumulative membership coverage differs: missing IDs {sorted(expected_ids - seen_ids)}, unexpected IDs {sorted(seen_ids - expected_ids)}.')
                item['status'] = 'failed' if any(team['differences'] for team in item['teams']) else 'passed'
            except SourceError as exc:
                item.update(status='failed', error=str(exc))
                report['failures'] += 1
            report['conferences'].append(item)
            self.stdout.write(f'{conference}: {item["status"]}; {len(item["teams"])} cumulative team totals checked.')
            Path(options['report']).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        if report['failures']:
            raise CommandError(f'{report["failures"]} cumulative source or team comparisons failed. Review {options["report"]}.')
