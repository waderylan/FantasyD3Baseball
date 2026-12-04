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
        named = candidates.filter(first_name__iexact=first_name, last_name__iexact=last_name)
        if source_id and not named.filter(source_id='').exists():
            # Distinct verified biography IDs establish separate identities,
            # even when two athletes share a display name.
            raise self.model.DoesNotExist
        matches = list(named[:2])
        if not matches:
            raise self.model.DoesNotExist
        if len(matches) != 1 or matches[0].source_id:
            # Refuse a blank-ID downgrade and ambiguous historical attachment.
            # Django loaddata rolls the whole fixture back on this exception.
            raise self.model.MultipleObjectsReturned('Ambiguous player transfer; reconcile the named identities before importing.')
        return matches[0]
