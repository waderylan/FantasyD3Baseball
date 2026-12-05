from django import template

from competition.research import formatted

register = template.Library()


@register.filter
def stat_value(value, metric):
    return formatted(value, metric)


@register.filter
def stat_label(key):
    return {'sac_flies': 'Sacrifice flies', 'sac_bunts': 'Sacrifice bunts', 'batters_faced': 'Batters faced',
        'hit_batters': 'Hit batters', 'strikeouts_looking': 'Strikeouts looking',
        'grounded_into_double_plays': 'Grounded into double plays'}.get(key, key.replace('_', ' ').capitalize())
