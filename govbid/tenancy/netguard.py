"""Where a business's mail server may be: the open internet, never the platform's own network.

A business types its own mail server host and port. Left unchecked that is a way to make the platform's
servers connect to anything the platform can reach (a cloud metadata address, an internal service, a database
port) and to read what comes back in the error. So a mail host is accepted only if EVERY address it resolves
to is a public one, the port is one a mail submission service uses, and the check is made again at the moment
of connecting, against the address actually connected to (a name can change what it points at between the
two). ``SMTP_ALLOW_PRIVATE_HOSTS`` turns the check off for local development and the test suite, and nothing
else.
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Any

from govbid.config import get_settings

ALLOWED_PORTS = frozenset({25, 465, 587, 2525})


class HostNotAllowed(ValueError):
    """The mail server address is not one a business may use. The message does not say what is there."""


def _public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    return addr.is_global and not addr.is_multicast


def resolve_public(host: str, port: int) -> list[str]:
    """Every address ``host`` resolves to, after checking that all of them are public."""
    s = get_settings()
    if not s.SMTP_ALLOW_PRIVATE_HOSTS and port not in ALLOWED_PORTS:
        raise HostNotAllowed(
            f"port {port} is not a mail submission port (use one of {sorted(ALLOWED_PORTS)})"
        )
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise HostNotAllowed("that mail server name could not be found") from None
    addresses = sorted({info[4][0] for info in infos})
    if not addresses:
        raise HostNotAllowed("that mail server name could not be found")
    if not s.SMTP_ALLOW_PRIVATE_HOSTS and not all(_public(a) for a in addresses):
        raise HostNotAllowed(
            "that mail server address is not allowed: it is not a public internet address"
        )
    return addresses


def check_mail_host(host: str, port: int) -> None:
    resolve_public(host, port)


def connect(host: str, port: int, timeout: float, source_address: Any = None) -> socket.socket:
    """A connected socket to ``host``, made only to an address that was vetted just now."""
    last: OSError | None = None
    for ip in resolve_public(host, port):
        try:
            return socket.create_connection((ip, port), timeout, source_address)
        except OSError as exc:
            last = exc
    raise last or OSError("could not connect")
