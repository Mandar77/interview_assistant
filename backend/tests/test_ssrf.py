"""
SSRF guard tests.
Location: backend/tests/test_ssrf.py

Run: python tests/test_ssrf.py

The culture crawler accepted a URL from a request body and returned the
response text, which made it an arbitrary read of anything the server could
reach -- cloud metadata, this API from inside, the host's private network.

The redirect tests matter most. Validating the submitted URL and then calling
a client with `follow_redirects=True` is the common half-fix: it passes every
test that only checks the first URL, and it is defeated by a public page that
302s to `http://169.254.169.254/`. The assertions below drive a real httpx
client through MockTransport so the redirect is followed the way it would be
in production.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.ERROR)

import httpx  # noqa: E402

from utils.safe_fetch import (  # noqa: E402
    UnsafeClient,
    UnsafeUrl,
    assert_safe_url,
    safe_get,
)

from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
#: Which test functions actually recorded a check. See suite_guard.
_ran: set = set()


def check(name, ok, detail=""):
    global _passed, _failed
    note_caller(_ran)
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name} {detail}")


def blocks(url: str) -> bool:
    try:
        assert_safe_url(url)
        return False
    except UnsafeUrl:
        return True


def main() -> int:
    print("\n[SSRF] destinations that must be refused")
    for url, label in [
        ("http://169.254.169.254/latest/meta-data/iam/security-credentials/",
         "cloud metadata endpoint"),
        ("http://127.0.0.1:8000/api/v1/config", "this API from inside the host"),
        ("http://localhost/", "loopback reached by name"),
        ("http://10.0.0.5/", "RFC1918 10/8"),
        ("http://172.16.0.1/", "RFC1918 172.16/12"),
        ("http://192.168.1.1/", "RFC1918 192.168/16"),
        ("http://[::1]/", "IPv6 loopback"),
        ("http://[::ffff:127.0.0.1]/", "IPv4-mapped IPv6 loopback"),
        ("http://0.0.0.0/", "unspecified address"),
        ("file:///etc/passwd", "file scheme"),
        ("gopher://host/_payload", "gopher scheme"),
        ("ftp://host/x", "ftp scheme"),
        # The three above are all refused for reasons that are not the scheme
        # check: file:// has no hostname, and "host" does not resolve. Delete
        # the scheme check and every one of them still passes, which mutation
        # testing is how we found out. These two use a host that resolves and
        # a port that is not on the denylist, so the scheme is the only thing
        # standing between them and a fetch.
        ("gopher://example.com/_payload", "gopher scheme on a resolvable host"),
        ("ftp://example.com/x", "ftp scheme on a resolvable host"),
        ("http://example.com:22/", "ssh port"),
        ("http://example.com:6379/", "redis port"),
        ("http://example.com:25/", "smtp port"),
    ]:
        check(f"blocks {label}", blocks(url), url)

    print("\n[SSRF] destinations that must still work")
    for url, label in [
        ("https://example.com/careers", "ordinary https page"),
        ("http://example.com/about", "ordinary http page"),
        ("https://example.com:8443/jobs", "https on a non-standard web port"),
    ]:
        check(f"allows {label}", not blocks(url), url)

    print("\n[SSRF] redirects are re-validated at every hop")

    # A public page that redirects to the metadata endpoint. This is the case
    # that defeats a guard which only checks the submitted URL.
    def redirect_to_metadata(request: httpx.Request) -> httpx.Response:
        if "evil.example.com" in str(request.url):
            return httpx.Response(
                302, headers={"location": "http://169.254.169.254/latest/meta-data/"}
            )
        return httpx.Response(200, text="SECRET CREDENTIALS")

    client = httpx.Client(
        transport=httpx.MockTransport(redirect_to_metadata), follow_redirects=False
    )
    try:
        safe_get(client, "https://evil.example.com/jobs")
        check("public URL redirecting to metadata is refused", False, "it was followed")
    except UnsafeUrl:
        check("public URL redirecting to metadata is refused", True)

    # A normal redirect between two public URLs must still work, or the guard
    # has broken ordinary sites that redirect to a canonical host.
    def redirect_public(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/jobs":
            return httpx.Response(301, headers={"location": "https://example.com/careers"})
        return httpx.Response(200, text="careers page")

    client2 = httpx.Client(
        transport=httpx.MockTransport(redirect_public), follow_redirects=False
    )
    try:
        resp, chain = safe_get(client2, "https://example.com/jobs")
        check(
            "public-to-public redirect is followed",
            resp.status_code == 200 and len(chain) == 2,
            f"status={resp.status_code} chain={chain}",
        )
    except UnsafeUrl as exc:
        check("public-to-public redirect is followed", False, str(exc))

    # A redirect loop must terminate rather than spin.
    def loop(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://example.com/loop"})

    client3 = httpx.Client(transport=httpx.MockTransport(loop), follow_redirects=False)
    try:
        safe_get(client3, "https://example.com/loop", max_redirects=3)
        check("redirect loop is bounded", False, "it did not stop")
    except UnsafeUrl as exc:
        check("redirect loop is bounded", "redirects" in str(exc), str(exc))

    print("")
    print("[SSRF] the client itself must not follow redirects")

    # This was a precondition in a docstring and nothing enforced it. Getting
    # it wrong fails silently in the worst direction: httpx follows the 302
    # itself, so the response safe_get sees is NOT a redirect, and it returns
    # happily having validated only the first URL.
    following = httpx.Client(
        transport=httpx.MockTransport(redirect_to_metadata), follow_redirects=True
    )
    try:
        resp, _ = safe_get(following, "https://evil.example.com/jobs")
        check("a redirect-following client is refused", False,
              f"it returned {resp.text!r}")
    except UnsafeClient:
        check("a redirect-following client is refused", True)
    except UnsafeUrl:
        # Refusing is right; refusing as a *bad URL* is not. That message goes
        # to whoever submitted the URL, and the fault here is ours.
        check("a redirect-following client is refused", False,
              "reported as a bad URL rather than as a misconfigured client")

    # And the check is not academic: the same transport and the same URL,
    # fetched with redirects on, hands back what the guard exists to protect.
    leak = httpx.Client(
        transport=httpx.MockTransport(redirect_to_metadata), follow_redirects=True
    ).get("https://evil.example.com/jobs")
    check("which is exactly what it would otherwise have returned",
          "SECRET CREDENTIALS" in leak.text, leak.text[:60])

    print("")
    print("[SSRF] a refusal has to say the right thing")

    # http:// with no host is refused either way -- getaddrinfo(None, 80)
    # returns loopback, which the IP check rejects. So the hostname branch
    # buys the MESSAGE, not the outcome, and only asserting the outcome let a
    # mutation delete it unnoticed. "resolves to a non-public address" would
    # send someone looking at their DNS for a URL that has no host in it.
    try:
        assert_safe_url("http:///etc/passwd")
        check("a URL with no hostname is refused", False, "it was accepted")
    except UnsafeUrl as exc:
        check("a URL with no hostname is refused", True)
        check("and says the hostname is missing, not that DNS resolved oddly",
              "hostname" in str(exc).lower(), str(exc))

    print("")
    print("[SSRF] a malformed URL is refused, not a crash")

    # UnsafeUrl subclasses ValueError, so `except UnsafeUrl` does NOT catch a
    # bare one -- and urlparse(...).port raises bare. culture_service turns a
    # refusal into a 400 and would have turned each of these into a 500.
    for bad, label in [
        ("http://example.com:99999/", "port above the valid range"),
        ("http://example.com:-1/", "negative port"),
        ("http://example.com:notaport/", "non-numeric port"),
    ]:
        try:
            assert_safe_url(bad)
            check(f"refuses a {label}", False, "it was accepted")
        except UnsafeUrl:
            check(f"refuses a {label}", True)
        except ValueError as exc:
            check(f"refuses a {label}", False,
                  f"raised bare {type(exc).__name__}, which the route does not catch")

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
