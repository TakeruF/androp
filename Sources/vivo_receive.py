# SPDX-License-Identifier: GPL-3.0-only
"""Receive one user-selected VivoShare PC offer, with no persistent pairing.

The ConnBase selection identifies which local phone to contact. The phone
generates its own TLS certificate. Pin that leaf for the approved download,
never treat it (or any name or sender ID in the offer) as a trusted device.
"""
import asyncio
import errno
from contextlib import asynccontextmanager
import hashlib
import re
import socket
import ssl
import uuid

from aiohttp import (ClientSession, ClientTimeout, DummyCookieJar, Fingerprint,
                     TCPConnector, TraceConfig, WSServerHandshakeError)

from engine import (connection_error_fields, connect_receive_channel,
                    t, transfer_error_detail, wire)
from motion_photos import materialize_received
from network_routes import bind_interface, interfaces
from vivo_connbase import DEFAULT_SHARE_PORT, ShareRequest
from vivo_native import _link, _source
from vivo_pc import SEND_IDLE_TIMEOUT, PC_OFFER_BYTES, ApprovalTimeout, pc_control_message, receive_pc_offer, require_pc_open

_FINISHED = ('complete', 'declined', 'cancelled', 'failed')
_RECEIPT_FRAME_LIMIT = 4


class VivoTrace:
    # Only fixed tokens reach routine diagnostics. Keep packet fields, HTTP
    # values and exceptions in the existing opt-in detailed trace.
    _steps = frozenset(('selection', 'local_route', 'websocket', 'version', 'file_offer',
                        'approval', 'http_download', 'archive', 'receipt', 'save',
                        'vivo_connect', 'vivo_auth', 'prepare', 'vivo_upload'))
    _outcomes = frozenset(('start', 'ok', 'missing', 'expired', 'busy', 'declined',
                           'peer_error', 'peer_mismatch', 'timeout', 'cancelled', 'failed',
                           'invalid', 'other', 'closed', 'phone_busy', 'phone_cloud_busy',
                           'phone_auth_failed'))

    def __init__(self, engine, session, emit):
        self.trace = engine.trace
        self.emit = emit
        self.transfer = session['id']
        self.direction = session['direction']
        self.step = 'local_route'

    def __call__(self, step, outcome, **fields):
        self.step = step
        if step in self._steps and outcome in self._outcomes:
            self.emit('diagnostic', transfer_id=self.transfer, direction=self.direction,
                      phase='vivo_' + step.removeprefix('vivo_'), detail='vivo_' + outcome)
        self.trace.detail('vivo', transfer=self.transfer, direction=self.direction,
                          step=step, outcome=outcome, status=fields.get('http_status'))
        if fields.get('error'):
            self.trace.failure(fields['error'])

    def control(self, code, **fields):
        self.trace.detail('vivo', step=code, **fields)

    def declaration(self, step, mime):
        self.trace.detail('vivo', step=step, mime=mime)


def _connector(link, phone, port):
    def create(info):
        family, kind, protocol, _, endpoint = info
        if family != socket.AF_INET or endpoint != (phone, port):
            raise ValueError('Unexpected VivoShare endpoint')
        sock = socket.socket(family, kind, protocol)
        try:
            bind_interface(sock, link.interface)
            return sock
        except BaseException:
            sock.close()
            raise
    # X300 Pro starts a one-second finish timer when the last download
    # disconnects. HTTP EOF precedes CRC checks, fsync and the WSS status.
    # Retain the idle GET through the validation and status deadlines. The
    # session belongs to one selection and closes both sockets on every exit.
    return TCPConnector(family=socket.AF_INET, local_addr=(link.address, 0),
                        keepalive_timeout=SEND_IDLE_TIMEOUT + 15, socket_factory=create)


def _client(link, phone, port, *, check_route=None):
    # aiohttp's WebSocket handshake follows HTTP redirects by default. Stop
    # before any redirected request, even if it stays on the original host.
    async def reject_redirect(*_):
        raise ValueError('Redirected VivoShare handshake')

    policy = TraceConfig()
    policy.on_request_redirect.append(reject_redirect)
    if check_route is not None:
        async def validate(*_):
            await check_route()
        policy.on_request_start.append(validate)
    timeout = ClientTimeout(total=None, sock_connect=8, sock_read=35)
    return ClientSession(connector=_connector(link, phone, port), timeout=timeout,
                         cookie_jar=DummyCookieJar(), trust_env=False,
                         auto_decompress=False, headers={'Accept-Encoding': 'identity'},
                         trace_configs=[policy])


async def _receipt(ws, trace, *, task_id=None, on_interrupt=None):
    # PD2224 h6.b replies "ack:2:status" then disconnects. A closing
    # connection cannot undo a completed, validated save on this Mac.
    try:
        async with asyncio.timeout(2):
            # Buffered frames may not yield to the deadline. Skip only a
            # well-formed interrupt for a different PC task, without replying.
            for _ in range(_RECEIPT_FRAME_LIMIT):
                frame = await ws.receive()
                try:
                    payload = pc_control_message(frame, trace.control)[3]
                except (ValueError, RecursionError):
                    trace('receipt', 'invalid')
                    return
                # The shared parser normalizes decimal indices such as "02".
                raw = frame.data if isinstance(frame.data, str) else frame.data.decode('utf-8')
                head, sep, body = raw.partition('?')
                if head == 'ack:2:status' and not payload and (not sep or body):
                    trace('receipt', 'ok')
                    return
                sender_task = payload.get('taskId')
                if (head != 'action:2:status' or on_interrupt is None or task_id is None
                        or type(payload.get('type')) is not int or payload['type'] != 3
                        or not isinstance(sender_task, str)
                        or not re.fullmatch(r'[A-Za-z0-9_.-]{1,256}', sender_task)):
                    break
                if sender_task != task_id:
                    continue
                # Commit cancellation before the ACK write, keeping the verified files.
                on_interrupt()
                await ws.send_str(wire('ack', 2, 'status'))
                return
            trace('receipt', 'other')
    except TimeoutError:
        trace('receipt', 'timeout')
    except ConnectionError:
        trace('receipt', 'closed')
    except Exception as error:
        trace('receipt', 'failed', error=error)


async def receive_share(engine, emit, link, phone, *, request: ShareRequest, on_refused=None):
    """Called only after Allow Once and a matching phone-initiated TCP request."""
    if engine.busy or not engine._vivo_allowed():
        return
    session = dict(id=uuid.uuid4().hex, direction='receive', protocol='vivo_pc', brand='vivo',
                   peer=t('vivo Share (unverified)', 'vivo 互传（身份未验证）'),
                   task=asyncio.current_task(), central='')
    engine.session = session
    trace = VivoTrace(engine, session, emit)
    destination = engine.destination
    saved = []
    download_task_id = None
    phase = 'connect'
    declined = False

    def diagnostic(code, **fields):
        emit('diagnostic', detail=code, transfer_id=session['id'], direction='receive', phase=phase, **fields)

    async def check_route():
        links = await asyncio.to_thread(interfaces)
        if (engine.session is not session or not engine.scan_enabled or engine.trusted_only
                or not engine._vivo_allowed() or session.get('cancel_requested')
                or engine.destination != destination):
            raise asyncio.CancelledError
        if _link(links) != link or not _source(phone, link, links):
            trace('local_route', 'missing')
            raise ConnectionError('VivoShare route changed')

    async def preview(task, offer):
        from photo_preview import receive_thumbnail
        await check_route()
        return await receive_thumbnail(client, phone, port, pin, task, offer)

    async def approve(files, *, thumbnail=None):
        nonlocal declined
        # No identifier can match a saved trust record. Supply only the
        # validated manifest to the normal decision UI, never senderId.
        session['count'] = len(files)
        session['total'] = sum(size for _, size in files)
        trace('approval', 'start')
        # receive_pc_offer owns the approval deadline. The ordinary engine
        # timer would expire first and turn a missing decision into a decline.
        accepted = await engine.approve_receive(session, {
            'fileName': files[0][0], 'totalSize': session['total']}, timeout=None, validated_files=tuple(files), thumbnail=thumbnail)
        if not accepted and session.get('state') != 'request':
            raise asyncio.CancelledError
        if accepted:
            require_pc_open(ws)
        # Phone cancellation can interrupt this await while the Mac still
        # shows the request. Only a completed local decision can decline it.
        declined = not accepted
        trace('approval', 'ok' if accepted else 'declined')
        return accepted

    def report_failure(error):
        diagnostic('receive_failed', error_type=type(error).__name__, **connection_error_fields(error))

    def stop(error=None):
        nonlocal phase
        # Withdraw a pending request before the final write. Keep the session
        # busy through teardown and report its outcome only once.
        if session.get('state') in _FINISHED:
            return
        if error is None:
            if not declined:
                trace(trace.step, 'cancelled')
            engine.update(session, 'declined' if declined else 'cancelled', files=saved)
            return
        if isinstance(error, ApprovalTimeout):
            trace('approval', 'timeout')
            phase = 'request'
            diagnostic('receive_failed', error_type=type(error).__name__)
            engine.update(session, 'failed', detail=t(
                'The file request expired. Send the files again from the phone and accept on this Mac.',
                '接收请求已过期。请在手机上重新发送，并在这台 Mac 上确认接收。'), files=saved)
            return
        if isinstance(error, WSServerHandshakeError):
            trace('websocket', 'peer_error', http_status=error.status)
        elif trace.step == 'archive':
            trace('archive', 'failed', error=error)
        else:
            trace(trace.step, 'failed', error=error)
        report_failure(error)
        engine.update(session, 'failed', detail=transfer_error_detail(error), files=saved)

    async def connect():
        await check_route()
        engine.trace.detail('WSS', peer=phone, port=port, local=link.address)
        trace('websocket', 'start')
        # VivoShare uses a fresh self-signed server certificate. This first
        # encrypted channel is restricted to the user's selected peer.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        try:
            return await client.ws_connect(origin + '/websocket', ssl=context,
                                           protocols=('v1.vs.vivo.com.cn',), max_msg_size=PC_OFFER_BYTES)
        except OSError as error:
            if on_refused and error.errno == errno.ECONNREFUSED:
                await check_route()
                await on_refused()
            raise

    @asynccontextmanager
    async def download(params):
        nonlocal phase, download_task_id
        require_pc_open(ws)
        download_task_id = params['taskId']
        phase = 'download'
        trace('http_download', 'start')
        diagnostic('receive_download_start')
        engine.update(session, 'transferring', count=session['count'], total=session['total'], completed=0)
        async with client.get(origin + '/download', params=params, ssl=pin, allow_redirects=False) as response:
            trace('http_download', 'ok' if response.status == 200 else 'peer_error', http_status=response.status)
            if response.status == 200:
                trace('archive', 'start')
            yield response

    try:
        engine.read_state()
        engine.update(session, 'verifying')
        # One port for both WSS and HTTPS. Never guess, scan, or retry on
        # another port if the phone did not announce its alternate listener.
        port = request.port if request.port is not None else DEFAULT_SHARE_PORT
        origin = f'https://{phone}:{port}'
        async with _client(link, phone, port) as client:
            async with await connect_receive_channel(connect, diagnostic) as ws:
                if (ws.get_extra_info('peername') != (phone, port)
                        or ws.get_extra_info('sockname')[0] != link.address):
                    trace('websocket', 'peer_mismatch')
                    raise ConnectionError('Unexpected VivoShare peer')
                leaf = ws.get_extra_info('ssl_object').getpeercert(binary_form=True)
                if not leaf:
                    raise ssl.SSLError('Missing VivoShare certificate')
                pin = Fingerprint(hashlib.sha256(leaf).digest())
                trace('websocket', 'ok')
                diagnostic('receive_connected')
                phase = 'negotiate'
                diagnostic('receive_negotiating')
                ws = engine.trace.channel(ws, session['id'])
                ok = await receive_pc_offer(ws, download, destination, approve,
                                            lambda n, size: engine.progress(session, n, size), saved,
                                            trace=trace, on_withdraw=stop, on_local_stop=stop,
                                            check_route=check_route, preview=preview)
                if not ok:
                    stop()
                    return declined
                await _receipt(ws, trace, task_id=download_task_id, on_interrupt=stop)
                if session.get('state') == 'cancelled':
                    return
                phase = 'save'
                trace('save', 'start')
                diagnostic('receive_save_start')
                saved = await materialize_received(saved, diagnostic)
                trace('save', 'ok')
                engine.complete_received_files(session, saved, session['count'], session['total'])
                await engine.reset(session)
                return True
    except ApprovalTimeout as error:
        stop(error)
    except asyncio.CancelledError:
        if session.get('state') not in _FINISHED:
            trace(trace.step, 'cancelled')
            engine.update(session, 'cancelled', files=saved)
        return False
    except Exception as error:
        # A failed refusal write is still diagnostic evidence. It cannot
        # change the decision already shown on this Mac.
        if session.get('state') == 'declined':
            report_failure(error)
        else:
            stop(error)
    finally:
        if engine.session is session:
            await engine.reset(session)
    return phase == 'download' or declined
