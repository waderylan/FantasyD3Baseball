"""Current-page attributes for shared, server-rendered navigation."""
from django import template
from django.utils.html import format_html

register = template.Library()


@register.simple_tag(takes_context=True)
def nav_current(context, *names):
    request = context.get('request')
    match = getattr(request, 'resolver_match', None)
    if match and (match.url_name in names or match.view_name in names):
        return format_html(' aria-current="{}"', 'page')
    return ''
