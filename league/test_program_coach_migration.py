"""Run the coaching slot upgrade against an isolated populated source catalog."""
import copy
import datetime as dt
import unittest

from django.db import connections
from django.db.migrations.executor import MigrationExecutor


class ProgramCoachMigrationTests(unittest.TestCase):
    def test_forward_preserves_named_coach_ownership_and_reversal_keeps_person_rows(self):
        original = connections['default']
        config = copy.deepcopy(original.settings_dict)
        config['NAME'] = ':memory:'
        connection = original.__class__(config, alias='default')
        connections['default'] = connection
        try:
            executor = MigrationExecutor(connection)
            before = [('league', '0033_schedule_source_lifecycle')]
            after = [('league', '0034_program_coaching_slots')]
            executor.migrate(before)
            old = executor.loader.project_state(before).apps
            conf = old.get_model('league', 'Conference').objects.create(name='Verified', slug='verified')
            sample = old.get_model('league', 'Conference').objects.create(name='Sample', slug='sample', is_sample=True)
            Team = old.get_model('league', 'RealTeam')
            Membership = old.get_model('league', 'ConferenceMembership')
            real = []
            for sport in ('baseball', 'softball'):
                program = Team.objects.create(name='College', abbreviation='COL', sport=sport, conference=conf)
                Membership.objects.create(team=program, conference=conf, sport=sport, season=2026)
                Membership.objects.create(team=program, conference=conf, sport=sport, season=2027)
                real.append(program)
            for name, current, annual, team_sport, member_sport in [
                    ('Unknown', conf, None, 'baseball', 'baseball'),
                    ('Sample current', sample, conf, 'baseball', 'baseball'),
                    ('Sample annual', conf, sample, 'baseball', 'baseball'),
                    ('Wrong sport', conf, conf, 'baseball', 'softball')]:
                program = Team.objects.create(name=name, abbreviation=name[:10], sport=team_sport, conference=current)
                if annual:
                    Membership.objects.create(team=program, conference=annual, sport=member_sport, season=2026)
            coach = old.get_model('league', 'Coach').objects.create(real_team=real[0], first_name='Existing', last_name='Coach')
            actor = old.get_model('auth', 'User').objects.create(username='manager')
            league = old.get_model('competition', 'League').objects.create(name='Existing league', commissioner=actor, season=2026)
            fantasy = old.get_model('competition', 'Team').objects.create(league=league, owner=actor, name='Existing team')
            entry = old.get_model('competition', 'CoachRosterEntry').objects.create(league=league, team=fantasy, coach=coach)
            week = old.get_model('competition', 'Week').objects.create(league=league, number=1, start_date=dt.date(2026, 3, 2), end_date=dt.date(2026, 3, 8))
            lineup = old.get_model('competition', 'CoachLineup').objects.create(team=fantasy, week=week, coach=coach)
            executor = MigrationExecutor(connection); executor.migrate(after)
            new = executor.loader.project_state(after).apps
            Coach = new.get_model('league', 'Coach')
            self.assertEqual(list(Coach.objects.filter(kind='program').order_by('real_team_id').values_list('real_team_id', flat=True)), [p.pk for p in real])
            self.assertFalse(Coach.objects.filter(kind='program').exclude(first_name='', last_name='').exists())
            self.assertEqual(Coach.objects.get(pk=coach.pk).kind, 'person')
            self.assertEqual(Coach.objects.get(pk=coach.pk).first_name, 'Existing')
            self.assertEqual(new.get_model('competition', 'CoachRosterEntry').objects.get(pk=entry.pk).coach_id, coach.pk)
            self.assertEqual(new.get_model('competition', 'CoachLineup').objects.get(pk=lineup.pk).coach_id, coach.pk)
            executor = MigrationExecutor(connection); executor.migrate(before)
            reversed_apps = executor.loader.project_state(before).apps
            self.assertEqual(list(reversed_apps.get_model('league', 'Coach').objects.values_list('pk', flat=True)), [coach.pk])
            executor = MigrationExecutor(connection); executor.migrate(after)
            new = executor.loader.project_state(after).apps
            self.assertEqual(new.get_model('league', 'Coach').objects.filter(kind='program').count(), 2)
        finally:
            connection.close()
            connections['default'] = original
