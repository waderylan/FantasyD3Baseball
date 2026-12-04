"""Record only committed league events; delivery stays inside the application."""
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Draft, RosterEntry, Trade
from .community_models import TradeListing


@receiver(post_save, sender=Draft, dispatch_uid='competition.notify_draft_turn')
def draft_saved(sender, instance, raw=False, **kwargs):
    if not raw:
        from .notifications import draft_turn
        draft_turn(instance)


@receiver(post_save, sender=Trade, dispatch_uid='competition.notify_trade_event')
def trade_saved(sender, instance, raw=False, **kwargs):
    if not raw:
        from .notifications import trade_event
        trade_event(instance)


@receiver(post_save, sender=RosterEntry, dispatch_uid='competition.retire_trade_listing')
def roster_saved(sender, instance, raw=False, **kwargs):
    if not raw and instance.released_at is not None:
        TradeListing.objects.filter(league_id=instance.league_id, team_id=instance.team_id,
                                    player_id=instance.player_id, active=True).update(active=False)
