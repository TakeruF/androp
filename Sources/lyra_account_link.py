# SPDX-License-Identifier: GPL-3.0-only
"""One lasting connection to each phone or tablet signed in to our account.

Android lists this Mac as its own device only while a proven connection keeps
the Mac registered, and opens a share over that same connection. The link thus
stays up while receiving is on, whether or not a send panel is open, and both
directions use it.

Interoperability references: Mi Clip handshake.rs and file_channel.rs (key
reuse on the registered connection), HyperClix session/actor (complete proof
for each channel, quick port request, heartbeat). A link or a channel is never
permission to save a file: that stays with Engine.approve_receive.
"""
import asyncio
from contextlib import suppress
from dataclasses import replace
import secrets
import socket
import time

from lyra_account_codec import _check, fields, pb
from lyra_account_sender import AccountSender, LinkLost
from lyra_account_session import (_ANDROID, _APP, _DIALED, _NETWORK, _OWN, _PAIR, _SHARE,
                                  _Session, _Wire, _feature, _network_device, _port_key, _sdk_message)
import lyra_discovery
from lyra_control import Control, ProtocolError
from lyra_listen import link_label, linked, receive
from network_routes import lan_socket

HEARTBEAT = 10
IDLE = 45  # Mi Clip handshake.rs PHONE_TIMEOUT_AFTER.
STALE = 15  # Unanswered for this long while the phone still advertises itself.
SETUP = 20
SHARE_ANSWER = 6
BACKGROUND_QUERY = 30
MAX_LINKS, MAX_UNPROVEN, MAX_CHANNELS = 8, 2, 8
MAX_MALFORMED = 32
OTHER_ACCOUNT = 600
FAILURES = (OSError, ValueError, KeyError, TypeError, IndexError, RuntimeError)
SHARES = (_DIALED, _OWN)


class _Routed(_Wire):
    """Frames of one logical connection, delivered by the link's only reader."""

    def __init__(self, link, stage):
        super().__init__(link.control, stage)
        self.link = link
        self.frames = asyncio.Queue(32)

    def claim(self, session):
        self.link.routes[session.full] = session

    def offer(self, packet):
        with suppress(asyncio.QueueFull):  # The sender of an ignored flood times out.
            self.frames.put_nowait(packet)

    async def packet(self):
        packet = await self.frames.get()
        if packet is None:
            raise ProtocolError('link_closed')
        return packet

    async def _write(self, kind, body):
        await super()._write(kind, body)
        self.link.written.set()

    async def _read(self, kind):
        packet = await self.packet()
        _check(packet[0] >> 3 == kind)
        body = packet[4:]
        return kind, fields(fields(fields(body)[2])[2]) if kind == 1 else body


class _Parked:
    """Socket addresses for the media lane. The link itself does the reading."""

    def __init__(self, control):
        self.sock = control.sock

    async def read(self, timeout=None):
        async with asyncio.timeout(timeout):
            await asyncio.Event().wait()


def _logical(packet):
    """Routing fields. Nothing in them is authenticated yet."""
    msg = fields(fields(fields(packet[4:])[2])[1])
    remote, local, full = msg[1], msg.get(2, 0), msg[3]
    _check(all(type(n) is int for n in (remote, local, full))
           and 0 < remote < 256 and 0 <= local < 256 and 0 < full < 2**32)
    return remote, local, full, msg.get(4, 0) == 1, msg[5]


class Channel(_Session):
    """A logical connection opened by the phone, for its registry or a share."""

    def __init__(self, link, remote, full, name):
        super().__init__(link.control, True, link.mark)
        self.wire = _Routed(link, link.mark)
        self.control = _Parked(link.control)
        self.link = link
        self.local = next(n for n in range(128, 256)
                          if all(r.local != n for r in link.routes.values()))
        self.remote, self.full, self.name = remote, full, name
        self.shared = False
        self.task = self.quick = self.response = None
        self.port = asyncio.get_running_loop().create_future()

    def valid(self, engine):
        """Proof for this one share. Checked again at every step up to saving."""
        session = self.session
        return (self.task is asyncio.current_task() and self.link.current()
                and engine is self.link.engine and session is not None and session.complete
                and session.peer == self.link.peer and self.link.peer._valid())

    def release(self):
        if self.shared:
            self.session = None
        super().release()

    def _body(self, packet):
        protected, data = _logical(packet)[3:]
        if protected:
            _check(self.session is not None)
            data = self.session.try_decrypt(data)
        inner = fields(data)
        kind = inner[1]
        # Only the proof itself, and a close, are ever accepted in the clear.
        _check(type(kind) is int and (protected or kind in (4, 5, 6)))
        return kind, fields(inner.get(kind + 1, b''))

    async def take(self, expected):
        while True:
            packet = await self.wire.packet()
            _check(packet[0] >> 3 == 2)
            kind, body = self._body(packet)
            if kind == 4:
                raise ProtocolError('remote_closed')
            if kind == expected:
                return body
            _check(kind in (3, 5))  # A late receipt or a repeated opening.

    async def prove(self, sync):
        """Prove both ends for this connection, then return the phone's request."""
        self.wire._mark('link_proof')
        link, account = self.link, self.link.account
        hint = _feature(account, secrets.token_bytes(8))
        # Mi Clip: the phone refers to the key of the connection we opened and
        # signs a fresh challenge inside it. Anything else gets a full exchange.
        if sync.get(3) and link.client and link.peer and type(sync.get(6)) is bytes:
            group = link.main.session.try_decrypt(sync[6])
            if group is not None:
                group = fields(group)
                credential = fields(group[3])
                _check(group[1] == 1 and credential[1] == 2)
                link.peer.verify_share_proof(credential[3])
                self.session, self.shared = link.main.session, True
                own = pb((1, 1), (3, pb((1, 2), (3, account.share_proof()))))
                await self.write(5, pb((1, 15000), (2, _SHARE), (3, 1), (4, self.name), (5, hint),
                                       (6, self.session.encrypt(own))))
                return await self.take(1)
        await self.write(5, pb((1, 10000), (2, _PAIR), (4, self.name), (5, hint)))
        embedded = fields(sync.get(8, b''))
        # A service request can be embedded here too, but in the clear, with
        # its media key. Never use that one.
        exchange = fields(embedded[7]) if embedded.get(1) == 6 else await self.take(6)
        family = fields(exchange[2]).get(1)
        if family == 5:
            raise ProtocolError('guest_proof')
        cached = family == 4
        _check(family == 2 or cached and link.peer is not None)
        factory = account.server
        session = self.session = factory(self.kind, self.short, peer=link.peer, cached=cached,
                                         expected_full=link.peer and link.peer.full_id)
        while True:
            reply = session.handle(exchange[2])
            if reply is not None:
                await self.write(6, pb((1, exchange.get(1, 1)), (2, reply)))
            if session.complete:
                break
            exchange = await self.take(6)
        link.proven(session.peer)
        private = session.take_private_data()
        if private is None:
            return await self.take(1)
        inner = fields(private)
        _check(inner[1] == 1)
        return fields(inner[2])

    async def run(self, sync):
        try:
            async with asyncio.timeout(SETUP):
                await self.link.synced.wait()
                self.short, self.kind = self.link.main.short, self.link.main.kind
                request = await self.prove(sync)
                self.wire._mark('link_service')
                _check(request[2] == self.name)
                if self.name != _NETWORK:
                    # MiShare names itself. Its own checks on us apply only to
                    # the requesting side, so our acceptance carries no name.
                    user = fields(request[3])
                    _check(request[4] == _SHARE and user[2] == _ANDROID)
                    if 10 in user:
                        self.quick = fields(user[10])
                    if self.link.engine.busy:
                        await self.write(2, pb((1, 1), (3, 1)))
                        return
                self.response = pb((3, 1))
                await self.write(2, self.response)
            if self.name == _NETWORK:
                await self.link.registry(self)
            else:
                await self.share()
        except FAILURES as error:
            if self.name != _NETWORK:
                self.link.report('xiaomi_share_failed', error)
        finally:
            self.link.routes.pop(self.full, None)
            if not self.port.cancel():
                self.port.exception()  # Already reported, or never needed.
            self.release()

    async def share(self):
        engine, links = self.link.engine, self.link.links
        attending = asyncio.create_task(self.attend())
        try:
            links.emit('diagnostic', detail='xiaomi_share_requested')

            async def opened(stage):
                return self, self

            def enabled():
                return linked(engine) is self.link.binding

            await receive(engine, links.emit, links.t, opened, enabled)
        finally:
            attending.cancel()
            await asyncio.gather(attending, return_exceptions=True)

    async def attend(self):
        """Answer what the phone repeats while the media lane does the work."""
        while True:
            packet = await self.wire.packet()
            with suppress(*FAILURES):
                if packet[0] >> 3 == 2:
                    kind, _ = self._body(packet)
                    if kind == 1:
                        await self.write(2, self.response)
                    elif kind == 4 and not self.port.done():
                        self.port.set_exception(ProtocolError('remote_closed'))
                elif packet[0] >> 3 == 5:
                    await self._port_message(packet[5], packet[6:])

    async def _port_message(self, mode, data):
        clear = mode == 0
        kind, info = _sdk_message(data if clear else self.session.try_decrypt(data))
        if kind != 2:
            return
        key, request = _port_key(info, self.full)
        # The phone may repeat this request in the clear, never introduce a key
        # that way: it must match the one in its encrypted service request.
        if self.quick is not None:
            _check(self.quick[4] == key and self.quick[1] == request)
        else:
            _check(not clear)
        if not self.port.done():
            self.port.set_result((key, request, clear))
        elif self.port.result()[:2] == (key, request) and self.reply:
            await self._send_port(clear)

    async def port_request(self):
        self.reply = None
        if self.quick is not None and not self.port.done():
            # HyperClix: the phone gives up unless its quick request is
            # answered straight after the acceptance.
            key, request = _port_key({**self.quick, 3: self.full}, self.full)
            self.port.set_result((key, request, False))
        async with asyncio.timeout(SETUP):
            key, request, self.clear = await asyncio.shield(self.port)
        return key, request

    reply = None

    async def _send_port(self, clear):
        header = bytes([16, 0, 3, 16]) + (16 + len(self.reply)).to_bytes(2, 'big') + bytes(10)
        data = header + self.reply
        await self.wire._write(5, bytes([self.remote, int(not clear)])
                               + (data if clear else self.session.encrypt(data)))

    async def write_sdk(self, op, payload):
        _check(op == 3)
        self.reply = payload
        await self._send_port(self.clear)


class LinkSender(AccountSender):
    """A share from this Mac over the connection that the phone already trusts."""

    def __init__(self, link, stage):
        super().__init__(_Parked(link.control), False, stage)
        self.link, main = link, link.main
        self.wire = _Routed(link, stage)
        self.session, self.remote = main.session, main.remote
        self.kind, self.short = main.kind, main.short

    @property
    def answered(self):
        return self.full is not None and self.remote is not None

    def release(self):
        self.session = None  # It belongs to the link.
        if self.link.routes.get(self.full) is self:
            del self.link.routes[self.full]
        self.link.finish()


class PhoneLink:
    """A physical connection. Either end may have opened it."""

    def __init__(self, links, control, candidate=None):
        self.links, self.engine = links, links.engine
        self.binding = self.engine.xiaomi_binding
        self.generation = self.binding.generation
        self.account = self.binding.account()
        self.label = link_label(self.engine)
        self.control = control
        self.candidate = candidate
        self.client = candidate is not None
        self.written, self.synced, self.authenticated = (asyncio.Event() for _ in range(3))
        self.routes = {}
        self.main = _Session(control, not self.client, self.mark)
        self.main.wire = _Routed(self, self.mark)
        self.main.short = candidate._instance.decode().upper() if self.client else None
        self.peer = self.task = None
        self.online = self.closed = False
        self.phase = 'link_open'
        self.open_phase = self.phase
        self.started = time.monotonic()
        self.malformed = 0

    def mark(self, stage):
        if stage.startswith('link_open_'):
            self.open_phase = stage
            return
        if stage in ('lyra_negotiate', 'lyra_key_agree'):
            stage = 'link_proof'
        if stage in ('link_proof', 'link_service'):
            self.phase = stage

    def report(self, code, error):
        reason = str(error) if isinstance(error, ProtocolError) else ''
        phase = self.open_phase if self.phase == 'link_open' else self.phase
        if code == 'xiaomi_link_closed' and self.main.diagnostic_phase:
            phase = self.main.diagnostic_phase
        self.describe()
        self.links.emit('diagnostic', detail=code, phase=phase, error_type=type(error).__name__,
                        reason=reason if reason.isidentifier() and len(reason) <= 40 else '')

    def describe(self):
        """Name each difference in the first reply once, whether or not it mattered."""
        stages, self.main.mismatches = self.main.mismatches, []
        for stage in stages:
            self.links.emit('diagnostic', detail='xiaomi_link_mismatch', phase=stage)

    def current(self):
        return (self.binding is linked(self.engine) and self.generation == self.binding.generation)

    def silent(self):
        return time.monotonic() - self.control.heard > STALE

    def proven(self, peer):
        _check(peer.device_type == self.main.kind and peer.short_id == self.main.short
               and peer.full_id != self.account.full_id and self.peer in (None, peer))
        self.peer = peer
        self.authenticated.set()

    def registered(self, name=b''):
        self.name = lyra_discovery.display_name(name) or self.name
        if not self.online:
            self.online = True
            self.links.emit('diagnostic', detail='xiaomi_link_ready')
            self.links.changed(self)

    async def run(self):
        parts = [asyncio.create_task(part) for part in (self._read(), self._resend(), self._live())]
        try:
            await asyncio.wait(parts, return_when=asyncio.FIRST_COMPLETED)
            for part in parts:
                if part.done():
                    part.result()
        finally:
            self.closed = True
            was_online, self.online = self.online, False
            for part in parts:
                part.cancel()
            await asyncio.gather(*parts, return_exceptions=True)
            if was_online:
                self.links.changed(self)
            for route in (self.main, *self.routes.values()):
                with suppress(asyncio.QueueFull):
                    route.wire.frames.put_nowait(None)
            with suppress(*FAILURES):
                await self.main.wire._physical(6, pb((1, time.time_ns() // 1_000_000)))
            # A share that already has its own lane can still finish.
            tasks = [r.task for r in self.routes.values() if isinstance(r, Channel)]
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            finally:
                self.finished = True
                self.finish()

    def finish(self):
        """Drop the account session once nothing uses it."""
        if self.finished and not any(isinstance(r, LinkSender) for r in self.routes.values()):
            self.main.release()

    async def stop(self):
        tasks = [r.task for r in self.routes.values() if isinstance(r, Channel)]
        for task in (self.task, *tasks):
            task.cancel()
        await asyncio.gather(self.task, *tasks, return_exceptions=True)

    async def _live(self):
        main = self.main
        async with asyncio.timeout(SETUP):
            if self.client:
                kinds = {n for n, kind in lyra_discovery.DEVICE_KINDS.items() if kind == self.candidate.kind}
                await main.sync(self.account, self.label, _ANDROID, mark_open=self.mark,
                                expected=(kinds, main.short))
                self.describe()
                self.synced.set()
                self.proven(await main.pair(self.account, None))
                self.phase = 'link_registry'
                await main.networking(self.account, self.label, self.peer)
            else:
                await main.sync(self.account, self.label, _APP, mark_open=self.mark)
                self.mark('link_open_candidate_type')
                _check(main.kind in lyra_discovery.DEVICE_KINDS)
                self.open_phase = self.phase
                self.describe()
                self.synced.set()
                await self.authenticated.wait()
        if self.client:
            self.registered(main.device_name)
            updates = asyncio.create_task(self.registry(main))
        else:
            self.links.supersede(self)
            updates = None
        try:
            while True:
                await asyncio.sleep(HEARTBEAT)
                if not self.current() or self.client and not main.session.complete:
                    raise ProtocolError('account_unavailable')
                if time.monotonic() - self.control.heard > IDLE:
                    raise ProtocolError('link_idle')
                uptime = int((time.monotonic() - self.started) * 1000)
                await main.wire._physical(4, pb((1, uptime), (2, 1)))
        finally:
            if updates:
                updates.cancel()
                await asyncio.gather(updates, return_exceptions=True)

    finished = False
    name = ''

    async def _resend(self):
        while True:
            await self.written.wait()
            self.written.clear()
            while self.control.unacked:
                await self.control.flush()
                await asyncio.sleep(.35)

    async def _read(self):
        while True:
            packet = await self.control.read(None)
            try:
                closed = self._route(packet)
            except (ValueError, KeyError, TypeError, IndexError):
                self.malformed += 1
                if self.malformed > MAX_MALFORMED:
                    raise ProtocolError('link_malformed')
                continue
            if closed:
                await self.main.wire._physical(7, pb((1, time.time_ns() // 1_000_000)))
                raise ProtocolError('remote_closed')

    def _route(self, packet):
        """Deliver one frame. True only for a request to close the whole link."""
        kind = packet[0] >> 3
        _check(packet[0] & 7 == 1 and packet[1] == 4)
        if kind == 1:
            op = fields(fields(fields(packet[4:])[2])[2])[2]
            if op in (1, 2):
                self.main.wire.offer(packet)
            return op == 6
        if kind == 2:
            remote, local, full, protected, body = _logical(packet)
            target = self.routes.get(full)
            if target:
                _check(local in (0, target.local))
                target.wire.offer(packet)
            elif not local and not protected:
                self._opening(remote, full, body)
        elif kind in (4, 5):
            for target in self.routes.values():
                if target.local == packet[4]:
                    target.wire.offer(packet)
                    break
        return False

    def _opening(self, remote, full, body):
        inner = fields(body)
        if inner[1] != 5:
            return
        sync = fields(inner[6])
        name = sync.get(4)
        channels = [r for r in self.routes.values() if isinstance(r, Channel)]
        # Other Xiaomi services are not offered here, and get no answer.
        if name not in (_NETWORK, *SHARES) or len(channels) >= MAX_CHANNELS:
            return
        channel = Channel(self, remote, full, name)
        self.routes[full] = channel
        channel.task = self.engine.launch(channel.run(sync))

    async def registry(self, session):
        """Exchange device records, now and whenever the phone asks again."""
        def record(op):
            device = _network_device(self.account, self.label)
            body = pb((1, 1), (2, device)) if op == 1 else pb((2, 1), (3, device))
            return b'\0' + pb((1, op), (op + 4, body))

        while True:
            packet = await session.wire.packet()
            try:
                if packet[0] >> 3 == 4:
                    data = session.session.try_decrypt(packet[5:])
                    if data is None or data[:1] != b'\0':
                        continue
                    message = fields(data[1:])
                    if message[1] == 1:
                        device = fields(fields(message[5])[2], repeated=(14,))
                        await session.write_data(4, record(2))
                        name = device.get(1)
                        self.registered(name if type(name) is bytes else b'')
                elif packet[0] >> 3 == 2 and isinstance(session, Channel):
                    kind, _ = session._body(packet)
                    if kind == 3:
                        await session.write_data(4, record(1))
                    elif kind == 4:
                        return
            except (ValueError, KeyError, TypeError, IndexError):
                continue

    def sender(self, stage):
        return LinkSender(self, stage)

    async def open_share(self, sender):
        used = {r.local for r in self.routes.values()}
        # Silence here says that the phone lost the link, not that it declined.
        try:
            async with asyncio.timeout(SHARE_ANSWER):
                await sender.open_share(self.account, self.peer,
                                        next(n for n in range(2, 128) if n not in used))
        except (TimeoutError, ProtocolError):
            if sender.answered:
                raise
            raise LinkLost from None

    def drop(self):
        self.closed = True
        self.task.cancel()


class PhoneLinks:
    """Keep a link to every same-account phone that is advertising itself."""

    def __init__(self, engine, emit, t):
        self.engine, self.emit, self.t = engine, emit, t
        self.links = []
        self.retry = {}

    def _find(self, candidate, *, client=False):
        short = candidate._instance.decode('ascii', 'replace').upper()
        return next((x for x in self.links if x.online and not x.closed and x.current()
                     and x.main.short == short and (x.client or not client)), None)

    def shown(self, candidate):
        """The candidate as this proven phone, or None. Never on its word alone."""
        link = self._find(candidate)
        if link is None:
            return None
        return replace(candidate, name=candidate.name or link.name)

    async def ready(self, candidate):
        """Our own connection for a send, after any that is just being set up."""
        short = candidate._instance.decode('ascii', 'replace').upper()
        with suppress(TimeoutError):
            async with asyncio.timeout(SETUP / 2):
                while any(x.client and x.main.short == short and not (x.online or x.closed)
                          for x in self.links):
                    await asyncio.sleep(.1)
        link = self._find(candidate, client=True)
        return link if link and not link.silent() and link.main.session.complete else None

    def observe(self, candidate):
        """A phone is advertising. Connect unless one of our links already is."""
        engine = self.engine
        # A second connection during a transfer could cost the phone the first.
        if not linked(engine) or engine.busy or not candidate.local_address:
            return
        short = candidate._instance.decode('ascii', 'replace').upper()
        for link in self.links:
            if link.main.short == short and not link.closed:
                if not (link.online and link.silent()):
                    return
                link.drop()
        after, _ = self.retry.get(short, (0, 0))
        if time.monotonic() < after or len(self.links) >= MAX_LINKS:
            return
        try:
            sock = lan_socket(candidate.local_address, socket.SOCK_DGRAM)
            try:
                sock.connect((candidate.host, candidate.port))
                link = PhoneLink(self, Control(sock), candidate)
            except BaseException:
                sock.close()
                raise
        except OSError:
            self._postpone(short, 30)
            return
        self._start(link, sock, short)

    def adopt(self, sock, control):
        """Take over a connection that the phone opened to our listener."""
        unproven = [x for x in self.links if not x.client and x.peer is None]
        if len(self.links) >= MAX_LINKS or len(unproven) >= MAX_UNPROVEN:
            return
        sock = control.sock = sock.dup()  # The listener closes its own.
        sock.setblocking(False)
        self._start(PhoneLink(self, control), sock)

    def _start(self, link, sock, short=None):
        self.links.append(link)
        link.task = self.engine.launch(self._run(link, sock, short))

    async def _run(self, link, sock, short):
        try:
            with sock:
                await link.run()
        except FAILURES as error:
            link.report('xiaomi_link_closed', error)
            if (link.phase == 'link_open' and not isinstance(error, OSError)
                    or str(error) == 'other_account'):
                # It answered but is not ours, such as a neighbour's phone.
                self._postpone(short, OTHER_ACCOUNT)
            elif time.monotonic() - link.started > 2 * IDLE:
                self._postpone(short, 2)
            else:
                self._postpone(short)
        finally:
            self.links.remove(link)

    def _postpone(self, short, delay=None):
        if short:
            if len(self.retry) >= 64:
                self.retry.clear()
            _, last = self.retry.get(short, (0, 0))
            delay = delay or min(max(2 * last, 4), 60)
            self.retry[short] = (time.monotonic() + delay, delay)

    def supersede(self, link):
        """A phone that connects again has abandoned its earlier connection."""
        for other in self.links:
            if other is not link and not other.client and other.peer == link.peer:
                other.task.cancel()

    def changed(self, link):
        self.engine.xiaomi_link_changed(link)

    async def stop(self):
        self.retry.clear()
        await asyncio.gather(*(link.stop() for link in list(self.links)), return_exceptions=True)

    async def watch(self):
        """Find phones while no send panel does. Their own list needs us there."""
        scan = None
        try:
            while True:
                wanted = linked(self.engine) is not None and not self.engine.discovering
                if wanted and (scan is None or scan.done()):
                    scan = asyncio.create_task(lyra_discovery.observe(
                        self.seen, seconds=BACKGROUND_QUERY, every=BACKGROUND_QUERY))
                elif not wanted and scan is not None:
                    scan.cancel()
                    await asyncio.gather(scan, return_exceptions=True)
                    scan = None
                await asyncio.sleep(1)
        finally:
            if scan is not None:
                scan.cancel()
                await asyncio.gather(scan, return_exceptions=True)

    def seen(self, event):
        candidate = getattr(event, 'account_candidate', None) or event
        if isinstance(candidate, lyra_discovery.Candidate):
            self.observe(candidate)
