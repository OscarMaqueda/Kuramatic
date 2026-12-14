"""Passwords, CSRF tokens and login throttling. Standard library only."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time

# scrypt with N=2^15, r=8, p=1: ~32 MB and ~0.1 s per hash on a small server.
_N, _R, _P, _DKLEN = 2 ** 15, 8, 1, 32


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=_DKLEN,
                        maxmem=64 * 1024 * 1024)
    b64 = base64.b64encode
    return f'scrypt${_N}${_R}${_P}${b64(salt).decode()}${b64(dk).decode()}'


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split('$')
        if algo != 'scrypt':
            return False
        expected = base64.b64decode(dk)
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r),
                             p=int(p), dklen=len(expected), maxmem=128 * 1024 * 1024)
        return hmac.compare_digest(got, expected)
    except (ValueError, TypeError):
        return False


# A fixed hash to compare against when the user does not exist, so that "unknown user"
# and "wrong password" take the same time.
DUMMY_HASH = hash_password(secrets.token_hex(8))


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def same_token(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(str(a), str(b))


class Throttle:
    """At most `limit` failures per key inside `window` seconds (in memory, per process)."""

    def __init__(self, limit: int = 8, window: float = 15 * 60):
        self.limit, self.window = limit, window
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        fails = [t for t in self._fails.get(key, []) if now - t < self.window]
        if fails:
            self._fails[key] = fails
        else:
            self._fails.pop(key, None)
        return fails

    def blocked(self, *keys: str) -> int:
        """Seconds until a new attempt is allowed (0 = allowed now)."""
        now = time.monotonic()
        with self._lock:
            wait = 0.0
            for k in keys:
                fails = self._recent(k, now)
                if len(fails) >= self.limit:
                    wait = max(wait, self.window - (now - fails[-self.limit]))
            return int(wait) + (1 if wait else 0)

    def fail(self, *keys: str) -> None:
        now = time.monotonic()
        with self._lock:
            for k in keys:
                self._recent(k, now)
                self._fails.setdefault(k, []).append(now)

    def reset(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fails.pop(k, None)


login_throttle = Throttle()
# per account, whatever the address: much higher, so that someone guessing on purpose cannot lock
# the real owner out in a few tries, but a slow guess from many addresses still meets a wall
user_throttle = Throttle(limit=50)
