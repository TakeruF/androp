# SPDX-License-Identifier: GPL-3.0-only
"""Run Transfer Lab against an isolated Android emulator and Mac loopback."""
import asyncio, hashlib, ipaddress, re, subprocess, sys, time
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'Sources'))
from network_routes import LANAddress
from transfer_trial import RoundTrip, DIGEST, NAME

PACKAGE = 'com.takeruf.androp.transferlab'


def adb(*args):
    process = subprocess.run(['adb','-s','emulator-5576',*args], capture_output=True, timeout=20)
    if process.returncode:
        raise ValueError('ADB command failed')
    return process.stdout


def ui():
    raw = adb('exec-out','uiautomator','dump','/dev/tty')
    tree = ET.fromstring(raw.partition(b'</hierarchy>')[0] + b'</hierarchy>')
    return [node.attrib for node in tree.iter('node') if node.get('package') == PACKAGE]


def wait(label):
    for _ in range(6):
        try:
            nodes = ui()
        except ET.ParseError:
            continue
        if any(n.get('text') == label for n in nodes):
            return nodes
        time.sleep(.2)
    raise AssertionError('Screen not reached: '+label)


def click(node):
    x, y, x2, y2 = map(int,re.findall(r'\d+',node['bounds']))
    adb('shell','input','tap',str((x+x2)//2),str((y+y2)//2))


def tap(label):
    nodes=wait(label)
    click(next(n for n in nodes if n.get('text') == label))


def pair(endpoint, code):
    adb('shell','am','start','-S','-W','-n',PACKAGE+'/.MainActivity')
    tap('Pair Wi-Fi')
    for index, value in enumerate([endpoint, code]):
        fields=[n for n in wait('Connect') if n['class']=='android.widget.EditText']
        click(fields[index])
        adb('shell','input','text',value)
        adb('shell','input','keyevent','KEYCODE_BACK')
    tap('Connect')


async def run(mode):
    started = asyncio.get_running_loop().create_future()
    observed=[]
    paired=asyncio.Event()
    def stage(code, **values):
        observed.append(code)
        print(code,flush=True)
        if code == 'trial_listening':
            started.set_result((values['endpoint'], values['pin']))

    async def decision(code, **values):
        stage(code)
        if code == 'trial_compare':
            nodes=await asyncio.to_thread(wait, 'Compare on Mac')
            assert any(n.get('text')==values['check'] for n in nodes)
            paired.set()
            return mode != 'unpaired'
        return mode != 'decline_return'

    trial=RoundTrip(stage,decision)
    host=LANAddress('lo0','127.0.0.1',ipaddress.IPv4Network('127.0.0.0/8'))
    task=asyncio.create_task(trial.run(host,alias='10.0.2.2'))
    try:
        done,_=await asyncio.wait([task,started],return_when=asyncio.FIRST_COMPLETED)
        if task in done:raise AssertionError(task.result())
        endpoint, pin=await started
        if mode=='bad_pin':pin=f'{(int(pin)+1)%10**12:012d}'
        await asyncio.to_thread(pair, endpoint, pin)
        if mode=='bad_pin':
            await asyncio.to_thread(wait,'Connection failed')
            assert observed==['trial_listening'] and not trial.downloaded
            print('wrong pin rejected before WebSocket',flush=True)
            return
        ready=asyncio.create_task(paired.wait())
        await asyncio.wait([ready,task],timeout=16,return_when=asyncio.FIRST_COMPLETED)
        if not paired.is_set():
            ready.cancel()
            raise AssertionError((observed,task.result() if task.done() else 'no channel'))
        if mode!='unpaired':
            await asyncio.to_thread(tap,'Reject' if mode=='decline' else 'Accept')
            if mode!='decline':
                await asyncio.to_thread(tap,'Send back')
                content=adb('exec-out','run-as',PACKAGE,'cat','files/'+NAME)
                assert hashlib.sha256(content).hexdigest()==DIGEST
        result=await asyncio.wait_for(task,20)
        expected,screen={'success':('trial_verified','Round trip · SHA-256 OK'),
                         'decline':('trial_phone_declined','Rejected · no download'),
                         'decline_return':('trial_mac_declined','Mac declined'),
                         'unpaired':('trial_unpaired','Pairing failed')}[mode]
        print(mode,*observed,result,flush=True)
        assert result==expected and trial.downloaded==(mode in ['success','decline_return'])
        await asyncio.to_thread(wait,screen)
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)


if __name__=='__main__':
    if adb('emu','avd','name').decode().splitlines()[0]!='anDropNext' or adb('shell','getprop','ro.hardware').strip() not in (b'ranchu',b'goldfish'):
        raise RuntimeError('Use the isolated anDropNext emulator only')
    for mode in sys.argv[1:] or ['success','decline','decline_return','unpaired','bad_pin']:
        asyncio.run(run(mode))
