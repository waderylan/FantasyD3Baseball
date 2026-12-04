"""Validate remote image URLs without fetching them during rendering."""
import ipaddress
from urllib.parse import urlsplit

from django import template
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator


register = template.Library()
validate_url = URLValidator(schemes=['http', 'https'])


@register.filter
def safe_image_url(value):
    if not isinstance(value, str) or len(value) > 500 or '\\' in value or any(char.isspace() or ord(char) < 32 for char in value):
        return ''
    try:
        validate_url(value)
        parsed = urlsplit(value)
        hostname = parsed.hostname or ''
        if parsed.username is not None or parsed.password is not None or parsed.port not in {None, 80, 443}:
            return ''
        if hostname.lower().rstrip('.') == 'localhost' or hostname.lower().endswith(('.localhost', '.local', '.internal')):
            return ''
        try:
            if not ipaddress.ip_address(hostname).is_global:
                return ''
        except ValueError:
            pass
    except (ValidationError, ValueError):
        return ''
    return value


@register.filter
def person_initials(player):
    return ''.join((getattr(player, field, '') or '').strip()[:1] for field in ('first_name', 'last_name')).upper() or '?'


@register.filter
def school_initials(team):
    abbreviation = (getattr(team, 'abbreviation', '') or '').strip()
    if abbreviation:
        return abbreviation[:4].upper()
    return ''.join(word[:1] for word in (getattr(team, 'name', '') or '').split()[:3]).upper() or '?'
