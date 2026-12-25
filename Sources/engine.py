# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""anDrop local interoperability engine. JSON-lines IPC with its native host.
No cloud, saved peer credentials, or USB transport. One transfer at a time.
"""
import asyncio, base64, datetime, errno, hashlib, ipaddress, json, os, re, shutil, signal, socket, ssl, sys, tempfile, time, uuid, zipfile
from pathlib import Path
from peer_metadata import UNION_UUID, XIAOMI_BRANDS, union_metadata, oshare_brands, oshare_vendor, parse_peer_metadata, peer_identifier, oneplus_receiver
from lyra_discovery import XIAOMI_UUID, classify_xiaomi_ble
from honor_discovery import HONOR_UUID, classify_honor_ble
from file_types import offer_mime_type
from android_files import safe_name, validate_archive, create_archive, receive_archive, receive_vivo_union_archive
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
# CoreBluetooth coalesces repeated sightings during a background scan.
# Renew the scan periodically so a later retry can appear in a fresh report.
NEARBY_REFRESH_SECONDS = 120.0
BLE_START_TIMEOUT = 15.0
BLE_RETRY_SECONDS = 5.0
BLE_MAX_RETRY_SECONDS = 120.0
SEND_IDLE_TIMEOUT = 120
SEND_CLEANUP_TIMEOUT = 2.0
SEND_CHUNK_SIZE = 64 * 1024


def _xiaomi_beta():
    return getattr(sys, '_androp_xiaomi_beta', False) is True


def _xiaomi_account_beta():
    return _xiaomi_beta() and getattr(sys, '_androp_xiaomi_account_beta', False) is True


def _lan_beta():
    # Both beta builds use the Lyra picker, sleep handling and diagnostics.
    # Only the multi-vendor hook enables the other experimental transports.
    return _xiaomi_beta() or getattr(sys, '_androp_vendor_beta', False) is True


LANG = 'en'
def t(en,zh): return zh if LANG=='zh' else en

UUID_BASE = '-0000-1000-8000-00805f9b34fb'
def bu(short): return '0000' + short + UUID_BASE
FE35_UUID = bu('fe35')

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
def parse_wire(raw,*,unique=False):
    if not isinstance(raw,str) or len(raw)>131072: raise ValueError('Invalid protocol message')
    head, sep, body = raw.partition('?'); kind,index,name = head.split(':',2)
    if kind not in ('action','ack') or not index.isdecimal(): raise ValueError('Invalid message type')
    if unique and sep and body:
        from union_probe import _unique_object
        obj=json.loads(body,object_pairs_hook=_unique_object)
    else:obj=json.loads(body) if sep and body else {}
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

def send_status_issue(payload,task_id,*,body_written):
    """Return a fixed diagnostic for an unusable status, without peer data."""
    if payload.get('taskId')!=task_id:return 'send_status_wrong_task'
    # JSON true and 1.0 compare equal to the integer success code in Python.
    if type(payload.get('type')) is not int:return 'send_status_invalid_type'
    if payload['type']==1 and not body_written:return 'send_status_early'
    return None

def send_offer_diagnostic(payload,transfer_id,trace=None):
    fields={'wlan','wlan_accept','ip','port','ssid','psk','reuse','key','state','number','type','taskId','id','status','reason'}
    kind=('lan_accepted' if payload.get('wlan_accept') is True else 'lan_rejected') if 'wlan_accept' in payload else ('lan_request' if 'wlan' in payload else 'direct_request' if 'ssid' in payload else 'reuse_request' if 'reuse' in payload else 'other')
    if trace and not trace.first(('offer',kind,trace.attempt)):return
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
    def __init__(self,*args,failure_kind=None):
        super().__init__(*args)
        self.failure_kind=failure_kind


# These are also allowlisted at the Swift report boundary. Never derive these
# labels from the peer's reason string, action name, address or response body.
LOG_MIME=frozenset({
    'text/plain','application/pdf','application/zip','application/vnd.android.package-archive',
    'application/octet-stream','image/jpeg','image/png','image/heic','image/heif','image/webp',
    'image/*','audio/*','video/*','document/*','file/*','*/*','*',
})
LAN_STEPS=frozenset({
    'lyra_kcp','lyra_sync','lyra_negotiate','lyra_key_agree','lyra_service',
    'lyra_proxy','lyra_channel','lyra_express','lyra_stream','lyra_save',
    'prepare','ble_connect','service_9955','read_9954','service_9999','read_9897','write_9896','subscribe_9898',
    'receiver_offer','local_route','listener','wlan_reply','websocket','bandwidth','version',
    'file_offer','approval','thumbnail','http_download','archive','receipt','control',
})
LAN_OUTCOMES=frozenset({
    'start','ok','failed','timeout','declined','cancelled','busy','missing','ambiguous',
    'unsupported','invalid','bad_key','no_cccd','closed','out_of_order','peer_mismatch',
    'task_mismatch','count_mismatch','size_mismatch','no_space','name_rejected','corrupt','manifest_mismatch',
    'headers_only','duplicate','peer_error','other','access_denied','wrong_index','wrong_type','direct_only','catshare',
})

# An optional, unverified hint from the first authorized HTTP download.
# No model inferred from advertisements, device names or app versions. Only
# exact tokens from the project's device / vendor profiles can leave here.
PEER_MODELS=frozenset({'PLG110','PD2224','V2219','I2501i','REDMI K90','Redmi K90'})
_DALVIK_AGENT=re.compile(
    r'Dalvik/2\.1\.0 \(Linux; U; Android ([89]|1[0-9]|20)(?:\.[0-9]{1,2}){0,2}; '
    r'([A-Za-z0-9][A-Za-z0-9._ -]{0,47}) Build/[A-Za-z0-9][A-Za-z0-9._-]{0,47}\)')

def peer_platform_hint(agents):
    if len(agents)!=1:return None
    agent=agents[0]
    if type(agent) is not str or len(agent)>160 or agent.count('Android ')!=1:return None
    match=_DALVIK_AGENT.fullmatch(agent)
    if not match:return None
    fields={'android_major':int(match[1])}
    if match[2] in PEER_MODELS:fields['peer_model']=match[2]
    return fields

class LANTrace:
    """Bound repeated peer-driven events to the first observation per attempt.

    A session has one transfer ID, even when retrying another LAN interface.
    Only this local ID links messages. This class never needs the peer ID.
    """
    def __init__(self,session):
        self.session=session
        self.attempt=None
        self.seen=set()

    def first(self,key):
        if key in self.seen:return False
        self.seen.add(key)
        return True

    def failure(self,step,error):
        # Keep a rejected route or a GATT property mismatch as the last
        # useful reason. Avoid a second generic failure for the same step.
        if any(outcome not in ('start','ok','other') and (step,outcome,self.attempt) in self.seen
               for outcome in LAN_OUTCOMES):return
        self(step,'failed',error=error)

    def __call__(self,step,outcome,*,error=None,http_status=None,idle_ms=None,progress_pct=None):
        if not self.session.get('id') or step not in LAN_STEPS or outcome not in LAN_OUTCOMES:return
        if not self.first((step,outcome,self.attempt)):return
        fields={}
        for key,value,minimum,maximum in (
            ('attempt',self.attempt,1,32),('http_status',http_status,100,599),
            ('idle_ms',idle_ms,0,86400000),('progress_pct',progress_pct,0,100)):
            if type(value) is int and minimum<=value<=maximum:fields[key]=value
        if error is not None:
            fields.update(transfer_failure_fields(error))
        elif _lan_beta():
            kind={'busy':'busy','closed':'disconnected',
                  'timeout':'timeout','no_space':'no_space','access_denied':'permission'}.get(outcome)
            if outcome=='declined' and self.session.get('direction')=='send':
                kind='unreachable' if step=='wlan_reply' else 'peer_declined'
            if outcome=='missing' and step=='local_route':kind='address_unavailable'
            if kind:fields['failure_kind']=kind
        emit('diagnostic',detail='lan_trace',transfer_id=self.session['id'],
             direction=self.session.get('direction'),phase=self.session.get('state'),
             lan_step=step,lan_outcome=outcome,**fields)

    def declaration(self,channel,value,preview=None):
        if not self.session.get('id') or not self.first(('declaration',channel)):return
        category=value if type(value) is str and value in LOG_MIME else 'other'
        fields={}
        if channel=='offer' and self.session.get('direction')=='send':
            fields['preview']=preview if preview in ('image/jpeg','image/png') else 'none'
        emit('diagnostic',detail='file_declaration',transfer_id=self.session['id'],
             direction=self.session['direction'],channel=channel,mime=category,**fields)

    def control(self,code,**fields):
        # control_message already maps arbitrary actions to "other".
        if self.first((code,tuple(fields.values()),self.attempt)):
            emit('diagnostic',detail=code,transfer_id=self.session['id'],phase='negotiate',**fields)


def archive_issue(error):
    # Only exact invariants raised by android_files are recognized. Even on
    # failure the name of a bad ZIP entry must not escape to the report.
    if isinstance(error,PermissionError):return 'access_denied'
    if isinstance(error,OSError) and error.errno==errno.ENOSPC:return 'no_space'
    if isinstance(error,zipfile.BadZipFile):return 'corrupt'
    if isinstance(error,ValueError) and error.args and type(error.args[0]) is str:
        name=error.args[0]
        if name in ('Unsafe archive path','Unsupported file name','Too many files with the same name',
                    'Unsupported Android storage label','Ambiguous Android storage labels',
                    'Android storage labels require approved file names','Invalid MediaStore label'):return 'name_rejected'
        if name in ('ZIP contents differ from the approved file list','ZIP name differs from the approved file list',
                    'ZIP order differs from the approved file list'):return 'manifest_mismatch'
        if name=='File count mismatch':return 'count_mismatch'
        if name in ('File size mismatch','Unexpected file size','Incomplete file','Transfer exceeds declared size'):return 'size_mismatch'
        if name in ('Saved file readback mismatch','ZIP local/central metadata mismatch','Invalid vivo peer file CRC',
                    'ZIP data mismatch','ZIP file size mismatch','Invalid local ZIP header'):return 'corrupt'
    return 'failed'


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


# Only fixed class names and bounded codes may cross the reporting boundary.
# Huawei's send worker uses the same projection for its private state file.
_FAILURE_CLASSES=(
    TimeoutError, PermissionError, FileNotFoundError, ConnectionRefusedError,
    ConnectionAbortedError, ConnectionResetError, BrokenPipeError, ConnectionError,
    ServerFingerprintMismatch, ClientSSLError, ssl.SSLError, WSServerHandshakeError,
    ClientConnectorError, ClientConnectionError, OSError, zipfile.BadZipFile,
    TransferError, UnicodeDecodeError, ValueError, TypeError)
_FAILURE_NAMES=frozenset(cls.__name__ for cls in _FAILURE_CLASSES) | {
    'ClientConnectionResetError','ClientOSError','ClientPayloadError','ServerDisconnectedError',
    'ServerTimeoutError','ConnectionTimeoutError','SocketTimeoutError','BleakError','BleakDBusError'}
_ERRNO_KINDS={
    errno.EPERM:'permission',errno.EACCES:'permission',errno.EROFS:'permission',
    errno.ECONNREFUSED:'refused',errno.EHOSTUNREACH:'unreachable',errno.ENETUNREACH:'unreachable',
    errno.EHOSTDOWN:'unreachable',
    errno.ECONNABORTED:'disconnected',errno.ECONNRESET:'disconnected',errno.EPIPE:'disconnected',
    errno.ENOTCONN:'disconnected',errno.ENETRESET:'disconnected',errno.ETIMEDOUT:'timeout',
    errno.EADDRINUSE:'port_in_use',errno.EADDRNOTAVAIL:'address_unavailable',
    errno.ENETDOWN:'network_down',errno.ENOSPC:'no_space',errno.EDQUOT:'no_space',errno.EBUSY:'busy',
    errno.EIO:'io'}

def failure_codes(name,number=None):
    """Classify both local errors and untrusted worker metadata without echoing arbitrary values."""
    if type(name) is not str or name not in _FAILURE_NAMES:name='OtherError'
    fields={'error_type':name}
    if name in ('SSLError','ServerFingerprintMismatch','ClientSSLError'):
        kind='tls'  # SSL error codes overlap POSIX errno (including EPERM).
    else:
        if type(number) is int and -65535<=number<=65535:fields['errno']=number
        kind=_ERRNO_KINDS.get(fields.get('errno'))
        if name.endswith('TimeoutError'):kind='timeout'
        elif not kind:
            if name=='PermissionError':kind='permission'
            elif name=='ConnectionRefusedError':kind='refused'
            elif name in ('ConnectionAbortedError','ConnectionResetError','BrokenPipeError',
                          'ClientConnectionResetError','ServerDisconnectedError'):kind='disconnected'
            elif name in ('ValueError','UnicodeDecodeError','BadZipFile','WSServerHandshakeError',
                          'ClientPayloadError'):kind='protocol'
            elif name in ('OSError','ClientOSError','FileNotFoundError'):kind='io'
    if _lan_beta():fields['failure_kind']=kind or 'other'
    return fields

def transfer_failure_fields(error,*,connection=None):
    # Retry policy still consumes connection_error_fields alone, independently
    # of the beta classifier. Never inspect endpoint strings or error reprs.
    name=type(error).__name__
    if name not in _FAILURE_NAMES:
        name=next((cls.__name__ for cls in _FAILURE_CLASSES if isinstance(error,cls)),'OtherError')
    beta=_lan_beta()
    info=connection if connection is not None else connection_error_fields(error) if beta else {}
    fields=failure_codes(name,info.get('errno',getattr(error,'errno',None)))
    if beta and isinstance(error,TransferError) and error.failure_kind in (
            'no_space','busy','unreachable','address_unavailable','peer_declined','protocol'):
        fields['failure_kind']=error.failure_kind
    issue=info.get('connection_issue')
    if issue and (connection is not None or issue!='errno_unavailable'):
        fields['connection_issue']=issue
        if beta and issue in ('local_address_family_mismatch','interface_unavailable'):
            fields['failure_kind']='address_unavailable'
    return fields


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
                diagnostic('receive_connect_interrupted',**transfer_failure_fields(error,connection=fields))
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
        diagnostic('receive_route_wait',mode='lan',**transfer_failure_fields(error,connection=fields))
        await asyncio.sleep(OPPO_ROUTE_GRACE_SECONDS)
        diagnostic('receive_route_expired',mode='lan')
        raise


async def unpack(archive_path, destination, count, total, progress):
    destination=Path(destination).resolve(strict=True)
    if not destination.is_dir(): raise ValueError('Save folder is unavailable')
    if shutil.disk_usage(destination).free < total+16*1024*1024: raise TransferError(t('Not enough free disk space.','磁盘空间不足。'),failure_kind='no_space')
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
        while chunk:=source.read(SEND_CHUNK_SIZE):
            await response.write(chunk);sent+=len(chunk);progress(sent,total)
    await response.write_eof()
    return total

def ble_failure_code(error):
    """Only public error categories; never serialize backend text or addresses."""
    from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason as Reason, BleakError
    if isinstance(error,BleakBluetoothNotAvailableError):
        if error.reason in (Reason.DENIED_BY_USER,Reason.DENIED_BY_SYSTEM,Reason.DENIED_BY_UNKNOWN):
            return 'ble_failure_denied'
        if error.reason in (Reason.NO_BLUETOOTH,Reason.NO_BLE_CENTRAL_ROLE):
            return 'ble_failure_unsupported'
        if error.reason==Reason.POWERED_OFF:return 'ble_failure_powered_off'
        return 'ble_failure_unavailable'
    if isinstance(error,PermissionError):return 'ble_failure_denied'
    if isinstance(error,TimeoutError):return 'ble_failure_timeout'
    if isinstance(error,NotImplementedError):return 'ble_failure_unsupported'
    if isinstance(error,OSError):
        if error.errno in (errno.EBUSY,errno.EALREADY,errno.EINPROGRESS,errno.EADDRINUSE):
            return 'ble_failure_busy'
        if error.errno in (errno.ENODEV,errno.ENXIO,errno.ENETDOWN):
            return 'ble_failure_unavailable'
        if error.errno in (errno.ENOTSUP,errno.EPROTONOSUPPORT):
            return 'ble_failure_unsupported'
    if isinstance(error,BleakError):return 'ble_failure_unavailable'
    return 'ble_failure_other'


class Engine:
    def __init__(self):
        self.trusted_only=False;self.trusted_ids=set();self.auto_accept_trusted=True
        self.destination=str(Path.home()/'Downloads');self.name='anDrop Mac';self.keys=Keys();self.session=None
        self.scanner=None;self.scan_token=None;self.devices={};self.peers={};self.decisions={};self.scan_enabled=True;self.discovering=False;self.jobs=set()
        self.scan_facts=set();self.brand_hints={}
        self.picker_token=object()
        self.huawei_sender_at=None
        self._observe_enabled=False
        self._observer_sleep=False
        self._observer_handoffs=0
        self._receive_observer=None
        self._wake_scan=asyncio.Event()
        self.outgoing={}
        self._send_disconnects={}
        self.lan_check=None
        self.trial=None
        self.destination_access=None
        self.huawei_enabled=True
        self._huawei_start_pending=False
        self.union_candidates=None
        self.vivo=None
        self.vivo_requester=None
        self.native_discovery=None
        self.lyra_receiver=None
        self.xiaomi_binding=None
        if _xiaomi_account_beta():
            # Even without a host channel, never select accountless Lyra.
            from lyra_account_binding import XiaomiBinding
            self.xiaomi_binding=XiaomiBinding(self,emit)
        # Only isolated interoperability tests may inject a DirectReceiver.
        # The 9955 handoff has no verified sender brand before Wi-Fi changes.
        self.direct=None
        if getattr(sys,'_androp_vendor_beta',False) is True:
            from union_sender import UnionCandidates
            from vivo_native import VivoReceiver
            from vivo_request import VivoRequester
            self.union_candidates=UnionCandidates(ttl=PEER_TTL)
            self.vivo=VivoReceiver(self,emit,searching=self._picker_search)
            self.vivo_requester=VivoRequester(self.vivo,emit)
        from huawei_runtime import HuaweiRuntime
        self.huawei=HuaweiRuntime(self,emit)
    def launch(self,coro):
        task=asyncio.create_task(coro);self.jobs.add(task);task.add_done_callback(self.jobs.discard);return task
    def read_state(self):
        self._sync_receive_observer()
        emit('ble_read',uuid='9898',value={'state':1 if self.busy else 0,'key':self.keys.public,'version':'10014','isFast':0,'pv':4})
    @property
    def busy(self):
        return bool(self.session or self.outgoing)
    def start_outgoing(self,s,peer_id):
        # Reserve before the first await so concurrent commands cannot duplicate
        # a destination or steal a receive session. Each sender owns its keys,
        # sockets, archive and cancellation task.
        if (self.session or s['id'] in self.outgoing or any(
                x['peer_id']==peer_id or (s.get('radio') and s['radio']==x.get('radio'))
                for x in self.outgoing.values())):
            return False
        s['peer_id']=peer_id;s['task']=asyncio.current_task()
        self.outgoing[s['id']]=s;self.read_state();return True
    def notify(self,value,central=None):
        data=value if isinstance(value,str) else json.dumps(value,separators=(',',':'))
        emit('ble_notify',uuid='9895',data=base64.b64encode(data.encode()).decode(),central=central)
    def update(self,session,state,**kwargs):
        session['state']=state
        if 'trial_progress' in session:
            session['trial_progress'](state)
            return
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
    async def approve_receive(self,s,metadata,*,timeout=28,validated_files: tuple[tuple[str,int], ...]=()):
        if s.get('protocol')=='huawei':
            # Set only by the receive handshake after proving possession of the
            # peer RSA key. Discovery names, IPs and senderId never authorize it.
            identity=valid_trust_identifier(s.get('device_identifier'))
            if not identity or not identity.startswith('huawei-key:'):identity=None
        elif s.get('protocol') in ('vivo_pc','direct','lyra'):
            # The discovery request, address and TLS leaf for this one
            # connection cannot authorize a persistent or automatic receipt.
            identity=None
        else:identity=sender_identifier(metadata.get('senderId'))
        if identity:s['device_identifier']=identity
        def enabled():
            if s.get('protocol')=='huawei':return self.huawei_enabled
            if s.get('protocol') in ('vivo_pc','direct','lyra'):
                return (self.scan_enabled and not self._observer_sleep and not self.trusted_only
                        and not s.get('cancel_requested') and self.session is s)
            return self.scan_enabled
        if not enabled() or not self.may_receive(s['central'],identity):
            emit('diagnostic',detail='receive_untrusted_sender',transfer_id=s.get('id'))
            return False
        # Match the transfer identity, never the display name, discovery ID or
        # legacy Bluetooth address. This applies independently of receive scope.
        if self.auto_accept_trusted and identity and identity in self.trusted_ids:
            return self.session is s
        request=dict(count=s['count'],name=str(metadata.get('fileName',t('Files','文件')))[:240],
                     total=int(metadata['totalSize']))
        # Only the two receivers supply validated manifest pairs. Never pull
        # a list from peer metadata or retain it on the transfer session.
        if (s.get('direction')=='receive' and s.get('protocol') in ('lyra','vivo_pc')
                and type(validated_files) is tuple and 1<len(validated_files)==request['count']
                and validated_files[0][0]==request['name']
                and sum(size for _,size in validated_files)==request['total']):
            request['offeredFiles']=[[name,size] for name,size in validated_files]
        future=asyncio.get_running_loop().create_future();self.decisions[s['id']]=future
        self.update(s,'request',**request)
        try:accepted=await asyncio.wait_for(future,timeout)
        except TimeoutError:
            if s.get('protocol')!='huawei':LANTrace(s)('approval','timeout')
            accepted=False
        finally:self.decisions.pop(s['id'],None)
        return bool(accepted and self.session is s and enabled() and self.may_receive(s['central'],identity))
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
                        elif target=='brand':value=oshare_vendor(value) or value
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
                LANTrace(s)('local_route','unsupported')
                self.notify('cancel',central);self.update(s,'failed',detail=t('The other device requested a direct Wi-Fi connection that is not reachable from this Mac. Disconnect its other interconnect session and try again.','对方请求的 Wi-Fi 直连网络无法从此 Mac 访问。请断开对方与其他设备的互联后重试。'));await self.reset(s)
    async def replace_receive_route(self,s,host,port,is_lan):
        async with s.setdefault('route_lock',asyncio.Lock()):
            if self.session is not s or s.get('channel_established'):return
            route=(host,port)
            mode='lan' if is_lan else 'direct'
            # The LAN hint can resolve a direct offer to the previous endpoint.
            switch_to_direct=(s.get('route_mode')=='lan' and not is_lan and oshare_vendor(s.get('brand'))=='OPPO')
            if s.get('route')==route and not switch_to_direct:return
            try:local=local_endpoint(host,port)
            except Exception as error:
                LANTrace(s)('local_route','failed',error=error)
                raise
            if s.get('route_changes',0)>=4:
                LANTrace(s)('local_route','unsupported')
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
                emit('diagnostic',detail='receive_endpoint_replaced',transfer_id=s['id'])
            if self.session is not s or s.get('cancel_requested'):return
            s['route_mode']=mode
            s['route']=route;s['route_changes']=s.get('route_changes',0)+1;s['local_address']=local
            emit('diagnostic',detail='receive_network_offer',transfer_id=s['id'],mode=mode)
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
                emit('diagnostic',detail='receive_udp_probe_unavailable',transfer_id=s['id'],phase='bind',**transfer_failure_fields(error))
            s['route_udp']=udp
            if is_lan:self.notify({'wlan':'wlan','wlan_accept':True,'ip':s['keys'].encrypt(local)},s['central'])
            s['task']=self.launch(self.receive(s,host,port,udp))

    async def expire_receive_offer(self,s,central):
        await asyncio.sleep(15)
        if self.session is s and s.get('state') in ('verifying','connecting') and 'task' not in s:
            LANTrace(s)('receiver_offer','timeout')
            self.notify('cancel',central);self.update(s,'failed',detail=t('The other device did not finish network negotiation. Keep sharing open and check whether another interconnect session is using the connection.','对方未完成网络协商。请保持互传页面打开，并检查是否有其他设备互联正在占用连接。'));await self.reset(s)
    async def receive(self,s,host,port,udp,*,union=False,vivo_union=False,honor_union=False,trial_certificate=None):
        direct=s.get('protocol')=='direct'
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
        trace=LANTrace(s)
        trace.attempt=s.get('route_changes')
        def diagnostic(code,**fields):
            if code=='receive_connect_attempt':
                s['connect_attempt']=fields['attempt']
            if code in ('receive_connect_interrupted','receive_route_wait','receive_route_expired'):
                fields.update(attempt=s.get('connect_attempt'),mode=s.get('route_mode'))
            emit('diagnostic',detail=code,transfer_id=s['id'],phase=phase,**fields)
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
                if error:fields.update(transfer_failure_fields(error))
                emit('diagnostic',detail='receive_udp_probe_result',transfer_id=s['id'],phase='bandwidth',**fields)
                if not probe_bytes:
                    emit('diagnostic',detail='receive_udp_probe_unavailable',transfer_id=s['id'],phase='bandwidth')
                return speed
            finally:
                if not bw.done():bw.cancel()
                await asyncio.gather(bw,return_exceptions=True)
        try:
            self.update(s,'verifying')
            if honor_union and (not union or vivo_union):
                raise ValueError('Invalid Union trial profile')
            if trial_certificate is not None:
                if not union or type(trial_certificate) is not bytes or len(trial_certificate)!=32:
                    raise ValueError('Invalid trial certificate digest')
                context=Fingerprint(trial_certificate)
            else:
                context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);context.check_hostname=False;context.verify_mode=ssl.CERT_NONE
            timeout=ClientTimeout(total=None,sock_connect=8,sock_read=35)
            local=udp.getsockname()[0] if udp else s['local_address']
            if direct:
                from direct_receive import client_options
                factory,options=client_options(s,host,port)
            else:
                factory,options=client_socket_factory(local),{}
            connector=TCPConnector(local_addr=(local,0),socket_factory=factory,force_close=direct)
            async with ClientSession(timeout=timeout,trust_env=False,connector=connector,**options) as client:
                async with await connect_receive_route(s,lambda: client.ws_connect(f'https://{host}:{port}/websocket',ssl=context,max_msg_size=131072),diagnostic) as ws:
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
                        first=control_message(pending,trace.control,unique=direct) if pending is not None else None
                        # Only the legacy route may require an implicit bandwidth ACK.
                        # A Union peer's action:0:versionNegotiation can arrive later.
                        if not (union or vivo_union) and (first is None or first[0]!='action' or
                                first[2] not in ('wlanBandwidth','versionNegotiation','sendRequest')):
                            speed=await sample
                            await ws.send_str(wire('ack',0,'wlanBandwidth',{'speed':f'{speed:.2f}'}))
                        if first is None:first=control_message(await first_message,trace.control,unique=direct)
                        while True:
                            kind,index,name,p=first if first is not None else control_message(await ws.receive(),trace.control,unique=direct)
                            first=None
                            if kind!='action':continue
                            if name=='wlanBandwidth':
                                speed=await sample
                                await ws.send_str(wire('ack',index,name,{'speed':f'{speed:.2f}'}))
                            elif name=='versionNegotiation':
                                await ws.send_str(wire('ack',index,name,{'version':1,'threadLimit':1}))
                                trace('version','ok')
                            elif name=='sendRequest':break
                            else:await ws.send_str(wire('ack',index,name))
                    trace.declaration('offer',p.get('mimeType'))
                    if direct:
                        # The initial direct group has no file metadata. Do not
                        # use a name or a sender ID from an unverified network
                        # to authorize saving anything.
                        if (type(p.get('fileCount')) is not int or not 1<=p['fileCount']<=10000
                                or type(p.get('totalSize')) is not int or not 0<=p['totalSize']<2**63
                                or not isinstance(p.get('fileName'),str) or not p['fileName'].isprintable()
                                or safe_name(p['fileName'])!=p['fileName']):
                            trace('file_offer','invalid')
                            raise ValueError('Invalid phone file metadata')
                        s['count']=p['fileCount']
                    try:count=int(p.get('fileCount',0));size=int(p.get('totalSize',-1))
                    except (TypeError,ValueError,OverflowError):
                        trace('file_offer','wrong_type')
                        raise
                    # HnNearby sends id alone. Other Union peers send the same
                    # value in both fields. Never approve an ambiguous offer.
                    taskid=p.get('id','')
                    if not union:taskid=str(taskid)
                    elif not isinstance(taskid,str) or not taskid.isprintable() or p.get('taskId',taskid)!=taskid:
                        trace('file_offer','task_mismatch')
                        raise ValueError('Invalid Union task ID')
                    if count!=s['count'] or size<0 or len(taskid)>256 or not taskid:
                        trace('file_offer','count_mismatch' if count!=s['count'] else 'size_mismatch' if size<0 else 'invalid')
                        raise ValueError('Invalid transfer metadata')
                    trace('file_offer','ok')
                    if not await self.approve_receive(s,p):
                        # HnNearby distinguishes refusals and disk errors by
                        # exact reason strings. Keep the legacy OPPO reply.
                        reason='user refuse' if honor_union or direct else 'declined'
                        trace('approval','declined')
                        await ws.send_str(wire('action',101,'status',{'taskId':taskid,'type':3,'reason':reason}))
                        if not direct:self.notify('3',s['central'])
                        self.update(s,'declined');return
                    if shutil.disk_usage(self.destination).free<size*2+16*1024*1024:
                        trace('archive','no_space')
                        if honor_union:
                            await ws.send_str(wire('action',101,'status',{'taskId':taskid,'type':2,'reason':'no enough space'}))
                        raise TransferError(t('Not enough free disk space.','磁盘空间不足。'),failure_kind='no_space')
                    await ws.send_str(wire('ack',index,name));self.update(s,'transferring',name=str(p.get('fileName',t('Files','文件')))[:240],count=count,total=size,completed=0)
                    phase='download';diagnostic('receive_download_start')
                    with tempfile.TemporaryDirectory(prefix='anDrop-',dir=self.destination) as td:
                        archive=Path(td)/'incoming.zip'
                        async with client.get(f'https://{host}:{port}/download',params={'taskId':taskid},ssl=Fingerprint(fingerprint)) as response:
                            trace('http_download','start' if response.status==200 else 'peer_error',http_status=response.status)
                            if response.status!=200 or (direct and response.headers.get('Content-Encoding','identity')!='identity'):raise TransferError(t('Could not download files from the other device.','无法从对方设备下载文件。'),failure_kind='protocol')
                            chunks=response.content.iter_chunked(1024*1024)
                            args=(chunks,archive,self.destination,count,size,lambda n,t:self.progress(s,n,t),saved)
                            # Only the dedicated peer trial selects this format. Never infer
                            # it from a sender name, advertisement or a failed ZIP download.
                            try:
                                if vivo_union:
                                    await receive_vivo_union_archive(*args,expected_name=p.get('fileName'))
                                elif direct and count==1:
                                    await receive_archive(*args,expected_name=p['fileName'])
                                else:
                                    await receive_archive(*args)
                            except Exception as error:
                                if isinstance(error,(ClientConnectionError,TimeoutError)):
                                    trace('http_download','timeout' if isinstance(error,TimeoutError) else 'closed',error=error)
                                else:trace('archive',archive_issue(error),error=error)
                                raise
                            trace('archive','ok')
                        phase='save';diagnostic('receive_save_start')
                    # The last progress callback may have cancelled this task.
                    # A buffered WebSocket write can run without suspending,
                    # so deliver pending cancellation before reporting success.
                    await asyncio.sleep(0)
                    if s.get('cancel_requested'):
                        raise asyncio.CancelledError
                    await ws.send_str(wire('action',100,'status',{'taskId':taskid,'id':taskid,'type':1,'reason':'ok'}))
                    trace('receipt','start')
                    if trial_certificate is not None:
                        # Link Lab controls both ends. Require the exact final
                        # acknowledgement there, without tightening legacy peers.
                        receipt=control_message(await asyncio.wait_for(ws.receive(),2),trace.control)
                        if receipt != ('ack',100,'status',{}):
                            trace('receipt','invalid')
                            raise ValueError('Unexpected trial acknowledgement')
                        trace('receipt','ok')
                    else:
                        # The legacy sender's final ACK is advisory. Observe the
                        # frame without making its absence a delivery failure.
                        try:reply=await asyncio.wait_for(ws.receive(),2)
                        except TimeoutError:trace('receipt','timeout')
                        else:
                            try:head=control_message(reply,trace.control)[:3]
                            except Exception:
                                trace('receipt','closed' if getattr(reply,'type',None) in (WSMsgType.CLOSE,WSMsgType.CLOSED,WSMsgType.CLOSING) else 'invalid')
                            else:trace('receipt','ok' if head==('ack',100,'status') else 'other')
                    saved=await materialize_received(saved,diagnostic)
                    self.complete_received_files(s,saved,count,size)
                    # WebSocket close may wait for the peer for ten seconds.
                    # Saved, acknowledged files no longer reserve the receiver:
                    # publish fresh idle GATT state before that cleanup begins.
                    if not direct:await self.reset(s)
        except asyncio.CancelledError:
            if asyncio.current_task() in s.get('superseded_tasks',()):return
            if s.get('state')=='complete':return
            if ws and not ws.closed:
                try:await ws.send_str(wire('action',101,'status',{'taskId':taskid,'type':3,'reason':'user interrupt'}))
                except Exception:pass
            if not direct:self.notify('cancel',s['central'])
            self.update(s,'cancelled',files=saved)
        except Exception as e:
            # A completed channel's cleanup must never cancel a newer offer.
            if s.get('state')=='complete':return
            if isinstance(e,WSServerHandshakeError):trace('websocket','peer_error',http_status=e.status)
            diagnostic('receive_failed',**transfer_failure_fields(e,connection=connection_error_fields(e)))
            if not direct:self.notify('cancel',s['central'])
            self.update(s,'failed',detail=transfer_error_detail(e),files=saved)
        finally:
            tasks=[task for task in (bw,sample,first_message) if task is not None]
            for task in tasks:
                if not task.done():task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            if udp:udp.close()
            if not direct and asyncio.current_task() not in s.get('superseded_tasks',()):await self.reset(s)
    def scan_diagnostic(self,code):
        if self.native_discovery is not None and code.startswith(('lan_vivo_', 'lan_honor_')):
            self.native_discovery.notice(code)
        # One fixed observation per kind per chooser session, including retries.
        if code not in self.scan_facts:
            self.scan_facts.add(code)
            emit('diagnostic',detail=code,phase='discovery')
    def reset_scan_session(self):
        self.picker_token=object()
        self.scan_token=None
        self.scan_facts=set()
        self.clear_peers()
    def clear_peers(self):
        self.brand_hints.clear()
        if self.union_candidates is not None:self.union_candidates.clear()
        self.huawei_sender_at=None
        self.peers.clear();self.devices.clear();emit('peers',peers=[],xiaomi_union_visible=False,brand_hints=[])
    def prune_peers(self):
        now=time.monotonic()
        self.brand_hints={brand:last for brand,last in self.brand_hints.items() if now-last<PEER_TTL}
        if self.huawei_sender_at is not None and now-self.huawei_sender_at>=PEER_TTL:
            self.huawei_sender_at=None
        for identifier in list(self.peers):
            if now-self.peers[identifier]['last']>=PEER_TTL:
                self.peers.pop(identifier,None);self.devices.pop(identifier,None)
    def publish_peers(self):
        self.prune_peers()
        hints=sorted(self.brand_hints) if self.scan_enabled and self.discovering else []
        sender=(self.huawei_sender_at is not None and self.scan_enabled and self.discovering and self.huawei_enabled)
        union=[];signals=[]
        if self.union_candidates is not None and self.scan_enabled and self.discovering:
            union=self.union_candidates.rows()
        if self.native_discovery is not None and self.scan_enabled and self.discovering:
            union=self.native_discovery.rows()+[row for row in union if row['brand'] not in XIAOMI_BRANDS]
            signals=self.native_discovery.signals()
        if self.huawei_enabled and self.discovering and self.huawei.onehop_visible() is True:
            signals=[*signals,'huawei_onehop']
        # These local-only rows can request PC connection, never send files.
        vivo_rows=self.vivo.rows() if self.vivo and self.scan_enabled and self.discovering else []
        emit('peers',peers=[{k:v for k,v in p.items() if k in ('id','name','brand','kind')} for p in self.peers.values()] + union
             + (self.huawei.visible_peers() if self.huawei_enabled and self.discovering else []),
             xiaomi_union_visible=not XIAOMI_BRANDS.isdisjoint(hints),brand_hints=hints,
             **({'lan_signals':signals} if signals else {}),
             **({'vivo_requests':vivo_rows} if vivo_rows else {}),
             **({'huawei_sender_visible':True} if sender else {}))
    def discovered(self,device,ad):
        if not self.scan_enabled or not self.discovering:return
        uuids=getattr(ad,'service_uuids',())
        data=ad.service_data
        manufacturer=getattr(ad,'manufacturer_data',None) or {}
        nearby=()
        if self.huawei_enabled and (FE35_UUID in data or 0x027D in manufacturer):
            nearby=self.huawei.nearby(manufacturer.get(0x027D), service=data.get(FE35_UUID),
                                      listed=FE35_UUID in uuids)
        xiaomi=classify_xiaomi_ble(uuids,data,getattr(ad,'local_name',None),manufacturer)
        if xiaomi:
            self.scan_diagnostic(xiaomi)
        honor=classify_honor_ble(uuids,getattr(ad,'local_name',None))
        if honor:
            self.scan_diagnostic(honor)
        union,brand=union_metadata(uuids,data)
        if self.union_candidates is not None:
            self.union_candidates.observe(device,ad)
            if union and getattr(device,'address',None):self.revoke_endpoint(device)
        hints=oshare_brands(uuids,data)
        if brand:hints.add(brand)
        if union:
            self.scan_diagnostic('ble_union_partial' if union=='partial' else 'ble_union_full')
            if union=='xiaomi':
                self.scan_diagnostic('ble_union_xiaomi')
        oneplus=bu('8181') in uuids
        other_format=(xiaomi or honor or union or oneplus or bu('6667') in uuids or bu('8182') in uuids
                      or FE35_UUID in uuids or FE35_UUID in data or nearby)
        classic=bu('3333') in data and (not other_format or bu('3333') in uuids)
        if classic:
            raw=data[bu('3333')]
            identity=raw.decode('ascii') if isinstance(raw,bytes) and raw.isascii() else ''
            fields=identity.split('-')
            if len(identity)<14 or len(fields)<2 or fields[1] not in ('r','sr'):
                self.revoke_endpoint(device)
                return
            identifier=peer_identifier(identity,device.address)
            metadata=parse_peer_metadata(identity)
            # Keep the profile check even if another hint suppresses the logo
            # or the receiver has no usable ID. This flag stays in the engine.
            if metadata.get('brand')=='realme':metadata['_strict_gatt']=True
            if hints and hints!={metadata.get('brand')}:
                metadata.pop('brand',None)
            self.scan_diagnostic('ble_3333_receiver')
        else:
            identity=None
            if oneplus and not union and hints=={'OnePlus'} and not any(
                    bu(key) in uuids or bu(key) in data for key in ('3333','6667','8182')):
                identity=oneplus_receiver(data.get(bu('8181')),data.get(bu('3334')))
            if not identity:
                if oneplus and bu('8181') in data:
                    self.revoke_endpoint(device,oneplus_only=True)
                if len(hints)==1 and None not in hints:
                    self.brand_hints[hints.pop()]=time.monotonic()
                return
            identifier='oneplus11:'+identity[:12].lower()
            metadata={**parse_peer_metadata(identity),'brand':'OnePlus'}
            self.scan_diagnostic('ble_8181_receiver')
        name=data.get(bu('3334'),b'').decode(errors='replace').strip('\0') or ad.local_name or 'Android'
        # An endpoint changing profiles must not remain selectable twice.
        for key,value in list(self.devices.items()):
            if value.address==device.address and key!=identifier:
                self.devices.pop(key,None);self.peers.pop(key,None)
        self.devices[identifier]=device;self.peers[identifier]={'id':identifier,'name':name[:100],'last':time.monotonic(),**metadata}
    def revoke_endpoint(self,device,*,oneplus_only=False):
        removed=[key for key,value in self.devices.items() if value.address==device.address
                 and (not oneplus_only or key.startswith('oneplus11:'))]
        for key in removed:self.devices.pop(key,None);self.peers.pop(key,None)
        if removed:self.publish_peers()
    def discovery_callback(self,token):
        def found(device,ad):
            if self.scan_token is token:self.discovered(device,ad)
        return found
    def nearby_callback(self,token):
        def found(company, *, service=None, split=False, has_hash=False, connectable=None):
            if (self.scan_token is token and self.scan_enabled and self.discovering
                    and self.huawei_enabled):
                if has_hash:
                    self.scan_diagnostic('ble_nearby_hash_shape')
                if connectable is not None:
                    self.scan_diagnostic('ble_nearby_connectable' if connectable else 'ble_nearby_nonconnectable')
                if split:
                    self.scan_diagnostic('ble_nearby_split')
                if company is not None or service is not None:
                    self.huawei.nearby(company, service=service, before_filter=True)
        return found
    def _picker_search(self):
        if self.native_discovery is not None:
            return self.native_discovery.searching()

    def _may_observe_receiver(self):
        return (self._observe_enabled and self.scan_enabled and self.huawei_enabled
                and not self._observer_sleep and not self._observer_handoffs
                and not self.discovering and not self.busy
                and (not self.lan_check or self.lan_check.done())
                and (not self.trial or not self.trial.job or self.trial.job.done()))

    def _sync_receive_observer(self,completed=None,*,rescan=False,file_handoff=False):
        if getattr(sys,'_androp_vendor_beta',False) is True:
            self.huawei.sync_nearby_visibility()
        if self.direct is not None:self.direct.sync()
        if self.native_discovery is not None:self.native_discovery.sync(rescan=rescan,file_handoff=file_handoff)
        if self.lyra_receiver is not None:self.lyra_receiver.sync()
        if self.vivo is not None:
            self.vivo.sync(enabled=self._may_observe_receiver() and not self.trusted_only)
        if self.vivo_requester is not None:self.vivo_requester.sync()
        if (self.session and self.session.get('protocol') in ('vivo_pc','direct','lyra') and
                (self._observer_sleep or self.trusted_only or not self.scan_enabled or not self.huawei_enabled)):
            self._cancel_unverified(self.session)
        task=self._receive_observer
        if task and not task.done() and not task.cancelling() and not self._may_observe_receiver():
            task.cancel()
        self._wake_scan.set()

    async def _yield_receive_observer(self):
        # Wait for CoreBluetooth to unregister the callback before launching
        # a separate foreground diagnostic. Hold off renewal during cleanup.
        task=self._receive_observer
        if task and not task.done():
            self._observer_handoffs+=1
            try:
                self._sync_receive_observer()
                await asyncio.gather(task,return_exceptions=True)
            finally:
                self._observer_handoffs-=1
                self._wake_scan.set()

    async def _wait_receive_refresh(self,scanner):
        # Bleak 3.0.2's macOS delegate signals central state changes. This
        # scanner has no connected clients and can wait without radio polling.
        # Other backends still get a fresh scan at the renewal boundary.
        manager=getattr(getattr(scanner,'_backend',None),'_manager',None)
        changed=getattr(manager,'did_update_state_event',None)
        try:
            async with asyncio.timeout(NEARBY_REFRESH_SECONDS) as refresh:
                if not isinstance(changed,asyncio.Event):
                    await asyncio.Future()
                while True:
                    await changed.wait()
                    await manager.wait_until_ready()
                    changed.clear()
        except TimeoutError:
            if not refresh.expired():raise

    async def _observe_huawei_receiver(self):
        # Beta only, never publish peers, trigger LAN replies or attempt GATT.
        # The background scanner coalesces duplicates. Rotate its callback
        # token on renewal so late advertisements cannot leak into a new scan.
        task=asyncio.current_task()
        active=None
        announced=False
        last_failure=None
        retry=BLE_RETRY_SECONDS
        def current(owner):
            return (active is owner and self._receive_observer is task and not task.cancelling()
                    and not task.done() and self._may_observe_receiver())
        try:
            while self._may_observe_receiver():
                active=object()
                facts=set()
                def observe(code,owner=active):
                    if current(owner) and code not in facts:
                        facts.add(code)
                        emit('diagnostic',detail=code,phase='discovery')
                def shape(value,owner=active):
                    if current(owner):
                        emit('diagnostic',detail='ble_nearby_shape',phase='discovery',ble_shape=value)
                try:
                    from discovery import LiveScannerCoreBluetooth
                    async with asyncio.timeout(BLE_START_TIMEOUT) as startup:
                        async with BleakScanner(backend=LiveScannerCoreBluetooth,service_uuids=[FE35_UUID],
                                                nearby_diagnostic=observe,nearby_shape=shape) as scanner:
                            startup.reschedule(None)
                            if not announced:
                                observe('ble_nearby_listening')
                                announced=True
                            last_failure=None
                            retry=BLE_RETRY_SECONDS
                            await self._wait_receive_refresh(scanner)
                except Exception as error:
                    if not current(active):return
                    if announced:
                        emit('diagnostic',detail='ble_nearby_listen_end',phase='discovery')
                        announced=False
                    failure=ble_failure_code(error)
                    if failure!=last_failure:
                        observe('ble_nearby_listen_failed')
                        observe(failure)
                        last_failure=failure
                    active=None
                    await asyncio.sleep(retry)
                    retry=min(BLE_MAX_RETRY_SECONDS,retry*2)
                finally:
                    active=None
        finally:
            if announced:emit('diagnostic',detail='ble_nearby_listen_end',phase='discovery')

    async def scanning(self):
        while True:
            if not self.scan_enabled or not self.discovering or self._observer_sleep:
                if not _xiaomi_beta() and self._may_observe_receiver():
                    # One radio owner. Finish shutdown, including cancellation
                    # during a permission prompt, before opening the picker scan.
                    self._receive_observer=asyncio.create_task(self._observe_huawei_receiver())
                    try:
                        await asyncio.gather(self._receive_observer,return_exceptions=True)
                    finally:
                        self._receive_observer=None
                else:
                    self._wake_scan.clear()
                    await self._wake_scan.wait()
                continue
            self.clear_peers()
            token=object();self.scan_token=token
            session=self.scan_facts
            found=self.discovery_callback(token)
            beta=_lan_beta()
            vendor=getattr(sys,'_androp_vendor_beta',False) is True
            try:
                options={}
                if sys.platform=='darwin':
                    from discovery import LiveScannerCoreBluetooth
                    options['backend']=LiveScannerCoreBluetooth
                    if vendor:
                        def record_vivo(code,owner=token):
                            if self.scan_token is owner and self.scan_enabled and self.discovering:
                                self.scan_diagnostic(code)
                        options['vivo_diagnostic']=record_vivo
                    if self.huawei_enabled:
                        options['nearby_callback']=self.nearby_callback(token)
                        if vendor:
                            def record(code,owner=token):
                                if (self.scan_token is owner and self.scan_enabled and self.discovering
                                        and self.huawei_enabled):
                                    self.scan_diagnostic(code)
                            def shape(value,owner=token):
                                if (self.scan_token is owner and self.scan_enabled and self.discovering
                                        and self.huawei_enabled):
                                    emit('diagnostic',detail='ble_nearby_shape',phase='discovery',ble_shape=value)
                            options['nearby_diagnostic']=record
                            options['nearby_shape']=shape
                async with (asyncio.timeout(BLE_START_TIMEOUT if beta else None) as startup,
                            BleakScanner(detection_callback=found,service_uuids=[bu('3333'),UNION_UUID,bu('8181'),bu('6667'),XIAOMI_UUID,HONOR_UUID,FE35_UUID],**options) as scanner):
                    startup.reschedule(None)
                    if self.scan_token is not token:continue
                    self.scanner=scanner
                    self.scan_diagnostic('ble_scan_started')
                    try:
                        while self.scan_token is token and self.scan_enabled and self.discovering:
                            self.publish_peers()
                            if beta:await self._wait_picker(1)
                            else:await asyncio.sleep(1)
                    finally:
                        self.scan_token=None;self.scanner=None;self.clear_peers()
            except asyncio.CancelledError:
                self.scan_token=None;self.clear_peers();raise
            except Exception as error:
                self.scan_token=None;self.clear_peers()
                if self.scan_facts is not session or self._observer_sleep:continue
                self.scan_diagnostic('ble_scan_failed')
                if beta:self.scan_diagnostic(ble_failure_code(error))
                emit('scan_status',detail=t('Check Bluetooth and its access permission.','请检查蓝牙和蓝牙访问权限。'))
                if beta:
                    # BLE failure invalidates BLE rows only. Restore live LAN
                    # results during backoff, including valid Huawei offers.
                    if self.native_discovery is not None and self.discovering and self.scan_enabled:
                        self.publish_peers()
                    await self._wait_picker(5)
                else:await asyncio.sleep(5)
    async def _wait_picker(self,seconds):
        self._wake_scan.clear()
        try:await asyncio.wait_for(self._wake_scan.wait(),seconds)
        except TimeoutError:pass
    async def send(self,peer_id,paths,peer_label=None,request_id=None,*,preserve_originals=False):
        if request_id and uuid.UUID(request_id).hex in self.outgoing:
            return  # Repeated delivery of one command must not corrupt its result.
        if isinstance(peer_id,str) and peer_id.startswith('huawei:'):
            await self.huawei.send(peer_id,paths,peer_label,request_id,preserve_originals=preserve_originals);return
        identifier=uuid.UUID(request_id).hex if request_id else uuid.uuid4().hex
        label=peer_label[:200] if isinstance(peer_label,str) and peer_label else self.peers.get(peer_id,{}).get('name','Android')
        s={'id':identifier,'direction':'send','peer':label}
        lyra=isinstance(peer_id,str) and peer_id.startswith('lyra:')
        binding=getattr(self,'xiaomi_binding',None) if lyra else None
        if binding is not None and (not binding.active or self.native_discovery is None):
            self.update(s,'failed',detail=t('Link your Xiaomi account and choose the device again.',
                                            '请关联小米账号后重新选择设备。'))
            return
        if lyra and self.native_discovery is not None:
            from lyra_transfer import send_selected
            target=self.native_discovery.select(peer_id) if self.scan_enabled and self.discovering else None
            if target is not None and (not isinstance(peer_label,str) or not peer_label):
                s.pop('peer')  # Let send_selected use the selected Lyra device name.
            await send_selected(self,s,target,paths,preserve_originals)
            return
        self.prune_peers()
        selected=None
        if self.scan_enabled and self.discovering and self.union_candidates is not None:
            selected=self.union_candidates.select(peer_id)
        if selected:
            device,brand,name=selected
            s.update(peer=name,brand=brand,kind=self.union_candidates.kind(peer_id))
            await self.send_selected(s,device,peer_id,paths,preserve_originals=preserve_originals,
                                     checked_profile=True)
            return
        if not self.scan_enabled or not self.discovering or peer_id not in self.devices:
            LANTrace(s)('ble_connect','missing')
            self.publish_peers();self.update(s,'failed',detail=t('This device is no longer discoverable. Enable sharing on it and choose it again.','此设备已无法被发现。请在对方设备上开启互传后重新选择。'));return
        device=self.devices[peer_id]  # Keep the selected route while the chooser closes.
        peer=self.peers.get(peer_id,{})
        if oshare_vendor(peer.get('brand')):
            s.update(brand=oshare_vendor(peer['brand']),kind=peer.get('kind','unknown'))
        check_profile=peer_id.startswith(('oneplus11:','mta8:')) or peer.get('_strict_gatt') is True
        await self.send_selected(s,device,peer_id,paths,preserve_originals=preserve_originals,
                                 checked_profile=check_profile)
    async def send_selected(self,s,device,peer_id,paths,*,preserve_originals,checked_profile):
        union=peer_id.startswith('union:')
        # A scan handle is only good in this picker. Reserve the underlying
        # radio across concurrent sends, but never persist it as trusted.
        s['radio']=device.address
        if not union:s['device_identifier']=device.address
        trace=LANTrace(s)
        if not self.start_outgoing(s,peer_id):
            trace('prepare','busy')
            self.update(s,'failed',detail=t('This device or the receiver is busy. Please try again shortly.','此设备或接收服务正忙，请稍后重试。'));return
        trial='trial_progress' in s
        bounded_ble_cleanup=not (union or trial) and oshare_vendor(s.get('brand')) is not None
        chars={short:bu(short) for short in ('9894','9896','9897','9898')}
        offer_started=False
        send_step='prepare'
        runner=None;client=None;ws=None;photo_workspace=None;send_timer=None
        try:
            self.update(s,'preparing',name=Path(paths[0]).name if paths else '',count=len(paths))
            if not 1<=len(paths)<=10000:raise TransferError(t('Choose files to send.','请选择要发送的文件。'))
            # CoreBluetooth can complete an older disconnect after the send has returned.
            pending_disconnect=self._send_disconnects.get(s['radio'])
            if pending_disconnect is not None:
                await asyncio.shield(pending_disconnect)
            if union:
                # Do not read, convert or zip files for a Direct-only peer.
                # Keep this same BLE connection for any subsequent key exchange.
                from union_sender import require_lan
                send_step='ble_connect'
                self.update(s,'connecting')
                trace(send_step,'start')
                client=BleakClient(device,timeout=15)
                async with asyncio.timeout(20):
                    await client.connect()
                    # require_lan records the exact rejecting service or read.
                    send_step='control'
                    await require_lan(client,s['brand'],trace)
                send_step='prepare'
                self.update(s,'preparing')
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
                if shutil.disk_usage(root).free<total+16*1024*1024:
                    trace('archive','no_space')
                    raise TransferError(t('Not enough space to prepare these files.','没有足够空间准备发送文件。'),failure_kind='no_space')
                total=await create_archive(files,archive)
                archive_size=archive.stat().st_size
                mime_type=offer_mime_type(files)
                keys=Keys();done=asyncio.get_running_loop().create_future();queue=asyncio.Queue();allowed_ip=None;confirmed_ip=None;port=0;offered=False;downloaded=False;acknowledged=False;lan_confirmed=asyncio.Event();channel_connected=asyncio.Event()
                if union:
                    # A protocol rejection can race a GATT timeout or cancel.
                    # Retrieving the exception does not change await done.
                    done.add_done_callback(lambda f: None if f.cancelled() else f.exception())
                certkey=ec.generate_private_key(ec.SECP256R1());name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'anDrop')]);now=datetime.datetime.now(datetime.timezone.utc)
                cert=x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(certkey.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=1)).not_valid_after(now+datetime.timedelta(days=1)).sign(certkey,hashes.SHA256())
                (root/'cert').write_bytes(cert.public_bytes(serialization.Encoding.PEM));(root/'key').write_bytes(certkey.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()));(root/'key').chmod(0o600)
                context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(root/'cert',root/'key')
                download_started=False
                body_queued=False
                download_tasks=set()
                ignored_statuses=set()
                furthest=-1
                def renew_send_timeout():
                    if send_timer is not None and not done.done():
                        send_timer.reschedule(asyncio.get_running_loop().time()+SEND_IDLE_TIMEOUT)
                def sent(n,size):
                    nonlocal furthest
                    if done.done():raise asyncio.CancelledError()
                    # Count the start once, then only newly written bytes. A
                    # repeated GET must not keep a stalled transfer alive.
                    if n>furthest:
                        furthest=n
                        renew_send_timeout()
                        self.progress(s,n,size)
                async def socket_handler(req):
                    nonlocal ws,offered,allowed_ip,acknowledged
                    if not private_ipv4(req.remote) or ws is not None or (confirmed_ip and req.remote!=confirmed_ip):
                        trace('websocket','duplicate' if ws is not None else 'peer_mismatch',http_status=403)
                        raise web.HTTPForbidden()
                    allowed_ip=req.remote
                    ws=web.WebSocketResponse(max_msg_size=131072)
                    try:await ws.prepare(req)
                    except Exception as error:
                        trace('websocket','failed',error=error,http_status=getattr(error,'status',None))
                        raise
                    channel_connected.set()
                    emit('diagnostic',detail='WebSocket connected',transfer_id=s['id'],phase='connect')
                    async def udp():
                        try:
                            if union:
                                await lan_confirmed.wait()
                                if req.remote!=confirmed_ip or done.done():return
                            await asyncio.sleep(.15)
                            async def burst():
                                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
                                    bind_interface(sock,interface_for_address(req.transport.get_extra_info('sockname')[0]))
                                    for _ in range(256):sock.sendto(bytes(4096),(req.remote,port+1));await asyncio.sleep(.001)
                            await retry_local_route(burst)
                            emit('diagnostic',detail='Bandwidth probes sent',transfer_id=s['id'],phase='bandwidth')
                        except Exception as e:
                            trace('bandwidth','failed',error=e)
                            # A working control channel may proceed without the
                            # advisory UDP benchmark; the peer decides readiness.
                    # The experimental Union peers start with version negotiation.
                    # No UDP benchmark or unconfirmed offer on this path.
                    udp_task=None
                    bandwidth_acknowledged=False
                    if trial:
                        s['trial_progress']('negotiating')
                        await ws.send_str(wire('action',0,'versionNegotiation',{'versions':[1],'version':1}))
                    else:
                        udp_task=asyncio.create_task(udp())
                        await ws.send_str(wire('action',0,'wlanBandwidth',{}))
                    try:
                        async for m in ws:
                            kind,index,action,p=control_message(m,trace.control,unique=union)
                            if not trial and kind=='ack' and action=='wlanBandwidth':
                                if union and (index!=0 or bandwidth_acknowledged):
                                    trace('bandwidth','wrong_index' if index!=0 else 'duplicate')
                                    if not done.done():done.set_exception(ValueError('Invalid probe acknowledgement'))
                                    break
                                bandwidth_acknowledged=True
                                await ws.send_str(wire('action',1,'versionNegotiation',{'versions':[1],'version':1}))
                            elif kind=='ack' and action=='versionNegotiation':
                                result=('out_of_order' if union and not bandwidth_acknowledged
                                        else 'duplicate' if offered else 'wrong_index' if index!=(0 if trial else 1)
                                        else 'missing' if 'version' not in p else 'wrong_type' if type(p['version']) is not int
                                        else 'unsupported' if p['version']!=1 else 'ok')
                                trace('version',result)
                                if (trial or union) and result!='ok':
                                    if not done.done():done.set_exception(ValueError('Invalid version reply'))
                                    break
                                await asyncio.wait_for(lan_confirmed.wait(),8)
                                if union and (req.remote!=confirmed_ip or ws.closed or done.done()):
                                    trace('version','peer_mismatch')
                                    break
                                offered=True
                                offer={'id':s['id'],'senderId':s['id'][:12],'senderName':self.name,'fileName':files[0].name,'fileCount':len(files),'number':str(len(files)),'totalSize':total,'mimeType':mime_type,'wlan':True}
                                if trial:
                                    s['trial_progress']('offered')
                                    offer['taskId']=s['id']
                                    # GATT uses the OShare content MIME. The selected receiver's
                                    # trial dialect can also describe the individual files.
                                    offer.update(s.get('trial_offer_fields', {}))
                                await ws.send_str(wire('action',1 if trial else 2,'sendRequest',offer))
                                trace.declaration('offer',offer.get('mimeType'),s.get('trial_thumbnail_type'))
                                trace('file_offer','start')
                            elif kind=='ack' and action=='sendRequest':
                                # A control ACK confirms a message, not user consent.
                                trace('file_offer','ok' if offered else 'out_of_order')
                            elif kind=='action':
                                # Snapshot progress before the ACK can yield to the HTTP
                                # writer. Only a receipt after the final body write counts.
                                # It may arrive while the final write drains or EOF is pending.
                                body_written=body_queued or furthest==archive_size
                                status_phase=s.get('state')
                                await ws.send_str(wire('ack',index,action,p))
                                if action=='status' and not done.done():
                                    issue=send_status_issue(p,s['id'],body_written=body_written)
                                    if issue:
                                        if issue not in ignored_statuses:
                                            ignored_statuses.add(issue)
                                            emit('diagnostic',detail=issue,transfer_id=s['id'],phase=status_phase)
                                        continue
                                    if p['type']==1:
                                        trace('receipt','ok')
                                        acknowledged=True
                                        if downloaded:done.set_result(True)
                                    elif (trial or union) and offered and not download_started and p['type']==3:
                                        trace('approval','declined')
                                        done.set_result(False)
                                    elif p['type'] in (2,3):
                                        trace('receipt' if download_started else 'approval','peer_error' if p['type']==2 else 'cancelled')
                                        done.set_exception(ValueError(t('The other device cancelled the transfer.','对方已取消传输。')))
                                    else:trace('receipt','other')
                    except Exception as error:
                        trace('control','invalid' if isinstance(error,ValueError) else 'failed',error=error)
                        if union:
                            if not done.done():done.set_exception(error)
                            return ws
                        raise
                    finally:
                        if not done.done() and not acknowledged:
                            trace('control','closed')
                            if union:done.set_exception(ConnectionResetError('Control connection closed'))
                        if udp_task:udp_task.cancel()
                    return ws
                async def download(req):
                    nonlocal downloaded,download_started
                    issue=('peer_mismatch' if req.remote!=allowed_ip else 'out_of_order' if not offered or done.done()
                           else 'peer_mismatch' if union and req.remote!=confirmed_ip
                           else 'task_mismatch' if req.query.get('taskId')!=s['id'] or
                                (union and list(req.query.items())!=[('taskId',s['id'])])
                           else 'duplicate' if (trial or union) and download_started else None)
                    if issue:
                        trace('http_download',issue,http_status=403)
                        raise web.HTTPForbidden()
                    headers={'Content-Type':'application/zip','Content-Length':str(archive_size),'Cache-Control':'no-store'}
                    if req.method=='HEAD':
                        trace('http_download','headers_only',http_status=200)
                        return web.Response(headers=headers)
                    if not download_started and req.remote==confirmed_ip and req.query.getall('taskId')==[s['id']]:
                        hint=peer_platform_hint(req.headers.getall('User-Agent',[]))
                        if hint:emit('diagnostic',detail='peer_platform',transfer_id=s['id'],**hint)
                    trace('http_download','duplicate' if download_started else 'start')
                    download_started=True
                    response=web.StreamResponse(status=200,headers=headers)
                    task=asyncio.current_task()
                    download_tasks.add(task)
                    try:
                        writer=await response.prepare(req)
                        # aiohttp accepts each body chunk before awaiting drain().
                        # Count bytes per GET so retries cannot add up to a complete ZIP.
                        queued=0
                        previous=getattr(writer,'on_body_write',None)
                        def on_write(count,output_size):
                            nonlocal queued,body_queued
                            queued+=count
                            if queued==archive_size:body_queued=True
                            if previous is not None:previous(count,output_size)
                        writer.on_body_write=on_write
                        try:
                            wire_total=await stream_archive(response,archive,sent)
                        finally:
                            writer.on_body_write=previous
                    except Exception as e:
                        trace('http_download','failed',error=e)
                        if not done.done():done.set_exception(e)
                        raise
                    finally:
                        download_tasks.discard(task)
                    if not downloaded and not done.done():
                        trace('http_download','ok',http_status=200)
                        downloaded=True
                        renew_send_timeout()
                        self.update(s,'confirming',completed=wire_total,total=wire_total)
                    if acknowledged and not done.done():done.set_result(True)
                    return response
                @web.middleware
                async def routing_errors(request,handler):
                    try:return await handler(request)
                    except (web.HTTPNotFound,web.HTTPMethodNotAllowed) as error:
                        # Include route/method mismatches only for a known peer.
                        # Unknown paths, query strings and methods are never logged.
                        if allowed_ip and request.remote==allowed_ip:
                            step={'/thumbnail':'thumbnail','/download':'http_download','/websocket':'websocket'}.get(request.path,'control')
                            trace(step,'unsupported',http_status=error.status)
                        raise
                app=web.Application(client_max_size=131072,middlewares=[routing_errors]);app.router.add_get('/websocket',socket_handler,allow_head=not (trial or union));app.router.add_get('/download',download,allow_head=not (trial or union))
                if trial and s.get('trial_thumbnail'):
                    async def thumbnail(req):
                        issue=('out_of_order' if done.done() or download_started or not lan_confirmed.is_set() or not offered
                               else 'peer_mismatch' if req.remote!=allowed_ip or req.remote!=confirmed_ip
                               else 'task_mismatch' if list(req.query.items())!=[('taskId',s['id'])] else None)
                        if issue:
                            trace('thumbnail',issue,http_status=403)
                            raise web.HTTPForbidden()
                        trace('thumbnail','ok',http_status=200)
                        s['trial_progress']('thumbnail')
                        return web.Response(body=s['trial_thumbnail'], content_type=s['trial_thumbnail_type'],
                                            headers={'Cache-Control':'no-store'})
                    app.router.add_get('/thumbnail', thumbnail, allow_head=False)
                send_step='ble_connect'
                if client is None:
                    trace(send_step,'start')
                    client=BleakClient(device,timeout=15)
                    await client.connect()
                elif not client.is_connected:
                    raise ConnectionAbortedError('Selected receiver disconnected')
                self.update(s,'connecting',total=total,count=len(files))
                if checked_profile:
                    send_step='service_9999'
                    chars=receiver_characteristics(client.services,trace)
                    if not chars:
                        emit('diagnostic',detail='oshare_gatt_mismatch',transfer_id=s['id'],phase='connecting')
                        raise TransferError(t('This device does not offer the required sharing service.','此设备未提供所需的互传服务。'),failure_kind='protocol')
                    emit('diagnostic',detail='oshare_gatt_ready',transfer_id=s['id'],phase='connecting')
                send_step='read_9897'
                raw_reply=await asyncio.wait_for(client.read_gatt_char(chars['9897']),5)
                try:
                    if union:
                        from union_probe import _unique_object
                        if not isinstance(raw_reply,(bytes,bytearray)) or not 1<=len(raw_reply)<=512:
                            raise ValueError('Invalid receiver status length')
                        reply=json.loads(raw_reply.decode('utf-8'),object_pairs_hook=_unique_object)
                    else:reply=json.loads(raw_reply)
                except (ValueError,TypeError):
                    trace(send_step,'invalid')
                    raise
                if checked_profile and (not isinstance(reply,dict) or type(reply.get('state')) is not int
                                        or not isinstance(reply.get('key'),str)):
                    trace(send_step,'missing' if isinstance(reply,dict) and not {'state','key'}<=reply.keys() else 'wrong_type')
                    raise ValueError('Invalid receiver status')
                if reply.get('state')!=0:
                    trace(send_step,'busy' if type(reply.get('state')) is int else 'wrong_type')
                    raise TransferError(t('The other device is busy. Please try again shortly.','对方设备正忙，请稍后重试。'),failure_kind='busy' if type(reply.get('state')) is int else 'protocol')
                try:keys.derive(reply['key'])
                except Exception:
                    trace(send_step,'bad_key')
                    raise
                trace(send_step,'ok')
                send_step='subscribe_9898'
                try:await client.start_notify(chars['9898'],lambda _,value:queue.put_nowait(bytes(value)))
                except Exception as e:
                    # OPPO omits a CCC descriptor, but sends notifications. CoreBluetooth delivers them after this request.
                    if 'CBATTErrorDomain Code=10' not in str(e):raise
                    trace(send_step,'no_cccd')
                # The approval card is shown from this BLE metadata, before the
                # receiver can see the later WebSocket sendRequest.
                initial={'key':keys.public,'version':keys.encrypt('10014'),'pv':4,'isFast':0,'number':keys.encrypt(str(len(files))),'type':keys.encrypt(mime_type),'device_name':keys.encrypt(self.name),'random_code':keys.encrypt('')}
                trace.declaration('bluetooth',mime_type)
                offer_started=True
                send_step='write_9896'
                await client.write_gatt_char(chars['9896'],json.dumps(initial,separators=(',',':')).encode(),response=True)
                trace(send_step,'ok')
                send_step='receiver_offer'
                self.update(s,'waiting',name=files[0].name,count=len(files),total=total)
                async with asyncio.timeout(60):
                    while True:
                        raw=await queue.get()
                        if raw==b'3':
                            trace(send_step,'declined')
                            self.update(s,'declined',detail=t('The recipient declined the files.','对方已拒绝接收文件。'))
                            return
                        if raw.startswith(b'{'):
                            p=json.loads(raw,object_pairs_hook=_unique_object) if union else json.loads(raw)
                            if not isinstance(p,dict):raise ValueError('Invalid network offer')
                            send_offer_diagnostic(p,s['id'],trace)
                            if 'wlan' in p and 'wlan_accept' not in p:break
                        else:trace(send_step,'other')
                # Prefer a directly attached subnet; never advertise a VPN default
                # route or a dormant hotspot address as this Mac's LAN endpoint.
                peer_hint=keys.decrypt(p['ip'])
                send_step='local_route'
                candidates=lan_addresses(peer_hint)
                if not candidates:
                    trace(send_step,'missing')
                    raise TransferError(t('No active local network address. Connect Wi-Fi or Ethernet and try again.','未找到可用的局域网地址。请连接 Wi-Fi 或以太网后重试。'),failure_kind='address_unavailable')
                send_step='listener'
                runner=web.AppRunner(app,access_log=None);await runner.setup()
                for candidate_index,local in enumerate(candidates):
                    trace.attempt=candidate_index+1
                    send_step='listener'
                    listener=lan_socket(local)
                    try:
                        site=web.SockSite(runner,listener,ssl_context=context);await site.start()
                    except BaseException:listener.close();raise
                    port=listener.getsockname()[1]
                    trace(send_step,'ok')
                    allowed_ip=None;confirmed_ip=None;channel_connected.clear()
                    send_step='write_9896'
                    await client.write_gatt_char(chars['9896'],json.dumps({'wlan':'wlan','ip':keys.encrypt(local),'port':keys.encrypt(str(port))},separators=(',',':')).encode(),response=True)
                    send_step='wlan_reply'
                    trace(send_step,'start')
                    self.update(s,'connecting')
                    async with asyncio.timeout(20):
                        while True:
                            raw=await queue.get()
                            if raw in (b'3',b'cancel'):
                                trace(send_step,'cancelled')
                                raise TransferError(t('The recipient cancelled the transfer.','对方已取消传输。'),failure_kind='peer_declined')
                            if not raw.startswith(b'{'):continue
                            try:p=json.loads(raw,object_pairs_hook=_unique_object) if union else json.loads(raw)
                            except ValueError:
                                trace(send_step,'invalid')
                                raise
                            if not isinstance(p,dict):raise ValueError('Invalid network offer')
                            send_offer_diagnostic(p,s['id'],trace)
                            if 'wlan_accept' not in p:continue
                            if p['wlan_accept'] is not True:
                                trace(send_step,'declined' if p['wlan_accept'] is False else 'wrong_type')
                                if candidate_index+1==len(candidates):raise TransferError(t('The other device could not reach this Mac over the local network. Public Wi-Fi may block communication between devices. Connect both devices to the same personal hotspot or private network and retry. If it still fails, check Local Network permission, VPN routing, and other interconnect sessions.','对方无法通过局域网连接此 Mac。公共 Wi-Fi 可能禁止设备之间通信。请将双方连接到同一个个人热点或私人局域网后重试；若仍失败，请检查本地网络权限、VPN 路由及其他设备互联连接。'),failure_kind='unreachable' if p['wlan_accept'] is False else 'protocol')
                                if ws is not None:await ws.close();ws=None
                                await site.stop();break
                            confirmed_ip=keys.decrypt(p['ip'])
                            if not private_ipv4(confirmed_ip):
                                trace(send_step,'invalid')
                                raise ValueError('Invalid peer address')
                            # GATT acknowledgement and the TLS connection can arrive in
                            # either order. Authorize only after both agree on the peer.
                            send_step='websocket'
                            await channel_connected.wait()
                            if allowed_ip!=confirmed_ip:
                                trace(send_step,'peer_mismatch')
                                raise ValueError('Peer address mismatch')
                            trace(send_step,'ok')
                            lan_confirmed.set();break
                    if lan_confirmed.is_set():break
                # A slow but moving LAN connection has no fixed minimum rate.
                # The first GET, advancing writes and final receipt each get
                # a fresh idle window. Control messages cannot extend it.
                send_step='control'
                try:
                    async with asyncio.timeout(SEND_IDLE_TIMEOUT) as send_timer:
                        accepted=await done
                finally:
                    for task in download_tasks:task.cancel()
                if accepted is False:
                    self.update(s,'declined')
                    return
                self.update(s,'complete',count=len(files),total=total,completed=total,files=[])
                if not trial:await asyncio.sleep(.6)
        except asyncio.CancelledError:self.update(s,'cancelled')
        except TimeoutError:
            if send_timer is not None and send_timer.expired():
                # The idle budget is renewed only on real forward progress.
                # Do not export archive sizes or byte counts from the sender.
                idle=asyncio.get_running_loop().time()-send_timer.when()+SEND_IDLE_TIMEOUT
                step='receipt' if downloaded else 'http_download' if offered else 'version'
                trace(step,'timeout',idle_ms=max(0,min(86400000,round(idle*1000))),
                      progress_pct=furthest*100//archive_size if furthest>=0 and archive_size else None)
                emit('diagnostic',detail='send_idle_timeout',transfer_id=s['id'],phase=s.get('state'))
            else:trace(send_step,'timeout')
            emit('diagnostic',detail='send_failed',transfer_id=s['id'],phase=s.get('state'),**failure_codes('TimeoutError'))
            if s.get('state')=='transferring':
                detail=t('Sending stalled. Check the Wi-Fi connection on both devices and try again.', '发送进度停滞。请检查两台设备的 Wi-Fi 连接后重试。')
            elif s.get('state')=='confirming':
                detail=t('The other device did not confirm receipt. Check its files before sending again.', '未收到对方的接收确认。请先检查对方设备上的文件，再决定是否重试。')
            elif s.get('state')=='waiting':
                detail=t('No response. Keep the other device unlocked, enable sharing, and accept its transfer request.', '未收到回应。请解锁对方设备、开启互传，并确认接收请求。')
            else:
                detail=t('The transfer connection timed out. Check local-network access, VPN routing, and other interconnect sessions, then try again.','传输连接超时。请检查局域网访问权限、VPN 路由及其他设备互联连接后重试。')
            self.update(s,'failed',detail=detail)
        except Exception as e:
            if send_step!='control':trace.failure(send_step,e)
            emit('diagnostic',detail='send_failed',transfer_id=s['id'],phase=s.get('state'),**transfer_failure_fields(e))
            self.update(s,'failed',detail=transfer_error_detail(e,receiving=False))
        finally:
            async def disconnect():
                if not bounded_ble_cleanup:
                    await client.disconnect()
                    return

                async def wait_for_disconnect():
                    try:
                        async with asyncio.timeout(BLE_START_TIMEOUT):
                            await client.disconnect()
                    except Exception:
                        pass

                radio=s['radio']
                pending=self.launch(wait_for_disconnect())
                self._send_disconnects[radio]=pending
                def forget_disconnect(finished):
                    if self._send_disconnects.get(radio) is finished:
                        del self._send_disconnects[radio]
                pending.add_done_callback(forget_disconnect)
                try:
                    async with asyncio.timeout(SEND_CLEANUP_TIMEOUT):
                        await asyncio.shield(pending)
                except TimeoutError:
                    pass

            try:
                try:
                    if client and client.is_connected:
                        try:
                            if offer_started and s.get('state')!='complete' and '9894' in chars:
                                try:
                                    timeout=SEND_CLEANUP_TIMEOUT if bounded_ble_cleanup else None
                                    async with asyncio.timeout(timeout):
                                        await client.write_gatt_char(chars['9894'],b'cancel',response=True)
                                except Exception:
                                    pass
                        finally:
                            await disconnect()
                finally:
                    try:
                        if ws is not None and not ws.closed:await ws.close()
                    finally:
                        try:
                            if runner:await runner.cleanup()
                        finally:
                            if photo_workspace is not None:photo_workspace.cleanup()
            except Exception:
                # Cleanup errors must not replace the OShare outcome with an IPC error.
                if not bounded_ble_cleanup:raise
            finally:
                await self.reset(s)
    def local_ipv4(self):
        addresses=lan_addresses()
        if not addresses:raise TransferError(t('No active local network address. Connect Wi-Fi or Ethernet and try again.','未找到可用的局域网地址。请连接 Wi-Fi 或以太网后重试。'),failure_kind='address_unavailable')
        return addresses[0]
    async def check_vendor_lan(self):
        from vendor_lan import observe
        try:
            codes=await observe(families=('lyra',)) if _xiaomi_beta() else await observe()
        except Exception:
            codes=['lan_lyra_unavailable']
            if not _xiaomi_beta():codes+=['lan_vivo_unavailable','lan_honor_unavailable']
        for code in codes:
            emit('diagnostic',detail=code,phase='discovery')
        emit('diagnostic',detail='lan_check_finished',phase='discovery')
        emit('lan_result',codes=codes)

    def _cancel_unverified(self,session):
        if session.get('restoring'):return
        session['cancel_requested']=True
        task=session.get('task')
        if task and not task.done() and not task.cancelling():task.cancel()

    async def _stop_bound_lyra(self):
        # Called with the old generation already revoked. Stop advertising and
        # cancel every Lyra owner before yielding, including a pending decision.
        tasks=set()
        if self.native_discovery is not None:self.native_discovery.sync()
        if self.lyra_receiver is not None:
            listener=self.lyra_receiver._task
            self.lyra_receiver.sync()
            if listener is not None:tasks.add(listener)
        sessions=[s for s in (*self.outgoing.values(),self.session) if s and s.get('protocol')=='lyra']
        for s in sessions:
            self._cancel_unverified(s)
            if s.get('task'):tasks.add(s['task'])
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)
        for s in sessions:
            # A receive task cancelled before its first turn cannot run finally.
            if self.session is s or self.outgoing.get(s['id']) is s:
                self.update(s,'cancelled')
                await self.reset(s)

    async def command(self,obj):
        global LANG
        resolving_grant=False
        try:
            command=obj.get('command')
            if command=='configure':
                if _lan_beta() and type(obj.get('observer_sleep')) is bool:
                    self._observer_sleep=obj['observer_sleep']
                    if self._observer_sleep:self.scan_token=None
                LANG=obj.get('language','en')
                self.trusted_only=bool(obj.get('trusted_only',False))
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
                self.name=obj.get('name',self.name);self.read_state()
                enabled=bool(obj.get('huawei_enabled',self.scan_enabled))
                if self.huawei_enabled!=enabled:
                    self.scan_token=None
                    self.brand_hints.pop('Huawei',None)
                    self.huawei_sender_at=None
                self.huawei_enabled=enabled
                self._sync_receive_observer()
                self.huawei.can_review_size=obj.get('huawei_size_review') is True
                if self._huawei_start_pending:
                    self._huawei_start_pending=False
                    self.launch(self.huawei.run())
            elif command=='observer_sleep':
                if _lan_beta() and type(obj.get('value')) is bool:
                    self._observer_sleep=obj['value']
                    if self._observer_sleep:self.scan_token=None
                    self._sync_receive_observer()
            elif command=='enabled':
                self.scan_enabled=bool(obj.get('value'))
                self.huawei.awaiting_enabled=False
                self._observe_enabled=(self.scan_enabled and sys.platform=='darwin' and _lan_beta())
                if not self.scan_enabled:
                    self.reset_scan_session()
                    if self.trial and self.trial.job:self.trial.job.cancel()
                self._sync_receive_observer()
            elif command=='trial' and not _xiaomi_beta():
                if obj.get('action') in ('scan','nearby','pair'):
                    await self._yield_receive_observer()
                if self.trial is None:
                    from transfer_trial import TransferTrial
                    self.trial=TransferTrial(self,emit)
                previous=self.trial.job
                self.trial.command(obj)
                if self.trial.job and self.trial.job is not previous:
                    self.trial.job.add_done_callback(self._sync_receive_observer)
                    self._sync_receive_observer()
            elif command=='lan_check':
                await self._yield_receive_observer()
                if not self.lan_check or self.lan_check.done():
                    self.lan_check=self.launch(self.check_vendor_lan())
                    self.lan_check.add_done_callback(self._sync_receive_observer)
                    self._sync_receive_observer()
            elif command=='scan':
                value=bool(obj.get('value'))
                # A new file handoff can show the same, still-visible picker.
                reopening=self.discovering and obj.get('value') is True
                rescan=reopening and _xiaomi_beta()
                file_handoff=(reopening and not rescan and obj.get('file_handoff') is True
                              and getattr(sys,'_androp_vendor_beta',False) is True)
                if not value or not self.discovering:self.reset_scan_session()
                self.discovering=value
                self._sync_receive_observer(rescan=rescan,file_handoff=file_handoff)
            elif command=='lyra_refresh' and self.native_discovery is not None and self.discovering:
                self.native_discovery.refresh_lyra()
            elif (command=='refresh_discovery_requests' and self.native_discovery is not None
                  and getattr(sys,'_androp_vendor_beta',False) is True):
                self.native_discovery.refresh_requests()
            elif command=='subscribe':
                if obj.get('uuid')=='9895' and self.may_access_control(obj.get('central')):self.notify('ready',obj.get('central'))
            elif command=='write':await self.receive_write(obj)
            elif command=='huawei_datagram':self.huawei.datagram(obj)
            elif command=='direct_offer' and self.direct is not None:
                await self.direct.offer(obj)
            elif command=='direct_link' and self.direct is not None:
                self.direct.linked(obj)
            elif command in ('direct_prepare','direct_finished') and self.direct is not None:
                self.direct.restoration(obj)
            elif command=='vivo_accept' and self.vivo is not None:
                await self.vivo.accept(obj.get('id'),allow_offer=obj.get('allow_offer') is True)
            elif command=='vivo_request' and self.vivo_requester is not None:
                await self.vivo_requester.request(obj)
            elif command=='vivo_request_cancel' and self.vivo_requester is not None:
                self.vivo_requester.cancel(obj.get('attempt'))
            elif (command=='honor_accept' and self.native_discovery is not None
                  and getattr(sys,'_androp_vendor_beta',False) is True):
                await self.native_discovery.answer_honor(obj)
            elif command=='huawei_size_decision':self.huawei.decide_size(obj)
            elif command=='decision':
                future=self.decisions.get(obj.get('id'))
                if future and not future.done():future.set_result(obj.get('accept') is True)
            elif command=='send':
                if 'link' in obj or 'text' in obj:
                    emit('error',detail=t('URL and text sharing are not supported. Choose files to send.','不支持 URL 或文本共享，请选择文件发送。'))
                    return
                paths=obj.get('paths',[])
                preserve_originals=obj.get('preserve_originals',False)
                if not isinstance(preserve_originals,bool):raise ValueError('Invalid file preparation mode')
                if 'bookmarks' in obj:
                    resolving_grant=True
                    with BookmarkAccess(obj['bookmarks'], paths):
                        resolving_grant=False
                        await self.send(obj['peer'],paths,obj.get('peer_label'),obj.get('request_id'),preserve_originals=preserve_originals)
                elif os.environ.get('ANDROP_SANDBOXED') == '1':
                    resolving_grant=True
                    raise ValueError('File access is unavailable')
                else:
                    await self.send(obj['peer'],paths,obj.get('peer_label'),obj.get('request_id'),preserve_originals=preserve_originals)
            elif command=='cancel' and obj.get('id') in self.outgoing:
                s=self.outgoing[obj['id']];s['cancel_requested']=True
                task=s.get('task')
                if task:
                    task.cancel();await asyncio.gather(task,return_exceptions=True)
            elif command=='cancel' and self.session and self.session['id']==obj.get('id'):
                s=self.session;s['cancel_requested']=True
                if s.get('protocol') in ('vivo_pc','direct','lyra'):
                    self._cancel_unverified(s)
                    if s.get('task'):await asyncio.gather(s['task'],return_exceptions=True)
                    if self.session is s:self.update(s,'cancelled');await self.reset(s)
                    return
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
                        if _lan_beta():
                            fields=transfer_failure_fields(e)
                            if resolving_grant and isinstance(e,ValueError):
                                fields['failure_kind']='permission'
                            emit('diagnostic',detail='send_failed',transfer_id=identifier,phase='preparing',**fields)
                        self.update({'id':identifier,'direction':'send','peer':obj.get('peer_label','Android')},'failed',
                                    detail=t('Choose the files again to allow access.','请重新选择文件，以允许访问。'))
                # An invalid request must not cancel a different destination.
                emit('error',detail=t('Could not process the transfer request.','无法处理传输请求。'));return
            if obj.get('command')=='write' and self.session and obj.get('central')!=self.session.get('central'):
                emit('diagnostic',detail='ignored_unrelated_invalid_write');return
            if self.session:
                s=self.session
                if (obj.get('command')=='write' and s.get('direction')=='receive'
                        and _lan_beta()):
                    emit('diagnostic',detail='receive_failed',transfer_id=s['id'],
                         phase=s.get('state') or 'negotiate',**transfer_failure_fields(e))
                self.notify('cancel',s.get('central'));self.update(s,'failed',detail=transfer_error_detail(e,receiving=s.get('direction')=='receive'));await self.reset(s)
            else:emit('error',detail=str(e))
    async def run(self):
        loop=asyncio.get_running_loop();main_task=asyncio.current_task()
        loop.add_signal_handler(signal.SIGTERM,main_task.cancel)
        if self.vivo is not None or _xiaomi_beta():
            from native_discovery import NativeDiscovery
            from lyra_receive import LyraReceiver
            self.native_discovery=NativeDiscovery(self,emit,lyra_only=_xiaomi_beta())
            self.lyra_receiver=LyraReceiver(self,emit)
        if self.xiaomi_binding is not None and sys.argv[1:]==['--xiaomi-linked-engine']:
            self.launch(self.xiaomi_binding.watch(vars(sys).pop('_androp_xiaomi_input')))
        try:
            # Start Huawei once the first host configuration has been processed.
            self.huawei_enabled=False
            self._huawei_start_pending=True
            self.huawei.awaiting_enabled=getattr(sys,'_androp_vendor_beta',False) is True
            self.read_state();self.launch(self.scanning())
            if self.vivo is not None:self.launch(self.vivo.run())
            emit('ready')
            reader=asyncio.StreamReader(limit=1048576);protocol=asyncio.StreamReaderProtocol(reader)
            await loop.connect_read_pipe(lambda:protocol,sys.stdin)
            while line:=await reader.readline():
                try:self.launch(self.command(json.loads(line)))
                except Exception:emit('error',detail='Invalid app command')
        finally:
            self._huawei_start_pending=False
            self._observe_enabled=False
            if self.native_discovery is not None:self.native_discovery.sync()
            if self.lyra_receiver is not None:self.lyra_receiver.sync()
            self.huawei.cancel()
            for task in list(self.jobs):task.cancel()
            await asyncio.gather(*self.jobs,return_exceptions=True)
            if self.destination_access: self.destination_access.close()
            loop.remove_signal_handler(signal.SIGTERM)

if __name__=='__main__':
    if '--xiaomi-linked-engine' in sys.argv[1:] and (
            sys.argv[1:]!=['--xiaomi-linked-engine'] or not _xiaomi_account_beta()
            or not isinstance(getattr(sys,'_androp_xiaomi_input',None),socket.socket)):
        # Only the frozen Xiaomi runtime hook can hand this invocation its fd.
        raise SystemExit(2)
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
