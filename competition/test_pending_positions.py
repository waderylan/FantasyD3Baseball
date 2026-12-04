from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from league.models import Conference, ConferenceMembership, Player, RealTeam
from . import services
from .landing_views import catalog_coverage


class PendingPositionTests(TestCase):
    def test_unknown_metadata_is_retained_but_never_draftable(self):
        user = get_user_model().objects.create_user(username='pending-review')
        conference = Conference.objects.create(name='Verified Conference', slug='verified')
        team = RealTeam.objects.create(name='Verified School', abbreviation='VER', conference=conference)
        ConferenceMembership.objects.create(conference=conference, team=team, season=2026)
        player = Player.objects.create(first_name='Known', last_name='Identity', real_team=team, season=2026, position='UNK')
        player.full_clean()
        league = services.create_league(actor=user, name='Private', season=2026, conference_ids=[conference.pk], team_name='Team')
        self.assertFalse(services.eligible_players(league).filter(pk=player.pk).exists())
        with self.assertRaises(ValidationError):
            services.add_player(league.teams.get(), player, actor=user)
        coverage = catalog_coverage({'season': '2026'})
        self.assertEqual(coverage['catalog']['players'], 1)
        self.assertEqual(coverage['catalog']['pending_positions'], 1)
