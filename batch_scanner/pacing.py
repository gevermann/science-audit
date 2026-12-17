"""One serial publisher download stream, with separate clocks for each host."""
import math
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

from requests.adapters import HTTPAdapter


class FetchError(Exception):
    pass


class RateLimited(FetchError):
    pass


def retry_after(value):
    if not value:
        return 0
    try:
        if value.strip().isdigit():
            return int(value)
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0, dt.timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return 0


@dataclass
class Host:
    interval: float
    next_at: float = 0
    successes: int = 0


class HostPacer:
    def __init__(self, minimum=2.5, maximum=30.0):
        if not 0 < minimum <= maximum or not math.isfinite(maximum):
            raise ValueError("expected 0 < min interval <= max interval")
        self.minimum = minimum
        self.maximum = maximum
        self.hosts = defaultdict(lambda: Host(minimum))
        self.throttles = 0

    def wait(self, host):
        state = self.hosts[host]
        delay = state.next_at - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        state.next_at = time.monotonic() + state.interval

    def record(self, host, status, header=None):
        state = self.hosts[host]
        state.successes = state.successes + 1 if status == 200 else 0
        if status in (429, 503):
            self.throttles += status == 429
            state.interval = min(self.maximum, 2 * state.interval)
            state.next_at = time.monotonic() + max(state.interval, retry_after(header))
        elif state.successes == 20:
            state.interval = max(self.minimum, state.interval * 0.9)
            state.successes = 0


class PublisherAdapter(HTTPAdapter):
    # No hidden urllib3 retries. Requests dispatches redirects through send again.
    def __init__(self, pacer, *, staging):
        super().__init__(max_retries=0)
        self.pacer = pacer
        self.staging = staging

    def send(self, request, **kwargs):
        host = urlparse(request.url).hostname
        for attempt in range(4):
            self.pacer.wait(host)
            response = super().send(request, **kwargs)
            status = response.status_code
            self.pacer.record(host, status, response.headers.get("Retry-After"))
            if status in (429, 503):
                response.close()
                if attempt == 3:
                    # Respect the last cooldown even if the caller exits immediately.
                    self.pacer.wait(host)
                    raise RateLimited(f"publisher_direct HTTP {status} on {host}")
                continue
            if self.staging and status != 200 and not response.is_redirect:
                response.close()
                raise FetchError(f"publisher_direct HTTP {status}")
            return response
