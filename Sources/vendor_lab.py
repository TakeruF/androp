# SPDX-License-Identifier: GPL-3.0-only
"""Session-bound diagnostic actions. No listeners until an explicit test is chosen."""
import asyncio
import re
import subprocess
import time
from network_routes import interfaces
from vivo_native import VivoReceiver
from vivo_request import VivoRequester
from honor_contact import HonorContact
from honor_native import observe_honor_lan


def environment():
    status = dict(localNetwork='unknown', firewall='unknown', tunnelInterfaces='unknown')
    try:
        status['lan'] = [(item.interface, item.address) for item in interfaces()]
        names = subprocess.check_output(['/sbin/ifconfig','-l'], timeout=2, text=True)
        status['tunnelInterfaces'] = [n for n in names.split() if re.fullmatch(r'(utun|ipsec|ppp)\d+', n)]
        output = subprocess.check_output(['/usr/libexec/ApplicationFirewall/socketfilterfw','--getglobalstate'],
                                         timeout=2, text=True, stderr=subprocess.DEVNULL)
        if match := re.search(r'State = ([012])', output):
            status['firewall'] = int(match[1])
    except (OSError, subprocess.SubprocessError):
        pass
    return status


class VendorLab:
    def __init__(self, engine, emit):
        self.engine, self.emit = engine, emit
        self.trace = engine.trace
        self.mode = None
        self.epoch = 0
        self.worker = self.action = None
        self.vivo = self.honor = self.requester = None
        self.count = 0
        self.expiry = None

    @property
    def receiving(self):
        return self.mode == 'vivo_rx' and self.allowed()

    def allowed(self):
        return (self.trace.raw and self.trace.session and time.monotonic() < self.trace.deadline
                and self.engine.scan_enabled and not self.engine.trusted_only)

    def relay(self, event, **fields):
        if not self.mode or not self.allowed():
            return
        code = fields.get('code') or fields.get('detail')
        if code:
            self.trace.detail(self.mode, event=event, code=code)
        if event != 'diagnostic':
            self.emit('lab', session=self.trace.session, mode=self.mode, eventName=event,
                      code=code, candidates=fields.get('candidates'), packets=self.count)

    def stop(self):
        if self.mode:
            self.trace.detail(self.mode, event='stop', packets=self.count)
        self.mode = None
        if self.expiry:
            self.expiry.cancel()
            self.expiry = None
        if self.honor:
            self.honor.stop()
        if self.vivo:
            self.vivo.sync(enabled=False)
        for task in (self.worker, self.action):
            if task and (self.engine.session or {}).get('task') is task and self.engine.session.get('state') in ('transferring','confirming','complete'):
                continue
            if task and not task.done() and task is not asyncio.current_task():
                task.cancel()
        self.worker = self.action = self.vivo = self.honor = self.requester = None

    def observe(self, layer, origin, data):
        self.count += 1
        self.relay('count')
        self.trace.packet(layer,'rx',data,peer=origin[0],port=origin[1],packet=self.count)

    def note(self, code):
        self.relay('status', code=code)

    def targets(self):
        if self.mode == 'vivo_tx':
            self.relay('targets', candidates=self.vivo.rows())

    async def run(self, mode):
        try:
            if mode.startswith('vivo'):
                await self.vivo.run()
            else:
                await observe_honor_lan(self.note, searching=lambda: self.epoch if mode=='honor_tx' else None,
                    responder=self.honor.responder if mode=='honor_rx' else None,
                    packet_log=lambda source,data:self.observe('HONOR',source,data))
        except Exception as error:
            self.trace.failure(error)
            self.note('unavailable')

    async def command(self, obj):
        if not self.allowed() or obj.get('session') != self.trace.session or self.engine.busy:
            return
        mode = obj.get('mode')
        if mode not in ('vivo_rx','vivo_tx','honor_rx','honor_tx'):
            return
        if 'id' not in obj:
            self.stop()
            self.mode = mode
            self.count = 0
            self.epoch += 1
            epoch = self.epoch
            def current_emit(event, **fields):
                if self.epoch == epoch:
                    self.relay(event, **fields)
            self.expiry = asyncio.get_running_loop().call_later(max(0, self.trace.deadline-time.monotonic()), self.stop)
            self.vivo = VivoReceiver(self.engine,current_emit,searching=lambda:
                self.epoch if self.mode=='vivo_tx' and self.allowed() else None)
            self.requester = VivoRequester(self.vivo,current_emit)
            self.honor = HonorContact(current_emit,lambda:self.mode=='honor_rx' and self.allowed() and not self.engine.busy)
            if mode.startswith('vivo'):
                self.vivo.sync(enabled=self.receiving)
            self.note('started')
            self.trace.detail(mode, packets=0)
            self.worker = self.engine.launch(self.run(mode))
            return
        if mode != self.mode or obj.get('confirmed') is not True or (self.action and not self.action.done()):
            return
        self.action = asyncio.current_task()
        try:
            if mode=='vivo_tx':
                await self.requester.request(dict(command='vivo_request', attempt=obj.get('attempt'), id=obj['id'], confirmed=True))
            elif mode=='vivo_rx':
                await self.vivo.accept(obj['id'], allow_offer=True)
            elif mode=='honor_rx':
                await self.honor.accept(dict(command='honor_accept',id=obj['id'],confirmed=True))
        except Exception as error:
            self.trace.failure(error)
            self.note('failed')
        finally:
            if self.action is asyncio.current_task():
                self.action = None
