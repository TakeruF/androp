# SPDX-License-Identifier: GPL-3.0-only
"""In-memory Lyra ordering. Only discovery can create a route."""
from dataclasses import dataclass, replace
from ipaddress import IPv4Address, IPv4Network
from typing import NamedTuple

from lyra_discovery import Candidate, Withdrawal


SUCCESS_TTL = 300.0
MAX_RECENT_SUCCESSES = 32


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


@dataclass(frozen=True, repr=False)
class SuccessKey:
    endpoint: Withdrawal
    group: str
    peer_id: str


def success_key(candidate):
    group = getattr(candidate, 'lyra_group', '')
    instance = getattr(candidate, '_instance', b'')
    local, network = advertised_link(candidate)
    if not (group and instance and local and network):
        return None
    endpoint = Withdrawal(instance, candidate.host, candidate.interface, candidate.kind,
                          candidate.medium, candidate.port, local, network)
    return SuccessKey(endpoint, group, candidate.peer_id)


def recent_success(stamp, now):
    return stamp is not None and now - stamp < SUCCESS_TTL


class RecentSuccesses:
    """Keep rank timestamps across a clean pause, with no live route or lifetime."""

    def __init__(self):
        self._times = {}

    def clear(self):
        self._times.clear()

    def prune(self, now, links=None):
        for key, stamp in list(self._times.items()):
            if not recent_success(stamp, now) or (links is not None and not find_link(key.endpoint, links)):
                del self._times[key]

    def keep(self, routes, now):
        self.prune(now)
        for route in routes:
            stamp = route.lifetime.succeeded
            if route.expires > now and recent_success(stamp, now):
                if key := success_key(route.candidate):
                    self._times[key] = stamp
        while len(self._times) > MAX_RECENT_SUCCESSES:
            del self._times[min(self._times, key=self._times.__getitem__)]

    def withdraw(self, event):
        unbound = advertised_link(event) == (None, None)
        for key in list(self._times):
            endpoint = key.endpoint
            if unbound:
                endpoint = replace(endpoint, local_address=None, network=None)
            if event == endpoint:
                del self._times[key]

    def restore(self, candidate, lifetime):
        key = success_key(candidate)
        if key is None:
            return
        endpoint = key.endpoint
        for previous in list(self._times):
            old = previous.endpoint
            if (old.host == endpoint.host and old.interface == endpoint.interface
                    and old._instance == endpoint._instance and old.kind == endpoint.kind
                    and advertised_link(old) != advertised_link(endpoint)):
                del self._times[previous]
        stamp = self._times.pop(key, None)
        if lifetime.succeeded is None:
            lifetime.succeeded = stamp


def on_current_network(route, links):
    """Bind legacy observations on first use. Never rebind a live route."""
    if not device_key(route[0]):
        return True
    link = find_link(route.candidate, links, route.lifetime.link)
    if link is None:
        return False
    route.lifetime.link = (link.address, link.network)
    return True


def refresh(peers, candidate, now, ttl, recent):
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
    recent.restore(candidate, lifetime)
    peers[candidate.peer_id] = Route(candidate, now + min(candidate.ttl, ttl), now, lifetime)
    return removed


def ordered(peers, now):
    """Rank live advertisements separately within each device, never by TTL or medium."""
    def priority(route):
        success = route.lifetime.succeeded
        if recent_success(success, now):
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
