# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""anDrop local interoperability engine. JSON-lines IPC with its native host.
One transfer at a time. Account enrollment runs separately from the transfer engine.
"""
import sys

# A registration command may never fall through to the ordinary event log,
# guest receiver, diagnostics or transfer control channel.
if __name__ == '__main__' and any(arg.partition('=')[0] == '--xiaomi-account' for arg in sys.argv[1:]):
    if sys.argv[1:] != ['--xiaomi-account']:
        sys.exit(2)
    try:
        import xiaomi_link
        sys.exit(xiaomi_link.main())
    except Exception:
        sys.exit(1)

def _linked_input():
    # This hook runs before engine imports and before any helper can be spawned.
    # os.dup is non-inheritable. Never read from sys.stderr or write to the copy.
    import os
    import socket
    fd = os.dup(2)
    try:
        null = os.open(os.devnull, os.O_RDWR)
        try:
            os.dup2(null, 2)
        finally:
            os.close(null)
        channel = socket.socket(fileno=fd)
    except BaseException:
        os.close(fd)
        raise
    try:
        if (channel.family != socket.AF_UNIX
                or channel.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_STREAM
                or channel.getsockname() not in ('', b'') or channel.getpeername() not in ('', b'')):
            raise OSError
        channel.setblocking(False)
        return channel
    except BaseException:
        channel.close()
        raise


_binding_channel = None
if __name__ == '__main__' and '--xiaomi-linked-engine' in sys.argv:
    if sys.argv[1:] != ['--xiaomi-linked-engine'] or not getattr(sys, 'frozen', False):
        sys.exit(2)
    try:
        from lyra_account_codec import bundle_id
        if bundle_id() != 'com.takeruf.anDrop':
            sys.exit(2)
        _binding_channel = _linked_input()
    except Exception:
        sys.exit(78)

from ble_trace import BLETrace
from vendor_lab import VendorLab, environment
from vivo_native import VivoReceiver
import re
import lyra_discovery
import lyra_routes
import asyncio, base64, datetime, errno, hashlib, ipaddress, json, os, secrets, shutil, signal, socket, ssl, tempfile, time, uuid, zipfile
from pathlib import Path
from peer_metadata import parse_peer_metadata, peer_identifier, union_metadata, oshare_brands, UNION_UUID, XIAOMI_BRANDS, oshare_vendor
from union_sender import UnionCandidates, require_lan, archive_offer
from union_probe import _unique_object
from honor_contact import HonorContact
from honor_native import observe_honor_lan
from photo_preview import selected_thumbnail, mta_thumbnail_fields, receive_thumbnail
from file_types import offer_mime_type
from android_files import safe_name, validate_archive, create_archive, receive_archive
from sandbox_files import BookmarkAccess
from motion_photos import MotionPhotoError, prepare_send, materialize_received
from network_routes import lan_addresses, private_ipv4, direct_local_address, interface_for_address, bind_interface, lan_socket, client_socket_factory
from aiohttp import web, ClientSession, ClientTimeout, TCPConnector, Fingerprint, WSMsgType, ClientConnectionError, ClientConnectorError, ClientSSLError, ServerFingerprintMismatch, WSServerHandshakeError
from bleak import BleakClient, BleakScanner
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import serialization, hashes, padding
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PEER_TTL = 10.0
SEND_CHUNK_SIZE = 64 * 1024
SEND_IDLE_TIMEOUT = 120

LANG = 'en'
def t(en,zh): return zh if LANG=='zh' else en

UUID_BASE = '-0000-1000-8000-00805f9b34fb'
def bu(short): return '0000' + short + UUID_BASE
def receiver_characteristics(services,trace=None):
    # Resolve within a single service. Passing characteristic objects to Bleak
    # also prevents accidental use of duplicate UUIDs on unrelated services.
    matches=[service for service in services if service.uuid==bu('9999')]
    if len(matches)!=1:
        if trace:trace('service_9999','ambiguous' if matches else 'missing')
        return None
    result={}
    for short,required in [('9897','read'),('9896','write'),('9898','notify'),('9894','write')]:
        found=[c for c in matches[0].characteristics if c.uuid==bu(short)]
        if len(found)==1 and required in found[0].properties:
            result[short]=found[0]
        elif short!='9894':
            if trace:
                step={'9897':'read_9897','9896':'write_9896','9898':'subscribe_9898'}[short]
                trace(step,'missing' if not found else 'ambiguous' if len(found)>1 else 'unsupported')
            return None
    return result

def emit(event, **payload):
    print(json.dumps({'event':event, **payload}, ensure_ascii=False, separators=(',',':')), flush=True)
def wire(kind, index, name, payload=None):
    return f'{kind}:{index}:{name}' + ('?' + json.dumps(payload,separators=(',',':')) if payload is not None else '')
def parse_wire(raw, *, unique=False):
    if not isinstance(raw,str) or len(raw)>131072: raise ValueError('Invalid protocol message')
    head, sep, body = raw.partition('?'); kind,index,name = head.split(':',2)
    if kind not in ('action','ack') or not index.isdecimal(): raise ValueError('Invalid message type')
    from vivo_connbase import _unique
    obj=json.loads(body, object_pairs_hook=_unique if unique else None) if sep and body else {}
    if not isinstance(obj,dict): raise ValueError('Invalid message payload')
    return kind,int(index),name,obj

def control_message(message,diagnostic,*,unique=False):
    # Some sharing implementations send the same UTF-8 control protocol as
    # WebSocket binary frames. Apply the identical size and protocol validation;
    # never decode arbitrary file data or include payload values in diagnostics.
    message_type=message.type.name.lower()
    diagnostic('control_message',message_type=message_type)
    if message.type==WSMsgType.TEXT:raw=message.data
    elif message.type==WSMsgType.BINARY:
        if len(message.data)>131072:raise ValueError('Invalid protocol message')
        raw=message.data.decode('utf-8')
    elif message.type in (WSMsgType.CLOSE,WSMsgType.CLOSED,WSMsgType.CLOSING):
        raise ConnectionResetError('Peer closed the control channel')
    elif message.type==WSMsgType.ERROR:
        error=message.data
        if isinstance(error,Exception):raise error
        raise ConnectionError('Control channel failed')
    else:raise ValueError('Unsupported control frame')
    result=parse_wire(raw,unique=unique)
    action=result[2] if result[2] in ('wlanBandwidth','versionNegotiation','sendRequest','status') else 'other'
    diagnostic('control_action',protocol_action=action)
    return result

def send_status_issue(payload,task_id,*,body_written,honor=False):
    """Return a fixed diagnostic for an unusable status, without peer data."""
    received=payload.get('taskId',payload.get('id') if honor else None)
    if received!=task_id or (honor and payload.get('id',task_id)!=task_id):return 'send_status_wrong_task'
    # JSON true and 1.0 compare equal to the integer success code in Python.
    if type(payload.get('type')) is not int:return 'send_status_invalid_type'
    if payload['type']==1 and not body_written:return 'send_status_early'
    return None

def send_offer_diagnostic(payload,transfer_id):
    fields={'wlan','wlan_accept','ip','port','ssid','psk','reuse','key','state','number','type','taskId','id','status','reason'}
    kind=('lan_accepted' if payload.get('wlan_accept') is True else 'lan_rejected') if 'wlan_accept' in payload else ('lan_request' if 'wlan' in payload else 'direct_request' if 'ssid' in payload else 'reuse_request' if 'reuse' in payload else 'other')
    emit('diagnostic',detail='send_offer_fields',transfer_id=transfer_id,
         offer_fields=sorted(fields.intersection(payload)),offer_kind=kind)

class Keys:
    def __init__(self): self.private=ec.generate_private_key(ec.SECP256R1()); self.key=None
    @property
    def public(self):
        return base64.b64encode(self.private.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
    def derive(self, peer):
        if len(peer)>1024: raise ValueError('Invalid key')
        public=serialization.load_der_public_key(base64.b64decode(peer,validate=True))
        if not isinstance(public,ec.EllipticCurvePublicKey) or public.curve.name!='secp256r1': raise ValueError('Unsupported key')
        self.key=base64.b64encode(self.private.exchange(ec.ECDH(),public))[:16]
    def encrypt(self, text):
        pad=padding.PKCS7(128).padder();data=pad.update(text.encode())+pad.finalize()
        c=Cipher(algorithms.AES(self.key),modes.CBC(b'0102030405060708')).encryptor()
        return base64.b64encode(c.update(data)+c.finalize()).decode()
    def decrypt(self, value):
        if not isinstance(value,str) or len(value)>65536: raise ValueError('Invalid encrypted value')
        c=Cipher(algorithms.AES(self.key),modes.CBC(b'0102030405060708')).decryptor();data=c.update(base64.b64decode(value))+c.finalize()
        p=padding.PKCS7(128).unpadder();return (p.update(data)+p.finalize()).decode()

def sender_identifier(value):
    """A protocol identifier, never a display name, account, address, or task ID.

    It is self-reported, not cryptographic authentication. Hash at rest to avoid
    retaining vendor/account suffixes. Missing IDs cannot gain persistent trust.
    """
    if not isinstance(value,str) or not 8<=len(value)<=256 or value!=value.strip() or any(ord(c)<33 for c in value):
        return None
    return 'sender:' + hashlib.sha256(value.encode('utf-8')).hexdigest()


def valid_trust_identifier(value):
    if not isinstance(value,str):return None
    for prefix in ('sender:', 'huawei-key:'):
        if value.startswith(prefix) and len(value)==len(prefix)+64 and all(c in '0123456789abcdef' for c in value[len(prefix):]):return value
    try:return str(uuid.UUID(value)).upper()
    except ValueError:return None


def local_endpoint(host, port):
    ip=ipaddress.ip_address(host)
    if not private_ipv4(host) or not 1<=port<65535:
        raise ValueError('Invalid local endpoint')
    direct=direct_local_address(host)
    if direct:return direct
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
        s.connect((host,port));return s.getsockname()[0]

async def retry_local_route(operation):
    # macOS can briefly return EHOSTUNREACH while refreshing an already-approved
    # app's local-network permission after an update. Retry with a new socket;
    # persistent denial and all other errors still fail normally.
    delays=(.2,.4,.8)
    for attempt in range(len(delays)+1):
        try:return await operation()
        except OSError as error:
            if error.errno!=errno.EHOSTUNREACH or attempt==len(delays):raise
            await asyncio.sleep(delays[attempt])

class TransferError(ValueError):
    """A deliberate, localized message that is safe to show in a notification."""
    def __init__(self, message, *, failure_kind=None):
        super().__init__(message)
        self.failure_kind = failure_kind


def connection_error_fields(error):
    """Finite diagnostic metadata only; never stringify errors or endpoints.

    aiohttp wraps the original OSError in os_error, sometimes without errno.
    Inspect only bounded exception metadata and exact SDK message prefixes.
    Never include raw messages in diagnostic output.
    """
    pending=[error];seen=set();issue=None
    prefixes=(('no matching local address with family=','local_address_family_mismatch'),
              ('Multiple exceptions:','multiple_socket_errors'),
              ('no interface with this name','interface_unavailable'))
    for _ in range(8):
        if not pending:break
        current=pending.pop(0)
        if not isinstance(current,BaseException) or id(current) in seen:continue
        seen.add(id(current))
        number=getattr(current,'errno',None)
        if type(number) is int and -65535<=number<=65535:return {'errno':number}
        if issue is None and isinstance(current,(OSError,RuntimeError)):
            for value in current.args[:2]:
                if type(value) is str:
                    issue=next((code for prefix,code in prefixes if value.startswith(prefix)),None)
                    if issue:break
        if isinstance(current,ClientConnectionError):
            nested=getattr(current,'os_error',None)
            if isinstance(nested,BaseException):pending.append(nested)
        pending.extend(item for item in (current.__cause__,current.__context__) if isinstance(item,BaseException))
    return {'connection_issue':issue or 'errno_unavailable'}


def transfer_error_detail(error,receiving=True):
    if isinstance(error,TransferError):return str(error)
    if isinstance(error,MotionPhotoError):
        return t('Could not prepare this Live Photo. Export its original image and paired video, then choose them together.', '无法准备此实况照片。请导出原始照片与配对视频，然后一起选择。')
    if isinstance(error,(ssl.SSLError,ClientSSLError,ServerFingerprintMismatch)):
        return t('Could not establish a secure connection with the other device. Keep its sharing screen open and try again.','无法与对方设备建立安全连接。请保持对方互传页面打开后重试。')
    if isinstance(error,PermissionError):
        return t('File access was denied. Check the selected folder and file permissions.','文件访问被拒绝。请检查所选文件夹和文件的访问权限。')
    if isinstance(error,OSError) and error.errno==errno.ENOSPC:
        return t('Not enough free disk space.','磁盘空间不足。')
    if isinstance(error,(FileNotFoundError,NotADirectoryError,IsADirectoryError)):
        return t('The save folder is unavailable. Choose a folder in Settings and try again.','保存文件夹不可用。请在设置中重新选择文件夹后重试。') if receiving else t('A selected file is no longer available. Choose the files again.','所选文件已不可用。请重新选择文件。')
    if isinstance(error,TimeoutError):
        return t('The connection timed out. Keep sharing open on the other device and try again.','连接超时。请保持对方互传页面打开后重试。')
    if isinstance(error,(ConnectionResetError,ConnectionAbortedError)) or getattr(error,'errno',None) in (errno.ECONNRESET,errno.ECONNABORTED):
        return t('The other device closed the connection. Keep its sharing screen open and try again.','对方设备断开了连接。请保持对方互传页面打开后重试。')
    if isinstance(error,(ClientConnectionError,ConnectionError,OSError)):
        return t('Could not reach the other device. Check local network access, VPN routing, and other interconnect sessions.','无法连接到对方设备。请检查本地网络权限、VPN 路由及其他设备互联连接。')
    if isinstance(error,(ValueError,zipfile.BadZipFile)):
        return t('The other device sent invalid or unsupported file information. Please try a different file.','对方发送的文件信息无效或暂不支持。请尝试其他文件。') if receiving else t('Could not prepare the selected files. Please choose different files.','无法准备所选文件。请尝试其他文件。')
    return t('Could not receive the files. Keep sharing open on the other device and try again.','无法接收文件。请保持对方互传页面打开后重试。') if receiving else t('Could not send the files. Keep sharing open on the other device and try again.','无法发送文件。请保持对方互传页面打开后重试。')


async def connect_receive_channel(operation,diagnostic):
    # Retry only before a WebSocket is established: no transfer metadata or file
    # bytes are replayed. Keep certificate/protocol failures fatal.
    delays=(.2,.4,.8)
    transient={errno.EHOSTUNREACH,errno.ECONNRESET,errno.ECONNREFUSED,errno.ECONNABORTED}
    async with asyncio.timeout(10):
        for attempt in range(len(delays)+1):
            diagnostic('receive_connect_attempt',attempt=attempt+1)
            try:return await operation()
            except (ClientSSLError,ssl.SSLError,ServerFingerprintMismatch,WSServerHandshakeError):raise
            except OSError as error:
                fields=connection_error_fields(error)
                diagnostic('receive_connect_interrupted',error_type=type(error).__name__,**fields)
                # Some connector failures lose their errno. Give an otherwise
                # unclassified, plain socket error the same bounded recovery
                # window; known configuration/security failures remain fatal.
                unknown_connector=(isinstance(error,ClientConnectorError)
                                   and type(error.os_error) is OSError
                                   and error.errno is None
                                   and fields=={'connection_issue':'errno_unavailable'})
                if not (error.errno in transient or unknown_connector) or attempt==len(delays):raise
                await asyncio.sleep(delays[attempt])


OPPO_ROUTE_GRACE_SECONDS=4


async def connect_receive_route(session,operation,diagnostic):
    # A replacement offer cancels this task via replace_receive_route. Keep the
    # original error for expiry, and never replay an established WebSocket.
    try:
        return await connect_receive_channel(operation,diagnostic)
    except (ClientSSLError,ssl.SSLError,ServerFingerprintMismatch,WSServerHandshakeError):
        raise
    except OSError as error:
        if (session.get('route_mode')!='lan' or oshare_vendor(session.get('brand'))!='OPPO'
                or session.get('route_wait_used') or session.get('cancel_requested')
                or session.get('channel_established')):
            raise
        fields=connection_error_fields(error)
        if fields.get('errno') not in (errno.EHOSTUNREACH,errno.ENETUNREACH,errno.ECONNRESET,
                errno.ECONNREFUSED,errno.ECONNABORTED,errno.ETIMEDOUT,errno.EADDRNOTAVAIL) and not (
                isinstance(error,(ClientConnectorError,TimeoutError)) and 'errno' not in fields):
            raise
        session['route_wait_used']=True
        diagnostic('receive_route_wait',mode='lan',**fields)
        await asyncio.sleep(OPPO_ROUTE_GRACE_SECONDS)
        diagnostic('receive_route_expired',mode='lan')
        raise


async def unpack(archive_path, destination, count, total, progress):
    destination=Path(destination).resolve(strict=True)
    if not destination.is_dir(): raise ValueError('Save folder is unavailable')
    if shutil.disk_usage(destination).free < total+16*1024*1024: raise TransferError(t('Not enough free disk space.','磁盘空间不足。'))
    saved=[]; written=0
    # Place complete files by an exclusive hard link; never replace an existing file.
    try:
        with zipfile.ZipFile(archive_path) as archive:
            entries=validate_archive(archive,count,total)
            for entry in entries:
                name=safe_name(entry.filename)
                fd,tmp=tempfile.mkstemp(prefix='.anDrop-',dir=destination)
                try:
                    with os.fdopen(fd,'wb') as out, archive.open(entry) as src:
                        digest=hashlib.sha256(); n=0
                        while chunk:=src.read(1024*1024):
                            out.write(chunk);digest.update(chunk);n+=len(chunk);written+=len(chunk)
                            if n>entry.file_size or written>total: raise ValueError('Unexpected file size')
                            progress(written,total);await asyncio.sleep(0)
                        out.flush();os.fsync(out.fileno())
                    if n!=entry.file_size: raise ValueError('Incomplete file')
                    # Mark downloaded content; opening remains an explicit user action.
                    from received_files import mark_download
                    mark_download(tmp)
                    for attempt in range(10000):
                        stem=Path(name).stem;suffix=Path(name).suffix
                        final=destination/(name if not attempt else f'{stem} ({attempt}){suffix}')
                        try: os.link(tmp,final);break
                        except FileExistsError: continue
                    else: raise TransferError(t('Too many files with the same name.','同名文件过多。'))
                    saved.append({'path':str(final),'bytes':n,'sha256':digest.hexdigest()})
                finally:
                    try: os.unlink(tmp)
                    except FileNotFoundError: pass
        return saved
    except BaseException:
        for item in saved:
            try: Path(item['path']).unlink()
            except FileNotFoundError: pass
        raise

async def stream_archive(response,archive,progress):
    """Report actual ZIP response bytes, including overhead and empty files."""
    total=archive.stat().st_size;sent=0;progress(0,total)
    with archive.open('rb') as source:
        while chunk:=source.read(1024*1024):
            await response.write(chunk);sent+=len(chunk);progress(sent,total)
    await response.write_eof()
    return total

class Engine:
    def __init__(self):
        self.trace = BLETrace(emit)
        self.lab = VendorLab(self, emit)
        self._observer_sleep = False
        self.union_candidates = UnionCandidates(PEER_TTL)
        self.honor = HonorContact(emit, lambda: self._honor_allowed() and not self.discovering)
        self.honor_labels = frozenset()
        self.honor_task = None
        self.honor_running = False
        self._vivo_configured = False
        self._vivo_held = False
        self._vivo_epoch = 0
        self.vivo = VivoReceiver(self, emit, searching=self._vivo_search)
        self.trusted_only=False;self.trusted_ids=set();self.auto_accept_trusted=True
        self.destination=str(Path.home()/'Downloads');self.name='anDrop Mac';self.keys=Keys();self.session=None
        self.lyra_task=None
        self.lyra_listener=None
        # A new listening port should update the same Bonjour instance.
        # This is a process-local advertisement ID, never a trust credential.
        self.lyra_ident=secrets.token_bytes(4)
        self.lyra_name=None
        self.xiaomi_name=None
        self.xiaomi_binding=None
        self.linked_listener=None
        from lyra_account_link import PhoneLinks
        self.phone_links=PhoneLinks(self,emit,t)
        self.lyra_peers={}
        self.lyra_successes=lyra_routes.RecentSuccesses()
        self.scanner=None;self.scan_token=None;self.devices={};self.peers={};self.brand_hints={};self.decisions={};self.scan_enabled=True;self.discovering=False;self.jobs=set()
        self.outgoing={}
        self.destination_access=None
        self.huawei_enabled=True
        from huawei_runtime import HuaweiRuntime
        self.huawei=HuaweiRuntime(self,emit)
    def launch(self,coro):
        task=asyncio.create_task(coro);self.jobs.add(task);task.add_done_callback(self.jobs.discard);return task
    def scan_diagnostic(self, code):
        emit('diagnostic', detail=code, phase='discovery')
    def _vivo_allowed(self):
        return (not self._vivo_held and self.scan_enabled and self.huawei_enabled
                and not self.trusted_only and not self._observer_sleep)
    def _vivo_search(self):
        if self.discovering and self._vivo_configured and self._vivo_allowed() and not self.busy:
            return self._vivo_epoch
    def _nearby_allowed(self):
        return (self.scan_enabled and self.huawei_enabled and not self.trusted_only
                and not self._observer_sleep and not self.lab.mode)
    def _honor_allowed(self):
        return self._vivo_configured and self._nearby_allowed() and not self.busy
    def _honor_search(self):
        if self._honor_allowed() and self.discovering:
            return self._vivo_epoch or 1
    def _honor_visibility(self, session, labels):
        if session is not None and session == self._honor_search():
            self.honor_labels = labels
            self.publish_peers()
    def sync_honor(self):
        if not self._nearby_allowed():
            self.union_candidates.clear()
        if not self._honor_allowed() or self.discovering:
            self.honor.stop()
        if not self._honor_search():
            self.honor_labels = frozenset()
        if not self.honor_running or not self._honor_allowed():
            if self.honor_task:
                self.honor_task.cancel()
                self.honor_task = None
        elif self.honor_task is None or self.honor_task.done():
            self.honor_task = self.launch(observe_honor_lan(
                self.scan_diagnostic, searching=self._honor_search,
                on_visibility=self._honor_visibility, responder=self.honor.responder))
    def sync_vivo(self):
        self.sync_honor()
        allowed = self._vivo_allowed()
        self.vivo.sync(enabled=self._vivo_configured and allowed and not self.discovering)
        if not self._nearby_allowed():
            for transfer in self.outgoing.values():
                if transfer.get('protocol') == 'union_lan' and transfer.get('task') is not asyncio.current_task():
                    transfer['task'].cancel()
        if not allowed:
            for transfer in [self.session, *self.outgoing.values()]:
                if transfer and transfer.get('protocol') in ('vivo_pc', 'vivo_suite') and not transfer.get('cancel_requested'):
                    transfer['cancel_requested'] = True
                    task = transfer.get('task')
                    if task and task is not asyncio.current_task():
                        task.cancel()
    def read_state(self):
        self.sync_vivo()
        emit('ble_read',uuid='9898',value={'state':1 if self.busy else 0,'key':self.keys.public,'version':'10014','isFast':0,'pv':4})
    @property
    def busy(self):
        return bool(self.session or self.outgoing)
    def start_outgoing(self,s,peer_id):
        # Reserve before the first await so concurrent commands cannot duplicate
        # a destination or steal a receive session. Each sender owns its keys,
        # sockets, archive and cancellation task.
        if self.session or s['id'] in self.outgoing or any(
                x['peer_id']==peer_id or (s.get('lyra_group') and x.get('lyra_group')==s['lyra_group'])
                for x in self.outgoing.values()):
            return False
        s['peer_id']=peer_id;s['task']=asyncio.current_task()
        self.outgoing[s['id']]=s;self.read_state();return True
    def notify(self,value,central=None):
        data=value if isinstance(value,str) else json.dumps(value,separators=(',',':'))
        self.trace.packet('GATT','tx',data,central=central,characteristic='9895')
        emit('ble_notify',uuid='9895',data=base64.b64encode(data.encode()).decode(),central=central)
    def update(self,session,state,**kwargs):
        session['state']=state
        if self.trace.raw and ('name' in kwargs or 'files' in kwargs):
            self.trace.detail('transfer', transfer=session['id'], state=state, name=kwargs.get('name'),
                              files=[Path(f['path']).name for f in (kwargs.get('files') or [])[:500] if isinstance(f,dict) and f.get('path')])
        emit('transfer',id=session['id'],direction=session['direction'],peer=session.get('peer','Android'),state=state,device_identifier=session.get('device_identifier') or session.get('central'),transport_identifier=session.get('central'),device_kind=session.get('kind'),device_brand=session.get('brand'),**kwargs)
    def complete_received_files(self,session,files,count,total):
        fields={}
        if count==1 and any(file.get('kind')=='live_photo' for file in files):
            fields['name']=t('Live Photo','实况照片')
        self.update(session,'complete',files=files,count=count,total=total,completed=total,**fields)
    def progress(self,s,n,total):
        now=time.monotonic()
        if now-s.get('last_progress',0)>.2 or n>=total:
            s['last_progress']=now;self.update(s,'transferring',completed=n,total=total)
    async def reset(self,s):
        if self.outgoing.get(s['id']) is s:
            self.outgoing.pop(s['id']);self.read_state()
        if self.session is s:
            self.session=None;self.keys=Keys();self.read_state()
    def may_receive(self,central,sender=None):
        return not self.trusted_only or bool(central and central.upper() in self.trusted_ids) or bool(sender and sender in self.trusted_ids)
    def may_negotiate(self,central):
        # The sender ID arrives in TLS sendRequest, after GATT negotiation. This
        # permits metadata only; receipt and the download endpoint stay gated.
        return self.scan_enabled and (self.may_receive(central) or any(x.startswith('sender:') for x in self.trusted_ids))
    async def approve_receive(self,s,metadata,*,timeout=28,validated_files=(),thumbnail=None,account=None):
        # Only the current, locally authenticated service can pass this object.
        # Never take an account or a trust decision from the invitation.
        def authorized():
            if account is None:
                return self.may_receive(s['central'],identity)
            return s.get('protocol') == 'lyra' and self.xiaomi_name and account.valid(self)

        if s.get('protocol') in ('lyra', 'vivo_pc'):
            identity=None  # Public sharing never establishes persistent trust.
        elif s.get('protocol')=='huawei':
            # Set only by the receive handshake after proving possession of the
            # peer RSA key. Discovery names, IPs and senderId never authorize it.
            identity=valid_trust_identifier(s.get('device_identifier'))
            if not identity or not identity.startswith('huawei-key:'):identity=None
        else:identity=sender_identifier(metadata.get('senderId'))
        if identity:s['device_identifier']=identity
        def enabled():
            if s.get('protocol')=='vivo_pc':return self._vivo_allowed()
            if s.get('protocol')=='lyra':return account is not None or bool(self.lyra_name and not self.trusted_only)
            return self.huawei_enabled if s.get('protocol')=='huawei' else self.scan_enabled
        if not enabled() or not authorized():
            emit('diagnostic',detail='receive_untrusted_sender')
            return False
        # Match the transfer identity, never the display name, discovery ID or
        # legacy Bluetooth address. This applies independently of receive scope.
        if self.auto_accept_trusted and (account is not None or identity and identity in self.trusted_ids):
            return self.session is s
        request=dict(count=s['count'],name=str(metadata.get('fileName',t('Files','文件')))[:240],total=int(metadata['totalSize']))
        if (s.get('protocol') in ('lyra','vivo_pc') and 1<len(validated_files)==s['count']
                and validated_files[0][0]==request['name'] and sum(n for _,n in validated_files)==request['total']):
            request['offeredFiles']=validated_files
        if thumbnail:
            try:
                async with asyncio.timeout(1.5):
                    image=await thumbnail()
                    if image:request['offerThumbnail']=base64.b64encode(image).decode('ascii')
            except TimeoutError:pass
        if self.session is not s or not enabled() or not authorized():return False
        future=asyncio.get_running_loop().create_future();self.decisions[s['id']]=future
        self.update(s,'request',**request)
        try:accepted=await asyncio.wait_for(future,timeout)
        except TimeoutError:accepted=False
        finally:self.decisions.pop(s['id'],None)
        return bool(accepted and self.session is s and enabled() and authorized())
    def may_access_control(self,central):
        if not isinstance(central,str):return False
        try:identifier=str(uuid.UUID(central)).upper()
        except (ValueError,AttributeError):return False
        session=self.session
        if session and session.get('direction')=='receive' and session.get('state') in ('verifying','request','connecting','transferring','confirming') and session.get('central','').upper()==identifier:
            return True
        return self.may_negotiate(identifier)
    async def receive_write(self,obj):
        central=obj.get('central','')
        if obj.get('uuid')!='9896': return
        raw=base64.b64decode(obj.get('data',''))
        if len(raw)>65536: return
        self.trace.packet('GATT','rx',raw,central=central,characteristic='9896')
        payload=json.loads(raw)
        if not isinstance(payload,dict): return
        if 'key' in payload:
            if not self.may_negotiate(central): self.notify('3',central);return
            if self.busy: self.notify('3',central);return
            keys=self.keys;keys.derive(payload['key']);count=int(keys.decrypt(payload['number']))
            if not 1<=count<=10000: self.notify('3',central);return
            s={'id':uuid.uuid4().hex,'direction':'receive','peer':keys.decrypt(payload.get('device_name',''))[:100] or 'Android','central':central,'keys':keys,'count':count}
            for field,target in [('vender','brand'),('device_type','kind')]:
                if field in payload:
                    try:
                        value=keys.decrypt(payload[field])
                        if target=='kind':value={'0':'phone','1':'tablet'}.get(value)
                        if value:s[target]=value[:32]
                    except (ValueError,TypeError):pass
            if 'ip' in payload:
                hint=keys.decrypt(payload['ip'])
                if private_ipv4(hint):s['network_hint']=hint
            self.session=s;self.read_state()
            self.update(s,'verifying');self.notify('6',central)
            self.launch(self.expire_receive_offer(s,central))
        elif self.session and self.session.get('central')==central:
            s=self.session;k=s['keys']
            if 'reuse' in payload and 'port' in payload and 'ip' not in payload and s.get('network_hint') and k.decrypt(payload['reuse'])=='true':
                payload={**payload,'ip':k.encrypt(s['network_hint'])}
            if 'ip' in payload and 'port' in payload:
                host=k.decrypt(payload['ip']);port=int(k.decrypt(payload['port']))
                # A peer may abandon its first WLAN listener and announce a new
                # hotspot port. Its LAN address from THIS BLE exchange remains a
                # candidate for that port; never borrow another device's history.
                if 'wlan' in payload and private_ipv4(host):s['lan_hint']=host
                if 'ssid' in payload:
                    lan=s.get('lan_hint') or s.get('network_hint')
                    if lan and private_ipv4(lan) and direct_local_address(lan):
                        host=lan
                await self.replace_receive_route(s,host,port,'wlan' in payload)
            elif 'ssid' in payload and 'task' not in s:
                self.notify('cancel',central);self.update(s,'failed',detail=t('The other device requested a direct Wi-Fi connection that is not reachable from this Mac. Disconnect its other interconnect session and try again.','对方请求的 Wi-Fi 直连网络无法从此 Mac 访问。请断开对方与其他设备的互联后重试。'));await self.reset(s)
    async def replace_receive_route(self,s,host,port,is_lan):
        async with s.setdefault('route_lock',asyncio.Lock()):
            if self.session is not s or s.get('channel_established'):return
            route=(host,port)
            mode='lan' if is_lan else 'direct'
            switch_to_direct=(s.get('route_mode')=='lan' and not is_lan and oshare_vendor(s.get('brand'))=='OPPO')
            if s.get('route')==route and not switch_to_direct:return
            local=local_endpoint(host,port)
            if s.get('route_changes',0)>=4:
                raise TransferError(t('The other device keeps changing its connection. Please try again.','对方设备反复切换连接，请重试。'))
            previous=s.get('task')
            if previous:
                # Cancel only the obsolete connect attempt. Do not cancel the
                # protocol transfer, reset its keys, or emit a terminal result.
                s.setdefault('superseded_tasks',set()).add(previous)
                previous.cancel();await asyncio.gather(previous,return_exceptions=True)
                s['superseded_tasks'].discard(previous)
                old_udp=s.pop('route_udp',None)
                if old_udp:old_udp.close()  # Also covers a task cancelled before it starts.
                emit('diagnostic',detail='receive_endpoint_replaced')
            if self.session is not s or s.get('cancel_requested'):return
            s['route_mode']=mode;s['route']=route;s['route_changes']=s.get('route_changes',0)+1;s['local_address']=local
            emit('diagnostic',detail='receive_network_offer',transfer_id=s['id'],mode='lan' if is_lan else 'direct')
            udp=None
            try:
                udp=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
                # The peer can send its whole benchmark as soon as LAN is
                # accepted, before TLS finishes. Keep that burst buffered.
                try:udp.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,1048576)
                except OSError:pass  # Retain the platform default if capped.
                bind_interface(udp,interface_for_address(local));udp.bind((local,port+1));udp.setblocking(False)
            except OSError as error:
                if udp:udp.close()
                udp=None
                emit('diagnostic',detail='receive_udp_probe_unavailable',phase='bind',error_type=type(error).__name__,errno=error.errno)
            s['route_udp']=udp
            if is_lan:self.notify({'wlan':'wlan','wlan_accept':True,'ip':s['keys'].encrypt(local)},s['central'])
            s['task']=self.launch(self.receive(s,host,port,udp))

    async def expire_receive_offer(self,s,central):
        await asyncio.sleep(15)
        if self.session is s and s.get('state') in ('verifying','connecting') and 'task' not in s:
            self.notify('cancel',central);self.update(s,'failed',detail=t('The other device did not finish network negotiation. Keep sharing open and check whether another interconnect session is using the connection.','对方未完成网络协商。请保持互传页面打开，并检查是否有其他设备互联正在占用连接。'));await self.reset(s)
    async def receive(self,s,host,port,udp):
        honor_offer=str(s.get('brand','')).casefold() in ('honor','荣耀')
        probe_bytes=0;probe_packets=0;probe_start=None;probe_end=None
        async def bandwidth():
            nonlocal probe_bytes,probe_packets,probe_start,probe_end
            if udp is None:return
            loop=asyncio.get_running_loop()
            while probe_bytes<262144:
                # Do not truncate a peer's datagrams to our former 4 KiB size.
                packet,addr=await loop.sock_recvfrom(udp,65536)
                if addr[0]!=host or not packet:continue
                probe_end=time.monotonic();probe_start=probe_start or probe_end
                probe_bytes+=len(packet);probe_packets+=1
        bw=asyncio.create_task(bandwidth());sample=None;first_message=None
        ws=None;taskid='';phase='connect';saved=[]
        def diagnostic(code,**fields):emit('diagnostic',detail=code,transfer_id=s['id'],phase=phase,**fields)
        async def sample_bandwidth():
            started=time.monotonic();error=None
            try:
                done,_=await asyncio.wait([bw],timeout=.3)
                if done:
                    try:bw.result()
                    except OSError as e:error=e
                else:
                    bw.cancel();await asyncio.gather(bw,return_exceptions=True)
                # A short or lossy burst is still a measurement, rather than
                # an invented zero just because it did not reach 256 KiB.
                end=probe_end if probe_bytes>=262144 else time.monotonic()
                speed=probe_bytes/1048576/max(end-probe_start,.001) if probe_start is not None else 0.0
                result='complete' if probe_bytes>=262144 else 'partial' if probe_bytes else 'unavailable'
                fields={'probe_result':result,'probe_bytes':probe_bytes,'probe_packets':probe_packets,
                        'probe_wait_ms':min(10000,round((time.monotonic()-started)*1000))}
                if error:fields.update(error_type=type(error).__name__,errno=error.errno)
                emit('diagnostic',detail='receive_udp_probe_result',transfer_id=s['id'],phase='bandwidth',**fields)
                if not probe_bytes:
                    emit('diagnostic',detail='receive_udp_probe_unavailable',transfer_id=s['id'],phase='bandwidth')
                return speed
            finally:
                if not bw.done():bw.cancel()
                await asyncio.gather(bw,return_exceptions=True)
        try:
            self.update(s,'verifying')
            context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);context.check_hostname=False;context.verify_mode=ssl.CERT_NONE
            timeout=ClientTimeout(total=None,sock_connect=8,sock_read=35)
            local=udp.getsockname()[0] if udp else s['local_address']
            connector=TCPConnector(local_addr=(local,0),socket_factory=client_socket_factory(local))
            async with ClientSession(timeout=timeout,trust_env=False,connector=connector) as client:
                async with await connect_receive_route(s,lambda: client.ws_connect(f'https://{host}:{port}/websocket',ssl=context,max_msg_size=131072),diagnostic) as ws:
                    self.trace.detail('WSS',peer=host,port=port,local=local)
                    ws=self.trace.channel(ws,s['id'])
                    s['channel_established']=True
                    phase='bandwidth';diagnostic('receive_connected')
                    connection=ws._response.connection
                    sslobject=connection.transport.get_extra_info('ssl_object')
                    fingerprint=hashlib.sha256(sslobject.getpeercert(binary_form=True)).digest()
                    phase='negotiate';diagnostic('receive_negotiating')
                    async with asyncio.timeout(45):
                        sample=asyncio.create_task(sample_bandwidth())
                        first_message=asyncio.create_task(ws.receive())
                        await asyncio.wait([sample,first_message],return_when=asyncio.FIRST_COMPLETED)
                        # Some peers immediately start version negotiation and
                        # send no UDP benchmark. Answer them without waiting or
                        # sending an unsolicited zero-speed acknowledgement.
                        pending=first_message.result() if first_message.done() else None
                        first=control_message(pending,diagnostic,unique=honor_offer) if pending is not None else None
                        if first is None or first[0]!='action' or first[2] not in ('wlanBandwidth','versionNegotiation','sendRequest'):
                            speed=await sample
                            await ws.send_str(wire('ack',0,'wlanBandwidth',{'speed':f'{speed:.2f}'}))
                        if first is None:first=control_message(await first_message,diagnostic,unique=honor_offer)
                        while True:
                            kind,index,name,p=first if first is not None else control_message(await ws.receive(),diagnostic,unique=honor_offer)
                            first=None
                            if kind!='action':continue
                            if name=='wlanBandwidth':
                                speed=await sample
                                await ws.send_str(wire('ack',index,name,{'speed':f'{speed:.2f}'}))
                            elif name=='versionNegotiation':await ws.send_str(wire('ack',index,name,{'version':1,'threadLimit':1}))
                            elif name=='sendRequest':break
                            else:await ws.send_str(wire('ack',index,name))
                    count=int(p.get('fileCount',0));size=int(p.get('totalSize',-1))
                    taskid=p.get('id',p.get('taskId') if honor_offer else '')
                    if not honor_offer:taskid=str(taskid)
                    elif not isinstance(taskid,str) or not taskid.isprintable() or p.get('taskId',taskid)!=taskid:
                        raise ValueError('Invalid HONOR task ID')
                    if count!=s['count'] or size<0 or len(taskid)>256 or not taskid:raise ValueError('Invalid transfer metadata')
                    async def preview():
                        return await receive_thumbnail(client,host,port,Fingerprint(fingerprint),taskid,p)
                    if not await self.approve_receive(s,p,thumbnail=preview):
                        await ws.send_str(wire('action',101,'status',{'taskId':taskid,'type':3,'reason':'user refuse' if honor_offer else 'declined'}))
                        self.notify('3',s['central']);self.update(s,'declined');return
                    if shutil.disk_usage(self.destination).free<size*2+16*1024*1024:
                        if honor_offer:
                            await ws.send_str(wire('action',101,'status',{'taskId':taskid,'type':2,'reason':'no enough space'}))
                        raise TransferError(t('Not enough free disk space.','磁盘空间不足。'))
                    await ws.send_str(wire('ack',index,name));self.update(s,'transferring',name=str(p.get('fileName',t('Files','文件')))[:240],count=count,total=size,completed=0)
                    phase='download';diagnostic('receive_download_start')
                    with tempfile.TemporaryDirectory(prefix='anDrop-',dir=self.destination) as td:
                        archive=Path(td)/'incoming.zip'
                        async with client.get(f'https://{host}:{port}/download',params={'taskId':taskid},ssl=Fingerprint(fingerprint)) as response:
                            if response.status!=200:raise TransferError(t('Could not download files from the other device.','无法从对方设备下载文件。'))
                            await receive_archive(response.content.iter_chunked(1024*1024),archive,self.destination,count,size,
                                                  lambda n,t:self.progress(s,n,t),saved)
                        phase='save';diagnostic('receive_save_start')
                    await ws.send_str(wire('action',100,'status',{'taskId':taskid,'id':taskid,'type':1,'reason':'ok'}))
                    try:await asyncio.wait_for(ws.receive(),2)
                    except TimeoutError:pass
                    saved=await materialize_received(saved,diagnostic)
                    self.complete_received_files(s,saved,count,size)
                    # WebSocket close may wait for the peer for ten seconds.
                    # Saved, acknowledged files no longer reserve the receiver:
                    # publish fresh idle GATT state before that cleanup begins.
                    await self.reset(s)
        except asyncio.CancelledError:
            if asyncio.current_task() in s.get('superseded_tasks',()):return
            if s.get('state')=='complete':return
            if ws and not ws.closed:
                try:await ws.send_str(wire('action',101,'status',{'taskId':taskid,'type':3,'reason':'user interrupt'}))
                except Exception:pass
            self.notify('cancel',s['central']);self.update(s,'cancelled',files=saved)
        except Exception as e:
            # A completed channel's cleanup must never cancel a newer offer.
            if s.get('state')=='complete':return
            self.trace.failure(e)
            diagnostic('receive_failed',error_type=type(e).__name__,**connection_error_fields(e))
            self.notify('cancel',s['central']);self.update(s,'failed',detail=transfer_error_detail(e),files=saved)
        finally:
            tasks=[task for task in (bw,sample,first_message) if task is not None]
            for task in tasks:
                if not task.done():task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            if udp:udp.close()
            if asyncio.current_task() not in s.get('superseded_tasks',()):await self.reset(s)
    def sync_lyra_scan(self):
        if not self.scan_enabled or not self.discovering:
            if not self.scan_enabled or self.busy:
                self.lyra_successes.clear()
            elif self.lyra_task and not self.lyra_task.done():
                self.lyra_successes.keep(self.lyra_peers.values(), time.monotonic())
            if self.lyra_task:self.lyra_task.cancel()
            self.lyra_task=None
            self.lyra_peers.clear()
        elif self.lyra_task is None or self.lyra_task.done():
            self.lyra_peers.clear()
            def observed(event):
                if self.lyra_task is not task or task.done() or not self.scan_enabled or not self.discovering:
                    return
                self.phone_links.seen(event)
                if isinstance(event, lyra_discovery.Withdrawal):
                    hidden = self.account_route(event.account_candidate)
                    if hidden is None:
                        self.lyra_successes.withdraw(event)
                    removed = [key for key, route in self.lyra_peers.items() if event.matches(route[0])
                               and not (hidden and route[0].account_only)]
                    for key in removed:
                        del self.lyra_peers[key]
                    if removed:
                        self.publish_peers()
                    if hidden is None:
                        return
                    event = hidden
                now = self.prune_peers()
                if lyra_routes.refresh(self.lyra_peers, event, now, PEER_TTL, self.lyra_successes):
                    self._publish_peers(now)
            async def observe():
                try:
                    await lyra_discovery.observe(observed)
                finally:
                    if self.lyra_task is task:
                        self.lyra_successes.clear()
                        self.lyra_peers.clear()
                        self.publish_peers()
            task=self.launch(observe())
            self.lyra_task=task

    def account_route(self, candidate):
        """A phone that hides from strangers. Listed only while its account proof holds."""
        if candidate is None:
            return None
        shown = self.phone_links.shown(candidate)
        route = self.lyra_peers.get(candidate.peer_id)
        if (shown is None and route and route[0].account_only
                and any(s['peer_id'] == candidate.peer_id for s in self.outgoing.values())):
            return route[0]  # The running send proves the account again itself.
        return shown

    def xiaomi_link_changed(self, link):
        now = self.prune_peers()
        candidate = link.candidate
        if (link.online and candidate and candidate.account_only and self.scan_enabled and self.discovering
                and self.lyra_task and not self.lyra_task.done()):
            if shown := self.phone_links.shown(candidate):
                lyra_routes.refresh(self.lyra_peers, shown, now, PEER_TTL, self.lyra_successes)
        for key, route in list(self.lyra_peers.items()):
            if getattr(route[0], 'account_only', False) and self.account_route(route[0]) is None:
                del self.lyra_peers[key]
        self._publish_peers(now)

    def clear_peers(self):
        self.brand_hints.clear()
        self.union_candidates.clear()
        self.honor_labels = frozenset()
        self.peers.clear();self.devices.clear();emit('peers',peers=[])
    def prune_peers(self, *, links=None, publish=False):
        now=time.monotonic()
        self.lyra_successes.prune(now, links)
        for key, route in list(self.lyra_peers.items()):
            if route[1] <= now or (links is not None and not lyra_routes.on_current_network(route, links)):
                del self.lyra_peers[key]
                publish = True
        for identifier in list(self.peers):
            if now-self.peers[identifier]['last']>=PEER_TTL:
                self.peers.pop(identifier,None);self.devices.pop(identifier,None)
        if publish:
            self._publish_peers(now)
        return now

    def lyra_alternative(self, selected):
        now = self.prune_peers()
        key = lyra_routes.device_key(selected.candidate)
        routes = lyra_routes.ordered(self.lyra_peers, now).get(key, ())
        return next((r for r in routes if r.candidate.port != selected.candidate.port
                     and r.lifetime.link in (None, selected.lifetime.link)), None)

    def lyra_completed(self, route):
        now = self.prune_peers()
        current = self.lyra_peers.get(route.candidate.peer_id)
        if current and current.lifetime is route.lifetime:
            current.lifetime.succeeded = now
            self._publish_peers(now)

    def publish_peers(self):
        self.prune_peers(publish=True)

    def _publish_peers(self, now):
        lyra = []
        ranks = {r.candidate.peer_id: str(i) for group in lyra_routes.ordered(self.lyra_peers, now).values()
                 for i, r in enumerate(group)}
        for identifier, route in self.lyra_peers.items():
            candidate = route[0]
            peer = dict(id=identifier, name=candidate.name,
                        kind=getattr(candidate, 'kind', 'phone'), brand='Xiaomi')
            if group := getattr(candidate, 'lyra_group', ''):
                peer.update(lyra_group=group, lyra_medium=str(candidate.medium), lyra_rank=ranks[identifier])
            lyra.append(peer)
        self.brand_hints={key:seen for key,seen in self.brand_hints.items() if now-seen<PEER_TTL}
        hints={'brand_hints': sorted(self.brand_hints)} if self.brand_hints else {}
        if self.discovering and self._vivo_allowed() and (rows := self.vivo.rows()):
            hints['vivo_requests'] = rows
        union = []
        if self.discovering and self._nearby_allowed():
            union = [r for r in self.union_candidates.rows() if r['brand'] not in XIAOMI_BRANDS]
            if self.honor_labels:
                hints['honor_visibility'] = sorted(self.honor_labels)
            if getattr(self.huawei, 'onehop_until', 0) > now:
                hints['onehop'] = True
        emit('peers',**hints,peers=[{k:v for k,v in p.items() if k!='last'} for p in self.peers.values()]
             + union + lyra
             + (self.huawei.visible_peers() if self.huawei_enabled and self.discovering else []))
    def discovered(self,device,ad):
        if not self.scan_enabled or not self.discovering:return
        if self._nearby_allowed():
            self.union_candidates.observe(device, ad)
        services={v.lower() for v in (getattr(ad,'service_uuids',None) or []) if isinstance(v,str)}
        _,brand=union_metadata(services,ad.service_data)
        hints=oshare_brands(services,ad.service_data)
        if brand:hints.add(brand)
        # Presence alone is not an endpoint. Never join LAN and BLE by display name.
        if len(hints)==1 and None not in hints:
            self.brand_hints[next(iter(hints))]=time.monotonic()
        if UNION_UUID in services and bu('3333') not in services:return  # Union service data keys can also be model codes.
        if bu('3333') not in ad.service_data:return  # A partial advertisement is not a withdrawal.
        self.trace.record('advertisement', device, characteristic=bu('3333'), ad=ad)
        identity=ad.service_data[bu('3333')].decode(errors='ignore')
        fields=identity.split('-')
        if len(identity)<14 or len(fields)<2 or fields[1] not in ('r','sr'):
            # Only revoke this endpoint, not a newer route after address rotation.
            removed=[key for key,value in self.devices.items() if value.address==device.address]
            for key in removed:self.devices.pop(key,None);self.peers.pop(key,None)
            if removed:self.publish_peers()
            return
        name=ad.service_data.get(bu('3334'),b'').decode(errors='replace').strip('\0') or ad.local_name or 'Android'
        identifier=peer_identifier(identity,device.address)
        metadata=parse_peer_metadata(identity)
        if len(hints)==1 and None not in hints:
            hint=next(iter(hints))
            if not metadata.get('brand') or (hint=='OnePlus' and metadata['brand']=='OPPO'):
                metadata['brand']=hint
        self.devices[identifier]=device;self.peers[identifier]={'id':identifier,'name':name[:100],'last':time.monotonic(),**metadata}
    def discovery_callback(self,token):
        def found(device,ad):
            if self.scan_token is token:self.discovered(device,ad)
        return found
    async def scanning(self):
        while True:
            if not self.scan_enabled or not self.discovering:
                self.lyra_successes.prune(time.monotonic())
                await asyncio.sleep(1);continue
            self.clear_peers()
            token=object();self.scan_token=token
            found=self.discovery_callback(token)
            try:
                options={}
                if sys.platform=='darwin':
                    from discovery import LiveScannerCoreBluetooth
                    options['backend']=LiveScannerCoreBluetooth
                async with BleakScanner(detection_callback=found,service_uuids=[bu('3333'),UNION_UUID,bu('8181'),bu('6667')],**options) as scanner:
                    self.scanner=scanner
                    self.trace.record('scanning')
                    try:
                        while self.scan_enabled and self.discovering:
                            self.publish_peers();await asyncio.sleep(1)
                    finally:
                        self.trace.record('scan_stopped')
                        self.scan_token=None;self.scanner=None;self.clear_peers()
            except asyncio.CancelledError:
                self.scan_token=None;self.clear_peers();raise
            except Exception as e:
                self.scan_token=None;self.clear_peers()
                self.trace.record('scan_error')
                emit('scan_status',detail=t(f'Check Bluetooth: {e}',f'请检查蓝牙：{e}'));await asyncio.sleep(5)
    async def send(self,peer_id,paths,peer_label=None,request_id=None,*,preserve_originals=False,vivo_confirmed=False):
        if self.trace.raw and isinstance(paths,list):
            self.trace.detail('send', peer=peer_id, names=[Path(f).name for f in paths[:500] if isinstance(f,str)])
        if request_id and uuid.UUID(request_id).hex in self.outgoing:
            return  # Repeated delivery of one command must not corrupt its result.
        if isinstance(peer_id,str) and peer_id.startswith('huawei:'):
            await self.huawei.send(peer_id,paths,peer_label,request_id,preserve_originals=preserve_originals);return
        identifier=uuid.UUID(request_id).hex if request_id else uuid.uuid4().hex
        label=peer_label[:200] if isinstance(peer_label,str) and peer_label else self.peers.get(peer_id,{}).get('name','Android')
        s={'id':identifier,'direction':'send','peer':label}
        if isinstance(peer_id,str) and peer_id.startswith('vivo:'):
            if self.vivo is None or vivo_confirmed is not True or not re.fullmatch('vivo:[a-f0-9]{32}',peer_id):
                emit('diagnostic', transfer_id=identifier, direction='send',
                     phase='vivo_selection', detail='vivo_unconfirmed')
                self.update(s,'failed',detail=t('Choose and confirm the vivo device again.','请重新选择并确认 vivo 设备。'))
                return
            from vivo_send import send_selected
            await send_selected(self,s,peer_id,paths,preserve_originals,emit)
            return
        self.prune_peers()
        if self.scan_enabled and self.discovering and peer_id in self.lyra_peers:
            from lyra_sender import send_selected
            await send_selected(self,s,self.lyra_peers[peer_id][0],paths,t)
            return
        union = self.union_candidates.select(peer_id) if self._nearby_allowed() else None
        if union and union[1] in XIAOMI_BRANDS:
            union = None  # Preserve the Xiaomi account and Lyra routes.
        if not self.scan_enabled or not self.discovering or (not union and peer_id not in self.devices):
            self.publish_peers();self.update(s,'failed',detail=t('This device is no longer discoverable. Enable sharing on it and choose it again.','此设备已无法被发现。请在对方设备上开启互传后重新选择。'));return
        if union:
            device,brand,name=union
            s.update(brand=brand,peer=name,kind=self.union_candidates.kind(peer_id),protocol='union_lan')
        else:
            device=self.devices[peer_id]  # Keep the selected route while the chooser closes.
            s['device_identifier']=device.address
        def trace(step,outcome,**unused):
            emit('diagnostic', detail='union_'+step+'_'+outcome, phase='negotiate',
                 lan_step=step,lan_outcome=outcome,transfer_id=s['id'])
        def reply_object(raw,step):
            try:
                obj=json.loads(raw,object_pairs_hook=_unique_object if union else None)
                if not isinstance(obj,dict):raise ValueError('Invalid BLE response')
                return obj
            except ValueError:
                if union:trace(step,'invalid')
                raise
        chars={} if union else {code:bu(code) for code in ('9894','9896','9897','9898')}
        wrote_offer=False
        if not self.start_outgoing(s,peer_id):
            self.update(s,'failed',detail=t('This device or the receiver is busy. Please try again shortly.','此设备或接收服务正忙，请稍后重试。'));return
        async def connect_device():
            nonlocal client
            client=BleakClient(device,timeout=15)
            self.trace.record('connecting', device)
            try:
                await client.connect()
            except Exception:
                self.trace.record("connect_error", device)
                raise
            self.trace.record('connected', device)
            return client
        runner=None;client=None;ws=None;photo_workspace=None
        try:
            self.update(s,'preparing',name=Path(paths[0]).name if paths else '',count=len(paths))
            if not 1<=len(paths)<=10000:raise TransferError(t('Choose files to send.','请选择要发送的文件。'))
            if union:
                client=await connect_device()
                await require_lan(client,brand,trace)
                chars=receiver_characteristics(client.services,trace)
                if not chars:raise ValueError('Missing LAN characteristics')
            photo_workspace=tempfile.TemporaryDirectory(prefix='anDrop-LivePhoto-send-')
            if not preserve_originals:paths=await prepare_send(paths,photo_workspace.name)
            files=[];names=set();total=0
            for raw in paths:
                p=Path(raw).resolve(strict=True)
                if not p.is_file():raise TransferError(t('Compress folders into ZIP files before sending.','请将文件夹压缩为 ZIP 后发送。'))
                name=safe_name(p.name)
                if name.casefold() in names:raise TransferError(t('Send files with identical names separately.','请分开发送同名文件。'))
                names.add(name.casefold());total+=p.stat().st_size;files.append(p)
            with tempfile.TemporaryDirectory(prefix='anDrop-send-') as td:
                root=Path(td);archive=root/'files.zip'
                if shutil.disk_usage(root).free<total+16*1024*1024:raise TransferError(t('Not enough space to prepare these files.','没有足够空间准备发送文件。'))
                total=await create_archive(files,archive)
                metadata=await asyncio.to_thread(archive_offer,brand,archive) if union else {}
                mime_type=metadata.get('mimeType') or offer_mime_type(files)
                preview=None
                if mime_type.startswith('image/'):
                    try:preview=await asyncio.wait_for(asyncio.to_thread(selected_thumbnail,files[0]),1.5)
                    except TimeoutError:pass
                preview_fields=mta_thumbnail_fields(s['id'],preview)
                keys=Keys();done=asyncio.get_running_loop().create_future();queue=asyncio.Queue();allowed_ip=None;confirmed_ip=None;port=0;offered=False;downloaded=False;acknowledged=False;lan_confirmed=asyncio.Event();channel_connected=asyncio.Event()
                certkey=ec.generate_private_key(ec.SECP256R1());name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'anDrop')]);now=datetime.datetime.now(datetime.timezone.utc)
                cert=x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(certkey.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=1)).not_valid_after(now+datetime.timedelta(days=1)).sign(certkey,hashes.SHA256())
                (root/'cert').write_bytes(cert.public_bytes(serialization.Encoding.PEM));(root/'key').write_bytes(certkey.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()));(root/'key').chmod(0o600)
                context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(root/'cert',root/'key')
                async def socket_handler(req):
                    nonlocal ws,offered,allowed_ip,acknowledged
                    candidate=ipaddress.ip_address(req.remote)
                    if not private_ipv4(req.remote) or ws is not None or (confirmed_ip and req.remote!=confirmed_ip):raise web.HTTPForbidden()
                    allowed_ip=req.remote
                    ws=web.WebSocketResponse(max_msg_size=131072);await ws.prepare(req);channel_connected.set()
                    emit('diagnostic',detail='WebSocket connected')
                    async def udp():
                        try:
                            await asyncio.sleep(.15)
                            async def burst():
                                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
                                    bind_interface(sock,interface_for_address(req.transport.get_extra_info('sockname')[0]))
                                    for _ in range(256):sock.sendto(bytes(4096),(req.remote,port+1));await asyncio.sleep(.001)
                            await retry_local_route(burst)
                            emit('diagnostic',detail='Bandwidth probes sent')
                        except Exception as e:
                            emit('diagnostic',detail=f'Bandwidth probe failed: {e}')
                            # A working control channel may proceed without the
                            # advisory UDP benchmark; the peer decides readiness.
                    udp_task=asyncio.create_task(udp())
                    self.trace.detail('WSS',peer=req.remote,port=port)
                    tx=self.trace.channel(ws,s['id'])
                    await tx.send_str(wire('action',0,'wlanBandwidth',{}))
                    negotiating=False
                    try:
                        async for m in ws:
                            self.trace.packet('WSS','rx',m.data,transfer=s['id'])
                            kind,index,action,p=control_message(m,lambda code,**fields:emit('diagnostic',detail=code,transfer_id=s['id'],phase='negotiate',**fields),unique=bool(union))
                            if not union:emit('diagnostic',detail=f'{kind}:{index}:{action}')
                            if union and kind=='ack':
                                if action=='wlanBandwidth':
                                    if negotiating or index!=0:
                                        trace('bandwidth','duplicate')
                                        raise ValueError('Invalid bandwidth reply')
                                    negotiating=True
                                elif action=='versionNegotiation' and (
                                        not negotiating or offered or index!=1 or
                                        type(p.get('version')) is not int or p['version']!=1):
                                    trace('version','out_of_order')
                                    raise ValueError('Invalid version reply')
                            if kind=='ack' and action=='wlanBandwidth':await tx.send_str(wire('action',1,'versionNegotiation',{'versions':[1],'version':1}))
                            elif kind=='ack' and action=='versionNegotiation':
                                await asyncio.wait_for(lan_confirmed.wait(),8)
                                offered=True
                                offer={'id':s['id'],'senderId':s['id'][:12],'senderName':self.name,'fileName':files[0].name,'fileCount':len(files),'number':str(len(files)),'totalSize':total,'mimeType':mime_type,'wlan':True,**preview_fields}
                                if union:
                                    trace('file_offer','start')
                                    offer['taskId']=s['id']
                                    if len(wire('action',2,'sendRequest',offer|metadata).encode())<=131072:
                                        offer.update(metadata)
                                await tx.send_str(wire('action',2,'sendRequest',offer))
                            elif kind=='action':
                                await tx.send_str(wire('ack',index,action,p))
                                if union and action=='status':
                                    issue=send_status_issue(p,s['id'],body_written=downloaded,honor=brand=='HONOR')
                                    if issue:
                                        emit('diagnostic',detail=issue,transfer_id=s['id'])
                                        continue
                                if action=='status' and (union or p.get('taskId')==s['id']):
                                    if p.get('type')==1:
                                        acknowledged=True
                                        if downloaded and not done.done():done.set_result(True)
                                    elif p.get('type') in (2,3):
                                        if not done.done():done.set_exception(ValueError(t('The other device cancelled the transfer.','对方已取消传输。')))
                    except Exception as error:
                        if not union:raise
                        trace('control','invalid')
                        if not done.done():done.set_exception(error)
                        await ws.close()
                    finally:udp_task.cancel()
                    return ws
                async def download(req):
                    nonlocal downloaded
                    emit('diagnostic',detail=f'Download request: peer={req.remote==allowed_ip}, offered={offered}, task={req.query.get("taskId")==s["id"]}')
                    if req.remote!=allowed_ip or not offered or req.query.getall('taskId',[])!=[s['id']]:raise web.HTTPForbidden()
                    response=web.StreamResponse(status=200,headers={'Content-Type':'application/zip','Content-Length':str(archive.stat().st_size),'Cache-Control':'no-store'})
                    await response.prepare(req)
                    try:
                        wire_total=await stream_archive(response,archive,lambda n,t:self.progress(s,n,t))
                    except Exception as e:
                        if not done.done():done.set_exception(e)
                        raise
                    downloaded=True
                    self.update(s,'confirming',completed=wire_total,total=wire_total)
                    if acknowledged and not done.done():done.set_result(True)
                    return response
                app=web.Application(client_max_size=131072);app.router.add_get('/websocket',socket_handler);app.router.add_get('/download',download,allow_head=False)
                if preview_fields:
                    async def thumbnail(req):
                        if req.remote!=allowed_ip or not offered or req.query.getall('taskId',[])!=[s['id']]:
                            raise web.HTTPForbidden()
                        return web.Response(body=preview,content_type='image/jpeg',headers={'Cache-Control':'no-store'})
                    app.router.add_get('/thumbnail',thumbnail,allow_head=False)
                if not union:
                    client=await connect_device()
                self.update(s,'connecting',total=total,count=len(files))
                try:
                    raw_reply=await asyncio.wait_for(client.read_gatt_char(chars['9897']),5)
                except Exception:
                    self.trace.record("read_error", device)
                    raise
                self.trace.record('read', device, characteristic='9897', data=raw_reply)
                reply=reply_object(raw_reply,'read_9897')
                if union and type(reply.get('state')) is not int:
                    trace('read_9897','invalid')
                    raise ValueError('Invalid LAN state')
                if reply.get('state')!=0:raise TransferError(t('The other device is busy. Please try again shortly.','对方设备正忙，请稍后重试。'))
                try:keys.derive(reply['key'])
                except (KeyError,ValueError,TypeError):
                    if union:trace('read_9897','bad_key')
                    raise
                def notified(_, value):
                    queue.put_nowait(bytes(value))
                    self.trace.record('notification', device, characteristic='9898', data=value)
                try:
                    await client.start_notify(chars['9898'],notified)
                    self.trace.record('subscribed', device, characteristic='9898')
                except Exception as e:
                    # OPPO omits a CCC descriptor, but sends notifications. CoreBluetooth delivers them after this request.
                    self.trace.record('subscribe_error', device, characteristic='9898')
                    if 'CBATTErrorDomain Code=10' not in str(e):raise
                # The approval card is shown from this BLE metadata, before the
                # receiver can see the later WebSocket sendRequest.
                initial={'key':keys.public,'version':keys.encrypt('10014'),'pv':4,'isFast':0,'number':keys.encrypt(str(len(files))),'type':keys.encrypt(mime_type),'device_name':keys.encrypt(self.name),'random_code':keys.encrypt('')}
                packet=json.dumps(initial,separators=(',',':')).encode()
                try:
                    await client.write_gatt_char(chars['9896'],packet,response=True)
                    wrote_offer=True
                except Exception:
                    self.trace.record("write_error", device)
                    raise
                self.trace.record('write', device, characteristic='9896', data=packet)
                self.update(s,'waiting',name=files[0].name,count=len(files),total=total)
                async with asyncio.timeout(60):
                    while True:
                        raw=await queue.get()
                        if raw==b'3':
                            self.update(s,'declined',detail=t('The recipient declined the files.','对方已拒绝接收文件。'))
                            return
                        if raw.startswith(b'{'):
                            p=reply_object(raw,'wlan_request')
                            send_offer_diagnostic(p,s['id'])
                            if 'wlan' in p and 'wlan_accept' not in p:break
                # Prefer a directly attached subnet; never advertise a VPN default
                # route or a dormant hotspot address as this Mac's LAN endpoint.
                peer_hint=keys.decrypt(p['ip'])
                candidates=lan_addresses(peer_hint)
                if not candidates:raise TransferError(t('No active local network address. Connect Wi-Fi or Ethernet and try again.','未找到可用的局域网地址。请连接 Wi-Fi 或以太网后重试。'))
                runner=web.AppRunner(app,access_log=None);await runner.setup()
                for candidate_index,local in enumerate(candidates):
                    listener=lan_socket(local)
                    try:
                        site=web.SockSite(runner,listener,ssl_context=context);await site.start()
                    except BaseException:listener.close();raise
                    port=listener.getsockname()[1]
                    allowed_ip=None;confirmed_ip=None;channel_connected.clear()
                    packet=json.dumps({'wlan':'wlan','ip':keys.encrypt(local),'port':keys.encrypt(str(port))},separators=(',',':')).encode()
                    try:
                        await client.write_gatt_char(chars['9896'],packet,response=True)
                    except Exception:
                        self.trace.record("write_error", device)
                        raise
                    self.trace.record('write', device, characteristic='9896', data=packet)
                    self.update(s,'connecting')
                    async with asyncio.timeout(20):
                        while True:
                            raw=await queue.get()
                            if raw in (b'3',b'cancel'):raise TransferError(t('The recipient cancelled the transfer.','对方已取消传输。'))
                            if not raw.startswith(b'{'):continue
                            p=reply_object(raw,'wlan_reply')
                            send_offer_diagnostic(p,s['id'])
                            if 'wlan_accept' not in p:continue
                            if p['wlan_accept'] is not True:
                                if candidate_index+1==len(candidates):raise TransferError(t('The other device could not reach this Mac over the local network. Public Wi-Fi may block communication between devices. Connect both devices to the same personal hotspot or private network and retry. If it still fails, check Local Network permission, VPN routing, and other interconnect sessions.','对方无法通过局域网连接此 Mac。公共 Wi-Fi 可能禁止设备之间通信。请将双方连接到同一个个人热点或私人局域网后重试；若仍失败，请检查本地网络权限、VPN 路由及其他设备互联连接。'))
                                if ws is not None:await ws.close();ws=None
                                await site.stop();break
                            confirmed_ip=keys.decrypt(p['ip'])
                            if not private_ipv4(confirmed_ip):raise ValueError('Invalid peer address')
                            # GATT acknowledgement and the TLS connection can arrive in
                            # either order. Authorize only after both agree on the peer.
                            await channel_connected.wait()
                            if allowed_ip!=confirmed_ip:raise ValueError('Peer address mismatch')
                            lan_confirmed.set();break
                    if lan_confirmed.is_set():break
                await asyncio.wait_for(done, max(120,total/(256*1024)))
                self.update(s,'complete',count=len(files),total=total,completed=total,files=[])
                await asyncio.sleep(.6)
        except asyncio.CancelledError:self.update(s,'cancelled')
        except TimeoutError as e:
            self.trace.failure(e)
            emit('diagnostic',detail='send_failed',transfer_id=s['id'],phase=s.get('state'),error_type='TimeoutError')
            detail=t('No response. Keep the other device unlocked, enable sharing, and accept its transfer request.', '未收到回应。请解锁对方设备、开启互传，并确认接收请求。') if s.get('state')=='waiting' else t('The transfer connection timed out. Check local-network access, VPN routing, and other interconnect sessions, then try again.','传输连接超时。请检查局域网访问权限、VPN 路由及其他设备互联连接后重试。')
            self.update(s,'failed',detail=detail)
        except Exception as e:
            self.trace.failure(e)
            emit('diagnostic',detail='send_failed',transfer_id=s['id'],phase=s.get('state'),error_type=type(e).__name__,errno=getattr(e,'errno',None))
            self.update(s,'failed',detail=transfer_error_detail(e,receiving=False))
        finally:
            try:
                if client and client.is_connected:
                    if s.get('state')!='complete' and '9894' in chars and (not union or wrote_offer):
                        try:
                            await client.write_gatt_char(chars['9894'],b'cancel',response=True)
                            self.trace.record('write', device, characteristic='9894', data=b'cancel')
                        except Exception:pass
                    await client.disconnect()
                    self.trace.record('disconnected', device)
                if ws is not None and not ws.closed:await ws.close()
                if runner:await runner.cleanup()
            finally:
                if photo_workspace is not None:photo_workspace.cleanup()
                await self.reset(s)
    def local_ipv4(self):
        addresses=lan_addresses()
        if not addresses:raise TransferError(t('No active local network address. Connect Wi-Fi or Ethernet and try again.','未找到可用的局域网地址。请连接 Wi-Fi 或以太网后重试。'))
        return addresses[0]
    async def command(self,obj):
        global LANG
        try:
            command=obj.get('command')
            if command=='ble_trace':
                self.lab.stop()
                self.sync_honor()
                self.trace.start(obj.get('session'), obj.get('local') is True, obj.get('raw') is True)
                if self.trace.raw:
                    async def snapshot(session):
                        fields = await asyncio.to_thread(environment)
                        if self.trace.session == session:
                            self.trace.detail('environment', **fields)
                    self.launch(snapshot(self.trace.session))
                self.trace.record('scanning' if self.scanner and self.scan_token else 'scan_idle')
            elif command=='lab':
                await self.lab.command(obj)
                self.sync_honor()
            elif command=='configure':
                new_name=obj.get('lyra_name') if not obj.get('trusted_only') and obj.get('destination') else None
                linked_name=obj.get('xiaomi_name') if obj.get('destination') else None
                if self.lyra_listener and (new_name!=self.lyra_name or linked_name!=self.xiaomi_name
                                           or obj.get('destination')!=self.destination):
                    self.lyra_listener.cancel()
                if linked_name!=self.xiaomi_name:self.launch(self.phone_links.stop())
                self.lyra_name=self.xiaomi_name=None
                LANG=obj.get('language','en')
                self.trusted_only=bool(obj.get('trusted_only',False))
                if self.trusted_only:self.lab.stop()
                self.auto_accept_trusted=bool(obj.get('auto_accept_trusted',True))
                self.trusted_ids={identifier for value in obj.get('trusted_ids',[]) if (identifier:=valid_trust_identifier(value))}
                if 'destination' in obj:
                    access = BookmarkAccess([obj['destination_bookmark']], [obj['destination']]) if 'destination_bookmark' in obj else None
                    if (os.environ.get('ANDROP_SANDBOXED') == '1' and access is None
                            and Path(obj['destination']).resolve() != (Path.home() / 'Downloads').resolve()):
                        raise ValueError('Save folder access is unavailable')
                    if self.destination_access: self.destination_access.close()
                    self.destination_access=access
                    self.destination=obj['destination']
                self.xiaomi_name=linked_name
                self.lyra_name=new_name
                self.name=obj.get('name',self.name);self.read_state()
                self.huawei_enabled=bool(obj.get('huawei_enabled',self.scan_enabled))
                self._vivo_configured=bool(obj.get('destination'))
                self.sync_vivo()
            elif command=='observer_sleep' and type(obj.get('value')) is bool:
                self._observer_sleep=obj['value']
                self._vivo_epoch+=1
                self.sync_vivo()
            elif command=='vivo_hold' and type(obj.get('value')) is bool:
                held = obj['value']
                if held != self._vivo_held:
                    self._vivo_held = held
                    self._vivo_epoch += 1
                    self.sync_vivo()
                # The receive and picker sockets close in their tasks' finally
                # blocks. Don't start PC Suite until those tasks have stopped.
                token = obj.get('release')
                if held and isinstance(token, str) and len(token) <= 64:
                    await self.vivo.wait_closed()
                    if self._vivo_held:
                        emit('vivo_released', token=token)
            elif command=='honor_accept':
                await self.honor.accept(obj)
            elif command=='vivo_accept' and obj.get('allow_offer') is True:
                await self.vivo.accept(obj.get('id'),allow_offer=True)
            elif command=='enabled':
                self.scan_enabled=bool(obj.get('value'))
                self.sync_lyra_scan()
                if not self.scan_enabled:self.lab.stop();self.clear_peers()
                self.sync_vivo()
            elif command=='scan':
                value=bool(obj.get('value'))
                if not value or not self.discovering:self.clear_peers()
                if value and (not self.discovering or obj.get('refresh') is True):
                    self._vivo_epoch+=1
                    self.honor_labels=frozenset()
                    self.huawei.onehop_until=0
                self.discovering=value
                self.sync_vivo()
                self.sync_lyra_scan()
            elif command=='subscribe':
                if obj.get('uuid')=='9895' and self.may_access_control(obj.get('central')):self.notify('ready',obj.get('central'))
            elif command=='write':await self.receive_write(obj)
            elif command=='huawei_datagram':self.huawei.datagram(obj)
            elif command=='decision':
                future=self.decisions.get(obj.get('id'))
                if future and not future.done():future.set_result(bool(obj.get('accept')))
            elif command=='send':
                if 'link' in obj or 'text' in obj:
                    emit('error',detail=t('URL and text sharing are not supported. Choose files to send.','不支持 URL 或文本共享，请选择文件发送。'))
                    return
                paths=obj.get('paths',[])
                preserve_originals=obj.get('preserve_originals',False)
                if not isinstance(preserve_originals,bool):raise ValueError('Invalid file preparation mode')
                options={'preserve_originals':preserve_originals}
                if obj.get('vivo_confirmed') is True:options['vivo_confirmed']=True
                if 'bookmarks' in obj:
                    with BookmarkAccess(obj['bookmarks'], paths):
                        await self.send(obj['peer'],paths,obj.get('peer_label'),obj.get('request_id'),**options)
                elif os.environ.get('ANDROP_SANDBOXED') == '1':
                    raise ValueError('File access is unavailable')
                else:
                    await self.send(obj['peer'],paths,obj.get('peer_label'),obj.get('request_id'),**options)
            elif command=='cancel' and obj.get('id') in self.outgoing:
                s=self.outgoing[obj['id']];s['cancel_requested']=True
                task=s.get('task')
                if task:
                    task.cancel();await asyncio.gather(task,return_exceptions=True)
            elif command=='cancel' and self.session and self.session['id']==obj.get('id'):
                s=self.session;s['cancel_requested']=True
                if s.get('protocol')=='huawei':
                    self.huawei.cancel_receive()
                    if s.get('task'):
                        s['task'].cancel();await asyncio.gather(s['task'],return_exceptions=True)
                    return
                if s.get('task'):
                    task=s['task'];task.cancel();await asyncio.gather(task,return_exceptions=True)
                    if self.session is s:
                        udp=s.pop('route_udp',None)
                        if udp:udp.close()
                        self.notify('cancel',s.get('central'));self.update(s,'cancelled');await self.reset(s)
                else:
                    future=self.decisions.get(s['id'])
                    if future and not future.done():future.set_result(False)
                    else:self.notify('cancel',s.get('central'));self.update(s,'cancelled');await self.reset(s)
        except Exception as e:
            if obj.get('command') in ('send','cancel'):
                if obj.get('command')=='send' and ('bookmarks' in obj or os.environ.get('ANDROP_SANDBOXED')=='1'):
                    try:identifier=uuid.UUID(obj.get('request_id','')).hex
                    except (ValueError,TypeError,AttributeError):identifier=None
                    if identifier and identifier not in self.outgoing:
                        self.update({'id':identifier,'direction':'send','peer':obj.get('peer_label','Android')},'failed',
                                    detail=t('Choose the files again to allow access.','请重新选择文件，以允许访问。'))
                # An invalid request must not cancel a different destination.
                emit('error',detail=t('Could not process the transfer request.','无法处理传输请求。'));return
            if obj.get('command')=='write' and self.session and obj.get('central')!=self.session.get('central'):
                emit('diagnostic',detail='ignored_unrelated_invalid_write');return
            if self.session:
                s=self.session;self.notify('cancel',s.get('central'));self.update(s,'failed',detail=transfer_error_detail(e,receiving=s.get('direction')=='receive'));await self.reset(s)
            else:emit('error',detail=str(e))
    async def _stop_bound_lyra(self):
        sends = [s['task'] for s in self.outgoing.values() if s.get('xiaomi_account')]
        for task in sends:
            task.cancel()
        if sends:
            await asyncio.gather(*sends, return_exceptions=True)
        await self.phone_links.stop()
        listener = self.lyra_listener
        if listener and self.linked_listener is listener:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)

    async def run(self):
        loop=asyncio.get_running_loop();main_task=asyncio.current_task()
        loop.add_signal_handler(signal.SIGTERM,main_task.cancel)
        if _binding_channel is not None:
            from lyra_account_binding import XiaomiBinding
            self.xiaomi_binding = XiaomiBinding(self, emit)
            self.launch(self.xiaomi_binding.watch(_binding_channel))
        from lyra_listen import supervise
        self.launch(supervise(self,emit,t))
        self.honor_running=True
        self.launch(self.vivo.run())
        self.launch(self.phone_links.watch())
        self.read_state();self.launch(self.scanning());self.launch(self.huawei.run());emit('ready')
        reader=asyncio.StreamReader(limit=1048576);protocol=asyncio.StreamReaderProtocol(reader)
        await asyncio.get_running_loop().connect_read_pipe(lambda:protocol,sys.stdin)
        try:
            while line:=await reader.readline():
                try:self.launch(self.command(json.loads(line)))
                except Exception:emit('error',detail='Invalid app command')
        finally:
            self.honor_running=False
            self.honor.stop()
            self.huawei.cancel()
            for task in list(self.jobs):task.cancel()
            await asyncio.gather(*self.jobs,return_exceptions=True)
            if self.destination_access: self.destination_access.close()
            loop.remove_signal_handler(signal.SIGTERM)

if __name__=='__main__':
    sys.modules.setdefault('engine',sys.modules[__name__])
    os.umask(0o077)
    if sys.argv[1:2]==['--huawei-send']:
        from huawei_runtime import send_worker
        send_worker()
    elif sys.argv[1:2]==['--huawei-check']:
        from huawei_runtime import runtime_check
        runtime_check()
    elif sys.argv[1:2]==['--live-photo-check']:
        import subprocess
        from motion_photos import helper_path
        probe=subprocess.run([str(helper_path())],capture_output=True,timeout=10)
        if probe.returncode==0 or probe.stderr!=b'invalid_arguments\n':
            raise RuntimeError('Live Photo helper packaging check failed')
        print('Live Photo helper packaging check passed')
    else:asyncio.run(Engine().run())
