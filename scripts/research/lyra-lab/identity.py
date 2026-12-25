# SPDX-License-Identifier: GPL-3.0-only
"""One explicit, user-approved Lyra sign-in for an isolated interoperability trial.

Protocol reference: HyperClix, copyright (c) 2026 linglitel (MIT).
The caller displays the QR locally and awaits all consumers before context exit.
Deleting the local session does not deregister a PC on the account server.
"""
import asyncio
import base64
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import string
import tempfile
import time
from urllib.parse import urlencode
import warnings

import aiohttp
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from yarl import URL

ACCOUNT = 'https://account.xiaomi.com'
IDM = 'https://idm.api.io.mi.com'
SERVICE = '/appgateway/miot/miconnect_server/MiconnectService/common'
_HEADERS = {'User-Agent': 'anDrop-Lyra-Lab/0.1', 'Accept-Encoding': 'identity'}
_CN = x509.oid.NameOID.COMMON_NAME
_BETA_SIGN_IN_SECONDS = 240


class IdentityError(Exception):
    """Fixed diagnostic code only. Never attach response text, URLs or credentials."""


class _BetaDeadline:
    """Check at handoffs too, even when a timer callback hasn't run yet."""

    def __init__(self, seconds):
        self.end = asyncio.get_running_loop().time() + seconds
        # Some event-loop clocks pause during sleep. A backwards wall clock
        # adjustment must never buy more time than the monotonic deadline.
        self.wall_end = time.time() + seconds

    def limit(self, seconds):
        # The challenge can only shorten the original sign-in window.
        self.end = min(self.end, asyncio.get_running_loop().time() + seconds)
        self.wall_end = min(self.wall_end, time.time() + seconds)

    def remaining(self):
        if asyncio.current_task().cancelling():
            raise asyncio.CancelledError
        left = min(self.end - asyncio.get_running_loop().time(), self.wall_end - time.time())
        if left <= 0:
            raise TimeoutError
        return left


def _check(condition, code='invalid_response'):
    if not condition:
        raise IdentityError(code)


def _object(pairs):
    result = dict(pairs)
    _check(len(pairs) == len(result))
    return result


def _json(raw):
    obj = json.loads(raw.removeprefix(b'&&&START&&&').decode('utf-8'), object_pairs_hook=_object)
    _check(type(obj) is dict)
    return obj


def _success(obj):
    _check(type(obj.get('code')) is int and obj['code'] == 0, 'not_approved')
    return obj


def _text(obj, field, *, allow_empty=False):
    value = obj.get(field)
    _check(type(value) is str and len(value) <= 16384 and (allow_empty or value))
    return value


# HyperClix identity/qr.rs and NekoDrop XiaomiLyraIdentity.cs obtain these
# URLs from the login responses. They publish no route table. These are
# local role restrictions, not URLs to synthesize or try in succession.
# The observed QR and polling routes are a pair. Only the original IDM
# flow may also use the same-origin fixture routes.
_QR_PATHS = {'/qr', '/longPolling/qr', '/pass/qr/login'}
_POLL_PATHS = {'/longPolling/login', '/longPolling/lp', '/longPolling/poll', '/lp/s'}
_LOGIN_POLL = 'https://sgp.lp.account.xiaomi.com'
_STS_PATHS = {'/sts', '/app/sts'}
_LOGIN_STS = 'https://sts-idm.api.io.mi.com'
_LOGIN_PARAMS = ('sid', 'qs', 'callback', 'serviceParam', '_sign')
_RESET_COOKIES = {'userId', 'cUserId', 'passToken', 'serviceToken'}
_APPROVAL_FIELDS = _RESET_COOKIES | {'approved', 'ssecurity', 'miconnect_serviceToken'}
_LOGIN_FLAGS = ('child', 'miDemo', 'pwd', 'securityStatus')
_LOGIN_FIELDS = {*_LOGIN_PARAMS, *_LOGIN_FLAGS, 'code', 'result', 'location', 'captchaUrl', 'desc', 'description'}


def _query_fields(url):
    # Preserve opaque signatures byte for byte. Only values may contain
    # escapes. Reject ambiguous keys and encoded controls or backslashes.
    fields = {}
    if url.raw_query_string:
        for pair in url.raw_query_string.split('&'):
            key, sep, value = pair.partition('=')
            _check(sep and re.fullmatch(r'[A-Za-z0-9_.~-]+', key) and key not in fields
                   and re.fullmatch(r'(?:[A-Za-z0-9_.~+/=:-]|%[0-9A-Fa-f]{2})*', value)
                   and not re.search(r'%(?:[01][0-9a-f]|7f|5c|23|25)', value, re.I), 'unapproved_endpoint')
            fields[key] = value
    _check(fields.get('sid', 'miconnect') == 'miconnect', 'unapproved_endpoint')
    return fields


def _endpoint(value, origin, paths=None):
    # Only the exact HTTPS authority on the default port. Pass this same
    # parsed URL to aiohttp and never automatically follow a redirect.
    _check(type(value) is str and value.startswith(origin + '/') and value.isascii()
           and all('!' <= c <= '~' and c not in '#\\' for c in value), 'unapproved_endpoint')
    url = URL(value, encoded=True)
    _check(str(url.origin()) == origin and not url.user and not url.password, 'unapproved_endpoint')
    if paths is not None:
        _check(str(url) == value and url.raw_path in paths, 'unapproved_endpoint')
        _query_fields(url)
    return url


def _login_response(obj, *, initial=False):
    if not initial and type(obj.get('code')) is int and obj['code'] == 70036:
        raise IdentityError('qr_login_failed')
    if not initial or 'code' in obj:
        _success(obj)
    _check(obj.get('sid', 'miconnect') == 'miconnect'
           and type(obj.get('securityStatus', 0)) is int and obj.get('securityStatus', 0) == 0
           and obj.get('result', 'ok') == 'ok' and obj.get('success', True) is True
           and obj.get('approved', True) is True and not obj.get('error') and not obj.get('denied')
           and not any(obj.get(k) for k in ('notificationUrl', 'captchaUrl', 'verifyUrl', 'verificationUrl')),
           'not_approved')
    return obj


def _check_deletion(attributes, started):
    # A malformed Max-Age must never fall back to a past Expires. Check
    # the original attributes because a cookie parser may discard duplicates.
    # Reject ambiguous separators, including a second attribute without
    # its semicolon. Stay within the parser's attribute and value limits.
    _check(len(attributes) <= 32, 'not_approved')
    attrs = {}
    for attribute in attributes:
        key, sep, value = attribute.strip(' \t').partition('=')
        key = key.lower()
        _check(re.fullmatch(r'[a-z0-9-]+', key) and key not in attrs and len(value) <= 1024, 'not_approved')
        if sep and key != 'expires':
            _check(re.fullmatch(r'[^",\\\s]+', value), 'not_approved')
        attrs[key] = value
    expires = None
    if 'expires' in attrs:
        # Accept the HTTP date and the legacy cookie date with hyphens.
        date = re.sub(r'([0-9]{2})-([A-Za-z]{3})-([0-9]{4})', r'\1 \2 \3', attrs['expires'])
        try:
            expires = parsedate_to_datetime(date)
            _check(expires.year >= 1601 and format_datetime(expires, usegmt=True) == date, 'not_approved')
        except (ValueError, OverflowError):
            raise IdentityError('not_approved') from None
    if 'max-age' in attrs:
        _check(re.fullmatch(r'0|-[1-9][0-9]*', attrs['max-age']), 'not_approved')
    else:
        _check(expires is not None and expires < started, 'not_approved')


def _check_login_resets(response, started):
    # response.cookies collapses same-name cookies, even across paths.
    # Inspect every Set-Cookie so a deletion cannot mask a live grant.
    _check(_APPROVAL_FIELDS.intersection(response.cookies) == _RESET_COOKIES, 'not_approved')
    cleared = set()
    for field in response.headers.getall('Set-Cookie', ()):
        pair, *attributes = field.split(';')
        name, sep, value = pair.partition('=')
        if name.strip() in _APPROVAL_FIELDS:
            # A semicolon inside a quoted value is not a deletion directive.
            _check(sep and name in _RESET_COOKIES and field.isascii() and field.isprintable()
                   and re.fullmatch(r'[^",\\\s]*|"[^",\\\s]*"', value), 'not_approved')
            _check_deletion(attributes, started)
            cleared.add(name)
    _check(cleared == _RESET_COOKIES, 'not_approved')


def _beta_login_origin(first, response, started):
    # Pin one callback origin for this attempt. Only the anonymous first
    # request can yield a login prompt in place of the ordinary challenge.
    if type(first.get('code')) is not int or first['code'] != 70016:
        _login_response(first, initial=True)
        _check('location' not in first and not _APPROVAL_FIELDS.intersection(first)
               and not _APPROVAL_FIELDS.intersection(response.cookies), 'not_approved')
        return IDM

    # This is a failed session login, never approval. Only the credential-free
    # first GET can use this response to start a new, interactive QR challenge.
    _check(first.keys() == _LOGIN_FIELDS
           and first['result'] == 'error' and first['sid'] == 'miconnect'
           and first['captchaUrl'] is None and first['desc'] == first['description'] == '登录验证失败'
           and all(type(first[k]) is int and first[k] == 0 for k in _LOGIN_FLAGS),
           'not_approved')
    sent = response.request_info.headers
    _check('Cookie' not in sent and 'Authorization' not in sent, 'not_approved')
    _check_login_resets(response, started)
    _check(first['callback'] == _LOGIN_STS + '/sts', 'unapproved_endpoint')
    # The page identifies the prompt only. Never follow it or forward its
    # opaque query, including any nested URL, to another request.
    page = _endpoint(_text(first, 'location'), ACCOUNT)
    _check(page.raw_path == '/fe/service/login' and page.raw_query_string and str(page) == first['location'],
           'unapproved_endpoint')
    return _LOGIN_STS


@asynccontextmanager
async def _response(client, url, *, method='GET', timeout=20, beta=False, before_qr=False, **kwargs):
    async with client.request(method, url, allow_redirects=False, ssl=True,
                              timeout=aiohttp.ClientTimeout(total=timeout), **kwargs) as response:
        if beta and response.status in (401, 403):
            raise IdentityError('not_approved')
        _check(response.status == 200, 'https_failed')
        if beta:
            _check('Location' not in response.headers, 'unapproved_endpoint')
            if before_qr:
                _check(not _APPROVAL_FIELDS.intersection(response.cookies), 'not_approved')
        data = bytearray()
        async for block in response.content.iter_chunked(16384):
            _check(len(data) + len(block) <= 512 * 1024, 'oversize_response')
            data.extend(block)
        yield response, bytes(data)


async def _request(client, url, **kwargs):
    async with _response(client, url, **kwargs) as (_, data):
        return data


async def _exchange(client, exchange, *, beta=False):
    # Follow a bounded chain within the pinned IDM origin only. Keep a
    # generic STS cookie only if no step sets the service-specific version.
    generic = None
    for _ in range(3):
        async with client.get(exchange, allow_redirects=False, ssl=True,
                              timeout=aiohttp.ClientTimeout(total=20)) as response:
            if beta:
                # No redirect chain or generic STS fallback in the account beta.
                _check(response.status not in (401, 403), 'not_approved')
                _check(response.status not in (408, 429) and response.status < 500, 'https_failed')
                _check(response.status == 200 and 'Location' not in response.headers, 'unapproved_endpoint')
                specific = response.cookies.get('miconnect_serviceToken')
                _check(specific is not None and specific.value, 'missing_service_token')
                # Only this response, and only a live cookie scoped to both
                # certificate endpoints. Never reuse a token from the session.
                jar = aiohttp.CookieJar()
                jar.update_cookies({'miconnect_serviceToken': specific}, response_url=exchange)
                for suffix in ('/lv2Cert', '/lyra/getCert'):
                    allowed = jar.filter_cookies(URL(IDM + '/app' + SERVICE + suffix))
                    _check('miconnect_serviceToken' in allowed, 'missing_service_token')
                return specific.value
            _check(response.status in (200, 301, 302, 303, 307, 308), 'callback_failed')
            specific = response.cookies.get('miconnect_serviceToken')
            if specific is not None and specific.value:
                return specific.value
            fallback = response.cookies.get('serviceToken')
            if fallback is not None:
                generic = fallback.value
            if response.status == 200 or 'Location' not in response.headers:
                _check(generic, 'missing_service_token')
                return generic
            location = response.headers['Location']
            if location.startswith('/') and not location.startswith('//'):
                location = IDM + location
            exchange = _endpoint(location, IDM)
    raise IdentityError('callback_failed')


def _signed_callback(exchange, nonce, security):
    """Bind the Xiaomi STS request to this approval, preserving the original query bytes."""
    _check(str(exchange.origin()) == _LOGIN_STS and exchange.raw_path == '/sts', 'unapproved_endpoint')
    # Xiaomi returns a decimal integer. Never round a 19-digit nonce through a float.
    _check(type(nonce) in (int, str) and re.fullmatch(r'0|-?[1-9][0-9]{0,18}', str(nonce))
           and -(1 << 63) <= int(nonce) < (1 << 63))
    # miconnect STS specifies a SHA-1 digest over the exact approved fields.
    signature = _b64(hashlib.sha1(f'nonce={nonce}&{security}'.encode('ascii')).digest())
    separator = '&' if exchange.raw_query_string else '?'
    return _endpoint(str(exchange) + separator + urlencode({'clientSign': signature}), _LOGIN_STS, {'/sts'})


async def _sign_in(client, show_qr, *, beta=False, on_approved=None, deadline=None):
    started = datetime.now(timezone.utc)
    if beta:
        deadline = deadline or _BetaDeadline(_BETA_SIGN_IN_SECONDS)
        deadline.remaining()
        _check(not client.cookie_jar and 'Cookie' not in client.headers
               and 'Authorization' not in client.headers, 'not_approved')
    async with _response(client, ACCOUNT + '/pass/serviceLogin', beta=beta,
                         params={'sid': 'miconnect', '_json': 'true'}) as (response, data):
        first = _json(data)
        origin = _beta_login_origin(first, response, started) if beta else IDM
        if origin == _LOGIN_STS:
            # Some jars retain an Expires timestamp of exactly zero. Never
            # replay even an expired reset value on the new challenge.
            client.cookie_jar.clear(lambda cookie: cookie.key in _RESET_COOKIES)
    _check(first.get('sid') == 'miconnect')
    params = {k: _text(first, k, allow_empty=k in ('qs', 'serviceParam')) for k in _LOGIN_PARAMS}
    if beta:
        _check(params['_sign'].strip())
    callback = _endpoint(params['callback'], origin, _STS_PATHS if beta else None)
    params.update(_qrsize='400', _locale='zh_CN', _hasLogo='false')
    check_result = _login_response if beta else _success
    if beta:
        deadline.remaining()
    challenge = check_result(_json(await _request(client, ACCOUNT + '/longPolling/loginUrl',
                                                  params=params, beta=beta, before_qr=True)))
    if beta:
        _check('location' not in challenge and not _APPROVAL_FIELDS.intersection(challenge), 'not_approved')
    image_url = _endpoint(_text(challenge, 'qr'), ACCOUNT, _QR_PATHS if beta else None)
    login_qr = beta and image_url.raw_path == '/pass/qr/login'
    poll_url = _endpoint(_text(challenge, 'lp'), _LOGIN_POLL if login_qr else ACCOUNT, _POLL_PATHS if beta else None)
    if beta:
        if login_qr:
            _check(poll_url.raw_path == '/lp/s' and image_url.raw_query_string and poll_url.raw_query_string,
                   'unapproved_endpoint')
        else:
            _check(origin == IDM and poll_url.raw_path != '/lp/s', 'unapproved_endpoint')
    # Both reference clients use seconds. Never extend a short server TTL.
    lifetime = challenge.get('timeout')
    _check(type(lifetime) is int and lifetime > 0)
    lifetime = min(lifetime, 180)
    if beta:
        deadline.limit(lifetime)
        deadline.remaining()
    timer = asyncio.timeout_at(deadline.end) if beta else asyncio.timeout(lifetime)
    async with timer:
        image = await _request(client, image_url, beta=beta, before_qr=True)
        # The reference client gives the image a .png name but does not
        # require a particular raster encoding. NSImage decodes the bytes.
        _check(image.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff', b'GIF87a', b'GIF89a')), 'invalid_qr')
        if beta:
            # Only the display budget is rounded. Enforce the precise window
            # locally, including image download, pipe writes and validation.
            lifetime = min(lifetime, math.ceil(deadline.remaining()))
        try:
            # The account beta stages the validated image until this exact
            # poll has been sent. The standalone Lab keeps its display API.
            answer = (await show_qr(image, lifetime, poll_url=poll_url) if beta
                      else await show_qr(image, lifetime))
        except Exception as exc:
            if beta and isinstance(exc, TimeoutError):
                raise TimeoutError from None
            raise IdentityError('display_failed') from None
        _check(answer is not False, 'cancelled')
        while True:
            try:
                poll_timeout = deadline.remaining() if beta else 45
                approved = check_result(_json(await _request(client, poll_url, timeout=poll_timeout, beta=beta)))
                break
            except TimeoutError:
                # The beta gives one request the remaining QR window. A
                # transport timeout ends it without replaying the request.
                if beta:
                    raise
                await asyncio.sleep(.5)
    uid = approved.get('userId')
    _check(type(uid) in (int, str) and re.fullmatch('[0-9]{1,32}', str(uid)))
    if beta:
        _check(not str(uid).startswith('0'))
    c_uid = approved.get('cUserId')
    if c_uid is None:
        c_uid = ''
    valid_c_uid = type(c_uid) is str and re.fullmatch(r'[A-Za-z0-9_.~+/=%:-]{0,4096}', c_uid)
    if beta:
        _check(valid_c_uid)
    security = _text(approved, 'ssecurity')
    _check(0 < len(base64.b64decode(security, validate=True)) <= 128)
    exchange = _endpoint(_text(approved, 'location'), origin, _STS_PATHS if beta else None)
    _check(exchange.raw_path == callback.raw_path, 'unapproved_endpoint')
    if beta:
        fields = _query_fields(exchange)
        _check(_query_fields(callback).items() <= fields.items(), 'unapproved_endpoint')
        if origin == _LOGIN_STS:
            _check(not any(key.lower() == 'clientsign' for key in fields), 'unapproved_endpoint')
            if 'nonce' in approved:
                exchange = _signed_callback(exchange, approved['nonce'], security)
        # A poll can complete on the same loop turn as its timeout. Commit
        # only a fully verified, in-time approval, before any STS request.
        deadline.remaining()
        if on_approved is not None:
            on_approved()
    # Only the approved STS callback may supply a service token. Do not
    # substitute the account site's generic sign-in cookie or import a jar.
    token = await _exchange(client, exchange, beta=beta)
    _check(valid_c_uid and re.fullmatch(r'[A-Za-z0-9_.~+/=%:-]{1,4096}', token))
    return dict(Sid='miconnect', UserId=str(uid), CUserId=c_uid, Security=security, ServiceToken=token)


def _b64(raw):
    return base64.b64encode(raw).decode('ascii')


def _digest(text):
    return base64.urlsafe_b64encode(hashlib.sha256(text.encode('ascii')).digest()).decode('ascii').rstrip('=')


async def _certificate(client, credentials, path, payload, *, beta=False, deadline=None):
    nonce = secrets.token_bytes(8) + (int(time.time()) // 60).to_bytes(4, 'big')
    key = hashlib.sha256(base64.b64decode(credentials['Security'], validate=True) + nonce).digest()
    iv = secrets.token_bytes(12)
    cipher = AESGCM(key)
    data = _b64(iv + cipher.encrypt(iv, payload, None))
    salt = ''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(10))
    signed = f'POST&{path}&data={data}&rc4_hash__={salt}&{_b64(key)}'
    body = urlencode(dict(_nonce=_b64(nonce), data=data, rc4_hash__=salt,
                          signature=_b64(hashlib.sha256(signed.encode('ascii')).digest())))
    headers = {'Content-Type': 'application/x-www-form-urlencoded',
               'X-XIAOMI-PROTOCAL-FLAG': 'PROTOCAL-HTTPS',
               'MIOT-ENCRYPT-ALGORITHM': 'ENCRYPT-AES', 'SHA-ALGORITHM': 'HASH-SHA256',
               'Cookie': f"serviceToken={credentials['ServiceToken']}; cUserId={credentials['CUserId']}"}
    timeout = min(25, deadline.remaining()) if deadline is not None else 25
    raw = await _request(client, IDM + '/app' + path, method='POST', headers=headers, data=body,
                         timeout=timeout, beta=beta)
    # Look past JSON whitespace only when identifying a plaintext object.
    # Never strip or normalize the authenticated base64 representation.
    if not (raw.lstrip(b' \t\r\n') if beta else raw).startswith(b'{'):
        encoded = base64.b64decode(raw, validate=True)
        _check(len(encoded) > 28)
        raw = cipher.decrypt(encoded[:12], encoded[12:], None)
    obj = _json(raw)
    if beta:
        # An unknown issuance result is not evidence of a refusal. HTTP
        # 401/403 were already handled before reading the response body.
        _check(type(obj.get('code')) is int and obj['code'] == 0)
        _check(type(obj.get('result')) is dict)
    else:
        _success(obj)
    certs = x509.load_pem_x509_certificates(_text(obj['result'], 'cert').encode('ascii'))
    _check(len(certs) == 1, 'invalid_certificate')
    cert, = certs
    now = datetime.now(timezone.utc)
    if beta:
        _check(now < cert.not_valid_after_utc, 'expired')
    _check(cert.not_valid_before_utc <= now <= cert.not_valid_after_utc, 'invalid_certificate')
    return cert


def _write(directory, name, data):
    fd = os.open(directory/name, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(data)


def _device_name(device_id, user_id, kind):
    did = _digest(device_id)
    cn = f"lyra.{_digest(did + user_id)}.{did}.{kind}"
    # The protocol's fixed two SHA-256 values exceed the X.520 display
    # length. This exception is only for the exact locally generated CN.
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', message="Attribute's length must be >= 1 and <= 64.*", category=UserWarning)
        return x509.Name([x509.NameAttribute(_CN, cn, _validate=False)])


def _verify_device(issuer, leaf, name, key):
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', message="Attribute's length must be >= 1 and <= 64.*", category=UserWarning)
        leaf.verify_directly_issued_by(issuer)
        _check(leaf.subject.get_attributes_for_oid(_CN) == list(name)
               and leaf.public_key() == key.public_key(), 'invalid_certificate')


async def _issue(credentials, device_id, kind, *, headers=_HEADERS, beta=False, deadline=None):
    name = _device_name(device_id, credentials['UserId'], kind)
    key = ec.generate_private_key(ec.SECP256R1())
    pem = serialization.Encoding.PEM
    request = x509.CertificateSigningRequestBuilder().subject_name(name).sign(key, hashes.SHA256())
    fields = dict(csr=request.public_bytes(pem).decode('ascii'), deviceType=kind, did=_digest(device_id))
    payload = json.dumps(fields, separators=(',', ':')).encode('ascii') + b'\n'
    async with aiohttp.ClientSession(headers=headers, trust_env=False, auto_decompress=False,
                                     cookie_jar=aiohttp.DummyCookieJar()) as client:
        issuer = await _certificate(client, credentials, SERVICE + '/lv2Cert', b'{}', beta=beta, deadline=deadline)
        leaf = await _certificate(client, credentials, SERVICE + '/lyra/getCert', payload, beta=beta, deadline=deadline)
    _verify_device(issuer, leaf, name, key)
    return key, issuer, leaf


async def _register(root, show_qr, kind):
    async with aiohttp.ClientSession(headers=_HEADERS, trust_env=False, auto_decompress=False) as client:
        credentials = await _sign_in(client, show_qr)
    device_id = 'androp-lab-' + secrets.token_hex(16)
    key, issuer, leaf = await _issue(credentials, device_id, kind)
    pem = serialization.Encoding.PEM
    # The supervised reader uses only the required account identifiers and the
    # verified device proof. Never export account cookies or session secrets.
    account = {'Sid': credentials['Sid'], 'UserId': credentials['UserId']}
    credentials.clear()
    target = root/'nekodrop'/'xiaomi-account'
    target.parent.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    _write(target, 'credentials.json', json.dumps(account).encode('ascii'))
    _write(target, 'device.json', json.dumps(dict(DeviceId=device_id, DeviceType=kind)).encode('ascii'))
    _write(target, 'device-key.pem', key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                                     serialization.NoEncryption()))
    _write(target, 'cert2.pem', issuer.public_bytes(pem))
    _write(target, 'cert3.pem', leaf.public_bytes(pem))


@asynccontextmanager
async def temporary_identity(directory, show_qr, *, authorized=False, device_type=21):
    """Yield a private LOCALAPPDATA path for a single supervised trial.

    The user must explicitly authorize registration before entry. show_qr is
    an async local-only display callback receiving image bytes and expiry seconds.
    Stop the child process before leaving this context. Never log this path.
    """
    _check(authorized is True, 'authorization_required')
    _check(callable(show_qr) and type(device_type) is int and device_type in (4, 21), 'invalid_options')
    base = Path(directory)
    info = base.lstat()
    _check(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700
           and info.st_uid == os.getuid() and not any(base.iterdir()), 'private_empty_directory_required')
    with tempfile.TemporaryDirectory(prefix='trial-', dir=base) as folder:
        root = Path(folder)
        # Do not chain network, parser or callback exceptions containing
        # response data to the user-visible diagnostic.
        failure = None
        try:
            await _register(root, show_qr, device_type)
        except IdentityError as exc:
            failure = str(exc)
        except TimeoutError:
            failure = 'timed_out'
        except Exception:
            failure = 'enrollment_failed'
        if failure:
            raise IdentityError(failure)
        yield root
