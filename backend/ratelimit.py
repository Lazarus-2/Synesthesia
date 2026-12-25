"""Shared slowapi limiter with trusted-proxy X-Forwarded-For extraction.

Single source of the ``Limiter`` instance so routers across the app key
their rate limits against the same Redis-backed fixed-window store (or in-memory
fallback in embedded mode).
"""

from __future__ import annotations

import ipaddress
import logging

from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.requests import Request

from backend.config import get_settings

logger = logging.getLogger(__name__)


def _parse_trusted_networks(cidrs: list[str]) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for raw in cidrs:
        try:
            nets.append(ipaddress.ip_network(raw.strip(), strict=False))
        except ValueError:
            logger.warning("Ignoring invalid trusted proxy CIDR: %r", raw)
    return tuple(nets)


def _is_trusted_proxy(
    ip_str: str,
    networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...],
) -> bool:
    if not networks:
        return False
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return any(addr in net for net in networks)


def get_client_ip(request: Request) -> str:
    """Resolve client IP, honoring ``X-Forwarded-For`` only from trusted proxies.

    Walks ``X-Forwarded-For`` right-to-left and returns the first IP that is
    NOT inside ``settings.trusted_proxy_cidrs``. Untrusted direct callers cannot
    spoof ``X-Forwarded-For`` to bypass per-IP limits.
    """
    remote_ip = get_remote_address(request) or "127.0.0.1"
    settings = get_settings()
    cidrs = getattr(settings, "trusted_proxy_cidrs", None) or []
    if not cidrs:
        return remote_ip

    networks = _parse_trusted_networks(cidrs)
    if not _is_trusted_proxy(remote_ip, networks):
        return remote_ip

    xff = request.headers.get("x-forwarded-for", "")
    if not xff:
        return remote_ip

    hops = [part.strip() for part in xff.split(",") if part.strip()]
    for hop in reversed(hops):
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            continue
        if not _is_trusted_proxy(hop, networks):
            return hop
    return hops[0] if hops else remote_ip


_s = get_settings()
_use_redis = bool(_s.redis_enabled and _s.redis_url)
_storage_uri = _s.redis_url if _use_redis else "memory://"
_storage_options = (
    {"socket_connect_timeout": 0.5, "socket_timeout": 0.5} if _use_redis else {}
)
limiter = Limiter(
    key_func=get_client_ip,
    storage_uri=_storage_uri,
    storage_options=_storage_options,
    strategy="fixed-window",
    in_memory_fallback_enabled=True,
)
