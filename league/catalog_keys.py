"""Stable catalog identities for transfers between databases with different PKs."""
from django.db import models


class ConferenceManager(models.Manager):
    def get_by_natural_key(self, slug):
        return self.get(slug=slug)


class RealTeamManager(models.Manager):
    def get_by_natural_key(self, abbreviation, sport):
        return self.get(abbreviation=abbreviation, sport=sport)


class MembershipManager(models.Manager):
    def get_by_natural_key(self, abbreviation, sport, season):
        return self.get(team__abbreviation=abbreviation, team__sport=sport, season=season)


class PlayerManager(models.Manager):
    def get_by_natural_key(self, abbreviation, sport, season, source_id, first_name, last_name):
        candidates = self.filter(real_team__abbreviation=abbreviation, real_team__sport=sport, season=season)
        if source_id:
            try:
                return candidates.get(source_id=source_id)
            except self.model.DoesNotExist:
                pass
        # A sourced identity may attach to one unsourced historical row.
        # Ambiguous names raise MultipleObjectsReturned and abort the import.
        return candidates.get(source_id='', first_name__iexact=first_name, last_name__iexact=last_name)
