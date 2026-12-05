"""Create deterministic, offline sample leagues without touching private data."""
import datetime
import random
from itertools import cycle

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from league.models import (Coach, Conference, ConferenceMembership, HittingGameLog,
                           PitchingGameLog, Player, RealGame, RealTeam)
from competition.models import (Activity, CoachLineup, CoachRosterEntry, Draft,
                                DraftPick, League, LeaguePolicy, Lineup, Matchup,
                                RosterEntry, SLOT_LIMITS, Team, Trade, TradeItem, Week, default_scoring)

SEASON = 2026
CATALOG_MARKER = 'https://example.invalid/fantasy-d3-demo/v1/'
TEAM_NAMES = ('Harbor Hawks', 'Cedar Foxes', 'Summit Owls', 'River Otters')
SCHOOLS = ('Sample Harbor College', 'Sample Cedar College', 'Sample Summit College', 'Sample River College')


class Command(BaseCommand):
    help = 'Create baseball and softball sample leagues with fictional 2026 statistics. No network access.'

    def add_arguments(self, parser):
        parser.add_argument('--seed', type=int, default=2026, help='Reproducible random seed for simulated snake draft picks (default: 2026).')
        parser.add_argument('--reset', action='store_true', help='Rebuild explicitly selected demo league IDs; retain their sample catalog.')
        parser.add_argument('--league-id', action='append', type=int, dest='league_ids', help='Demo league ID to reset; repeat for both sports. Requires --reset.')

    def handle(self, *args, **options):
        if getattr(settings, 'SIMULATION_MODE', False):
            raise CommandError('Sample demo data cannot be created in a live-source simulation.')
        return self._handle(*args, **options)

    @transaction.atomic
    def _handle(self, *args, **options):
        selected = options['league_ids'] or []
        if options['reset'] != bool(selected):
            raise CommandError('Use --reset with an explicit --league-id for each demo league to rebuild.')
        sports = ('baseball', 'softball')
        if selected:
            leagues = list(League.objects.filter(pk__in=selected, policy__is_demo=True))
            if len(leagues) != len(set(selected)) or any(
                league.name != f'Fantasy D3 {league.sport.title()} Demo' or league.season != SEASON
                for league in leagues
            ):
                raise CommandError('Reset accepts only the reserved, explicitly flagged demo league IDs. No changes were committed.')
            sports = [league.sport for league in leagues]
        for sport in sports:
            league = self._seed(sport, reset=options['reset'], seed=options['seed'])
            self.stdout.write(self.style.SUCCESS(f'{league.name}: /leagues/{league.pk}/ (sample data, read-only)'))

    def _account(self, sport, index):
        username = f'__demo_{sport}_{index}'
        user, created = get_user_model().objects.get_or_create(username=username, defaults={'is_active': False})
        if created:
            user.set_unusable_password()
            user.save(update_fields=['password'])
        elif user.is_active or user.has_usable_password() or user.is_staff or user.is_superuser:
            raise CommandError(f'Reserved demo account {username} is in use. No changes were committed.')
        if user.fantasy_teams.exclude(league__policy__is_demo=True).exists() or user.commissioned_leagues.exclude(policy__is_demo=True).exists():
            raise CommandError('A sample account belongs to a private league. No changes were committed.')
        return user

    def _catalog(self, sport):
        conference, created = Conference.objects.get_or_create(slug=f'fantasy-d3-sample-{sport}', defaults={
            'name': f'Sample {sport.title()} Conference', 'website_url': CATALOG_MARKER + sport, 'is_sample': True,
        })
        if conference.website_url != CATALOG_MARKER + sport:
            raise CommandError('The reserved sample conference is in use. No changes were committed.')
        if not conference.is_sample:
            conference.is_sample = True
            conference.save(update_fields=['is_sample'])
        schools = []
        for index, name in enumerate(SCHOOLS):
            school, _ = RealTeam.objects.get_or_create(name=name, sport=sport, defaults={
                'abbreviation': f'DEMO{index + 1}', 'conference': conference,
            })
            if school.conference_id != conference.pk:
                raise CommandError('A sample school belongs to another conference. No changes were committed.')
            membership, _ = ConferenceMembership.objects.get_or_create(team=school, season=SEASON, defaults={
                'conference': conference, 'sport': sport, 'source_url': CATALOG_MARKER,
            })
            if membership.conference_id != conference.pk or membership.sport != sport:
                raise CommandError('A sample school has conflicting season membership. No changes were committed.')
            schools.append(school)
        return conference, schools

    def _player(self, school, index, position):
        player, _ = Player.objects.get_or_create(real_team=school, season=SEASON, source_id=f'demo-v1-{index}', defaults={
            'first_name': 'Sample', 'last_name': f'{school.abbreviation}-{index:02}',
            'position': position, 'class_year': 'JR', 'source_url': CATALOG_MARKER,
        })
        if player.position != position or player.source_url != CATALOG_MARKER:
            raise CommandError('A sample player has conflicting catalog data. No changes were committed.')
        return player

    def _seed(self, sport, *, reset, seed):
        name = f'Fantasy D3 {sport.title()} Demo'
        matches = League.objects.filter(name=name)
        if matches.count() > 1:
            raise CommandError('Multiple leagues use a reserved demo name. No changes were committed.')
        existing = matches.first()
        if existing and not LeaguePolicy.objects.filter(league=existing, is_demo=True).exists():
            raise CommandError('A private league uses a reserved demo name. No changes were committed.')
        if existing and (existing.sport != sport or existing.season != SEASON):
            raise CommandError('The reserved demo league has conflicting sport or season. No changes were committed.')
        users = [self._account(sport, index) for index in range(4)]
        if existing:
            if existing.commissioner_id != users[0].pk or set(existing.teams.values_list('owner_id', flat=True)) != {user.pk for user in users}:
                raise CommandError('The demo contains non-sample owners. No changes were committed.')
            if not reset:
                return existing
            from competition.playoffs import clear_playoffs_for_reset
            clear_playoffs_for_reset(existing)
            from competition.community_models import Announcement, Notification, TradeListing, TradeNeed
            from competition.waiver_models import WaiverRound, WaiverSettings
            Announcement.objects.filter(league=existing).delete()
            Notification.objects.filter(league=existing).delete()
            TradeListing.objects.filter(league=existing).delete()
            TradeNeed.objects.filter(team__league=existing).delete()
            WaiverRound.objects.filter(league=existing).delete()
            WaiverSettings.objects.filter(league=existing).delete()
            # DraftPick protects its team. Remove only this league's picks first.
            DraftPick.objects.filter(draft__league=existing).delete()
            Draft.objects.filter(league=existing).delete()
            existing.teams.all().delete()
            existing.weeks.all().delete()
            existing.activity.all().delete()
            existing.invitations.all().delete()
            existing.stat_overrides.all().delete()
            existing.name, existing.status, existing.roster_size = name, 'active', 18
            existing.scoring = default_scoring()
            existing.save(update_fields=['name', 'status', 'roster_size', 'scoring'])
        conference, schools = self._catalog(sport)
        league = existing or League.objects.create(name=name, sport=sport, season=SEASON, commissioner=users[0], status='active')
        LeaguePolicy.objects.get_or_create(league=league, defaults={'is_demo': True})
        league.conferences.set([conference])
        teams = []
        rng = random.Random(f'{seed}:{sport}')
        pool = {position: [] for position in ('C', 'IF', 'OF', 'P')}
        slots = []
        position_cycle = cycle(('C', 'IF', 'OF', 'P'))
        for slot, count in SLOT_LIMITS.items():
            for slot_number in range(1, count + 1):
                position = next(position_cycle) if slot == 'BN' else 'IF' if slot == 'DH' else slot
                slots.append((slot, slot_number, position))
        acquired_at = timezone.make_aware(datetime.datetime(SEASON, 2, 1))
        for index, (user, school, team_name) in enumerate(zip(users, schools, TEAM_NAMES)):
            team = Team.objects.create(league=league, owner=user, name=team_name, created_at=acquired_at)
            teams.append(team)
            for number, (_, _, position) in enumerate(slots, start=1):
                pool[position].append(self._player(school, number, position))
            # Free agents have distinct source IDs and remain available for browsing.
            for number, position in ((19, 'IF'), (20, 'P')):
                pool[position].append(self._player(school, number, position))
            coach, _ = Coach.objects.get_or_create(real_team=school, first_name='Sample', last_name='Coach')
            CoachRosterEntry.objects.create(league=league, team=team, coach=coach, acquired_at=acquired_at)

        for players in pool.values():
            rng.shuffle(players)
        rng.shuffle(teams)
        draft = Draft.objects.create(league=league, status='complete', rounds=18, current_pick=73,
                                     order=[team.pk for team in teams], started_at=acquired_at)
        for round_index, (slot, slot_number, position) in enumerate(slots):
            order = teams if round_index % 2 == 0 else list(reversed(teams))
            for offset, team in enumerate(order):
                player = pool[position].pop()
                entry = RosterEntry(league=league, team=team, player=player, slot_type=slot,
                                    slot_number=slot_number, acquired_at=acquired_at)
                entry.full_clean()
                entry.save()
                DraftPick.objects.create(draft=draft, number=round_index * 4 + offset + 1,
                                         round_number=round_index + 1, team=team,
                                         player=player, created_at=acquired_at)
        rosters = {team.pk: list(team.roster.order_by('pk')) for team in teams}
        pairings = (((0, 1), (2, 3)), ((0, 2), (1, 3)), ((0, 3), (1, 2)))
        for week_index, pairs in enumerate(pairings):
            start = datetime.date(SEASON, 3, 2) + datetime.timedelta(days=week_index * 7)
            week = Week.objects.create(league=league, number=week_index + 1, start_date=start,
                                       end_date=start + datetime.timedelta(days=6), locked_at=acquired_at)
            for team in teams:
                Lineup.objects.bulk_create([Lineup(team=team, week=week, player=entry.player,
                    slot_type=entry.slot_type, slot_number=entry.slot_number) for entry in rosters[team.pk]])
                CoachLineup.objects.create(team=team, week=week, coach=team.coach_roster.get().coach)
            for home, away in pairs:
                Matchup.objects.create(week=week, home=teams[home], away=teams[away])
                game, _ = RealGame.objects.get_or_create(
                    date=start + datetime.timedelta(days=2), home_team=schools[home], away_team=schools[away], game_number=1,
                    defaults={'winner': schools[home], 'source_url': f'{CATALOG_MARKER}{sport}/week-{week_index + 1}/{home}-{away}'})
                for school_index in (home, away):
                    for player in schools[school_index].players.filter(season=SEASON, source_url=CATALOG_MARKER):
                        if player.position == 'P':
                            PitchingGameLog.objects.get_or_create(player=player, game=game, defaults={
                                'outs': 12 + school_index, 'hits': 3, 'runs': 2, 'er': 2, 'bb': 1,
                                'so': 4 + week_index, 'hr': 0, 'win': school_index == home,
                            })
                        else:
                            HittingGameLog.objects.get_or_create(player=player, game=game, defaults={
                                'ab': 4, 'hits': 1 + (school_index + week_index) % 2, 'runs': 1,
                                'doubles': 1, 'triples': 0, 'hr': 0, 'rbi': 1 + school_index,
                                'bb': 1, 'so': 1, 'sb': week_index % 2, 'cs': 0, 'hbp': 0,
                            })
        trade = Trade.objects.create(league=league, sender=teams[0], receiver=teams[1])
        TradeItem.objects.create(trade=trade, player=rosters[teams[0].pk][-1].player, direction='give')
        TradeItem.objects.create(trade=trade, player=rosters[teams[1].pk][-1].player, direction='receive')
        from competition.demo_extensions import seed_community_examples
        seed_community_examples(league)
        from competition.playoff_demo import seed_sample_playoffs
        seed_sample_playoffs(league)
        Activity.objects.create(league=league, kind='demo', description='Sample league prepared with fictional teams, draft results, and three weeks of statistics.', created_at=acquired_at)
        return league
