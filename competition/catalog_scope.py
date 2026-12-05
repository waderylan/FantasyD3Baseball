"""Shared source-catalog boundaries for school and game browsing."""
from django.db.models import Q

from league.models import RealTeam


def sample_program_ids(season, sport):
    return set(RealTeam.objects.filter(sport=sport).filter(
        Q(conference__is_sample=True) | Q(conference_memberships__season=season,
            conference_memberships__conference__is_sample=True)
    ).values_list('pk', flat=True).distinct())
