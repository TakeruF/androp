# SPDX-License-Identifier: GPL-3.0-only
"""One foreground PC Suite send to a user-selected LAN advertisement."""
import asyncio
import errno
import hashlib
from pathlib import Path
import secrets
import tempfile
import time

from aiohttp import ClientConnectorError, Fingerprint

from engine import TransferError, t, transfer_error_detail
from motion_photos import prepare_send
from network_routes import interfaces, single_private_link, unique_link_source
from vivo_connbase import pc_transfer_request, read_connection_frame
from vivo_pc_upload import send_pc_upload
from vivo_receive import VivoTrace, _client
from vivo_request import CONNECT_TIMEOUT, REPLY_TIMEOUT, _connect, write_request
from vivo_srp import CapabilityError, exchange_paired_session

SUITE_PORT = 10380


class _PairingLeaf(Fingerprint):
    """Bind SRP to a single TLS leaf, then require the SRP proof to attest it."""
    def __init__(self):
        self.pin = None

    def check(self, transport):
        if self.pin is None:
            tls = transport.get_extra_info('ssl_object')
            leaf = tls.getpeercert(binary_form=True) if tls else None
            if not leaf:
                raise ValueError('Missing PC Suite TLS certificate')
            self.pin = Fingerprint(hashlib.sha256(leaf).digest())
        self.pin.check(transport)


async def _authenticate(client, origin, token, on_capability):
    # A device can acknowledge ConnBase just before its HTTPS listener starts.
    # Retry only refused GET /test connections, never a proof or upload.
    leaf = _PairingLeaf()

    async def exchange(path, body):
        for delay in (.15, .35, .7, None):
            try:
                async with client.request('GET' if body is None else 'POST', origin + path,
                                          data=body, ssl=leaf, allow_redirects=False) as response:
                    if response.status != 200 or response.history:
                        if body is None:
                            raise CapabilityError('vivo_cap_invalid')
                        raise ValueError('PC Suite refused authentication')
                    limit = 4096 if body is None else 65536
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(4096):
                        if len(data) + len(chunk) > limit:
                            if body is None:
                                raise CapabilityError('vivo_cap_invalid')
                            raise ValueError('Oversized PC Suite reply')
                        data.extend(chunk)
                    return bytes(data)
            except ClientConnectorError as error:
                if body is not None or error.errno != errno.ECONNREFUSED or delay is None:
                    raise
                await asyncio.sleep(delay)

    grant = await exchange_paired_session(token, exchange, on_capability=on_capability)
    if leaf.pin is None or grant.certificate_sha256 != leaf.pin.fingerprint:
        raise ValueError('PC Suite certificate changed')
    return grant


async def send_selected(app, session, handle, paths, preserve_originals, emit):
    trace = VivoTrace(app, session, emit)
    # Take the handle before start_outgoing retires the picker. No lookup by
    # display name, address from IPC, or automatic reuse of an earlier approval.
    target = app.vivo.select(handle) if app.discovering and app.scan_enabled else None
    if (target is None or app.busy or app.trusted_only
            or app._observer_sleep or not app.huawei_enabled or not app.vivo.take(target)):
        trace('selection', 'busy' if app.busy else 'expired' if target is None else 'failed')
        app.update(session, 'failed', detail=t('Choose the vivo device again.', '请重新选择 vivo 设备。'))
        return
    session.update(protocol='vivo_suite', brand='vivo', kind=target.kind, peer=target.name)
    if not app.start_outgoing(session, handle):
        trace('selection', 'busy')
        app.update(session, 'failed', detail=t('The device is busy.', '设备正忙。'))
        return

    async def check_route():
        links = await asyncio.to_thread(interfaces)
        if (app.outgoing.get(session['id']) is not session or session.get('cancel_requested')
                or app.trusted_only or app._observer_sleep or not app.scan_enabled or not app.huawei_enabled):
            raise asyncio.CancelledError
        if (single_private_link(links) != target.link
                or not unique_link_source(target.phone, target.link, links)):
            trace('local_route', 'missing')
            raise ConnectionError('PC Suite route changed')

    def advance(step):
        trace(trace.step, 'ok')
        trace(step, 'start')

    def capability(category):
        # Supplemental diagnostics must not replace the active auth step.
        emit('diagnostic', transfer_id=session['id'], direction=session['direction'],
             phase='vivo_capability', detail=category)

    writer = None
    failure = 'failed'
    trace('selection', 'start')
    try:
        if not isinstance(paths, list) or not 1 <= len(paths) <= 1000:
            raise TransferError(t('Choose 1–1,000 files.', '请选择 1 至 1000 个文件。'))
        app.update(session, 'connecting', name=Path(paths[0]).name, count=len(paths))
        advance('vivo_connect')
        token = secrets.token_hex(32)
        async with asyncio.timeout(CONNECT_TIMEOUT):
            await check_route()
            reader, writer = await _connect(target)
            await check_route()
            if time.monotonic() >= target.expires:
                failure = 'expired'
                raise TransferError(t('Choose the vivo device again.', '请重新选择 vivo 设备。'))
            await write_request(reader, writer, pc_transfer_request(target.pc_id, token))
        advance('approval')
        app.update(session, 'waiting')
        async with asyncio.timeout(REPLY_TIMEOUT):
            reply = await read_connection_frame(reader, expected_id=target.sender,
                                                expected_port=SUITE_PORT, timeout=None)
            await check_route()
        if reply.service != 'suite':
            raise ValueError('Unexpected phone service')
        if reply.event == 'phone_reject':
            trace('approval', 'declined')
            app.update(session, 'declined')
            return
        if reply.event in ('phone_busy', 'phone_cloud_busy', 'phone_auth_failed'):
            failure = reply.event
        if reply.event in ('phone_busy', 'phone_cloud_busy'):
            raise TransferError(t('Close the other PC connection on your phone and try again.',
                                  '请先断开手机上的其他电脑连接，然后重试。'))
        if reply.event != 'phone_accept':
            raise TransferError(t('The phone did not approve the PC connection.', '手机未批准电脑连接。'))

        advance('vivo_auth')
        app.update(session, 'verifying')
        origin = f'https://{target.phone}:{SUITE_PORT}'
        async with _client(target.link, target.phone, SUITE_PORT, check_route=check_route) as client:
            grant = await _authenticate(client, origin, token, capability)
            await check_route()
            advance('prepare')
            app.update(session, 'preparing')
            with tempfile.TemporaryDirectory(prefix='anDrop-vivo-') as folder:
                files = paths if preserve_originals else await prepare_send(paths, folder)

                def post(path, **kwargs):
                    return client.post(origin + path, **kwargs)

                await send_pc_upload(files, post, lambda n, total: app.progress(session, n, total),
                                     certificate_sha256=grant.certificate_sha256,
                                     session_token=grant.session_token, on_stage=advance)
            trace('receipt', 'ok')
            app.update(session, 'complete', count=len(files))
    except asyncio.CancelledError:
        trace(trace.step, 'cancelled')
        app.update(session, 'cancelled')
    except Exception as error:
        trace(trace.step, 'timeout' if isinstance(error, TimeoutError) else failure, error=error)
        detail = transfer_error_detail(error, receiving=False)
        if isinstance(error, CapabilityError):
            for category in error.reasons:
                capability(category)
            if 'vivo_cap_version_old' in error.reasons or 'vivo_cap_srp_disabled' in error.reasons:
                detail = t('The phone does not support secure PC transfers. Check for system updates on the phone. No files were sent.',
                           '手机暂不支持安全的电脑互传。请检查手机系统更新。未发送文件。')
            else:
                detail = t('Could not verify the phone’s PC transfer support. Reopen PC sharing on the phone and try again. No files were sent.',
                           '无法确认手机是否支持电脑互传。请在手机上重新打开电脑互联后重试。未发送文件。')
        elif isinstance(error, ValueError) and not isinstance(error, TransferError):
            if trace.step == 'vivo_auth':
                detail = t('PC Suite authentication failed. Choose the phone again. No files were sent.',
                           '电脑互联验证失败。请重新选择手机。未发送文件。')
            elif trace.step in ('vivo_connect', 'approval'):
                detail = t('Unexpected PC Suite response. Choose the phone again.', '电脑互联响应异常，请重新选择手机。')
            elif trace.step in ('file_offer', 'vivo_upload', 'receipt'):
                detail = t('Could not verify receipt. Check the phone before retrying.',
                           '无法确认接收结果，请先检查手机再重试。')
        app.update(session, 'failed', detail=detail)
    finally:
        if writer is not None:
            writer.close()
        await app.reset(session)
