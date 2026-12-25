# SPDX-License-Identifier: GPL-3.0-only
"""HONOR Share discovery in the ordinary beta receiver and recipient picker.

Receiving requires explicit approval to reply to a phone's search.
Only an open picker can start a short CoAP search.
A correlated response is not authentication, approval or file transfer.
"""

import asyncio
import errno
import hashlib
import secrets
import socket
import subprocess
import time
from collections import deque
from contextlib import closing, contextmanager
from dataclasses import dataclass

from honor_discovery import (HONOR_DISCOVERY_PORT, classify_honor_lan,
                             discovery_request, discovery_response, mac_advertisement)
from network_routes import LANAddress, bind_interface, interfaces, wifi_channel

from vivo_native import _link, _source

def failure_code(error):
    """Only fixed categories may leave the listener, never addresses or OS messages."""
    if isinstance(error, PermissionError):
        return 'denied'
    if error.errno == errno.EADDRINUSE:
        return 'port_busy'
    return 'unavailable'


_REFRESH = 15
_LIMIT = 2100  # CoAP header, eight-byte token, path, 1024 hex-encoded bytes and sentinel.
_POLL = 0.5
_INTERVAL = 5
_ATTEMPTS = 3
_EXTRA_ATTEMPTS = 2
_MAX_SOURCES = 16
_MAX_RECHECKS = 4
_REPLY_WINDOW = 2
_INVITATION_TTL = 15
_MAX_INVITATIONS = 8
_RECENT_GETS = 32  # Covers 15 s even at HnNearby's initial 500 ms cadence.
_REPLACED_GET_WINDOW = 1  # At most one normal HnNearby GET interval.
_PICKER_CODES = frozenset('lan_honor_' + suffix for suffix in (
    'search', 'search_failed', 'peer', 'limited', 'response', 'only_shared', 'phone_search',
    'recheck', 'rechecked', 'recheck_failed', 'recheck_timeout', 'scope_opened', 'scope_limited',
))


def _phone_advertisement(packet):
    # Caller has already validated the full envelope and record boundaries.
    first_option = 4 + (packet[0] & 0x0f)
    body = packet.index(b'\xff', first_option) + 1
    return bytes.fromhex(packet[body:].removesuffix(b'\0').decode('ascii'))


def _phone_fields(raw):
    at = 0
    while raw[at + 1] != 0x7f:
        at += raw[at] + 1
    fields = raw[at + 2:]
    # DiscoverAdvertiser.g0 writes WLAN, OS, brand, optional USER_ID and
    # ABILITIES_EX. This hint applies only to that exact record shape.
    if (len(fields) < 16 or fields[:2] != b'\x71\x01' or fields[2] > 3
            or fields[3:13] != b'\x70\x01\x00\x72\x05HONOR'):
        return None, False
    pos = 13
    if fields[pos] == 0x75:
        pos += 2 + fields[pos + 1]
    scope = {b'\x74\x01\x04': 'limited', b'\x74\x01\x00': 'peer'}.get(fields[pos:])
    # HnNearby InnerNearbyDevice.convertFromType and yo.w: 0 and 1
    # are both STA values. 0 can also be the unknown-route fallback.
    return scope, scope is not None and fields[2] in (0, 1)


def _observation(packet, token):
    """Fixed diagnostics, temporary station ID and presence of a valid BtName."""
    shape = classify_honor_lan(packet)
    if shape is None:
        return (), None, False
    if shape == 'query':
        scope, station = _phone_fields(_phone_advertisement(packet))
        codes = ['lan_honor_query']
        if scope == 'limited':
            codes.append('lan_honor_only_shared')
        if station:
            codes.append('lan_honor_phone_search')
        return tuple(codes), None, False
    if shape == 'response' and token is not None and packet[0] == 0x58 and packet[4:12] == token:
        raw = _phone_advertisement(packet)
        scope, station = _phone_fields(raw)
        if scope:
            device, named = _station_identity(raw) if station and scope == 'peer' else (None, False)
            return ('lan_honor_response', 'lan_honor_' + scope), device, named
    return ('lan_honor_' + shape,), None, False


def signals(packet, token=None):
    return _observation(packet, token)[0]


def _listener(link):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        bind_interface(sock, link.interface)
        # No port sharing. Never consume another app's unicast replies.
        sock.bind(('', HONOR_DISCOVERY_PORT))
        sock.setblocking(False)
        return sock
    except BaseException:
        sock.close()
        raise


def _compact_fields(raw, at, end):
    """Return unique tag boundaries inside one record, never their contents."""
    fields = {}
    while at < end:
        kind, length = divmod(raw[at], 32)
        at += 1
        if not length or at + length > end or kind in fields:
            return None
        fields[kind] = slice(at, at + length)
        at += length
    return fields


def _device_id(raw):
    # DiscoverAdvertiser.e0: length, 0x0e, flags (2), service map (6),
    # then compact fields. Never scan the name or account for an ID.
    if (len(raw) < 17 or raw[0] < 16 or raw[0] >= len(raw) or raw[1] != 0x0e
            or raw[2] not in (0x80, 0x84, 0x85) or raw[3] not in (1, 129)):
        return None
    fields = _compact_fields(raw, 10, raw[0] + 1)
    if not fields or tuple(fields) not in ((0,), (1, 0), (0, 4)):
        return None
    device = raw[fields[0]]
    return device if len(device) == 6 else None


def _station_identity(raw):
    # HonorConnect 1.0.1662 ReportDevice checks GetBtName before adding a
    # new device. A nickname, a tag-only 0x0f or a name-like byte in another
    # field isn't a BtName. The outer record lengths were already checked.
    device = _device_id(raw)
    offset = 1 + raw[0]
    if raw[offset + 1] != 0x0f:
        return device, False
    fields = _compact_fields(raw, offset + 2, offset + 1 + raw[offset])
    # DiscoverAdvertiser.e0/Z: optional Ability, ApMacAddr, NickName, then BtName.
    if fields is None or tuple(fields) != tuple(k for k in (4, 5, 2, 3) if k in fields):
        return None, False
    return device, device is not None and 3 in fields


@dataclass(frozen=True, slots=True, repr=False)
class DiscoveryOrigin:
    """One invitation or picker only. Neither end of this check is trusted."""
    salt: bytes
    digest: bytes

    @classmethod
    def from_record(cls, raw):
        return cls.from_device(_device_id(raw))

    @classmethod
    def from_device(cls, device):
        if device is None:
            return None
        salt = secrets.token_bytes(16)
        return cls(salt, hashlib.sha256(salt + device).digest())

    def matches(self, summary):
        return self.digest == hashlib.sha256(self.salt + summary).digest()


@dataclass(slots=True, repr=False)
class _Invitation:
    handle: str
    origin: tuple[str, int]
    link: LANAddress
    sock: socket.socket
    fingerprint: bytes
    token: bytes
    expires: float
    advertised: DiscoveryOrigin | None
    recent_gets: deque[bytes]
    replaced_get: tuple[float, bytes] | None


def _station_band(channel):
    # CoreWLAN 5 and 6 GHz use the handset's non-2.4 GHz value.
    return 0 if channel and channel[1] in (2, 3) else 1


class HonorResponder:
    """Authorize one unicast discovery reply, never a connection or file.

    Keep only the last live query per on-link sender. Distinct phone GETs
    refresh their CoAP token, but a different endpoint or advertisement
    cannot inherit an old confirmation. Nothing here authenticates a phone.
    """
    def __init__(self, emit, *, allowed):
        self._emit = emit
        self._allowed = allowed
        self._pending = {}
        self._answered = {}
        self._busy = False

    def _publish(self):
        self._emit('honor_candidates', candidates=[
            dict(id=entry.handle, address=address) for address, entry in self._pending.items()])

    def _diagnostic(self, code):
        self._emit('diagnostic', detail='honor_native_' + code, phase='discovery')

    def _result(self, code):
        self._diagnostic(code)
        self._emit('honor_progress', code=code)
        return code == 'sent'

    def clear(self):
        self._answered.clear()
        self.discard_pending()

    def discard_pending(self):
        if self._pending:
            self._pending.clear()
            self._publish()

    def _expire(self):
        now = time.monotonic()
        self._answered = {ip: until for ip, until in self._answered.items() if until > now}
        if not self._allowed():
            # A contact check pauses new prompts. Keep its cooldown until
            # the phone's discovery burst ends or the receiver stops.
            self.discard_pending()
            return
        expired = []
        for ip, row in self._pending.items():
            if row.expires <= now:
                expired.append(ip)
            elif row.replaced_get and row.replaced_get[0] <= now:
                row.replaced_get = None
        if expired:
            for ip in expired:
                del self._pending[ip]
            self._publish()

    def _detach(self, sock):
        # A cancelled observer may finish after a new listener starts.
        stale = [ip for ip, entry in self._pending.items() if entry.sock is sock]
        if stale:
            for ip in stale:
                del self._pending[ip]
            self._publish()

    def observe(self, packet, origin, link, links, sock):
        """Called on the same event loop as accept(), for actual recvfrom data."""
        # A lease can expire while recvfrom is waiting. Reclaim it before
        # checking the candidate limit or a previous reply cooldown.
        self._expire()
        if not self._allowed() or _link(links) != link or not _source(origin[0], link, links):
            return
        address, port = origin
        shape = classify_honor_lan(packet)
        if shape not in ('query', 'response'):
            return
        raw = _phone_advertisement(packet)
        scope, station = _phone_fields(raw)
        prior = self._pending.get(address)
        # A restrictive or contradictory update revokes a pending selection.
        # Phone clients bind port 0, receiving an ephemeral port. Never read a
        # reply destination from the payload or take one from IPC.
        if (scope != 'peer' or not station or
                (port != HONOR_DISCOVERY_PORT and not 32768 <= port <= 65535)):
            if prior:
                del self._pending[address]
                self._publish()
            return
        if shape != 'query' or address in self._answered:
            return
        if prior is None and len(self._pending) + len(self._answered) >= _MAX_INVITATIONS:
            return
        token_end = 4 + (packet[0] & 0x0f)
        # Compare the advertisement without retaining its contents.
        fingerprint = hashlib.sha256(packet[token_end:]).digest()
        # Include the source port and every GET byte, even with a reused MID
        # or empty token. A duplicate never refreshes either deadline.
        get_digest = hashlib.sha256(port.to_bytes(2, 'big') + packet).digest()
        now = time.monotonic()
        replaced_get = None
        if prior and prior.expires > now and prior.link == link and prior.sock is sock:
            if prior.origin == origin and prior.fingerprint == fingerprint:
                if get_digest in prior.recent_gets:
                    return
                prior.recent_gets.append(get_digest)
                prior.token = packet[4:token_end]
                prior.expires = now + _INVITATION_TTL
                return
            # Suppress only a copy of the last displaced GET. Restrictions
            # above always revoke. Never carry a handle or a reply target over.
            if prior.replaced_get:
                until, digest = prior.replaced_get
                if now < until and get_digest == digest:
                    return
            replaced_get = (min(prior.expires, now + _REPLACED_GET_WINDOW), prior.recent_gets[-1])
        self._pending[address] = _Invitation(secrets.token_hex(16), origin, link, sock,
            fingerprint, packet[4:token_end], now + _INVITATION_TTL,
            DiscoveryOrigin.from_record(raw), deque([get_digest], maxlen=_RECENT_GETS), replaced_get)
        if not prior:
            self._diagnostic('query')
        self._publish()

    async def accept(self, handle, *, before_send=None):
        """Called only after explicit confirmation of an opaque UI handle."""
        if self._busy:
            return self._result('busy')
        self._expire()
        entry = next((e for e in self._pending.values() if e.handle == handle), None)
        if entry is None:
            return self._result('expired')
        self._busy = True
        try:
            self._diagnostic('allowed')
            try:
                channel = await asyncio.wait_for(
                    asyncio.to_thread(wifi_channel, entry.link.interface), 1)
            except TimeoutError:
                channel = None
            links = await asyncio.to_thread(interfaces)
            address = entry.origin[0]
            self._expire()
            if self._pending.get(address) is not entry:
                return self._result('expired')
            if _link(links) != entry.link or not _source(address, entry.link, links):
                self.clear()
                return self._result('expired')
            # No suspension between revalidation and send. Repeated GETs
            # from this endpoint cannot immediately re-arm the same prompt.
            del self._pending[address]
            self._publish()
            reply = discovery_response(entry.token, wlan=_station_band(channel))
            entry.sock.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
            if before_send is not None:
                try:
                    before_send(entry.link, address, entry.advertised)
                except OSError as exc:
                    if exc.errno == errno.EADDRINUSE:
                        return self._result('port_busy')
                    raise
            # A failed listener setup never sent a reply. Only suppress the
            # burst once sending is attempted; even an error can be ambiguous.
            self._answered[address] = time.monotonic() + _INVITATION_TTL
            if entry.sock.sendto(reply, entry.origin) != len(reply):
                return self._result('unavailable')
            return self._result('sent')
        except PermissionError:
            return self._result('permission')
        except (OSError, subprocess.SubprocessError):
            return self._result('unavailable')
        finally:
            self._busy = False


@contextmanager
def _listening(link, responder):
    with closing(_listener(link)) as sock:
        try:
            yield sock
        finally:
            if responder is not None:
                responder._detach(sock)


@dataclass(slots=True, repr=False)
class _Source:
    scope: str  # hint (observation only), peer or limited
    last_round: int  # latest correlated reply or restriction
    unanswered_get: bool = False
    recovering_name: bool = False
    due: float | None = None
    token: bytes | None = None
    deadline: float = 0
    confirmed: bool = False
    origin: DiscoveryOrigin | None = None
    conflict_round: int | None = None

    def observe_id(self, device, current_round):
        # Keep the comparison across a missing BtName. An ambiguous record
        # or changed ID must not be undone by a delayed reply in this round.
        if self.conflict_round == current_round:
            return False
        if self.origin is not None and (device is None or not self.origin.matches(device)):
            self.conflict_round = current_round
            self.origin = None
            return False
        if self.origin is None and self.token is None:
            self.origin = DiscoveryOrigin.from_device(device)
        return self.origin is not None


class _Search:
    """Ephemeral, per-picker evidence. No association with a BLE identity."""

    def __init__(self, searching, on_visibility=None, on_complete=None):
        self.searching = searching
        self.on_visibility = on_visibility
        self.on_complete = on_complete
        self.session = self.link = self.token = self.advertisement = None
        self.phone_search = set()  # GET-only addresses, never direct check targets
        self.generation = 0
        self.sources = {}
        self.attempted = set()
        self.visible = frozenset()

    def _publish(self):
        labels = set()
        if self.phone_search:
            labels.add("honor_searching")
        for peer in self.sources.values():
            labels.add('honor_limited' if peer.scope == 'limited' else 'honor')
            if peer.unanswered_get:
                labels.add('honor_searching')
            if peer.confirmed:
                labels.add('honor_rechecked')
        if labels != self.visible:
            self.visible = frozenset(labels)
            if self.on_visibility:
                self.on_visibility(self.session, self.visible)

    def stop(self, *, completed=False):
        self.link = self.token = self.advertisement = None
        self.phone_search.clear()
        self.sources.clear()
        self.attempted.clear()
        self._publish()
        # Closing, losing the route or failing to send is not a full search.
        if completed and self.on_complete and self.sent_rounds == self.round >= _ATTEMPTS:
            self.on_complete(self.session)

    def _next_recheck(self):
        if len(self.attempted) >= _MAX_RECHECKS:
            return None
        return min(((peer.due, address) for address, peer in self.sources.items()
                    if peer.due is not None), default=None)

    def _drop_hint(self):
        # Share the 16-address bound, including attempts remembered across a
        # scope change. Never displace a pending check or a restriction.
        victim = next((address for address, peer in self.sources.items()
                       if peer.scope == 'hint' and address not in self.attempted), None)
        if victim is not None:
            del self.sources[victim]
        elif self.phone_search:
            self.phone_search.pop()
        else:
            return False
        return True

    def sync(self, link, now, note=None):
        session = self.searching() or None
        if self.session != session:
            self.stop()
            self.session = session
            if session is not None:
                self.generation += 1
                self.link = link
                self.round = self.sent_rounds = 0
                self.next_at = self.started = now
                self.until = now + (_ATTEMPTS + _EXTRA_ATTEMPTS) * _INTERVAL
                self.display_until = now
        if self.link is None:
            return False
        if link != self.link:
            self.stop()
            return False
        for peer in self.sources.values():
            if peer.token is not None and now >= peer.deadline:
                peer.token = None
                if note:
                    note('lan_honor_recheck_timeout')
        # A phone publishing GETs may only start answering after its send
        # screen is closed. Keep the remaining scheduled broadcasts while
        # the picker shows either hint. A GET never queues a direct check.
        waiting = 'honor_limited' in self.visible or 'honor_searching' in self.visible
        # The first STA reply after a scope or role change can lack BtName.
        # Give it the next scheduled broadcast, never a direct check by itself.
        if not waiting and len(self.attempted) < _MAX_RECHECKS:
            waiting = any(p.recovering_name and p.due is None and p.last_round == self.round
                          for p in self.sources.values())
        rounds = _ATTEMPTS + (_EXTRA_ATTEMPTS if waiting else 0)
        if now >= self.until:
            self.stop(completed=True)
            return False
        queued = self._next_recheck()
        if queued is not None and max(now, queued[0]) + _REPLY_WINDOW > self.until:
            queued = None
        if now >= self.next_at:
            self.token = None
            if self.round < rounds and now < self.started + rounds * _INTERVAL:
                return True
            # Allow a final in-flight recheck after a restriction is lifted.
            if now >= self.display_until and queued is None and not any(p.token for p in self.sources.values()):
                self.stop(completed=True)
                return False
        return queued is not None and queued[0] <= now

    def receive(self, packet, address, now, note):
        peer = self.sources.get(address)
        directed = (peer is not None and peer.token is not None and now < peer.deadline
                    and packet[4:12] == peer.token)
        codes, device, named = _observation(packet, peer.token if directed else self.token)
        for code in codes:
            note(code)
        # A phone may search while the picker opens during sock_recvfrom,
        # before our first broadcast. Only GET hints are possible here since
        # no reply can be correlated until a token has actually been sent.
        if self.link is None:
            return
        limited = 'lan_honor_limited' in codes or 'lan_honor_only_shared' in codes
        if not limited and 'lan_honor_peer' not in codes:
            if 'lan_honor_phone_search' not in codes:
                return
            if peer is None and len(self.sources) + len(self.phone_search) < _MAX_SOURCES:
                self.phone_search.add(address)
                self._publish()
            elif peer and peer.scope == 'hint' and peer.last_round < self.round:
                # A nameless reply in an earlier round doesn't answer this
                # search. Keep its identity evidence and reuse its slot.
                peer.unanswered_get = True
                self._publish()
            return
        # A nearby receiver answering our GET says nothing about another
        # phone still in its send screen. Retire only this source's hint.
        was_waiting = (address in self.phone_search if peer is None else
                       peer.scope == 'limited' or peer.unanswered_get or peer.recovering_name)
        self.phone_search.discard(address)
        if peer is None and len(self.sources) + len(self.phone_search) >= _MAX_SOURCES:
            if not (limited or named) or not self._drop_hint():
                return
        if limited:
            if peer and peer.scope != 'limited':
                note('lan_honor_scope_limited')
            self.sources[address] = _Source('limited', self.round)
            self._publish()
            return
        if peer and peer.scope == 'limited':
            # A delayed duplicate of this round cannot lift a restriction.
            if peer.last_round == self.round:
                return
            note('lan_honor_scope_opened')
            peer = None
        if peer is None:
            self.sources[address] = peer = _Source('hint', self.round)
        else:
            peer.last_round = self.round
            peer.unanswered_get = False
        if named:
            peer.scope = 'peer'

        # Even a nameless response can reveal a different device at this IP.
        consistent_id = peer.observe_id(device, self.round)
        # A delayed nameless copy can cancel a queued check. Keep recovery
        # until the actual attempt unless the ID becomes inconsistent.
        if not consistent_id or not named:
            peer.recovering_name = was_waiting and consistent_id and address not in self.attempted
            peer.due = peer.token = None
            peer.confirmed = False
        elif directed:
            peer.token = None
            peer.confirmed = True
            # A late reply should remain visible long enough to read. This
            # does not renew the broadcast token or the overall deadline.
            self.display_until = now + _INTERVAL
            note('lan_honor_rechecked')
        elif (address not in self.attempted and peer.due is None
              and len(self.attempted) < _MAX_RECHECKS):
            peer.due = now + _POLL
        self._publish()

    def send(self, sock, now, note, links=None, *, channel=None):
        if self.advertisement is None:
            # Use CoreWLAN's band, not channel numbers shared by 2.4 and 6 GHz.
            # Match the handset's 2.4 / non-2.4 convention and unknown default.
            self.advertisement = mac_advertisement(wlan=_station_band(channel))
        queued = self._next_recheck()
        address = queued[1] if queued and queued[0] <= now and now + _REPLY_WINDOW <= self.until else None
        if address is None:
            self.round += 1
            self.next_at = now + _INTERVAL
            dest = str(self.link.network.broadcast_address)
            action = 'lan_honor_search'
        else:
            peer = self.sources[address]
            peer.due = None
            peer.recovering_name = False
            self.attempted.add(address)
            if not links or not _source(address, self.link, links):
                note('lan_honor_recheck_failed')
                return
            dest = address
            action = 'lan_honor_recheck'
        request, token = discovery_request(self.advertisement)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
            if sock.sendto(request, (dest, HONOR_DISCOVERY_PORT)) != len(request):
                note(action + '_failed')
                return
        except OSError:
            note(action + '_failed')
            return
        if address is None:
            self.sent_rounds += 1
            self.token = token
        else:
            peer.token = token
            peer.deadline = now + _REPLY_WINDOW
        note(action)


async def observe_honor_lan(record, *, searching=None, on_visibility=None, on_complete=None, responder=None, packet_log=None):
    """Observe until cancelled, reporting fixed labels to a synchronous sink."""
    loop = asyncio.get_running_loop()
    last = {}
    search = _Search(searching, on_visibility, on_complete) if searching is not None else None

    def note(code):
        now = loop.time()
        # Limit repeated packets within a picker. A new picker needs its own
        # result even when the background receiver never stopped listening.
        scope = search.generation if search and code in _PICKER_CODES else 0
        previous, timestamp = last.get(code, (None, 0))
        if previous != scope or now - timestamp >= 60:
            last[code] = scope, now
            record(code)

    while True:
        try:
            links = await asyncio.to_thread(interfaces)
            link = _link(links)
            if link is None:
                note('lan_honor_unavailable')
            else:
                with _listening(link, responder) as sock:
                    note('lan_honor_listening')
                    refresh = loop.time() + _REFRESH
                    while True:
                        if responder is not None:
                            responder._expire()
                        due = search and search.sync(link, loop.time(), note)
                        if due or loop.time() >= refresh:
                            channel = None
                            if due and search.advertisement is None:
                                try:
                                    channel = await asyncio.wait_for(
                                        asyncio.to_thread(wifi_channel, link.interface), 1)
                                except TimeoutError:
                                    pass
                            # Check the route again just before each send.
                            links = await asyncio.to_thread(interfaces)
                            if _link(links) != link:
                                if search:
                                    search.stop()
                                break
                            refresh = loop.time() + _REFRESH
                            now = loop.time()
                            if due and search.sync(link, now, note):
                                search.send(sock, now, note, links, channel=channel)
                        deadline = min(refresh, loop.time() + _POLL) if search or responder else refresh
                        try:
                            async with asyncio.timeout_at(deadline):
                                data, origin = await loop.sock_recvfrom(sock, _LIMIT)
                        except TimeoutError:
                            continue
                        if len(data) < _LIMIT and _source(origin[0], link, links):
                            if packet_log: packet_log(origin, data)
                            if responder is not None:
                                responder.observe(data, origin, link, links, sock)
                            if search:
                                now = loop.time()
                                search.sync(link, now, note)
                                search.receive(data, origin[0], now, note)
                            else:
                                for code in signals(data):
                                    note(code)
                        del data, origin
                        await asyncio.sleep(0)
                continue
        except OSError as exc:
            note('lan_honor_' + failure_code(exc))
        except subprocess.SubprocessError:
            note('lan_honor_unavailable')
        if search:
            search.stop()
        await asyncio.sleep(_REFRESH)
