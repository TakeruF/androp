# SPDX-License-Identifier: GPL-3.0-only
"""One foreground, USB-paired, 13-byte Android -> Mac trial. No peer logging."""
import argparse
import asyncio
import base64
import hashlib
import json
from pathlib import Path
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import uuid
import xml.etree.ElementTree as ET

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = ROOT/'build/link-lab-13909'
sys.path[:0] = [str(ROOT/'Sources'), str(HERE.parent/'virtual-p2p/device'), str(HERE.parent/'virtual-union')]
import engine
import mac_test
from transfer_trial import NAME, DATA
from union_handoff import IncomingTrial
from union_probe import _unique_object

APP = 'local.androp.linklab'
BEACON = OUT/'anDrop Link Lab.app/Contents/MacOS/LinkBeacon'


class LabError(Exception):
    pass


def require(ok, code):
    if not ok:
        raise LabError(code)


def b64(raw):
    return base64.b64encode(raw).decode('ascii')


def obj(raw):
    return json.loads(raw, object_pairs_hook=_unique_object)


def open_payload(packet, secret, key_hash):
    """Open the additional authenticated lab envelope before parsing OEM fields."""
    require(0 < len(packet) <= 512, 'invalid_length')
    record = obj(packet)
    require(type(record) is dict and set(record) == {'sealed'}, 'invalid_envelope')
    data = base64.b64decode(record['sealed'],validate=True)
    require(len(data) > 28 and b64(data) == record['sealed'], 'invalid_encoding')
    return AESGCM(secret).decrypt(data[:12],data[12:],key_hash.encode('ascii'))


class Phone:
    def __init__(self, virtual):
        self.virtual = virtual
        if virtual:
            from oem import guest
            from handoff_trial import isolated
            require(os.environ.get('ANDROID_SERIAL') == 'emulator-5628' and isolated(guest)
                    and guest('shell','getprop','ro.hardware') == 'ranchu', 'unexpected_guest')
            self.run = guest
        else:
            require(self.run('get-devpath').startswith('usb:') and
                    self.run('shell','getprop','ro.product.model') == 'PLG110','wrong_device')
            path = self.run('shell','pm','path',APP)
            require(re.fullmatch(r'package:/data/app/(?:[~a-zA-Z0-9_+=-]+/)?local\.androp\.linklab-[a-zA-Z0-9_=+-]+/base\.apk', path), 'missing_link_lab')
            installed = subprocess.check_output(['adb','-d','exec-out','cat',path[8:]],timeout=15)
            require(hashlib.sha256(installed).digest() == hashlib.sha256(
                (OUT/'anDrop-Link-Lab-0.2-beta.apk').read_bytes()).digest(), 'different_apk')

    def run(self,*args,stdin=None,allow_error=False):
        cmd = subprocess.run(['adb','-d',*args],text=True,input=stdin,capture_output=True,timeout=12)
        if not allow_error:
            require(cmd.returncode == 0,'adb')
        return cmd.stdout.strip()

    def read(self,name):
        return self.run('exec-out','run-as',APP,'cat','files/'+name,allow_error=True)

    def state(self):
        value = self.read('state')
        return value if re.fullmatch(r'[a-z_]{1,45}',value) else 'unavailable'

    def wait(self, expected, timeout):
        until = time.monotonic()+timeout
        last = None
        while time.monotonic()<until:
            state = self.state()
            if state == expected:
                return
            if state != last:
                print('Phone',state,flush=True)
                last = state
            require(not state.startswith('failed_') and state!='stopped','phone_incomplete')
            time.sleep(.3)
        raise LabError('waiting_for_'+expected)

    def tap(self,labels):
        raw = self.run('exec-out','uiautomator','dump','/dev/tty')
        root = ET.fromstring(raw[:raw.index('</hierarchy>')+12])
        nodes = [n for n in root.iter('node') if n.get('package')==APP and n.get('text') in labels
                 and n.get('enabled')=='true' and n.get('clickable')=='true']
        require(len(nodes) == 1, 'missing_button')
        x,y,r,b = map(int,re.findall(r'\d+',nodes[0].get('bounds')))
        require(APP+'/' in self.run('shell','dumpsys window | grep mCurrentFocus'),'not_foreground')
        self.run('shell','input','tap',str((x+r)//2),str((y+b)//2))

    def start(self):
        require('Status: ok' in self.run('shell','am','start','-W','-n',APP+'/.LinkActivity'), 'launch_failed')
        self.tap(('テストを開始','もう一度テスト'))
        self.wait('pairing',40)

    def pair(self, session, secret):
        challenge = self.read('challenge')
        require(re.fullmatch('[a-f0-9]{32}',challenge),'bad_challenge')
        config = dict(challenge=challenge, hash=session.key_hash, secret=b64(secret))
        self.run('shell','-T','run-as',APP,'dd','of=files/pair.tmp',stdin=json.dumps(config))
        self.run('shell','run-as',APP,'mv','files/pair.tmp','files/pair')
        return challenge

    def endpoint(self, challenge):
        info = obj(self.read('endpoint'))
        require(type(info) is dict and set(info)=={'host','pin','digest','challenge'} and
                info['challenge']==challenge and all(re.fullmatch('[0-9a-f]{64}', info[k])
                    for k in ('pin','digest')), 'endpoint_mismatch')
        return info

    def check_cleanup(self):
        # Failure to read the directory is not evidence that a file is absent.
        names = self.run('shell','run-as',APP,'ls','-1','files').splitlines()
        require('state' in names and not {'endpoint','pair','pair.tmp','challenge'}.intersection(names),
                'trial_data_left')


async def receive(host,port,local,pin):
    with tempfile.TemporaryDirectory(prefix='androp-link-') as target:
        receiver = engine.Engine()
        receiver.destination = target
        receiver.name = 'Link Lab'
        session = dict(id=uuid.uuid4().hex, direction='receive', central=str(uuid.uuid4()).upper(),
                       count=1, peer='Lab',local_address=local)
        receiver.session = session
        approvals, files = [], []
        def event(kind, **fields):
            if kind=='transfer' and fields.get('state')=='request':
                allowed = not approvals and (fields['name'],fields['count'],fields['total'])==(NAME,1,len(DATA))
                approvals.append(allowed)
                receiver.decisions[session['id']].set_result(allowed)
            if kind=='transfer' and fields.get('state')=='complete':
                files.extend(fields['files'])
            if kind=='diagnostic' and fields.get('error_type'):
                print('Engine',fields.get('phase'),fields['error_type'],flush=True)
        with patch.object(engine,'emit',event):
            await asyncio.wait_for(receiver.receive(session,host,port,None,union=True,
                                      trial_certificate=bytes.fromhex(pin)),30)
        require(session['state']=='complete' and approvals==[True] and len(files)==1, 'not_complete')
        require(files[0]['sha256']==hashlib.sha256(DATA).hexdigest() and
                (Path(target)/NAME).read_bytes()==DATA, 'digest_mismatch')
        print('Pinned TLS, 13-byte fixture saved, SHA-256 matched', flush=True)


async def virtual_beacon(session, phone, identifier, secret):
    from bumble import gatt,hci
    from bumble.core import AdvertisingData
    from bumble.device import Device
    from bumble.transport.android_netsim import open_android_netsim_transport
    from bumble.att import ATT_Error
    result = asyncio.get_running_loop().create_future()
    chunks = []
    owner = total = None

    def read(peer):
        nonlocal owner
        if owner is not None:
            raise ATT_Error(0x0e)
        owner = peer
        print('Guest read 9954',flush=True)
        return session.status(peer)

    def write(peer,value):
        nonlocal total
        try:
            require(owner is peer and not result.done() and 3<len(value)<=512 and value[0]==0xa1,
                    'unexpected_fragment')
            if total is None:
                total = value[2]
            require(1<=total<=32 and value[2]==total and value[1]==len(chunks),'fragment_order')
            chunks.append(bytes(value[3:]))
            require(sum(map(len,chunks))<=512, 'too_long')
            if len(chunks)==total:
                result.set_result((peer, b''.join(chunks)))
        except LabError:
            if not result.done():
                result.set_exception(LabError('fragment_rejected'))
            raise ATT_Error(0x0e) from None

    async with await open_android_netsim_transport('127.0.0.1:0,name=androp-link') as transport:
        dev = Device.with_hci('Link Lab',hci.Address('F1:10:00:00:00:43'),transport.source,transport.sink)
        dev.gatt_server.max_mtu = 185
        char = gatt.Characteristic
        dev.add_service(gatt.Service('FFF0',[
            char('9954',char.Properties.READ,char.Permissions.READABLE,gatt.CharacteristicValue(read=read)),
            char('9953',char.Properties.WRITE,char.Permissions.WRITEABLE,gatt.CharacteristicValue(write=write))]))
        await dev.power_on()
        ad = AdvertisingData([(1,b'\x06'), (3,b'\xf0\xff'), (7,identifier.bytes[::-1])])
        await dev.start_advertising(advertising_data=bytes(ad))
        try:
            challenge = await asyncio.to_thread(phone.pair, session,secret)
            peer, packet = await asyncio.wait_for(result,46)
            info = phone.endpoint(challenge)
            group = session.accept(peer,open_payload(packet,secret,session.key_hash),expected_digest=info['digest'])
            print('Guest sealed 9953 transfer verified, fragments',len(chunks),flush=True)
            await asyncio.to_thread(phone.wait,'serving',6)
            return group, info
        finally:
            await dev.stop_advertising()


async def mac_beacon(session,phone,identifier,secret):
    proc = await asyncio.create_subprocess_exec(str(BEACON), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)

    async def event(expected,seconds):
        raw = await asyncio.wait_for(proc.stdout.readline(),seconds)
        require(raw and len(raw)<1100, 'helper_closed')
        entry = obj(raw)
        if entry.get('event')=='failed' and re.fullmatch('[a-z_]+',entry.get('reason','')):
            raise LabError('beacon_'+entry['reason'])
        require(entry.get('event')==expected,'beacon_protocol')
        print('Mac Bluetooth',expected,flush=True)
        return entry
    try:
        status = session.prepared_status()
        proc.stdin.write((json.dumps(dict(session=str(identifier),status=b64(status)))+'\n').encode())
        await proc.stdin.drain()
        await event('ready',65)
        # Start group creation only after macOS has authorized the advertiser.
        await asyncio.to_thread(phone.start)
        challenge = await asyncio.to_thread(phone.pair,session,secret)
        await event('read',46)
        peer = object()
        require(session.status(peer)==status,'wrong_status')
        offer = await event('offer',5)
        payload = open_payload(base64.b64decode(offer['data'],validate=True),secret,session.key_hash)
        info = phone.endpoint(challenge)
        group = session.accept(peer,payload,expected_digest=info['digest'])
        print('Mac authenticated 9953 and verified group commitment',flush=True)
        await asyncio.to_thread(phone.wait,'serving',6)
        require(await asyncio.wait_for(proc.wait(),4)==0,'helper_shutdown')
        return group,info
    finally:
        if proc.returncode is None:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(),2)
            except asyncio.TimeoutError:
                proc.terminate()
                await proc.wait()


def run(args):
    phone = Phone(args.virtual)
    if not args.virtual:
        device = mac_test.wifi()
        require(args.return_ssid and mac_test.saved(device,args.return_ssid) and
                all(mac_test.lease(device)) and mac_test.DEFAULT_HELPER.is_file(), 'unsafe_return_path')
    session = IncomingTrial()
    identifier = uuid.UUID(hex=session.key_hash[:32])
    secret = secrets.token_bytes(32)
    try:
        if args.virtual:
            phone.start()
            group,info = asyncio.run(virtual_beacon(session,phone,identifier,secret))
        else:
            group,info = asyncio.run(mac_beacon(session,phone,identifier,secret))
        if args.virtual:
            port = phone.run('forward','--no-rebind','tcp:0','tcp:'+str(group.port))
            require(port.isdigit() and 0<int(port)<65536,'bad_forward')
            try:
                asyncio.run(receive('127.0.0.1',int(port),'127.0.0.1',info['pin']))
            finally:
                phone.run('forward','--remove','tcp:'+port)
        else:
            def transfer(host,port,source):
                require(phone.state()=='serving' and obj(phone.read('endpoint'))==info, 'session_changed')
                asyncio.run(receive(host,port,source,info['pin']))
            network=dict(host=info['host'],port=group.port,ssid=group.ssid,psk=group.psk)
            mac_test.with_group(network,transfer,return_ssid=args.return_ssid,dhcp_owner=True)
        phone.wait('complete',12)
        phone.check_cleanup()
        print('Android completion and temporary group cleanup confirmed',flush=True)
    except Exception:
        print('Phone final state',phone.state(),flush=True)
        stage = phone.read('link_stage')
        if re.fullmatch('ble_[a-z_]+',stage):
            print('Last BLE step',stage,flush=True)
        if phone.state() in ('starting','pairing','starting_tls','serving') or phone.state().startswith('ble_'):
            try:
                phone.tap(('停止',))
                phone.wait('stopped',12)
            except Exception:
                print('Check Android cleanup',phone.state(),flush=True)
        raise
    finally:
        session.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--virtual',action='store_true')
    mode.add_argument('--usb',action='store_true')
    parser.add_argument('--return-ssid')
    args=parser.parse_args()
    try:
        run(args)
    except LabError as exc:
        sys.exit('Link Lab stopped: '+str(exc))
    except Exception as exc:
        # Exception messages may contain command arguments or network information.
        import traceback
        where=traceback.extract_tb(exc.__traceback__)[-1]
        sys.exit(f'Link Lab stopped: {type(exc).__name__} in {Path(where.filename).name} line {where.lineno}')
