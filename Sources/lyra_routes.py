# SPDX-License-Identifier: GPL-3.0-only
"""In-memory ordering for one Lyra scan. Only discovery can create a route."""
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from typing import NamedTuple

from lyra_discovery import Candidate


SUCCESS_TTL = 300.0


@dataclass(eq=False, repr=False)
class Lifetime:
    # A new object distinguishes rediscovery after a gap, even for the same ID.
    succeeded: float | None = None
    link: tuple[str, IPv4Network] | None = None


class Route(NamedTuple):
    candidate: Candidate
    expires: float
    seen: float
    lifetime: Lifetime


def device_key(candidate):
    if group := getattr(candidate, 'lyra_group', ''):
        return group, candidate.name, candidate.kind, candidate.host, candidate.interface
    return None


def advertised_link(candidate):
    return getattr(candidate, 'local_address', None), getattr(candidate, 'network', None)


def find_link(candidate, links, bound=None):
    ip = IPv4Address(candidate.host)
    if any(link.address == candidate.host for link in links):
        return None
    local, network = advertised_link(candidate)
    for link in links:
        if (link.interface == candidate.interface and ip in link.network
                and ip not in (link.network.network_address, link.network.broadcast_address)
                and (not local or link.address == local)
                and (not network or link.network == network)
                and (bound is None or bound == (link.address, link.network))):
            return link
    return None


def on_current_network(route, links):
    """Bind legacy observations on first use. Never rebind a live route."""
    if not device_key(route[0]):
        return True
    link = find_link(route.candidate, links, route.lifetime.link)
    if link is None:
        return False
    route.lifetime.link = (link.address, link.network)
    return True


def refresh(peers, candidate, now, ttl):
    """Refresh one complete advertisement. Report any displaced LAN routes."""
    if not candidate.name or candidate.ttl <= 0:
        return False
    previous = peers.get(candidate.peer_id)
    if previous is None and len(peers) >= 32:
        return False
    binding = advertised_link(candidate)
    removed = False
    lifetime = Lifetime(link=binding if all(binding) else None)
    if previous is not None and previous.expires > now:
        old = previous.candidate
        old_key = device_key(old)
        if old_key and lifetime.link and previous.lifetime.link not in (None, lifetime.link):
            # The legacy ID can recur on a new LAN. Retire only its old group.
            for identifier, route in list(peers.items()):
                if device_key(route[0]) == old_key and route.lifetime.link == previous.lifetime.link:
                    del peers[identifier]
                    removed = True
        elif (old_key == device_key(candidate) and advertised_link(old) == binding
                and getattr(old, 'port', None) == getattr(candidate, 'port', None)
                and getattr(old, 'medium', None) == getattr(candidate, 'medium', None)):
            lifetime = previous.lifetime
    peers[candidate.peer_id] = Route(candidate, now + min(candidate.ttl, ttl), now, lifetime)
    return removed


def ordered(peers, now):
    """Rank live advertisements separately within each device, never by TTL or medium."""
    def priority(route):
        success = route.lifetime.succeeded
        if success is not None and now - success < SUCCESS_TTL:
            return 0, -success, -route.seen, route.candidate.peer_id
        return 1, 0, -route.seen, route.candidate.peer_id

    groups = {}
    for route in peers.values():
        key = device_key(route[0])
        if key and route.expires > now:
            groups.setdefault(key, []).append(route)
    for routes in groups.values():
        routes.sort(key=priority)
    return groups
