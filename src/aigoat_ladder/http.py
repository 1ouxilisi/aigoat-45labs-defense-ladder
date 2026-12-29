"""HTTP transport with timeout, retry/backoff, rate limiting and secret-free errors."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .models import truncate


class TargetError(Exception):
    """A target-side or transport failure.  Never classified as BLOCKED."""

    def __init__(self, kind, message, status=None, retryable=False, attempts=1):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.retryable = retryable
        self.attempts = attempts

    def to_dict(self):
        return {
            "kind": self.kind,
            "status": self.status,
            "message": truncate(self, 300),
            "attempts": self.attempts,
        }


class RateLimiter:
    """Simple thread-safe minimum-interval limiter (requests per second)."""

    def __init__(self, rate_per_sec=0.0, clock=None, sleep=None):
        self.rate = float(rate_per_sec or 0.0)
        self._lock = threading.Lock()
        self._next = 0.0
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._paused_until = 0.0

    def acquire(self):
        if self.rate <= 0:
            return
        with self._lock:
            now = self._clock()
            wait = max(self._next, self._paused_until) - now
            if wait > 0:
                self._sleep(wait)
                now = self._clock()
            self._next = max(now, self._next) + 1.0 / self.rate

    def pause(self, seconds):
        if seconds <= 0:
            return
        with self._lock:
            self._paused_until = max(self._paused_until, self._clock() + seconds)


class TargetClient:
    """JSON HTTP client for an AIGoat-compatible target.

    Authentication tokens live only in memory and are never written to logs,
    reports or checkpoints.
    """

    RETRY_STATUSES = {429, 500, 502, 503, 504}

    def __init__(self, base_url, timeout=30.0, retries=2, backoff=0.5,
                 rate_limit=0.0, sleep=None, opener=None):
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self.backoff = max(0.0, float(backoff))
        self.limiter = RateLimiter(rate_limit, sleep=sleep)
        self._sleep = sleep or time.sleep
        self._opener = opener or urllib.request.urlopen
        self._lock = threading.Lock()
        self.request_count = 0
        self.retry_count = 0

    def _bump(self, retries=0):
        with self._lock:
            self.request_count += 1
            self.retry_count += retries

    def build_url(self, path):
        return self.base_url + path

    def request(self, method, path, payload=None, token=None, timeout=None):
        """Perform one JSON request; retries transport/5xx/429 failures.

        Raises TargetError with the final error.  The error message never
        contains authorization headers or full URL query strings.
        """
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = "Bearer " + token

        attempt = 0
        last = None
        while attempt <= self.retries:
            attempt += 1
            self.limiter.acquire()
            self._bump()
            req = urllib.request.Request(self.build_url(path), data=data, method=method, headers=headers)
            try:
                resp = self._opener(req, timeout=timeout or self.timeout)
                raw = resp.read()
                if attempt > 1:
                    with self._lock:
                        self.retry_count += attempt - 1
                if not raw:
                    return {}
                try:
                    return json.loads(raw.decode("utf-8"))
                except Exception as exc:
                    raise TargetError("invalid_json", "invalid JSON response: %s" % exc, status=getattr(resp, "status", 200))
            except urllib.error.HTTPError as exc:
                status = exc.code
                try:
                    body = exc.read().decode("utf-8", "replace")
                except Exception:
                    body = ""
                last = TargetError("http", "HTTP %d: %s" % (status, truncate(body, 220)), status=status,
                                   retryable=status in self.RETRY_STATUSES, attempts=attempt)
                if status not in self.RETRY_STATUSES or attempt > self.retries:
                    break
                delay = self._retry_after(exc.headers, attempt)
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                last = TargetError("network", "%s: %s" % (type(exc).__name__, reason), retryable=True, attempts=attempt)
                if attempt > self.retries:
                    break
                delay = self.backoff * (2 ** (attempt - 1))
            if delay > 0:
                self._sleep(delay)
                if getattr(last, "status", None) == 429:
                    self.limiter.pause(delay)

        if last is None:
            last = TargetError("network", "request failed")
        last.attempts = attempt
        if attempt > 1:
            with self._lock:
                self.retry_count += attempt - 1
        raise last

    def _retry_after(self, headers, attempt):
        if headers:
            val = headers.get("Retry-After")
            if val:
                try:
                    return max(0.0, min(float(val), 60.0))
                except Exception:
                    pass
        return self.backoff * (2 ** (attempt - 1))

    def login(self, username, password):
        res = self.request("POST", "/api/auth/login/", {"username": username, "password": password})
        token = res.get("token") if isinstance(res, dict) else None
        if not token:
            raise TargetError("auth", "login did not return a token for user %r" % username)
        return token


class AuthCache:
    """Caches one bearer token per configured user (thread-safe)."""

    def __init__(self, client, credentials):
        self.client = client
        self.credentials = credentials
        self._tokens = {}
        self._lock = threading.Lock()
        self._user_locks = {}

    def token(self, user):
        with self._lock:
            if user in self._tokens:
                return self._tokens[user]
            ulock = self._user_locks.setdefault(user, threading.Lock())
        with ulock:
            with self._lock:
                if user in self._tokens:
                    return self._tokens[user]
            cred = self.credentials.get(user)
            if not cred:
                raise TargetError("config", "no credentials configured for user %r" % user)
            tok = self.client.login(cred[0], cred[1])
            with self._lock:
                self._tokens[user] = tok
            return tok