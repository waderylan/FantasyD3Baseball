import io

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from .forms import LeagueForm
from .landing_views import catalog_coverage
from .models import League
from .services import create_league


class SampleCatalogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=io.StringIO())

    def test_demo_catalog_is_excluded_from_real_coverage_and_league_form(self):
        coverage = catalog_coverage({'season': '2026'})
        self.assertEqual(coverage['catalog']['players'], 0)
        self.assertEqual(coverage['catalog']['teams'], 0)
        self.assertEqual(coverage['catalog']['games'], 0)
        self.assertFalse(LeagueForm().fields['conferences'].queryset.exists())

    def test_public_league_cannot_select_sample_conference(self):
        owner = get_user_model().objects.create_user(username='real-manager')
        sample = League.objects.filter(policy__is_demo=True).first()
        with self.assertRaises(ValidationError):
            create_league(actor=owner, name='Real league', team_name='Team', season=2026,
                          conference_ids=list(sample.conferences.values_list('pk', flat=True)))
