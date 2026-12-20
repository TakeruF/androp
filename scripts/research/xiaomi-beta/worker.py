# SPDX-License-Identifier: GPL-3.0-only
"""Isolated Xiaomi beta hook. Does not enable the general vendor lab."""
import sys

sys._androp_xiaomi_beta = True


def _check_linked_host(flag):
    if (sys.argv[1:] != [flag] or sys.platform != 'darwin'
            or getattr(sys, 'frozen', False) is not True
            or getattr(sys, '_androp_xiaomi_beta', False) is not True
            or getattr(sys, '_androp_xiaomi_account_beta', False) is not True
            or getattr(sys, '_androp_vendor_beta', False)):
        sys.exit(2)
    from lyra_channel import bundle_id
    if bundle_id() != 'com.takeruf.anDrop.beta':
        raise ValueError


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


async def _check_binding(channel):
    import asyncio
    import os
    from types import SimpleNamespace

    if (channel.getblocking() or channel.get_inheritable()
            or not all(os.path.samestat(os.fstat(fd), os.stat(os.devnull)) for fd in (0, 2))):
        raise ValueError

    from lyra_account_binding import XiaomiBinding
    import lyra_account_channel
    lyra_account_channel._host()  # Import the shipped channel/auth libraries, never open a session.

    events = []
    expected = [('xiaomi_binding', 'invalid'), ('xiaomi_binding', 'off')]

    class FixtureBinding(XiaomiBinding):
        # Only the exact two lines may reach the real decoder. Check clear
        # before EOF, since watch() can also report 'off' on disconnect.
        remaining = b'{"command":"bind","record":"e30="}\n{"command":"clear"}\n'

        async def _feed(self, pending, chunk):
            if not self.remaining.startswith(chunk):
                raise ValueError
            pending = await super()._feed(pending, chunk)
            self.remaining = self.remaining[len(chunk):]
            if not self.remaining and (pending != b'' or events != expected):
                raise ValueError
            return pending

    binding = FixtureBinding(SimpleNamespace(native_discovery=None, lyra_receiver=None),
                             lambda event, *, state: events.append((event, state)))
    async with asyncio.timeout(15):
        await binding.watch(channel)
    if binding.remaining or binding.active or events != expected:
        raise ValueError


if any(arg.partition('=')[0] == '--xiaomi-binding-offline-check' for arg in sys.argv[1:]):
    try:
        _check_linked_host('--xiaomi-binding-offline-check')
        with _linked_input() as channel:
            import asyncio
            asyncio.run(_check_binding(channel))
        print('Xiaomi binding offline check passed', flush=True)
    except Exception:
        sys.exit(1)
    sys.exit(0)


if any(arg.partition('=')[0] == '--xiaomi-linked-engine' for arg in sys.argv[1:]):
    try:
        _check_linked_host('--xiaomi-linked-engine')
    except Exception:
        sys.exit(2)
    try:
        sys._androp_xiaomi_input = _linked_input()
    except OSError:
        # Only a dedicated descriptor failure permits a restart without binding.
        sys.exit(78)
    except Exception:
        sys.exit(2)


# Never let an account invocation fall through to the normal engine's stdin.
if any(arg.partition('=')[0] == '--xiaomi-account' for arg in sys.argv[1:]):
    if (sys.argv[1:] != ['--xiaomi-account']
            or getattr(sys, '_androp_xiaomi_account_beta', False) is not True):
        sys.exit(2)
    try:
        import xiaomi_link
        sys.exit(xiaomi_link.main())
    except Exception:
        # Do not let the frozen bootloader print exception details or pipe data.
        sys.exit(1)


async def _check_xiaomi():
    """Check both roles in the actual sandbox without advertising or scanning."""
    import asyncio
    from types import SimpleNamespace

    from engine import Engine
    from lyra_advertise import _txt
    from lyra_channel import LyraChannel, bundle_id
    from lyra_discovery import LyraWLAN, account_beta
    from lyra_receive import LyraReceiver
    from lyra_transfer import frame, integer, number, parse_frame
    from native_discovery import NativeDiscovery
    from vendor_lan import GROUPS

    if (getattr(sys, '_androp_vendor_beta', False) or set(GROUPS) != {'lyra'}
            or bundle_id() != 'com.takeruf.anDrop.beta'):
        raise RuntimeError('unexpected beta configuration')
    engine = Engine()
    if any(x is not None for x in (engine.vivo, engine.vivo_requester, engine.union_candidates, engine.direct)):
        raise RuntimeError('other vendor experiment active')
    # Never emit a device name to stdout during the diagnostic.
    engine.publish_peers = lambda: None
    linked = account_beta()
    discovery = NativeDiscovery(engine, lambda *_args, **_kwargs: None, lyra_only=True)
    discovery._found(LyraWLAN(12345, 'REDMI', 10, 3), '192.0.2.1', 'en0', 0)
    if linked:
        if discovery.rows():
            raise RuntimeError('Lyra picker available without registration')
    else:
        row, = discovery.rows()
        if not row['id'].startswith('lyra:') or discovery.select(row['id']).port != 12345:
            raise RuntimeError('Lyra picker check failed')

    receiver = LyraReceiver(engine, lambda *_args, **_kwargs: None)
    engine._observe_enabled = True
    engine.trusted_only = False
    # The diagnostic never receives a registration. An account build must
    # therefore keep its normal receiver off, even in Everyone mode.
    if ((engine.xiaomi_binding is not None) != linked
            or (linked and engine.xiaomi_binding.active)
            or receiver._eligible() != (not linked)
            or b'MediumType=128' not in _txt(12345, '12345678', 'anDrop', account=linked)):
        raise RuntimeError('Lyra receive check failed')
    engine.trusted_only = True
    if receiver._eligible():
        raise RuntimeError('Lyra offered to unverified senders in trusted-only mode')

    left, right = asyncio.Queue(), asyncio.Queue()
    async with asyncio.timeout(5):
        first, second = await asyncio.gather(
            LyraChannel.open(SimpleNamespace(send=left.put, receive=right.get)),
            LyraChannel.accept(SimpleNamespace(send=right.put, receive=left.get)))
        for index, (sender, recipient) in enumerate(((first, second), (second, first)), start=1):
            await sender.send(frame(5, integer(1, index), integer(2, 1)))
            branch, record = parse_frame(await recipient.receive())
            if branch != 5 or number(record, 1) != index:
                raise RuntimeError('Lyra channel check failed')


if sys.argv[1:] == ['--xiaomi-offline-check']:
    import asyncio
    asyncio.run(_check_xiaomi())
    print('Xiaomi offline check passed', flush=True)
    raise SystemExit(0)
