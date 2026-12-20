# SPDX-License-Identifier: GPL-3.0-only
"""In-memory registration for the account beta's ordinary Lyra transfers."""
import asyncio
import base64
import time

import xiaomi_link


_MAX_LINE = 24000  # bytes, including the LF


def _decode(line):
    try:
        # Share the account helper's UTF-8, duplicate-key and CR checks.
        request = xiaomi_link._object(line)
        if request == {'command': 'clear'}:
            return 'off', None, 0
        if (request.keys() != {'command', 'record'} or request['command'] != 'bind'
                or type(request['record']) is not str):
            raise ValueError
        data = base64.b64decode(request['record'], validate=True)
        if base64.b64encode(data).decode('ascii') != request['record']:
            raise ValueError
        expiry = xiaomi_link.validate_record(data)['expiresAt']
        return 'ready', data, expiry
    except xiaomi_link.LinkError as error:
        if error.args == ('expired',):
            return 'expired', None, 0
    except Exception:
        pass  # Neither the command nor parser/validator errors may be logged.
    return 'invalid', None, 0


class XiaomiBinding:
    def __init__(self, engine, emit):
        self._engine = engine
        self._emit = emit
        self._state = None
        self._data = None
        self._expiry = 0
        self.generation = 0

    @property
    def active(self):
        return self._data is not None and time.time() < self._expiry

    def record(self):
        if not self.active:
            raise RuntimeError('Xiaomi registration unavailable')
        return self._data

    async def _change(self, state, data=None, expiry=0):
        if state == self._state and data == self._data and expiry == self._expiry:
            return
        had_record = self._data is not None
        self.generation += 1
        self._data, self._expiry = None, 0
        if had_record:
            await self._engine._stop_bound_lyra()
        # A previous session may have taken time to wind down.
        if data is not None and time.time() >= expiry:
            state, data, expiry = 'expired', None, 0
        self._state, self._data, self._expiry = state, data, expiry
        if self._engine.native_discovery is not None:
            self._engine.native_discovery.sync()
        if self._engine.lyra_receiver is not None:
            self._engine.lyra_receiver.sync()
        self._emit('xiaomi_binding', state=state)

    async def _feed(self, pending, chunk):
        # None discards the remainder of an oversized frame. Never interpret
        # its suffix as a new command, even across multiple socket reads.
        parts = chunk.split(b'\n')
        for index, part in enumerate(parts):
            if pending is not None:
                if len(pending) + len(part) >= _MAX_LINE:
                    pending = None
                    await self._change('invalid')
                else:
                    pending.extend(part)
            if index < len(parts) - 1:
                if pending is not None:
                    await self._change(*_decode(bytes(pending)))
                pending = bytearray()
        return pending

    async def watch(self, channel):
        """Single reader and writer of binding state on the engine event loop."""
        loop = asyncio.get_running_loop()
        pending = bytearray()
        with channel:
            try:
                while True:
                    # Do not cancel a recv when an expiry timer fires: it may
                    # already have consumed the next clear/bind from the socket.
                    read = asyncio.create_task(loop.sock_recv(channel, _MAX_LINE))
                    try:
                        while self._data is not None and not read.done():
                            delay = min(1, self._expiry - time.time())  # recheck on wake
                            if delay <= 0:
                                await self._change('expired')
                                break
                            await asyncio.wait((read,), timeout=delay)
                        chunk = await read
                    finally:
                        if not read.done():
                            read.cancel()
                            await asyncio.gather(read, return_exceptions=True)
                    del read
                    if not chunk:
                        await self._change('off' if pending == b'' else 'invalid')
                        return
                    pending = await self._feed(pending, chunk)
                    del chunk
            except Exception:
                await self._change('invalid')
            finally:
                # Engine shutdown also cancels all Lyra jobs. Drop the record
                # without starting a new receiver or reporting a fresh state.
                if self._data is not None:
                    self.generation += 1
                    self._data, self._expiry = None, 0
