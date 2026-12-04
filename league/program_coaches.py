"""Create school-win scoring slots from verified annual program membership."""
from django.db import transaction
from django.db.models import F

from league.models import Coach, ConferenceMembership, RealTeam


def verified_coaching_programs(*, season=None, sport=None, conferences=None):
    memberships = ConferenceMembership.objects.filter(conference__is_sample=False,
        sport__in=['baseball', 'softball'], sport=F('team__sport')).exclude(team__conference__is_sample=True)
    if season is not None:
        memberships = memberships.filter(season=season)
    if sport is not None:
        memberships = memberships.filter(sport=sport)
    if conferences is not None:
        memberships = memberships.filter(conference__in=conferences)
    return RealTeam.objects.filter(pk__in=memberships.values('team_id')).order_by('pk')


@transaction.atomic
def sync_program_coaches(*, season=None, sport=None, conferences=None):
    """Keep named coaches and every ownership/lineup FK unchanged."""
    programs = list(verified_coaching_programs(season=season, sport=sport, conferences=conferences).select_for_update())
    existing = set(Coach.objects.filter(kind='program', real_team__in=programs).values_list('real_team_id', flat=True))
    created = Coach.objects.bulk_create([Coach(kind='program', real_team=program) for program in programs if program.pk not in existing])
    return {'programs': len(programs), 'created': len(created), 'existing': len(existing)}
