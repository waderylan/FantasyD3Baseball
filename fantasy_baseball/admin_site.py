"""Global catalog and account administration belongs to active meta commissioners."""
from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect

from competition.auth import clear_account_attempts, reserve_attempt, throttle_response


def is_meta_admin(user):
    # Recheck the database even when a request carries an already loaded user.
    return bool(user.is_authenticated and get_user_model().objects.filter(
        pk=user.pk, is_active=True, is_staff=True, is_superuser=True,
    ).exists())


class MetaAdminAuthenticationForm(AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not is_meta_admin(user):
            raise ValidationError(self.error_messages['invalid_login'], code='invalid_login',
                                  params={'username': self.username_field.verbose_name})


class MetaAdminSite(AdminSite):
    login_form = MetaAdminAuthenticationForm

    def has_permission(self, request):
        return is_meta_admin(request.user)

    @method_decorator(never_cache)
    @method_decorator(csrf_protect)
    def login(self, request, extra_context=None):
        if request.method == 'POST' and not reserve_attempt(
            request.POST.get('username', ''), request.META.get('REMOTE_ADDR', 'unknown'),
        ):
            return throttle_response()
        # Keep Django's admin authentication form, redirect validation, CSRF,
        # session rotation, and login context rather than rebuilding login.
        response = super().login(request, extra_context=extra_context)
        if request.method == 'POST' and response.status_code == 302 and self.has_permission(request):
            clear_account_attempts(request.POST.get('username', ''))
        return response
