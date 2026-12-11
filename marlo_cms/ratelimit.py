"""Small cache-based limiter for failed logins.

Counters live in Django's cache. With the default local-memory cache each
gunicorn worker keeps its own counts; configure a shared cache to make the
limit exact across workers.
"""
from django.conf import settings
from django.core.cache import cache

WINDOW_SECONDS = 15 * 60
MAX_PER_ACCOUNT = 5   # failures for one email from one address
MAX_PER_ADDRESS = 50  # failures from one address across all emails


def client_ip(request):
    """Client address, trusting only the proxies we were told about."""
    hops = settings.NUM_PROXIES
    forwarded = [p.strip() for p in request.META.get('HTTP_X_FORWARDED_FOR', '').split(',') if p.strip()]
    if hops and forwarded:
        return forwarded[-min(hops, len(forwarded))]
    return request.META.get('REMOTE_ADDR', '')


def _keys(request, identifier):
    ip = client_ip(request)
    return (
        (f'login-fail:{ip}:{identifier.strip().lower()}', MAX_PER_ACCOUNT),
        (f'login-fail:{ip}', MAX_PER_ADDRESS),
    )


def is_locked(request, identifier):
    return any(cache.get(key, 0) >= limit for key, limit in _keys(request, identifier))


def record_failure(request, identifier):
    for key, _ in _keys(request, identifier):
        cache.add(key, 0, WINDOW_SECONDS)
        try:
            cache.incr(key)
        except ValueError:  # expired between add and incr
            cache.set(key, 1, WINDOW_SECONDS)


def reset(request, identifier):
    cache.delete(_keys(request, identifier)[0][0])
