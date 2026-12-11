from django.contrib.auth.backends import ModelBackend
from django.core.exceptions import PermissionDenied

from marlo_cms import ratelimit


class RateLimitedModelBackend(ModelBackend):
    """Locks out repeated failures for the site, the JWT endpoint and Django admin."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        identifier = username or kwargs.get('email') or ''
        if request is None or not identifier:
            return super().authenticate(request, username=username, password=password, **kwargs)

        if ratelimit.is_locked(request, identifier):
            raise PermissionDenied('Too many failed login attempts.')

        user = super().authenticate(request, username=username, password=password, **kwargs)
        if user is None:
            ratelimit.record_failure(request, identifier)
        else:
            ratelimit.reset(request, identifier)
        return user
