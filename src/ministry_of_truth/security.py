from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import socket
import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit

_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}
_CONTROL_OR_BACKSLASH = re.compile(r"[\x00-\x1f\x7f\\]")
_NAT64_WKP = ipaddress.IPv6Network("64:ff9b::/96")


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, dk_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), **_SCRYPT)
        return hmac.compare_digest(dk, bytes.fromhex(dk_hex))
    except ValueError:
        return False


class UnsafeUrl(ValueError):
    """The URL points somewhere a user-supplied fetch must never go."""


def _normalize_host(host: str) -> str:
    host = host.lower()
    return host[:-1] if host.endswith(".") else host


def _is_public(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if addr.version == 6:
        # Unwrap embedded IPv4 forms and judge the IPv4 address they carry.
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        elif addr.sixtofour is not None:
            addr = addr.sixtofour
        elif addr in _NAT64_WKP:
            addr = ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
    return addr.is_global and not addr.is_multicast and not addr.is_reserved


def assert_public_url(
    url: str,
    *,
    allowed_hosts: tuple[str, ...] | None = None,
    resolver: Callable | None = None,
) -> str:
    if _CONTROL_OR_BACKSLASH.search(url):
        raise UnsafeUrl("backslash or control character in URL")
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise UnsafeUrl("malformed URL") from exc
    if parts.scheme not in {"http", "https"} or not hostname:
        raise UnsafeUrl("only http(s) URLs with a host are allowed")
    if parts.username is not None:
        raise UnsafeUrl("userinfo is not allowed in URL")
    host = _normalize_host(hostname)
    if allowed_hosts is not None and host not in {_normalize_host(h) for h in allowed_hosts}:
        raise UnsafeUrl(f"host {host} is not on the allowlist")
    port = port or (443 if parts.scheme == "https" else 80)
    try:
        infos = list((resolver or socket.getaddrinfo)(host, port, type=socket.SOCK_STREAM))
    except (ValueError, OSError, UnicodeError) as exc:
        raise UnsafeUrl(f"cannot resolve {host}") from exc
    if not infos:
        raise UnsafeUrl(f"{host} resolved to no addresses")
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0].split("%")[0])
        except (ValueError, IndexError, TypeError) as exc:
            raise UnsafeUrl(f"{host} resolved to an unparseable address") from exc
        if not _is_public(addr):
            raise UnsafeUrl(f"{host} resolves to a non-public address")
    return url


class RateLimiter:
    def __init__(
        self,
        max_attempts: int = 5,
        window: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max, self._window, self._clock = max_attempts, window, clock
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.RLock()

    def _recent(self, key: str) -> list[float]:
        cutoff = self._clock() - self._window
        hits = [t for t in self._hits.get(key, []) if t > cutoff]
        self._hits[key] = hits
        return hits

    def allow(self, key: str) -> bool:
        with self._lock:
            return len(self._recent(key)) < self._max

    def try_acquire(self, key: str) -> bool:
        """Atomically check the cap and record an attempt; False when the cap is reached."""
        with self._lock:
            hits = self._recent(key)
            if len(hits) >= self._max:
                return False
            hits.append(self._clock())
            return True

    def record_failure(self, key: str) -> None:
        with self._lock:
            self._recent(key).append(self._clock())

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def csrf_ok(expected: str | None, given: str | None) -> bool:
    if not expected or not given:
        return False
    return hmac.compare_digest(
        expected.encode("utf-8", "surrogatepass"), given.encode("utf-8", "surrogatepass")
    )
