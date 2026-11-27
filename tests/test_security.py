import socket

import pytest

from ministry_of_truth.security import (
    RateLimiter,
    UnsafeUrl,
    assert_public_url,
    csrf_ok,
    hash_password,
    new_csrf_token,
    verify_password,
)


def fake_resolver(ip):
    def resolve(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    return resolve


def test_password_hash_verifies_and_salts():
    h1, h2 = hash_password("toor"), hash_password("toor")
    assert h1 != h2 and h1.startswith("scrypt$")
    assert verify_password("toor", h1)
    assert not verify_password("nope", h1)
    assert not verify_password("toor", "garbage")


@pytest.mark.parametrize(
    "ip", ["10.0.0.5", "192.168.1.9", "127.0.0.1", "169.254.1.1", "100.64.0.7", "::1"]
)
def test_private_targets_rejected(ip):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET

    def resolve(host, port, **kw):
        return [(family, socket.SOCK_STREAM, 6, "", (ip, port))]

    with pytest.raises(UnsafeUrl):
        assert_public_url("https://x.example/feed", resolver=resolve)


def test_public_target_ok_and_scheme_and_allowlist():
    assert assert_public_url("https://x.example/f", resolver=fake_resolver("93.184.216.34"))
    with pytest.raises(UnsafeUrl):
        assert_public_url("file:///etc/passwd", resolver=fake_resolver("93.184.216.34"))
    with pytest.raises(UnsafeUrl):
        assert_public_url(
            "https://evil.example/c",
            allowed_hosts=("calendar.google.com",),
            resolver=fake_resolver("93.184.216.34"),
        )
    assert_public_url(
        "https://calendar.google.com/c",
        allowed_hosts=("calendar.google.com",),
        resolver=fake_resolver("142.250.0.1"),
    )


def test_unresolvable_rejected():
    def boom(host, port, **kw):
        raise socket.gaierror("nope")

    with pytest.raises(UnsafeUrl):
        assert_public_url("https://x.example/f", resolver=boom)


def test_rate_limiter_blocks_then_expires():
    now = [0.0]
    rl = RateLimiter(max_attempts=2, window=10, clock=lambda: now[0])
    assert rl.allow("ip")
    rl.record_failure("ip")
    rl.record_failure("ip")
    assert not rl.allow("ip")
    now[0] = 11
    assert rl.allow("ip")
    rl.record_failure("ip")
    rl.reset("ip")
    assert rl.allow("ip")


def test_csrf():
    t = new_csrf_token()
    assert csrf_ok(t, t)
    assert not csrf_ok(t, "other") and not csrf_ok(None, t) and not csrf_ok(t, None)


@pytest.mark.parametrize(
    "ip",
    [
        "224.0.0.1",
        "239.1.1.1",
        "ff02::1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::1",
        "::ffff:10.0.0.5",
    ],
)
def test_multicast_reserved_and_embedded_private_rejected(ip):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET

    def resolve(host, port, **kw):
        return [(family, socket.SOCK_STREAM, 6, "", (ip, port))]

    with pytest.raises(UnsafeUrl):
        assert_public_url("https://x.example/feed", resolver=resolve)


def test_non_ascii_inputs_never_raise():
    t = new_csrf_token()
    assert csrf_ok(t, "é") is False
    assert csrf_ok("é", t) is False
    assert csrf_ok("é", "é") is True
    assert csrf_ok("\udc80", t) is False
    h = hash_password("toor")
    assert verify_password("toor", "scrypt$00$é") is False
    assert verify_password("toor", "scrypt$é$00") is False
    assert verify_password("\udc80", h) is False


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example\\@calendar.google.com/x",
        "https://x.example/a\\b",
        "https://x.example/a\tb",
        "https://x.example/a\nb",
        "https://x.example/a\x00b",
        "https://x.example/a\x7fb",
    ],
)
def test_backslash_and_control_chars_rejected(url):
    with pytest.raises(UnsafeUrl):
        assert_public_url(
            url,
            allowed_hosts=("calendar.google.com", "x.example"),
            resolver=fake_resolver("93.184.216.34"),
        )


@pytest.mark.parametrize(
    "url", ["http://a@b.example/", "http://@b.example/", "https://u:p@x.example/"]
)
def test_userinfo_rejected(url):
    with pytest.raises(UnsafeUrl):
        assert_public_url(url, resolver=fake_resolver("93.184.216.34"))


@pytest.mark.parametrize(
    "url", ["http://x.example:99999/", "http://x.example:abc/", "http://[::1/"]
)
def test_malformed_urls_raise_unsafe_only(url):
    with pytest.raises(UnsafeUrl):
        assert_public_url(url, resolver=fake_resolver("93.184.216.34"))


def test_resolver_unicode_error_raises_unsafe():
    def boom(host, port, **kw):
        raise UnicodeError("label too long")

    with pytest.raises(UnsafeUrl):
        assert_public_url("http://a..b/", resolver=boom)


def test_resolver_plain_oserror_raises_unsafe():
    def boom(host, port, **kw):
        raise OSError("network unreachable")

    with pytest.raises(UnsafeUrl):
        assert_public_url("https://x.example/f", resolver=boom)


def test_empty_resolution_rejected():
    def nothing(host, port, **kw):
        return []

    with pytest.raises(UnsafeUrl):
        assert_public_url("https://x.example/f", resolver=nothing)


def test_host_case_and_trailing_dot_normalized():
    assert assert_public_url(
        "https://CALENDAR.google.com./c",
        allowed_hosts=("Calendar.Google.com",),
        resolver=fake_resolver("142.250.0.1"),
    )
    with pytest.raises(UnsafeUrl):
        assert_public_url(
            "https://evil.calendar.google.com./c",
            allowed_hosts=("calendar.google.com.",),
            resolver=fake_resolver("142.250.0.1"),
        )


def test_try_acquire_caps_and_expires():
    now = [0.0]
    rl = RateLimiter(max_attempts=5, window=300.0, clock=lambda: now[0])
    assert [rl.try_acquire("k") for _ in range(6)] == [True] * 5 + [False]
    assert rl.try_acquire("other")
    now[0] = 301.0
    assert rl.try_acquire("k")
    rl.reset("k")
    assert [rl.try_acquire("k") for _ in range(5)] == [True] * 5


def test_try_acquire_is_thread_safe():
    from concurrent.futures import ThreadPoolExecutor

    rl = RateLimiter(max_attempts=5, window=300.0)
    with ThreadPoolExecutor(32) as pool:
        results = list(pool.map(lambda _: rl.try_acquire("k"), range(500)))
    assert sum(results) == 5
