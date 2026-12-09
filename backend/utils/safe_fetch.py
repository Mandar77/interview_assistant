"""
SSRF-safe outbound HTTP.
Location: backend/utils/safe_fetch.py

The culture crawler took a `root_url: str` straight from a request body and
handed it to `httpx.Client(follow_redirects=True).get()`, then returned the
response text to the caller. That is a *readable* SSRF: the attacker chooses
the destination and gets the body back, which makes it an arbitrary read of
anything the server can reach.

What that allowed, concretely:

* `http://169.254.169.254/...` — the cloud metadata endpoint, which on several
  providers hands out credentials to anyone who asks from inside the instance.
* `http://127.0.0.1:8000/api/v1/...` — this very API, reached from inside,
  which skips the rate limiter's per-IP accounting and any network ACL.
* Anything else on the host's private network.

Three things have to be true for a guard to actually hold, and the first two
on their own are a common half-fix:

1. **The scheme must be http or https.** Not `file:`, not `gopher:`.
2. **Every resolved IP must be public.** Checking the hostname is useless on
   its own: `localtest.me` and countless other public names resolve to
   127.0.0.1, and an attacker controls their own DNS.
3. **Every redirect hop must be re-checked.** This is the one that is usually
   missed. With `follow_redirects=True` the client silently follows a 302 from
   a perfectly public URL to `http://169.254.169.254/`, and only the first URL
   was ever validated. So redirects are followed manually here, validating
   each hop.

A race remains in principle: DNS could return a public address for the check
and a private one for the connection (DNS rebinding). Closing it entirely
means pinning the resolved address into the connection, which httpx does not
expose cleanly. The window is small, the attacker must control authoritative
DNS with a near-zero TTL, and the endpoint is authenticated and rate limited.
Stated here rather than left as an unknown.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
from typing import List, Tuple
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

ALLOWED_SCHEMES = frozenset({"http", "https"})
MAX_REDIRECTS = 5

# Ports that are not a normal web service. Blocking the whole range would stop
# legitimate sites on :8443, so this is a denylist of things that are only
# interesting to an attacker pivoting inside the network.
BLOCKED_PORTS = frozenset({
    22,    # ssh
    23,    # telnet
    25, 465, 587,  # smtp — an open relay via SSRF is a spam engine
    3306,  # mysql
    5432,  # postgres
    6379,  # redis
    9200,  # elasticsearch
    11211,  # memcached
    27017,  # mongodb
})


class UnsafeUrl(ValueError):
    """The URL is not safe to fetch. The message is shown to the caller."""


def _ip_is_public(ip: ipaddress._BaseAddress) -> bool:
    """Reject every address that is not globally routable.

    `is_global` already covers private, loopback, link-local, reserved and
    multicast in one property, and it is kept up to date by the stdlib, which
    is better than a hand-rolled list of CIDRs that will miss something.
    """
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        # ::ffff:127.0.0.1 is loopback wearing a v6 costume.
        ip = ip.ipv4_mapped
    return bool(ip.is_global)


def assert_safe_url(url: str) -> None:
    """Raise :class:`UnsafeUrl` unless this URL is safe to fetch."""
    parsed = urlparse(url)

    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise UnsafeUrl(
            f"Only http and https URLs can be fetched (got '{parsed.scheme or 'none'}')."
        )

    host = parsed.hostname
    if not host:
        raise UnsafeUrl("The URL has no hostname.")

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    if port in BLOCKED_PORTS:
        raise UnsafeUrl(f"Port {port} is not a web port and cannot be fetched.")

    # A literal IP skips DNS entirely, so check it directly first.
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not _ip_is_public(literal):
            raise UnsafeUrl(f"{host} is not a public address.")
        return

    try:
        # Every address the name resolves to, not just the first: a name can
        # return one public and one private address, and the connection may
        # use either.
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise UnsafeUrl(f"Could not resolve {host}.") from exc

    if not infos:
        raise UnsafeUrl(f"Could not resolve {host}.")

    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            raise UnsafeUrl(f"{host} resolved to an address that could not be parsed.")
        if not _ip_is_public(ip):
            # The address is deliberately not echoed: naming it confirms the
            # internal layout to whoever is probing.
            raise UnsafeUrl(f"{host} resolves to a non-public address.")


def safe_get(
    client: httpx.Client, url: str, *, max_redirects: int = MAX_REDIRECTS
) -> Tuple[httpx.Response, List[str]]:
    """GET `url`, validating the destination at every redirect hop.

    Returns the final response and the chain of URLs followed. The client must
    be configured with ``follow_redirects=False``; automatic redirects are the
    whole hole this function exists to close.
    """
    chain: List[str] = []
    current = url

    for _ in range(max_redirects + 1):
        assert_safe_url(current)
        chain.append(current)
        response = client.get(current)

        if not response.is_redirect:
            return response, chain

        location = response.headers.get("location")
        if not location:
            return response, chain
        # Relative redirects are normal and resolve against the current URL.
        current = str(response.url.join(location))

    raise UnsafeUrl(f"More than {max_redirects} redirects; refusing to follow further.")
