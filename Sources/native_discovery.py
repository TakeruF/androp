# SPDX-License-Identifier: GPL-3.0-only
"""LAN discovery scoped to the ordinary beta receiver and recipient picker."""
import asyncio
from dataclasses import dataclass, replace
import re
import secrets
import subprocess
import sys
import time

from lyra_discovery import LyraFlush, account_beta, account_device_tag
from vendor_lan import LYRA_DESKTOP_TYPES, observe


async def observe_honor_lan(*args, on_visibility, **kwargs):
    # The Xiaomi build ships no HONOR listener or contact handler.
    from honor_native import observe_honor_lan as listen
    await listen(*args, on_visibility=on_visibility,
                 on_complete=lambda session: on_visibility(session, frozenset(), completed=True),
                 **kwargs)


# A network reply can explain an empty destination list. It cannot establish
# a transfer route, identify a similarly named BLE peer or confer trust.
_SIGNALS = {
    'lan_vivo_' + form + '_' + profile: 'vivo_suite' if profile == 'pcsuite' else 'vivo'
    for form in ('mobile', 'pad') for profile in ('pc_share', 'share_only', 'pcsuite')
}
_PICKER_FAILURES = {'lan_vivo_port_busy': 'vivo_port_busy', 'lan_vivo_denied': 'vivo_denied'}
_LYRA_WINDOW_SECONDS = 20
_XIAOMI_WINDOWS = 6


@dataclass(frozen=True, slots=True, repr=False)
class _Lease:
    """One independently advertised DNS owner, at most two per destination."""
    owner: bytes | None
    received: float
    expires: float
    bye_tags: frozenset[bytes]
    withdrawing: bool = False


@dataclass(frozen=True, slots=True, repr=False)
class Destination:
    handle: str
    name: str
    host: str
    port: int
    interface: str
    scope: int
    record_tag: bytes | None
    leases: tuple[_Lease, ...]
    account_tag: bytes | None = None
    medium: int = 128

    def matches_account_peer(self, peer) -> bool:
        """Check discovery consistency only, after channel authentication.

        The LAN header exposes only the prefix of the certified ID. The caller
        must separately bind the full peer, live registration and user consent
        to this connection. Never infer any of these from this comparison.
        """
        if (type(self.account_tag) is not bytes or not account_beta() or self.withdrawing
                or time.monotonic() >= self.expires):
            return False
        short = getattr(peer, 'short_id', None)
        full = getattr(peer, 'full_id', None)
        if (type(full) is not str or not re.fullmatch('[0-9A-F]{64}', full)
                or type(short) is not str or short != full[:8]):
            return False
        tag = account_device_tag(getattr(peer, 'device_type', None), bytes.fromhex(short))
        return tag is not None and secrets.compare_digest(self.account_tag, tag)

    @property
    def expires(self):
        # A pending goodbye can keep the row visible but cannot extend
        # the lifetime of the remaining selectable route.
        live = [lease.expires for lease in self.leases if not lease.withdrawing]
        return max(live) if live else max(lease.expires for lease in self.leases)

    @property
    def withdrawing(self):
        return all(lease.withdrawing for lease in self.leases)


class NativeDiscovery:
    def __init__(self, engine, emit, *, lyra_only=False):
        self.engine, self.emit = engine, emit
        self._lyra_only = lyra_only
        self._account = (getattr(sys, '_androp_xiaomi_account_beta', False) is True
                         or getattr(engine, 'xiaomi_binding', None) is not None)
        self._registration = self._binding_generation() if self._account else None
        self._active = {}
        self._lyra_rescan_at = 0
        self._targets = {}
        self._withdraw_timer = None
        self._generation = 0
        self._search = None
        self._search_started = 0
        self._honor_completed = None
        self._signals = {}
        self._honor_signals = frozenset()
        self._honor_contact = None

    def _binding_generation(self):
        binding = getattr(self.engine, 'xiaomi_binding', None)
        if self._lyra_only and account_beta() and getattr(binding, 'active', False) is True:
            generation = getattr(binding, 'generation', None)
            if type(generation) is int:
                return generation
        return None

    def _registration_current(self):
        return not self._account or (self._registration is not None
                                     and self._registration == self._binding_generation())

    async def answer_honor(self, obj):
        if self._honor_contact is not None:
            await self._honor_contact.accept(obj)
        else:
            self.emit('honor_progress', code='expired')

    def refresh_requests(self):
        """Read live invitations without renewing leases, starting listeners or replying."""
        if self._lyra_only or self.engine.trusted_only or not self.engine._may_observe_receiver():
            return
        now = time.monotonic()
        vivo = self.engine.vivo
        if vivo is not None and vivo.enabled and vivo._udp is not None and vivo._opening is None:
            rows = [dict(id=q.token, address=q.phone) for q in vivo._queries.values() if q.expires > now]
            if rows:
                self.emit('vivo_candidates', candidates=rows, refresh=True)
        contact = self._honor_contact
        if contact is not None and contact.job is None and contact.active():
            rows = [dict(id=q.handle, address=ip) for ip, q in contact.responder._pending.items()
                    if q.expires > now]
            if rows:
                self.emit('honor_candidates', candidates=rows, refresh=True)

    def notice(self, code):
        signal = _SIGNALS.get(code) or _PICKER_FAILURES.get(code)
        if self._lyra_only or self._search is None or signal is None:
            return
        first = signal not in self.signals()
        # The listener is opened once per search. Its failure lasts until
        # the next search, even after other observations have expired.
        self._signals[signal] = float('inf') if code in _PICKER_FAILURES else time.monotonic() + 20
        if first:
            self.engine.publish_peers()

    def signals(self):
        now = time.monotonic()
        return sorted(self._honor_signals.union(
            name for name, expires in self._signals.items() if now < expires))

    def searching(self):
        """Only express interest while the user is looking for a recipient."""
        return self._search

    def _expire(self, *, publishing=False):
        now = time.monotonic()
        withdrawn = False
        for key, row in tuple(self._targets.items()):
            remaining = tuple(lease for lease in row.leases if lease.expires > now)
            if not remaining:
                del self._targets[key]
                withdrawn |= any(lease.withdrawing for lease in row.leases)
            elif len(remaining) != len(row.leases):
                self._targets[key] = replace(row, leases=remaining)
        # A queued read can expire a row just before a different peer's
        # rescue reschedules the timer. Publish even in that ordering.
        if withdrawn and not publishing:
            self.engine.publish_peers()
        return now

    def _schedule_withdrawals(self):
        # One timer for all pending rows. Never retain a packet or a route in
        # a callback, and cancel it when the picker closes or a reply rescues it.
        if self._withdraw_timer is not None:
            self._withdraw_timer.cancel()
            self._withdraw_timer = None
        due = min((lease.expires for row in self._targets.values()
                   for lease in row.leases if lease.withdrawing), default=None)
        if due is not None:
            self._withdraw_timer = asyncio.get_running_loop().call_later(
                max(0, due - time.monotonic()), self._finish_withdrawals)

    def _finish_withdrawals(self):
        self._withdraw_timer = None
        self._expire()
        self._schedule_withdrawals()

    def rows(self):
        if not self._registration_current():
            return []
        self._expire(publishing=True)
        return [dict(id=row.handle, name=row.name, brand='Xiaomi', kind='unknown')
                for row in self._targets.values()]

    def select(self, handle):
        if not self._registration_current():
            return None
        self._expire()
        return next((row for row in self._targets.values()
                     if row.handle == handle and not row.withdrawing), None)

    def _forget_finished_lyra(self):
        if 'lyra' in self._active and self._active['lyra'].done():
            self._active.pop('lyra')

    def refresh_lyra(self):
        self._forget_finished_lyra()
        self.sync()

    def _withdraw(self, key, owners, now, *, flush):
        old = self._targets.get(key)
        if not old:
            return
        # RFC 6762 §10.2 protects records received in the preceding second
        # (a burst may span packets). An exact §10.1 goodbye has no such
        # exemption. Neither kind can restart grace or extend a shorter TTL.
        leases = tuple(
            replace(lease, withdrawing=True, expires=min(lease.expires, now + 1))
            if (lease.owner in owners and not lease.withdrawing
                and (not flush or now - lease.received > 1)) else lease
            for lease in old.leases)
        if leases != old.leases:
            self._targets[key] = replace(old, leases=leases)
            self._schedule_withdrawals()

    def _found(self, candidate, host, interface, scope):
        # A name or concurrent BLE advertisement is not proof of identity.
        # Bind the selection to one mDNS source, service port and interface.
        if not self._registration_current():
            return
        now = self._expire()
        key = (host, interface, scope)
        if isinstance(candidate, LyraFlush):
            self._withdraw(key, candidate.flushed, now, flush=True)
            return
        if candidate.deviceType in LYRA_DESKTOP_TYPES:
            # A desktop is never a phone, but a cache-flush replacement
            # can still retire a previous advertisement for this owner.
            if self._lyra_only and candidate.ttl:
                self.engine.scan_diagnostic('lan_lyra_type_excluded')
            if candidate.flushed:
                self._withdraw(key, candidate.flushed, now, flush=True)
            return
        # Account sends only support the two Android types accepted by the
        # channel. Missing ID evidence must never create a selectable route.
        if (self._account and candidate.ttl
                and (candidate.deviceType not in (1, 2) or candidate.account_tag is None
                     or candidate.record_tag is None or not candidate.owners)):
            if candidate.flushed:
                self._withdraw(key, candidate.flushed, now, flush=True)
            return
        old = self._targets.get(key)
        if old is None and len(self._targets) >= 16:
            return
        same_endpoint = old is not None and old.port == candidate.port and old.medium == candidate.medium
        same = same_endpoint and old.record_tag == candidate.record_tag
        if candidate.ttl == 0:
            # A Xiaomi bye can change the message envelope. Compare it
            # only against evidence from the same DNS owner.
            if same_endpoint and candidate.record_tag is not None:
                matches = {lease.owner for lease in old.leases
                           if same or not lease.bye_tags.isdisjoint(candidate.bye_tags)}
                self._withdraw(key, candidate.owners & matches, now, flush=False)
            return
        name = candidate.name or 'Xiaomi Share'
        owners = candidate.owners or {None}
        same = same and old.name == name and any(lease.owner in owners for lease in old.leases)
        handle = old.handle if same else 'lyra:' + secrets.token_hex(16)
        # A refresh rescues only its own complete records. A changed TXT or
        # port replaces the whole route and can never retarget an old handle.
        leases = {lease.owner: lease for lease in old.leases} if same else {}
        for owner in owners:
            # A mixed refresh supplies no bye evidence. Keep only what this
            # unexpired owner already established for the identical TXT.
            tags = candidate.bye_tags
            if not tags and owner in leases:
                tags = leases[owner].bye_tags
            leases[owner] = _Lease(owner, now, now + min(60, candidate.ttl), tags)
        self._targets[key] = Destination(handle, name, host, candidate.port, interface, scope,
                                         candidate.record_tag, tuple(leases.values()),
                                         account_tag=candidate.account_tag if self._account else None,
                                         medium=candidate.medium)
        if old and any(lease.withdrawing for lease in old.leases):
            self._schedule_withdrawals()
        if not same:
            self.engine.publish_peers()
        return True

    def _available(self):
        engine = self.engine
        return (self._registration_current() and engine._observe_enabled and engine.scan_enabled
                and not engine._observer_sleep and not engine._observer_handoffs
                and not engine.busy and not (engine.lan_check and not engine.lan_check.done())
                and not (engine.trial and engine.trial.job and not engine.trial.job.done()))

    def _can_refresh_public(self):
        # HONOR keeps listening after its active search. Keep the full
        # backoff for an unstarted, interrupted or failed search.
        engine = self.engine
        if self._lyra_only or engine.vivo is None or engine.vivo_requester is None:
            return False
        from honor_native import _ATTEMPTS, _EXTRA_ATTEMPTS, _INTERVAL
        # A pending connection has already consumed its row.
        return ((self._honor_completed == self._search
                 or time.monotonic() - self._search_started >= (_ATTEMPTS + _EXTRA_ATTEMPTS) * _INTERVAL)
                and engine.vivo._watcher is None and engine.vivo_requester.job is None
                and not engine.vivo.rows())

    def sync(self, *, rescan=False, file_handoff=False):
        engine = self.engine
        registration = self._binding_generation() if self._account else None
        changed = registration != self._registration
        if changed:
            # A replacement registration can be active immediately. Retire
            # the old listener and every selection even in that case.
            self._registration = registration
            self._set('lyra', False)
        available = self._available()
        lyra_picker = available and engine.discovering
        # Public discovery uses an ephemeral session. Closing the picker or
        # suspending it invalidates replies even if the UDP socket stays open.
        public = available and engine.huawei_enabled and not engine.trusted_only
        if self._honor_contact is not None and (not public or engine.discovering):
            self._honor_contact.stop()
        if not (public and engine.discovering):
            # Revoking a public session invalidates any simultaneous rescan.
            # Engine applies configuration before the next picker command.
            if self._search is not None:
                rescan = False
            self._search = None
            self._signals.clear()
            self._honor_signals = frozenset()
        elif self._search is None or (file_handoff and self._can_refresh_public()):
            refreshing = self._search is not None
            self._generation += 1
            self._search = self._generation
            if not self._lyra_only:
                self._search_started = time.monotonic()
            if refreshing:
                self._signals.clear()
                self._honor_signals = frozenset()
                engine.publish_peers()
        # Outgoing Lyra scans use the same eligibility on every handoff.
        # The public session is only needed for the optional final query.
        if (rescan and self._lyra_only and lyra_picker
                and time.monotonic() >= self._lyra_rescan_at):
            self._forget_finished_lyra()
        self._set('lyra', lyra_picker)
        if changed or 'lyra' not in self._active:
            had_targets = bool(self._targets)
            self._targets.clear()
            self._schedule_withdrawals()
            # An open picker can still offer other recipients during a send.
            if had_targets and engine.scan_enabled and engine.discovering:
                engine.publish_peers()
        if not self._lyra_only:
            self._set('honor', public)

    def _set(self, family, enabled):
        if enabled:
            if family not in self._active:
                self._active[family] = self.engine.launch(self._listen(family))
        elif task := self._active.pop(family, None):
            task.cancel()

    async def _listen(self, family):
        owner = asyncio.current_task()

        def current():
            # A completed Xiaomi task only prevents automatic restarts. Its
            # callbacks must not refresh leases while waiting for a new scan.
            return (self._active.get(family) is owner and (not self._lyra_only or not owner.done())
                    and self._registration_current())

        def record(code):
            if not current():
                return
            if family == 'lyra' or (self._search is not None and code in ('lan_honor_peer', 'lan_honor_limited')):
                self.engine.scan_diagnostic(code)
            else:
                self.emit('diagnostic', detail=code, phase='discovery')

        try:
            if family == 'lyra':
                if self._lyra_only:
                    # Even an immediate listener failure must not turn repeated
                    # scan commands into bursts. No timer or queued retries.
                    self._lyra_rescan_at = time.monotonic() + _LYRA_WINDOW_SECONDS
                had_peer = False
                session = self._search

                def found(*args):
                    nonlocal had_peer
                    if current() and self._found(*args):
                        had_peer = True
                        if self._lyra_only:
                            record('lan_lyra_peer')

                def allow_final_query():
                    return (session is not None and self._search == session
                            and current() and not had_peer and not self._targets
                            and self.engine.discovering and self.engine.huawei_enabled
                            and not self.engine.trusted_only and self._available() and loop.time() < end)

                # The same task owns all windows, including the wait after an
                # early failure. Closing or suspending the picker cancels both.
                loop = asyncio.get_running_loop()
                vendor_beta = getattr(sys, '_androp_vendor_beta', False) is True
                windows = _XIAOMI_WINDOWS if self._lyra_only or vendor_beta else 1
                now = loop.time()
                end = now + _LYRA_WINDOW_SECONDS * windows
                for attempt in range(windows):
                    if attempt:
                        await asyncio.sleep(max(0, next_window - loop.time()))
                        if not current():
                            return
                        record('lan_lyra_search_retry')
                        now = loop.time()
                        if now >= end:
                            return
                    if not self._registration_current():
                        return
                    duration = min(_LYRA_WINDOW_SECONDS, end - now)
                    next_window = now + duration
                    options = {}
                    if self._lyra_only and attempt == windows - 1 and allow_final_query():
                        options['final_lyra'] = allow_final_query
                    try:
                        results = await observe(duration=duration, families=('lyra',), on_result=record,
                                                active_lyra=True, on_lyra=found, **options)
                    except (OSError, subprocess.TimeoutExpired, subprocess.CalledProcessError):
                        record('lan_lyra_unavailable')
                        continue
                    if self._lyra_only and not had_peer and 'lan_lyra_listening' in results:
                        record('lan_lyra_no_peer')
            elif family == 'honor' and not self._lyra_only:
                from honor_contact import HonorContact

                observed = None

                def searching():
                    nonlocal observed
                    session = self.searching() if self._active.get(family) is owner else None
                    if session is not None and session != observed:
                        # Interface setup can delay the first HONOR round.
                        observed = session
                        self._search_started = time.monotonic()
                        self._honor_completed = None
                    return session

                def visibility(session, labels, *, completed=False):
                    # Diagnostics are throttled. UI changes must never wait for
                    # the next log entry, or apply to a newly opened picker.
                    if session is None or session != self._search or not current():
                        return
                    if completed:
                        self._honor_completed = session
                    if labels != self._honor_signals:
                        self._honor_signals = labels
                        self.engine.publish_peers()

                def can_answer():
                    return (self._active.get(family) is owner and self.engine._may_observe_receiver()
                            and not self.engine.trusted_only)

                contact = HonorContact(self.emit, can_answer)
                self._honor_contact = contact
                try:
                    await observe_honor_lan(record, searching=searching, on_visibility=visibility,
                                            responder=contact.responder)
                finally:
                    contact.stop()
                    if self._honor_contact is contact:
                        self._honor_contact = None
        except Exception:
            # Never include exception text, hostnames or packet bytes.
            record('lan_' + family + '_unavailable')
        finally:
            if family == 'honor' and self._active.get(family) is owner:
                self._active.pop(family)
                if self._honor_signals:
                    self._honor_signals = frozenset()
                    self.engine.publish_peers()
