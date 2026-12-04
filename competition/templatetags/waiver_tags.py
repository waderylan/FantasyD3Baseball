from django import template
from competition.operations import feature_enabled
from competition.waivers import pending_round

register = template.Library()


@register.simple_tag
def waiver_round_open(league):
    return feature_enabled(league, 'waivers') and pending_round(league) is not None
