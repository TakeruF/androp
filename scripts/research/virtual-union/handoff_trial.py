# SPDX-License-Identifier: GPL-3.0-only
"""Private netsim -> Wi-Fi Direct -> two TLS transfers. Never target a physical radio."""
import asyncio
import json
import logging
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from types import SimpleNamespace

import wire_trial as wire
from wire_trial import require
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from virtual_union_check import Scan, _canonical
from union_probe import _resolve, _uuid
from union_handoff import TrialGroup

OWNER = 'local.androp.group'
CLIENT = wire.PACKAGE
BRANDS = ('HONOR', 'Xiaomi', 'vivo')


def owner(*args, allow_error=False):
    adb = [Path(os.environ['ANDROID_HOME'])/'platform-tools/adb', '-s', 'emulator-5558']
    name = subprocess.check_output([*adb, 'emu', 'avd', 'name'], text=True, timeout=6)
    require(name.splitlines()[0] == 'AndropP2pOwner', 'unexpected owner')
    result = subprocess.run([*adb, *args], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE if args[0]=='exec-out' else subprocess.STDOUT,
                            text=True, timeout=30)
    if not allow_error:
        result.check_returncode()
    return result.stdout.strip()


def contents(adb, package, name):
    return adb('exec-out', 'run-as', package, 'cat', 'files/'+name, allow_error=True)


def state(adb, package):
    result = contents(adb, package, 'state')
    return result if re.fullmatch('[A-Za-z0-9_]{1,116}', result) else 'unknown'


def wait_owner(expected):
    for _ in range(60):
        current = state(owner, OWNER)
        if current == expected:
            return
        require(not current.startswith('failed_'), current)
        time.sleep(.4)
    raise RuntimeError('group owner timeout at ' + expected)


def isolated(adb):
    for options in (('ip','route','get','192.0.2.1'), ('ip','-6','route','get','2001:db8::1')):
        result = adb('shell', *options, allow_error=True)
        if 'unreachable' not in result.lower():
            return False
    return True


def prepare_radios(adb):
    # Both named AVDs are newly created in WORK. Drop the emulator's built-in
    # simulated AP, leaving the Wi-Fi radio available for peer-to-peer only.
    require(adb('shell','getprop','ro.hardware') == 'ranchu', 'not an emulator')
    adb('shell','svc','data','disable')
    if adb('shell','cmd','connectivity','airplane-mode') == 'enabled':
        adb('shell','cmd','connectivity','airplane-mode','disable')
        time.sleep(2)
        adb('shell','svc','data','disable')
    adb('shell','svc','wifi','enable')
    adb('shell','svc','bluetooth','enable')
    for _ in range(20):
        if re.search(r'Wi-?Fi is enabled', adb('shell','cmd','wifi','status'), re.I):
            break
        time.sleep(.5)
    networks = adb('shell','cmd','wifi','list-networks')
    for line in networks.splitlines():
        match = re.fullmatch(r'\s*([0-9]+)\s+AndroidWifi\s+.*', line)
        if match:
            adb('shell','cmd','wifi','forget-network', match[1])
    for _ in range(20):
        bt = adb('shell','settings','get','global','bluetooth_on')
        if bt != '1':
            adb('shell','cmd','bluetooth_manager','enable', allow_error=True)
        if bt == '1' and isolated(adb) and re.search(r'Wi-?Fi is enabled', adb('shell','cmd','wifi','status'), re.I):
            return
        time.sleep(.5)
    raise RuntimeError('Wi-Fi Direct isolation failed: radio=' + str(bt == '1') + ' isolated=' + str(isolated(adb)))


def group_info(raw):
    group = json.loads(raw)
    require(set(group) == {'ssid','psk','port','freq'} and
            re.fullmatch('DIRECT-AB-[a-f0-9]{10}', group['ssid']) and
            re.fullmatch('[a-f0-9]{24}', group['psk']) and
            type(group['port']) is int and 1024 <= group['port'] <= 65535 and
            type(group['freq']) is int and 0 <= group['freq'] <= 7100, 'invalid test group')
    # Do not present Android's masked GO address as a usable radio address.
    # Placeholder for the codec only. Android joins by lab SSID and passphrase.
    return dict(group, id=secrets.token_hex(8), mac='02:00:00:00:00:43')


def commitment(group):
    return TrialGroup(**group).digest()


async def exchange(peer, brand, expected, group, control):
    await peer.request_mtu(185)
    services = await peer.discover_service('9955')
    require(len(services) == 1, 'unexpected service count')
    chars = await peer.discover_characteristics(['9953','9954'], services[0])
    mapped = [SimpleNamespace(uuid=_canonical(bytes(c.uuid)), source=c, properties=[
        name for bit, name in ((2,'read'),(8,'write')) if c.properties & bit]) for c in chars]
    _, read = _resolve([SimpleNamespace(uuid=_canonical(bytes(services[0].uuid)),
                                       characteristics=mapped)], allow_lan=False)
    require(read is not None, 'bad GATT profile')
    write, = [char for char in mapped if char.uuid == _uuid('9953')]
    started = time.monotonic()
    raw = await read.source.read_value()
    data = TrialGroup(**group).encode(brand, raw, expected)
    if control == 'timeout':
        await asyncio.sleep(5.6)
        return
    if control == 'commitment_mismatch':
        # Well-formed packet with a different port. The write can be ACKed
        # but the recovered group must never reach WifiP2pManager.
        data = data.replace(b'"port":34567', b'"port":34568')
        require(json.loads(data)['port'] == 34568, 'negative control unchanged')
    await write.source.write_value(data, with_response=True)
    elapsed = round((time.monotonic() - started) * 1000)
    print(brand, '9954 read -> 9953 ACK', elapsed, 'ms, bytes:', len(data),
          'OEM group JSON', flush=True)


async def deliver(guest, brand, group, pin, control=None):
    from bumble import hci
    from bumble.device import Device, Peer
    from bumble.transport.android_netsim import open_android_netsim_transport
    args = ['--es','brand',brand]
    require(re.fullmatch('[a-f0-9]{64}', pin), 'bad certificate pin')
    args.extend(['--es','commitment',commitment(group),'--es','pin',pin])
    result = await asyncio.to_thread(guest, 'shell','am','start','-W','-n',CLIENT+'/.Join',*args)
    require('Status: ok' in result, 'receiver launch failed')
    await wire.wait_state(guest, 'ready')
    expected = contents(guest, CLIENT, 'peer')
    require(re.fullmatch('[0-9a-f]{64}', expected), 'missing peer pin')
    await asyncio.sleep(2.5)
    scan = Scan()
    async with await open_android_netsim_transport('127.0.0.1:0,name=androp-handoff') as t:
        radio = Device.with_hci('anDrop lab', hci.Address('F1:10:00:00:00:42'), t.source, t.sink)
        await radio.power_on()
        radio.on('advertisement', scan.observe)
        await radio.start_scanning(active=True, scanning_phys=[hci.Phy.LE_1M])
        try:
            await asyncio.sleep(3)
        finally:
            radio.remove_listener('advertisement', scan.observe)
            await radio.stop_scanning()
        address = scan.select(brand)
        require(address is not None, 'scan ' + scan.report['check'])
        channel = await radio.connect(address, timeout=8)
        try:
            await exchange(Peer(channel), brand, expected, group, control)
        finally:
            await channel.disconnect()


async def test(guest, work, brands):
    def endpoint(*args, **kwargs):
        # Only the owner gets an ADB network path. All TLS traffic must cross P2P.
        return (owner if args[0] in ('forward','reverse') else guest)(*args, **kwargs)

    for control in ('commitment_mismatch', 'timeout'):
        guest('shell','am','force-stop',CLIENT)
        guest('shell','run-as',CLIENT,'rm','-f','files/state')
        fake = group_info(json.dumps(dict(ssid='DIRECT-AB-' + secrets.token_hex(5),
                                          psk=secrets.token_hex(12), port=34567, freq=2412)))
        await asyncio.wait_for(deliver(guest, 'HONOR', fake, '0'*64, control), 35)
        await wire.wait_state(guest, 'failed_'+control)
        require(not re.fullmatch('p2p_client_.*', contents(guest,CLIENT,'route')), 'unexpected join')
        print('HONOR lab control rejected:', control, flush=True)

    for brand in brands:
        guest('shell','am','force-stop',CLIENT)
        owner('shell','am','force-stop',OWNER)
        owner('shell','run-as',OWNER,'rm','-f','files/state')
        owner('shell','am','start','-W','-n',OWNER+'/.Owner')
        await asyncio.to_thread(wait_owner, 'ready')
        group = group_info(contents(owner, OWNER, 'group'))
        print(brand, 'new group ready, awaiting BLE', flush=True)

        async def handoff(pin):
            try:
                await deliver(guest, brand, group, pin)
            except Exception as exc:
                print('handoff failed:', type(exc).__name__, flush=True)
                raise

        profile = brand.lower()
        await wire.send(endpoint, profile, handoff=handoff)
        require(contents(guest, CLIENT, 'route') == 'p2p_client_'+brand, 'P2P join missing')
        await asyncio.to_thread(wait_owner, 'relayed')
        await wire.receive(endpoint, work, profile)
        await asyncio.to_thread(wait_owner, 'complete')
        print(brand, 'Wi-Fi Direct: two TLS connections each way, SHA-256 matched', flush=True)


def run(guest, work, *, mode, samples):
    require((work/'avd/AndropP2pOwner.avd').is_dir() and
            os.environ.get('ANDROID_AVD_HOME') == str(work/'avd') and
            os.environ.get('TMPDIR') == str(work/'tmp'), 'not an isolated lab')
    logging.disable(logging.CRITICAL)
    os.environ.pop('GRPC_TRACE', None)
    os.environ['GRPC_ENABLE_FORK_SUPPORT'] = '0'
    os.environ['no_grpc_proxy'] = '127.0.0.1'
    try:
        prepare_radios(owner)
        prepare_radios(guest)
        require(isolated(owner) and isolated(guest), 'external route')
        print('Private netsim radios ready, no external route', flush=True)
        require(mode in ('handoff', 'reverse', 'both'), 'invalid group test')
        if mode in ('handoff', 'both'):
            asyncio.run(test(guest, work, BRANDS))
        if mode in ('reverse', 'both'):
            import incoming_trial
            received = work/'received'
            received.mkdir()
            asyncio.run(incoming_trial.run(guest, work, samples, received))
    except Exception:
        print('Last states:', state(owner, OWNER), state(guest, CLIENT), flush=True)
        raise
