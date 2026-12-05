from django import template
from django.urls import reverse

from competition.stat_feed_models import StatFollow


register = template.Library()


@register.inclusion_tag('competition/research/follow_form.html', takes_context=True)
def follow_player_control(context, player):
    request = context['request']
    show = request.user.is_authenticated and not getattr(request, 'demo_mode', False)
    return {'request': request, 'player': player, 'show': show,
        'is_followed': show and StatFollow.objects.filter(owner=request.user, player=player).exists()}


@register.simple_tag
def save_stat_search_link(query):
    return reverse('competition:save_stat_search') + '?' + str(query)
