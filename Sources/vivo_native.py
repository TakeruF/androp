# SPDX-License-Identifier: GPL-3.0-only
"""vivo Share PC discovery in the ordinary beta receiver and destination picker.

A phone can search for a PC before it knows the PC's address. We keep the
source and sender ID in RAM for one short-lived menu selection. Never announce
the Mac to a query automatically. An ID match only correlates the opening
with the selected query, not an authenticated phone or a file offer.

Only an open destination picker sends an anonymous service query and scan-only
notice. A PC Suite reply permits one user-selected send attempt. It cannot
populate the inbound approval list or grant trust.
"""
import asyncio
import errno
import secrets
import socket
import subprocess
import time
import unicodedata
from contextlib import AsyncExitStack, closing, ExitStack, suppress
from dataclasses import dataclass, field, replace
from datetime import datetime

from network_routes import (LANAddress, bind_interface, interfaces, single_private_link as _link,
                            unique_link_source as _source)
from vivo_connbase import (DEFAULT_SHARE_PORT, SenderMismatch, ShareRequest, UnexpectedPort,
                           pc_connection_reply, read_connection_frame, read_share_request)
from vivo_discovery import (VIVO_DISCOVERY_GROUP, VIVO_DISCOVERY_PORT, encode_pc_response,
                            pc_probe_packet, pc_search_packet, picker_reply as picker_reply, picker_update,
                            share_query_sender)

_CONTROL = 10191
_TTL = 15
# X300 starts WLAN search with ten datagrams 300 ms apart. A Mac waking
# before DHCP is ready must retry inside that burst, then back off while
# offline. Neither the idle route check nor the retry resets a selection.
_LINK_REFRESH = 15
_WATCH_RETRY = (0.5, 1, 2, 4, 8, 12)
_OPEN_SECONDS = 30
_SEARCH_SECONDS = 20
_PROBE_DELAY = 0.5
_TARGET_TTL = 35
_TARGET_REFRESH = 5
_MAX_CANDIDATES = 8
_NETWORK_ERRORS = (OSError, subprocess.SubprocessError)


def _response(name, pc_id):
    # As in the native PC profile, this is an ephemeral 12-hex-digit PC
    # identity. Never use a hardware address, phone ID or account credential.
    if (not isinstance(name, str) or not name.strip() or len(name.encode('utf-8')) > 128
            or any(unicodedata.category(ch) in ('Cc', 'Cf') for ch in name)):
        raise ValueError('Unavailable sharing name')
    identity = dict(deviceType='pc', deviceId=pc_id, deviceName=name,
                    serviceRecord='com.vivo.share.CONNECT_PC', openId='', account='', port=_CONTROL)
    return encode_pc_response(identity)


def _failure(error):
    if isinstance(error, PermissionError):
        return 'permission'
    if getattr(error, 'errno', None) == errno.EADDRINUSE:
        return 'port_busy'
    return 'unavailable'


def _listener(link):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # No SO_REUSEPORT. If PC Suite is already using the port, leave it alone.
        bind_interface(sock, link.interface)
        sock.bind(('', VIVO_DISCOVERY_PORT))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                        socket.inet_aton(VIVO_DISCOVERY_GROUP) + socket.inet_aton(link.address))
        sock.setblocking(False)
        return sock
    except BaseException:
        sock.close()
        raise


@dataclass(repr=False)
class _Query:
    token: str
    phone: str
    sender: str
    link: LANAddress
    expires: float


@dataclass(frozen=True, slots=True, repr=False)
class SuiteTarget:
    """A local-only selection bound to one live picker and one UDP source."""
    handle: str | None  # No selection while only a Share scan notice is current.
    name: str
    kind: str
    phone: str
    sender: str
    pc_id: str
    link: LANAddress
    epoch: int
    expires: float
    # Ordering metadata may change while the same manual selection is live.
    stamp: datetime | None = field(default=None, compare=False)


class VivoReceiver:
    def __init__(self, engine, emit, *, searching=None):
        self.engine = engine
        self.emit = emit
        self._searching = searching
        self._epoch = None
        self.enabled = False
        self._wake = asyncio.Event()
        self._queries = {}
        self._selected = None
        self._targets = {}
        self._used = {}
        self._route_lost = False
        self._target_monitor = None
        self._watcher = self._opening = self._udp = None
        self._logged = {}
        self._watch_problem = None

    def _diagnostic(self, code):
        now = time.monotonic()
        if now - self._logged.get(code, float('-inf')) >= 5:
            self._logged[code] = now
            self.emit('diagnostic', detail='vivo_native_' + code, phase='discovery')

    def _progress(self, code):
        self._diagnostic(code)
        self.emit('vivo_progress', code=code)

    def _watch_failed(self, code):
        # PC Suite can own this port for hours. Only record changes.
        if code != self._watch_problem:
            self._watch_problem = code
            self._diagnostic(code)
            self.emit('vivo_listener', code=code)

    def _watch_ready(self):
        # A fresh socket invalidates the previous UI state, even if we
        # switched links or resumed within the diagnostic debounce window.
        self._watch_problem = None
        self.emit('diagnostic', detail='vivo_native_ready', phase='discovery')
        self.emit('vivo_listener', code='ready')

    def _available(self):
        return self.enabled and not self.engine.busy and not self.engine.trusted_only

    def _publish(self, *, discovered=False):
        # A second scan can fit entirely inside the 30 s wait for the first
        # PC selection. Keep its normal lease, but don't offer another Allow
        # Once while the previous listener is still active.
        if self._opening is not None:
            return
        if discovered:
            self._diagnostic('query')
        # Local UI only. Never put these addresses in diagnostics or history.
        self.emit('vivo_candidates', candidates=[dict(id=item.token, address=item.phone)
                                                  for item in self._queries.values()])

    def _clear(self):
        if self._queries:
            self._queries.clear()
            self._publish()

    def _expire(self):
        now = time.monotonic()
        stale = [key for key, item in self._queries.items() if item.expires <= now]
        if stale:
            for key in stale:
                del self._queries[key]
            self._publish()

    def _observe(self, data, source, link, links):
        if not self._available() or source[1] != VIVO_DISCOVERY_PORT:
            return
        sender = share_query_sender(data)
        phone = source[0]
        if sender is None or not _source(phone, link, links):
            return
        self._expire()
        now = time.monotonic()
        selected = self._selected
        # Consume the rest of the selected search against its original
        # deadline. A repeat must neither extend it nor occupy another slot.
        if (selected is not None and now < selected.expires
                and (phone, sender, link) == (selected.phone, selected.sender, selected.link)):
            return
        old = self._queries.get(phone)
        if old is not None and old.sender == sender and old.link == link:
            old.expires = now + _TTL
            return
        if old is None and len(self._queries) >= _MAX_CANDIDATES:
            return
        self._queries[phone] = _Query(secrets.token_hex(16), phone, sender, link, now + _TTL)
        self._publish(discovered=True)

    def sync(self, *, enabled):
        enabled = enabled is True and not self.engine.busy and not self.engine.trusted_only
        epoch = None if enabled else self._picker()
        if self.enabled == enabled and self._epoch == epoch:
            return
        self.enabled = enabled
        self._epoch = epoch
        self._reset_targets()
        self._watch_problem = None
        if not enabled:
            self._clear()
        for task in (self._opening, self._watcher):
            if task and not task.done():
                task.cancel()
        self._wake.set()

    async def wait_closed(self):
        # sync(enabled=False) already cancelled both tasks and cleared the
        # picker epoch. Never wait on an unrelated file-transfer task.
        pending = [t for t in (self._opening, self._watcher)
                   if t and not t.done() and t is not asyncio.current_task()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def _picker(self):
        if (self._searching and not self.engine.busy and not self.engine.trusted_only
                and not getattr(self.engine, '_observer_sleep', False)):
            epoch = self._searching()
            if type(epoch) is int and epoch > 0:
                return epoch
        return None

    def _current(self, epoch):
        return type(epoch) is int and epoch > 0 and self._epoch == epoch and self._picker() == epoch

    def _stop_target_monitor(self):
        monitor, self._target_monitor = self._target_monitor, None
        if monitor and not monitor.done() and monitor is not asyncio.current_task():
            monitor.cancel()

    def _reset_targets(self, *, lost=False):
        self._route_lost = lost
        self._used.clear()
        self._stop_target_monitor()
        if self._targets:
            self._targets.clear()
            self.engine.publish_peers()

    def _prune_targets(self):
        now = time.monotonic()
        stale = [ip for ip, t in self._targets.items() if t.expires <= now or not self._current(t.epoch)]
        for ip in stale:
            del self._targets[ip]
        if not self._targets:
            self._stop_target_monitor()
        return bool(stale)

    def rows(self):
        """Unverified PC Suite targets with a single-use handle and a local route."""
        self._prune_targets()
        return [dict(id=t.handle, name=t.name, kind=t.kind, brand='vivo', address=t.phone)
                for t in self._targets.values() if t.handle is not None]

    def select(self, handle):
        self._prune_targets()
        return next((t for t in self._targets.values() if t.handle is not None and t.handle == handle), None)

    def is_current(self, target):
        if not isinstance(target, SuiteTarget) or target.expires <= time.monotonic():
            return False
        current = self.select(target.handle)
        return current is not None and replace(target, expires=current.expires) == current

    async def valid_target(self, target):
        """Check immediately before using the selected, source-bound endpoint."""
        return await self._valid_route(target, lambda: self.is_current(target))

    async def wait_for_reply(self, target, reply):
        """Return the first frame on the selected route, or None on route loss."""
        # take() removed the row and may have stopped the picker monitor.
        # Keep checking its original route without extending the read deadline
        # or requiring the discovery lease to outlive the phone's decision.
        def current():
            return (self._current(target.epoch) and not self._route_lost
                    and self._used.get(target.phone) == target.sender.lower())

        while current():
            done, _ = await asyncio.wait([reply], timeout=_TARGET_REFRESH)
            # Surface a failed read immediately. A frame arriving during a
            # periodic lookup still needs a fresh check after that lookup.
            result = reply.result() if done else None
            if not await self._valid_route(target, current):
                break
            if done:
                return result
        return None

    async def _valid_route(self, target, current):
        if not current():
            return False
        try:
            links = await asyncio.to_thread(interfaces)
        except _NETWORK_ERRORS:
            links = []
        if not current():
            return False
        if _link(links) != target.link or not _source(target.phone, target.link, links):
            self._reset_targets(lost=True)
            return False
        return True

    def take(self, target):
        """Consume once, synchronously before writing. A repeated ad cannot re-arm it."""
        if not self.is_current(target):
            return False
        self._retire([target])
        return True

    def _retire(self, targets):
        for target in targets:
            del self._targets[target.phone]
            self._used[target.phone] = target.sender.lower()
        if not self._targets:
            self._stop_target_monitor()
        self.engine.publish_peers()

    async def _monitor_targets(self, epoch):
        while self._targets and self._current(epoch):
            next_expiry = min(t.expires for t in self._targets.values()) - time.monotonic()
            await asyncio.sleep(min(_TARGET_REFRESH, max(0, next_expiry)))
            if not self._current(epoch):
                return
            if self._prune_targets():
                self.engine.publish_peers()
            if self._targets:
                # A withdrawn row still reserves its source until its original
                # deadline. Monitor the route without making the row selectable.
                target = next(iter(self._targets.values()))
                await self._valid_route(target, lambda: self._current(epoch) and target.phone in self._targets)

    def _record_target(self, identity, phone, link, epoch, pc_id, *, notice=False, probe=False, stamp=None):
        """Update one source. Only return fixed diagnostic codes to the picker."""
        if not self._current(epoch) or self._route_lost:
            return
        if self._prune_targets():
            self.engine.publish_peers()
        sender = identity.sender.lower()
        old = self._targets.get(phone)
        expires = time.monotonic() + _TARGET_TTL
        if old and (old.sender, old.name, old.kind, old.link, old.pc_id) == (
                identity.sender, identity.name, identity.kind, link, pc_id):
            # Compare only this source's own dated advertisements. Same-second
            # transitions are possible. Only the monotonic clock sets expiry.
            if stamp is not None and old.stamp is not None and stamp < old.stamp:
                return 'drop_stale'
            latest = stamp or old.stamp
            if notice:
                # Withdraw immediately. A scan notice neither consumes a manual
                # request nor extends the previous Suite advertisement.
                self._targets[phone] = replace(old, handle=None, stamp=latest)
                if old.handle is not None:
                    self.engine.publish_peers()
                    return 'withdrawn'
            elif old.handle is not None:
                if stamp is None or stamp != old.stamp:
                    self._targets[phone] = replace(old, expires=expires, stamp=latest)
            elif probe:
                # Only a full Suite probe can offer a new manual selection.
                # Never restore an old handle, even during a pending connect.
                self._targets[phone] = replace(old, handle='vivo:' + secrets.token_hex(16),
                                               expires=expires, stamp=latest)
                self.engine.publish_peers()
            elif latest != old.stamp:
                self._targets[phone] = replace(old, stamp=latest)
            return
        if notice:
            # A mismatched Share notice can revoke only its own source.
            if old:
                self._retire([old])
                return 'drop_conflict'
            return
        # Never redirect an existing prompt, even if a new reply reuses its
        # name or source. Keep the quarantine bounded by the picker row limit.
        conflicts = [t for t in self._targets.values() if t.phone == phone or t.sender.lower() == sender]
        if conflicts:
            self._retire(conflicts)
            return 'drop_conflict'
        if phone in self._used or sender in self._used.values():
            return 'drop_used'
        if len(self._targets) + len(self._used) >= _MAX_CANDIDATES:
            return 'drop_limit'
        self._targets[phone] = SuiteTarget('vivo:' + secrets.token_hex(16), identity.name, identity.kind,
                                           phone, identity.sender, pc_id, link, epoch, expires, stamp)
        if self._target_monitor is None or self._target_monitor.done():
            self._target_monitor = asyncio.create_task(self._monitor_targets(epoch))
        self.engine.publish_peers()

    async def run(self):
        last = None
        retry = 0
        try:
            while True:
                self._wake.clear()
                epoch = self._epoch
                started = time.monotonic()
                if epoch is not None and epoch != last:
                    # One burst per visible picker. The same UDP port is owned
                    # exclusively by the inbound watcher the rest of the time.
                    last = epoch
                    self._watcher = asyncio.create_task(self._search(epoch))
                elif self._available():
                    self._watcher = asyncio.create_task(self._watch())
                else:
                    await self._wake.wait()
                    continue
                try:
                    await self._watcher
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        raise
                except _NETWORK_ERRORS as error:
                    if epoch is None:
                        self._watch_failed(_failure(error))
                    else:
                        failure = _failure(error)
                        self._diagnostic(failure)
                        if self._current(epoch):
                            self._reset_targets(lost=True)
                            if failure == 'port_busy':
                                self.engine.scan_diagnostic('lan_vivo_port_busy')
                            elif failure == 'permission':
                                self.engine.scan_diagnostic('lan_vivo_denied')
                            self.engine.scan_diagnostic('lan_vivo_search_failed')
                finally:
                    self._watcher = None
                    self._clear()
                    if self._opening and not self._opening.done():
                        self._opening.cancel()
                # A route change closes the old socket and clears its
                # candidates above. Re-enumerate and bind immediately.
                if epoch is not None or not self._available() or self._watch_problem is None:
                    retry = 0
                    continue
                if time.monotonic() - started >= _LINK_REFRESH:
                    retry = 0
                try:
                    async with asyncio.timeout(_WATCH_RETRY[retry]):
                        await self._wake.wait()
                    retry = 0
                except TimeoutError:
                    retry = min(retry + 1, len(_WATCH_RETRY) - 1)
        finally:
            self.enabled, self._epoch = False, None
            self._reset_targets()
            self._clear()

    async def _search(self, epoch):
        links = await asyncio.to_thread(interfaces)
        if not self._current(epoch):
            return
        link = _link(links)
        if link is None:
            self.engine.scan_diagnostic('lan_vivo_search_failed')
            return
        pc_id = '02' + secrets.token_hex(5)
        packet = pc_search_packet(pc_id)
        target = (VIVO_DISCOVERY_GROUP, VIVO_DISCOVERY_PORT)
        # Only counts of selectable rows, never a handle or a remote field.
        # Bound churn during a burst, but always report the final count.
        last_count, remaining = None, 2 * _MAX_CANDIDATES

        def report_count(*, final=False):
            nonlocal last_count, remaining
            count = sum(t.handle is not None for t in self._targets.values())
            if count != last_count and (final or (remaining and (count or last_count is not None))):
                self.engine.scan_diagnostic(f'lan_vivo_candidates_{count}')
                last_count = count
                remaining -= 1

        with closing(_listener(link)) as sock:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(link.address))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, b'\x01')
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, b'\x00')
            if sock.sendto(packet, target) != len(packet):
                self.engine.scan_diagnostic('lan_vivo_search_failed')
                return
            self.engine.scan_diagnostic('lan_vivo_search')
            try:
                async with asyncio.timeout(_SEARCH_SECONDS):
                    # Give ConnBase time to notice the service query. Keep the
                    # same socket live for early replies and the same deadline.
                    try:
                        async with asyncio.timeout(_PROBE_DELAY):
                            await self._collect(sock, epoch, link, links, pc_id, report_count)
                    except TimeoutError:
                        pass
                    if not self._current(epoch):
                        return
                    try:
                        links = await asyncio.to_thread(interfaces)
                    except _NETWORK_ERRORS:
                        if self._current(epoch):
                            self._reset_targets(lost=True)
                            self.engine.scan_diagnostic('lan_vivo_probe_failed')
                        return
                    if not self._current(epoch):
                        return
                    if _link(links) != link:
                        self._reset_targets(lost=True)
                        self.engine.scan_diagnostic('lan_vivo_probe_failed')
                        return
                    probe = pc_probe_packet(pc_id)
                    try:
                        sent = sock.sendto(probe, target) == len(probe)
                    except OSError:
                        sent = False
                    self.engine.scan_diagnostic('lan_vivo_probe' if sent else 'lan_vivo_probe_failed')
                    await self._collect(sock, epoch, link, links, pc_id, report_count)
            except TimeoutError:
                if self._current(epoch):
                    report_count(final=True)

    async def _collect(self, sock, epoch, link, links, pc_id, report_count):
        # One entry per observed profile per search/probe window. Still process
        # every reply so renewal and revocation of picker rows are unaffected.
        reported = set()

        def report(kind):
            if kind not in reported:
                reported.add(kind)
                self.engine.scan_diagnostic('lan_vivo_' + kind)

        loop = asyncio.get_running_loop()
        while self._current(epoch):
            data, source = await loop.sock_recvfrom(sock, 4097)
            if not self._current(epoch):
                return
            if source[1] == VIVO_DISCOVERY_PORT and _source(source[0], link, links):
                observation = picker_update(data, trace=report)
                if observation:
                    kind, probe, identity, notice, stamp = observation
                    report(kind)
                    if probe:
                        report('probe_reply')
                    if identity or (notice and source[0] in self._targets):
                        reason = self._record_target(identity or notice, source[0], link, epoch, pc_id,
                                                     notice=notice is not None, probe=probe, stamp=stamp)
                        if reason:
                            report(reason)
                    elif source[0] in self._targets:
                        # A subsequent mobile response at this address no longer
                        # offers a compatible PC Suite profile. Revoke the prompt.
                        self._retire([self._targets[source[0]]])
                        report('withdrawn')
                    report_count()
            await asyncio.sleep(0)

    async def _watch(self):
        links = await asyncio.to_thread(interfaces)
        link = _link(links)
        if link is None:
            self._watch_failed('unavailable')
            return
        loop = asyncio.get_running_loop()
        with closing(_listener(link)) as sock:
            self._udp = sock
            try:
                self._watch_ready()
                refresh = time.monotonic() + _LINK_REFRESH
                while self._available():
                    self._expire()
                    if time.monotonic() >= refresh:
                        links = await asyncio.to_thread(interfaces)
                        if _link(links) != link:
                            return
                        refresh = time.monotonic() + _LINK_REFRESH
                    until = min([refresh, *(item.expires for item in self._queries.values())])
                    try:
                        async with asyncio.timeout(max(0, until - time.monotonic())):
                            packet, source = await loop.sock_recvfrom(sock, 4097)
                    except TimeoutError:
                        continue
                    self._observe(packet, source, link, links)
                    # Even a full UDP buffer must not starve cancellation.
                    await asyncio.sleep(0)
            finally:
                self._udp = None

    async def accept(self, token, *, allow_offer=False):
        """Reply to one fresh user selection and wait for a matching opening."""
        # The selected stream must survive discovery shutdown, but never
        # outlive this attempt, even on cancellation during the handoff.
        async with AsyncExitStack() as streams:
            await self._accept(token, allow_offer, streams)

    async def _accept(self, token, allow_offer, streams):
        if self._opening is not None:
            self._diagnostic('busy')
            return
        self._expire()
        item = next((q for q in self._queries.values() if q.token == token), None)
        if item is None or not self._available() or self._udp is None:
            self._progress('expired')
            return
        # Each Allow Once is a separate attempt, even if the previous
        # connection was cancelled inside the diagnostic debounce interval.
        self._logged.clear()
        self._clear()
        sock = self._udp
        result = None
        self._selected = item
        self._opening = asyncio.create_task(self._open(item, sock, allow_offer is True, streams))
        try:
            result = await self._opening
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            result = 'stopped'
        except TimeoutError:
            result = 'timeout'
        except SenderMismatch:
            result = 'mismatch'
        except UnexpectedPort:
            result = 'unsupported_port'
        except (ValueError, EOFError):
            result = 'invalid'
        except _NETWORK_ERRORS as error:
            result = _failure(error)
        finally:
            self._selected = None
            # Only a timeout on the same listener can release queued searches.
            # Each keeps its own deadline from the last observation.
            if result == 'timeout' and self._available() and self._udp is sock:
                self._expire()
            else:
                self._queries.clear()
            self._opening = None
        if isinstance(result, tuple):
            request, answer = result
            # A transfer reserves the engine and stops the UDP watcher. Detach
            # this operation from the discovery task before reserving it.
            if not self._available():
                self._progress('stopped')
                return
            from vivo_receive import receive_share
            self._progress('connecting')
            # iQOO can close the share service on the ConnBase answer.
            # Finish WSS/HTTPS first. Only a refused TCP connection can
            # trigger an early answer for phones that start WSS on demand.
            if await receive_share(self.engine, self.emit, item.link, item.phone,
                                   request=request, on_refused=answer):
                try:
                    await answer()
                except (OSError, TimeoutError):
                    # A late control close cannot undo an already saved file.
                    self._diagnostic('unavailable')
            return
        self._progress(result)
        if self._queries:
            self._publish(discovered=True)

    async def _valid(self, item, sock):
        links = await asyncio.to_thread(interfaces)
        return (self._available() and self._udp is sock and _link(links) == item.link
                and _source(item.phone, item.link, links))

    async def _open(self, item, sock, allow_offer, streams):
        if not await self._valid(item, sock) or time.monotonic() >= item.expires:
            return 'expired'
        loop = asyncio.get_running_loop()
        with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as server:
            bind_interface(server, item.link.interface)
            # Permit a fresh selection during TIME_WAIT without sharing a listener.
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind((item.link.address, _CONTROL))
            server.listen(1)
            server.setblocking(False)
            # Bind and listen before answering. No reply if PC Suite owns TCP.
            pc_id, name = '02' + secrets.token_hex(5), self.engine.name
            reply = _response(name, pc_id)
            if sock.sendto(reply, (item.phone, VIVO_DISCOVERY_PORT)) != len(reply):
                return 'unavailable'
            self._progress('waiting')
            async with asyncio.timeout(_OPEN_SECONDS):
                while True:
                    peer, origin = await loop.sock_accept(server)
                    with ExitStack() as pending:
                        pending.callback(peer.close)
                        if origin[0] != item.phone:
                            await asyncio.sleep(0)
                            continue
                        if peer.getsockname()[0] != item.link.address or not await self._valid(item, sock):
                            return 'expired'
                        reader, writer = await asyncio.open_connection(sock=peer, limit=16384)
                        pending.pop_all()  # Ownership passed to the stream transport.

                        async def close_stream():
                            writer.close()
                            with suppress(OSError, TimeoutError):
                                async with asyncio.timeout(1):
                                    await writer.wait_closed()

                        streams.push_async_callback(close_stream)
                        if not allow_offer:
                            opening = await read_connection_frame(reader, expected_id=item.sender)
                            if not await self._valid(item, sock):
                                return 'expired'
                            if opening.service != 'share' or opening.event != 'request':
                                return 'invalid'
                            return 'request_port' if opening.has_port_hint else 'request_no_port'
                        request = await read_share_request(reader, expected_id=item.sender)
                        if not await self._valid(item, sock):
                            return 'expired'
                        self._diagnostic('request_no_port' if request.port is None else 'request_port')
                        if request.port is not None and request.port != DEFAULT_SHARE_PORT:
                            self._diagnostic('alternate_port')
                        frame = pc_connection_reply(pc_id, name)

                        async def answer():
                            nonlocal frame
                            if frame is not None:
                                writer.write(frame)
                                frame = None
                                async with asyncio.timeout(1):
                                    await writer.drain()

                        return request, answer
