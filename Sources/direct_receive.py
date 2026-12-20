# SPDX-License-Identifier: GPL-3.0-only
"""Single-use MTA receiver. No phone-supplied host or automatic Wi-Fi change."""
import asyncio
import base64
from dataclasses import dataclass
import ipaddress
import json
import re
import secrets
import socket
import subprocess
import uuid

from aiohttp import DummyCookieJar, TraceConfig
from cryptography.hazmat.primitives.asymmetric import ec

from network_routes import bind_interface, interfaces
from union_handoff import _b64, _exchange, _public, _read, _transform
from union_probe import _unique_object
from vivo_native import _source

_PRIVATE = tuple(map(ipaddress.IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


@dataclass(frozen=True, repr=False)
class Group:
    ssid: str
    password: str
    port: int


def _invalid():
    raise ValueError('Invalid phone handoff')


class Exchange:
    """Consume once. The legacy encrypted fields do not authenticate a phone."""
    def __init__(self):
        self._key = ec.generate_private_key(ec.SECP256R1())
        self.status = json.dumps(dict(state=0, mac='02:' + secrets.token_bytes(5).hex(':'),
                                      key=_b64(_public(self._key))), separators=(',', ':')).encode()

    def consume(self, packet):
        private, self._key = self._key, None
        if private is None or type(packet) is not bytes or not 0 < len(packet) <= 512:
            _invalid()
        try:
            body = json.loads(packet.decode('utf-8'), object_pairs_hook=_unique_object,
                              parse_constant=lambda _: _invalid())
            if (type(body) is not dict or not {'ssid','psk','mac','key','port','id'} <= body.keys()
                    or type(body['port']) is not int or not 1024 <= body['port'] <= 65535
                    or type(body['id']) is not str or not 0 < len(body['id']) <= 128
                    or type(body.get('freq', 0)) is not int or not 0 <= body.get('freq', 0) <= 7125
                    or any(type(body.get(key, 1)) is not int or body.get(key, 1) != 1 for key in ('G','M'))
                    or type(body.get('P', 2)) is not int or body.get('P', 2) != 2):
                _invalid()
            secret = _exchange(private, body['key'])
            name, password, mac = (_transform(secret, _read(body[k])).decode('utf-8')
                                   for k in ('ssid', 'psk', 'mac'))
            if (not re.fullmatch(r'[a-fA-F0-9]{2}(:[a-fA-F0-9]{2}){5}', mac)
                    or not re.fullmatch(r'DIRECT-[a-zA-Z0-9]{2}.*', name)
                    or not name.isprintable() or len(name.encode()) > 32 or name != name.strip()
                    or not re.fullmatch(r'[ -~]{8,63}', password)):
                _invalid()
            return Group(name, password, body['port'])
        except Exception:
            # A parser error must never echo any field back into diagnostics.
            raise ValueError('Invalid phone handoff') from None


def _lease(interface):
    def read(*args):
        result = subprocess.run(['/usr/sbin/ipconfig', *args], capture_output=True, timeout=2)
        return result.stdout.decode('ascii').strip() if result.returncode == 0 else ''
    return (read('getifaddr', interface), read('getoption', interface, 'router'),
            read('getoption', interface, 'server_identifier'))


def _endpoint(interface, previous):
    if type(interface) is not str or not re.fullmatch('en[0-9]{1,3}', interface):
        _invalid()
    local, router, host = _lease(interface)
    if not host or not local or (router and router != host) or local == host:
        return None
    links = interfaces()
    link = next((x for x in links if x.interface == interface and x.address == local), None)
    if (link is None or not any(link.network.subnet_of(n) for n in _PRIVATE)
            or not _source(host, link, links)
            or any(x.address == local or ipaddress.IPv4Address(host) in x.network for x in previous)):
        return None
    return link, host


def _require_route(session, host, port):
    link, owner = session['direct_route']
    if (session.get('cancel_requested') or owner != host or session['direct_port'] != port
            or _endpoint(link.interface, session['previous_links']) != (link, host)):
        raise ConnectionError('Phone connection changed')


def client_options(session, host, port):
    def create(info):
        family, kind, proto, _, address = info
        if family != socket.AF_INET or address != (host, port):
            _invalid()
        sock = socket.socket(family, kind, proto)
        try:
            bind_interface(sock, session['direct_route'][0].interface)
            return sock
        except BaseException:
            sock.close()
            raise

    async def validate(*_):
        await asyncio.to_thread(_require_route, session, host, port)

    async def redirect(*_):
        raise ValueError('Redirect refused')

    trace = TraceConfig()
    trace.on_request_start.append(validate)
    trace.on_request_redirect.append(redirect)
    return create, dict(trace_configs=[trace], auto_decompress=False,
                        headers={'Accept-Encoding': 'identity'}, cookie_jar=DummyCookieJar())


class DirectReceiver:
    def __init__(self, engine, emit):
        self.engine, self.emit = engine, emit
        self._key = self._token = None

    def enabled(self):
        app = self.engine
        return (app._observe_enabled and app.huawei_enabled and app.scan_enabled and not app.trusted_only
                and not app._observer_sleep and not app.discovering and not app._observer_handoffs
                and not (app.trial and app.trial.job and not app.trial.job.done())
                and not (app.lan_check and not app.lan_check.done()))

    def sync(self):
        available = self.enabled() and not self.engine.busy
        if available and self._key is None:
            self._token, self._key = uuid.uuid4().hex, Exchange()
            self.emit('direct_status', token=self._token, status=_b64(self._key.status))
        elif not available and self._key:
            self._token = self._key = None
            self.emit('direct_status')

    def linked(self, obj):
        session = self.engine.session
        if not session or session.get('protocol') != 'direct' or session['id'] != obj.get('id'):
            return
        future = session.get('joined')
        if future is not None and not future.done():
            future.set_result(obj.get('interface') if obj.get('approved') is True else None)

    def restoration(self, obj):
        # Reserve the receiver from the user's switch decision until the host
        # finishes restoration, even if the phone disconnects during the join.
        session = self.engine.session
        if not session or session.get('protocol') != 'direct' or session['id'] != obj.get('id'):
            return
        finished = session.get('restoration')
        if obj['command'] == 'direct_prepare':
            if finished is None and 'joined' in session and not session['joined'].done():
                session['restoration'] = asyncio.get_running_loop().create_future()
        elif finished is not None and not finished.done():
            finished.set_result(None)

    async def offer(self, obj):
        app = self.engine
        if not self._key or self._token != obj.get('token') or not self.enabled() or app.busy:
            return
        key, self._key, self._token = self._key, None, None
        self.emit('direct_status')
        try:
            raw = obj['data']
            if type(raw) is not str or len(raw) > 684:
                _invalid()
            group = key.consume(base64.b64decode(raw, validate=True))
        except Exception:
            self.emit('diagnostic', detail='direct_invalid', phase='discovery')
            self.sync()
            return
        identifier = uuid.uuid4().hex
        joined = asyncio.get_running_loop().create_future()
        session = dict(id=identifier, protocol='direct', direction='receive', task=asyncio.current_task(),
                       central='', joined=joined, direct_port=group.port, count=0,
                       peer='Android · Wi-Fi Direct')
        app.session = session
        app.read_state()
        try:
            session['previous_links'] = await asyncio.to_thread(interfaces)
            if not session['previous_links'] or not self.enabled():
                raise ConnectionError
            # These events go only to the app's private, in-memory pipe. Never
            # forward the handoff or its secrets to history or diagnostic sinks.
            self.emit('direct_proposal', id=identifier, group=group.ssid, secret=group.password)
            del group
            interface = await asyncio.wait_for(joined, 45)
            session.pop('joined', None)
            if interface is None:
                return
            if not self.enabled() or session.get('cancel_requested'):
                raise asyncio.CancelledError
            app.update(session, 'connecting')
            async with asyncio.timeout(10):
                while True:
                    route = await asyncio.to_thread(_endpoint, interface, session['previous_links'])
                    if route:
                        break
                    await asyncio.sleep(.25)
            session.update(direct_route=route, local_address=route[0].address)
            self.emit('diagnostic', transfer_id=identifier, detail='direct_connected', phase='connect')
            await app.receive(session, route[1], session['direct_port'], None, union=True)
        except asyncio.CancelledError:
            if session.get('state') == 'connecting':
                app.update(session, 'cancelled')
            raise
        except (OSError, ValueError, subprocess.SubprocessError):
            self.emit('diagnostic', detail='direct_route_failed', phase='discovery')
            if session.get('state'):
                app.update(session, 'failed')
        finally:
            session.pop('joined', None)
            session['restoring'] = True
            try:
                self.emit('direct_release', id=identifier)
                if (finished := session.get('restoration')) is not None:
                    await asyncio.wait_for(finished, 35)
            except TimeoutError:
                self.emit('diagnostic', detail='direct_interrupted', phase='discovery')
            finally:
                if app.session is session:
                    await app.reset(session)
