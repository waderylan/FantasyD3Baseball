"""Database-backed authentication throttling shared by all web workers."""
import datetime
import hashlib
import unicodedata

from django.contrib.auth.views import LoginView
from django.db import transaction
from django.db.models import F
from django.http import HttpResponse
from django.utils import timezone

from .models import LoginThrottle


def _key(scope, value):
    return hashlib.sha256(f'{scope}:{value}'.encode()).hexdigest()


def account_name(value):
    return unicodedata.normalize('NFKC', value.strip()).casefold()[:254]


@transaction.atomic
def reserve_attempt(username, address):
    """Reserve a failed attempt before expensive password work; reset after 15 min."""
    now = timezone.now()
    window = now - datetime.timedelta(minutes=15)
    keys = [(_key('address', address), 100), (_key('account', account_name(username)), 10)]
    rows = []
    for key, limit in keys:
        row, _ = LoginThrottle.objects.get_or_create(key=key)
        # This write acquires SQLite's writer lock before reading the counter.
        LoginThrottle.objects.filter(pk=row.pk).update(failures=F('failures') + 0)
        row.refresh_from_db()
        if row.window_started <= window:
            row.window_started, row.failures = now, 0
            row.save(update_fields=['window_started', 'failures'])
        if row.failures >= limit:
            return False
        rows.append(row)
    for row in rows:
        LoginThrottle.objects.filter(pk=row.pk).update(failures=F('failures') + 1)
    return True


class AccountLoginView(LoginView):
    template_name = 'competition/login.html'

    def post(self, request, *args, **kwargs):
        if not reserve_attempt(request.POST.get('username', ''), request.META.get('REMOTE_ADDR', 'unknown')):
            response = HttpResponse('Too many login attempts. Try again in 15 minutes.', status=429, content_type='text/plain')
            response['Retry-After'] = '900'
            return response
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        LoginThrottle.objects.filter(key=_key('account', account_name(form.cleaned_data['username']))).delete()
        return super().form_valid(form)
