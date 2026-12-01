"""Per-process, bounded IP limits for public metadata (never auth counters)."""

from collections import OrderedDict, deque
from ipaddress import ip_address, ip_network
from math import ceil
from threading import Lock
import time

from fastapi import HTTPException


def public_client_address(request, trusted_proxies):
    # Unlike the legacy helper, a private socket peer alone grants no trust.
    peer = request.client.host if request.client else 'unknown'
    try:
        address = ip_address(peer)
    except ValueError:
        return 'unknown'
    if any(address in network for network in trusted_proxies):
        try:
            return str(ip_address(request.headers.get('x-real-ip', '')))
        except ValueError:
            pass
    return str(address)


class PublicReadLimiter:
    def __init__(self, policy):
        self.maximum = policy.requests_per_minute
        self.capacity = policy.max_client_keys
        self.trusted_proxies = tuple(ip_network(value) for value in policy.trusted_proxies)
        self._attempts = OrderedDict()
        self._lock = Lock()

    @staticmethod
    def reject(seconds):
        raise HTTPException(429, 'Too many requests. Please try again later.',
                            headers={'Retry-After': str(max(1, ceil(seconds))), 'Cache-Control': 'no-store'})

    def enforce(self, request, *, now=None):
        # Intentionally active in tests too: endpoint regressions must exercise 429.
        current = time.monotonic() if now is None else now
        cutoff = current - 60
        key = public_client_address(request, self.trusted_proxies)
        with self._lock:
            # Ordered by the last accepted attempt. Expired clients cannot leave
            # permanent keys, and rotating clients cannot grow memory indefinitely.
            while self._attempts and next(iter(self._attempts.values()))[-1] <= cutoff:
                self._attempts.popitem(last=False)
            attempts = self._attempts.get(key)
            if attempts is None:
                if len(self._attempts) >= self.capacity:
                    self.reject(next(iter(self._attempts.values()))[-1] + 60 - current)
                attempts = deque()
                self._attempts[key] = attempts
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if len(attempts) >= self.maximum:
                self.reject(attempts[0] + 60 - current)
            attempts.append(current)
            self._attempts.move_to_end(key)
