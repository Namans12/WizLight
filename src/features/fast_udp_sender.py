"""Fire-and-forget WiZ UDP sender for low-latency screen sync."""

from __future__ import annotations

import json
import queue
import socket
import threading
import time
from collections import deque
from typing import Callable, Mapping, NamedTuple, Optional, Sequence

from ..core.frame_pacer import FramePacer
from ..core.sync_payload import SyncPayload, WhiteMode

WIZ_PORT = 38899
DEFAULT_MAX_SEND_HZ = 28.0
_SNDBUF = 262144

_ENCODE_CACHE: dict[tuple[tuple[int, ...], Optional[int]], bytes] = {}
_CACHE_LOCK = threading.Lock()
_MAX_CACHE_SIZE = 4096
_CACHE_EVICT_SIZE = 512

# UDP has no retransmit; on lossy Wi-Fi an occasional setPilot is dropped and
# the bulb keeps the wrong color until the next change. When the color actually
# CHANGES we fire the packet _BURST_REPEATS times ~_BURST_GAP apart (Hue-style
# loss insurance). Unchanged repeats (heartbeat/force-refresh) send once.
_BURST_REPEATS = 3
_BURST_GAP = 0.003
# A short burst can be lost as a group during Wi-Fi contention. Repeat a
# settled update later, but cancel these retries as soon as a newer one queues.
# The earlier retry is an additional recovery opportunity; the later retry
# still covers longer loss bursts. Each adds one datagram per settled change.
_SETTLED_RETRY_DELAYS = (0.06, 0.15, 0.45)
# With a link monitor the bulb's own reports decide when a copy is needed. In
# 107 logged changes sent into a silent spell the access point had kept the
# first copy, and each further copy only took the waking bulb about 5 ms more
# to work through. Keep one timed copy in case the monitor itself is stuck.
_LINKED_RETRY_DELAYS = (0.15,)

_FMT_5 = (
    b'{"method":"setPilot","params":{"state":%s,'
    b'"r":%d,"g":%d,"b":%d,"c":%d,"w":%d%s}}'
)
_FMT_4 = (
    b'{"method":"setPilot","params":{"state":%s,'
    b'"r":%d,"g":%d,"b":%d,"c":0,"w":%d%s}}'
)
_FMT_DIM = b',"dimming":%d'

# ── Keep-awake link ─────────────────────────────────────────────────────────
# Measured on a WiZ ESP25 bulb (2026-11-13, read-only status queries): the
# bulb's radio listens roughly once every 205 ms (two Wi-Fi beacon periods),
# so a datagram normally waits 0-205 ms in the router before the bulb sees it,
# and about 5% of those queued datagrams got no answer. For about 5 ms after
# the bulb transmits a reply it is still listening: a query sent in that
# window was answered in ~6 ms. Chaining queries reply-to-reply held that
# state for a 5-minute soak. BulbLinkMonitor runs that chain during sync so a
# colour update lands while the bulb is listening, and uses the replies (which
# report the colour the bulb is showing) as the delivery confirmation UDP
# itself does not provide.
_LINK_QUERY = b'{"method":"getPilot","id":%d,"params":{}}'
_LINK_REPLY_TIMEOUT = 0.3
# The monitor tolerates short gaps before overlapping its reads. For
# suppressing the sender's loss-insurance burst, require a much fresher
# reply: a 23 ms old reply preceded a 232 ms silence in the optical run.
_LINK_GAP_WINDOW = 0.04
_LINK_HOT_WINDOW = 0.012
# After a long reply gap, keep at most two read-only requests in flight.
# Space them out even when replies arrive in a burst. A quiet link reverts
# to one outstanding query, and a silent bulb retains the normal backoff.
_LINK_OVERLAP_INTERVAL = 0.0055
_LINK_OVERLAP_DURATION = 10.0
_LINK_FAST_RTT_MS = 25.0
# Stop the chain when nothing has been sent for this long (paused video); the
# next colour change restarts it. Refreshes of an unchanged picture do not count.
_LINK_IDLE_PAUSE = 8.0
# A refresh of a colour the bulb reported within this long adds nothing.
_REFRESH_SKIP_AGE = 0.5
# Re-send an update the bulb does not report showing, at most this many times.
_CONFIRM_RESEND_AFTER = 0.035
_CONFIRM_MAX_RESENDS = 4
# A persistent mismatch must not exhaust recovery forever, nor cause a tight
# resend loop on firmware that reports channels differently.
_CONFIRM_RETRY_COOLDOWN = 1.0
_STALE_CONFIRM_AFTER = 0.035
# A connected UDP socket reports an ICMP port-unreachable as a connection
# error on the next recv (Windows: WSAECONNRESET). That is "no reply", not a
# broken socket: keep the chain going, pacing queries at this interval.
_LINK_RESET_PACE = 0.1
# Persistent socket errors: reopen after a short, doubling pause.
_LINK_ERROR_BACKOFF_MIN = 0.05
_LINK_ERROR_BACKOFF_MAX = 0.5
# While the bulb stays silent its radio is asleep and the AP buffers frames
# for it. Re-send the unconfirmed colour on reply timeouts so a copy is
# already queued when it wakes: at most one per interval, bounded per outage,
# and only through resend_if_latest so a stale colour is never queued.
_OUTAGE_RESEND_INTERVAL = 0.25
_OUTAGE_MAX_RESENDS = 12
# After this much silence, query once per _LINK_SLOW_INTERVAL instead of
# back-to-back; the first reply restores the reply-clocked chain.
_LINK_SLOW_AFTER = 5.0
_LINK_SLOW_INTERVAL = 1.0


def _clamp_channel(value: int) -> int:
    return max(0, min(255, int(value)))


class WhiteState(NamedTuple):
    kelvin: int
    dimming: Optional[int]


def _dimming(brightness: Optional[int]) -> Optional[int]:
    return None if brightness is None else max(10, min(100, round(int(brightness) / 255 * 100)))


def _normalize_payload(
    payload: tuple[int, ...],
    brightness: Optional[int],
) -> tuple[tuple[int, ...], Optional[int]]:
    if len(payload) not in {4, 5}:
        raise ValueError("WiZ payload must be RGBW or RGBWW")

    # Preserve the mapper's channel values: cache reuse must never change hue.
    channels = tuple(_clamp_channel(value) for value in payload)
    dimming = _dimming(brightness)
    return channels, dimming


def expected_pilot_state(
    payload: SyncPayload,
    brightness: Optional[int] = None,
) -> tuple:
    """The state a bulb should report after accepting this payload.

    Returns WhiteState for native white, otherwise ``(state, r, g, b, c, w, dimming)``; an all-zero payload turns the
    bulb off, after which only ``state`` is meaningful.
    """

    if isinstance(payload, WhiteMode):
        return WhiteState(payload.value, _dimming(brightness))
    channels, dimming = _normalize_payload(payload, brightness)
    if not any(channels):
        return (False, 0, 0, 0, 0, 0, None)
    if len(channels) == 5:
        r, g, b, c, w = channels
    else:
        r, g, b, w = channels
        c = 0
    return (True, r, g, b, c, w, dimming)


def pilot_state_matches(result: Mapping, expected: tuple) -> bool:
    """Whether a getPilot result shows the state from expected_pilot_state()."""

    if any(type(result[k]) is not int for k in ("r", "g", "b", "c", "w", "temp", "dimming") if k in result):
        return False
    if isinstance(expected, WhiteState):
        try:
            return (
                result.get("state") is True and int(result.get("temp")) == expected.kelvin
                and (expected.dimming is None or abs(int(result.get("dimming")) - expected.dimming) <= 1)
            )
        except (TypeError, ValueError, OverflowError):
            return False
    state, r, g, b, c, w, dimming = expected
    if not isinstance(result.get("state"), bool) or result["state"] != state:
        return False
    if not state:
        return True
    try:
        reported = tuple(int(result.get(name, 0)) for name in ("r", "g", "b", "c", "w"))
        if reported != (r, g, b, c, w):
            return False
        return dimming is None or abs(int(result.get("dimming")) - dimming) <= 1
    except (TypeError, ValueError):
        return False


def encode_set_pilot_payload(
    payload: SyncPayload,
    brightness: Optional[int] = None,
) -> bytes:
    """Encode a native white or explicit RGBW/RGBWW WiZ setPilot packet."""

    if isinstance(payload, WhiteMode):
        level = _dimming(brightness)
        dim = b"" if level is None else _FMT_DIM % level
        return b'{"method":"setPilot","params":{"state":true,"temp":%d%s}}' % (payload.value, dim)

    channels, dimming = _normalize_payload(payload, brightness)
    key = (channels, dimming)

    cached = _ENCODE_CACHE.get(key)
    if cached is not None:
        return cached

    state = b"true" if any(channels) else b"false"
    dim_part = b"" if dimming is None or not any(channels) else _FMT_DIM % dimming
    if len(channels) == 5:
        encoded = _FMT_5 % (state, channels[0], channels[1], channels[2], channels[3], channels[4], dim_part)
    else:
        encoded = _FMT_4 % (state, channels[0], channels[1], channels[2], channels[3], dim_part)

    with _CACHE_LOCK:
        if len(_ENCODE_CACHE) >= _MAX_CACHE_SIZE:
            for old_key in list(_ENCODE_CACHE)[:_CACHE_EVICT_SIZE]:
                _ENCODE_CACHE.pop(old_key, None)
        _ENCODE_CACHE[key] = encoded
    return encoded


# Waits up to this long use the high-resolution pacer. Event.wait() on Windows
# is quantised to the ~8-16 ms system timer (a 3 ms wait took ~9 ms), but it
# can be interrupted at once; the pacer cannot, so the cap bounds how long a
# stop request can go unnoticed. Longer waits stay on the interruptible Event.
_PRECISE_WAIT_MAX = 0.05


def _precise_wait(pacer: Optional[FramePacer], stop_event: threading.Event, seconds: float) -> bool:
    """Wait ``seconds`` precisely; return True if ``stop_event`` is set."""
    if stop_event.is_set():
        return True
    if seconds <= 0:
        return False
    if pacer is None or seconds > _PRECISE_WAIT_MAX:
        return stop_event.wait(seconds)
    pacer.sleep(seconds)
    return stop_event.is_set()


class BulbUDPSocket:
    """Persistent latest-wins sender for one WiZ bulb."""

    _SENTINEL = object()
    _RESEND = object()

    def __init__(self, ip: str, max_send_hz: float = DEFAULT_MAX_SEND_HZ):
        self.ip = ip
        self.max_send_hz = max(1.0, float(max_send_hz))
        self._min_interval = 1.0 / self.max_send_hz
        self._queue: queue.SimpleQueue[bytes | object] = queue.SimpleQueue()
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._socket = self._connect()
        self._running = True
        self._sent = 0
        self._dropped = 0
        self._attempted = 0
        self._datagrams_sent = 0
        self._send_errors = 0
        self._last_error: Optional[str] = None
        self._last_send_at = 0.0
        self._last_packet_sent: bytes | None = None
        self._latest_packet: bytes | None = None
        self._confirmed_packet: bytes | None = None
        # Set by the pool when a BulbLinkMonitor holds this bulb awake.
        self.burst_size: Optional[Callable[[], int]] = None
        self.on_first_write: Optional[Callable[[bytes], None]] = None
        self.linked = False
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"WiZFastUDP-{ip}")
        self._thread.start()

    def _connect(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.004)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, _SNDBUF)
        except OSError:
            pass
        try:
            # IPTOS_LOWDELAY (0x10): hint routers / Wi-Fi WMM to prioritize these
            # latency-sensitive screen-sync packets. Honored on Linux and most
            # routers; silently ignored on some Windows stacks (harmless).
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 0x10)
        except OSError:
            pass
        try:
            sock.connect((self.ip, WIZ_PORT))
        except OSError:
            sock.close()
            raise
        return sock

    def send(self, packet: bytes) -> bool:
        """Queue a packet, or return False once shutdown has begun."""
        with self._state_lock:
            if not self._running:
                return False
            self._drain_latest(packet)
            if packet != self._latest_packet:
                self._confirmed_packet = None
            self._latest_packet = packet
            self._queue.put(packet)
            return True

    def invalidate(self) -> None:
        """Drop pending colour, its burst, and any future confirmation retries."""
        with self._state_lock:
            if self._running:
                self._latest_packet = None
                self._confirmed_packet = None
                self._drain_latest(b"")

    def resend_if_latest(self, packet: bytes) -> bool:
        """Send one more copy of ``packet`` unless a newer update replaced it.

        Used by the link monitor when the bulb does not report the state it
        was sent. Checked under the same lock as send(), so a stale colour can
        never be re-queued behind a newer one.
        """
        with self._state_lock:
            if not self._running or packet != self._latest_packet:
                return False
            self._queue.put((self._RESEND, packet))
            return True

    def mark_confirmed(self, packet: bytes) -> None:
        """The bulb reports this update; its remaining blind retries can stop."""
        with self._state_lock:
            if packet == self._latest_packet:
                self._confirmed_packet = packet

    def _drain_latest(self, packet: bytes) -> bytes:
        """Drain pending updates while holding _state_lock."""
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                return packet
            if isinstance(item, bytes):
                packet = item
                self._dropped += 1

    def stop(self) -> None:
        with self._state_lock:
            if self._running:
                self._running = False
                self._stop_event.set()
                self._queue.put(self._SENTINEL)
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.0)

    def _run(self) -> None:
        retry_packet: bytes | None = None
        retry_deadlines: list[float] = []
        retry_group_counted = False
        last_blind_retry = None
        # The waitable timer belongs to this worker thread; closed in finally.
        pacer = FramePacer()
        try:
            while not self._stop_event.is_set():
                timeout = max(0.0, retry_deadlines[0] - time.perf_counter()) if retry_deadlines else 1.0
                try:
                    item = self._queue.get(timeout=timeout)
                except queue.Empty:
                    if not retry_deadlines or retry_packet is None:
                        continue
                    with self._state_lock:
                        if not self._running:
                            return
                        # Queueing and this check share the same lock, so a
                        # newer color cannot be followed by a stale retry.
                        if not self._queue.empty():
                            continue
                        if retry_packet != self._latest_packet or retry_packet == self._confirmed_packet:
                            # The bulb already reports this state.
                            retry_deadlines.clear()
                            continue
                        success = self._send_raw(retry_packet)
                        if success:
                            last_blind_retry = time.perf_counter()
                            self._datagrams_sent += 1
                            self._last_error = None
                            if not retry_group_counted:
                                self._last_packet_sent = retry_packet
                                self._sent += 1
                                retry_group_counted = True
                        else:
                            self._send_errors += 1
                    retry_deadlines.pop(0)
                    continue
                if item is self._SENTINEL:
                    return
                if isinstance(item, tuple) and item and item[0] is self._RESEND:
                    # One extra copy of the current update; pending settled
                    # retries stay scheduled as the fallback.
                    with self._state_lock:
                        if self._running and item[1] == self._latest_packet and self._queue.empty():
                            # A scheduled copy and a link resend can coincide.
                            # Merge only adjacent retries of the same update.
                            now = time.perf_counter()
                            if last_blind_retry is not None and now - last_blind_retry < _BURST_GAP:
                                continue
                            if self._send_raw(item[1]):
                                self._datagrams_sent += 1
                                self._last_error = None
                                if retry_deadlines and retry_deadlines[0] <= now + _LINK_HOT_WINDOW:
                                    retry_deadlines.pop(0)
                            else:
                                self._send_errors += 1
                    continue
                if not isinstance(item, bytes):
                    continue
                retry_packet = None
                last_blind_retry = None
                retry_deadlines.clear()
                retry_group_counted = False
                wait_time = self._min_interval - (time.perf_counter() - self._last_send_at)
                if _precise_wait(pacer, self._stop_event, wait_time):
                    return
                with self._state_lock:
                    if not self._running:
                        return
                    # Recheck AFTER the rate wait so a newer update wins.
                    packet = self._drain_latest(item)
                    self._attempted += 1
                    changed = packet != self._last_packet_sent
                    repeats = 1
                    if changed:
                        repeats = self.burst_size() if self.burst_size else _BURST_REPEATS
                sent_any = False
                for attempt in range(repeats):
                    with self._state_lock:
                        if not self._running:
                            break
                        # Do not repeat a stale colour once a newer update is
                        # queued. The next loop iteration will send that update.
                        if packet != self._latest_packet or (
                            attempt and (packet == self._confirmed_packet or not self._queue.empty())
                        ):
                            break
                        if not attempt:
                            # Pace changes from the first write. Insurance
                            # copies must not delay the next scene cut.
                            self._last_send_at = time.perf_counter()
                        success = self._send_raw(packet)
                        if not attempt and self.on_first_write is not None:
                            # Wake the reader after the first socket attempt.
                            # It must run even on failure to drive recovery.
                            self.on_first_write(packet)
                        if success:
                            self._datagrams_sent += 1
                            self._last_error = None
                        else:
                            self._send_errors += 1
                    if not success:
                        break
                    sent_any = True
                    if attempt + 1 < repeats and _precise_wait(pacer, self._stop_event, _BURST_GAP):
                        break
                with self._state_lock:
                    if sent_any:
                        self._last_packet_sent = packet
                        self._sent += 1
                    # Also recover from local socket failures. A successful
                    # local send is not a delivery acknowledgement, while a
                    # failed one should not wait for the 1.5 s scene refresh.
                    if changed or not sent_any:
                        retry_packet = packet
                        delays = _LINKED_RETRY_DELAYS if self.linked else _SETTLED_RETRY_DELAYS
                        retry_deadlines = [self._last_send_at + delay for delay in delays]
                        retry_group_counted = sent_any
        finally:
            pacer.close()
            try:
                self._socket.close()
            except OSError:
                pass

    def _send_raw(self, packet: bytes) -> bool:
        try:
            self._socket.send(packet)
            return True
        except OSError:
            try:
                self._socket.close()
            except OSError:
                pass
            try:
                self._socket = self._connect()
                self._socket.send(packet)
                return True
            except OSError as exc:
                self._last_error = str(exc)
                return False

    @property
    def stats(self) -> dict[str, int | str | None]:
        """Successful socket sends, not acknowledgements from the bulb.

        The legacy sent count remains update groups; datagrams_sent includes
        burst and settled-retry copies. Send errors count failed send
        operations, including retries; failed groups do not count as sent.
        """
        with self._state_lock:
            return {
                "ip": self.ip, "sent": self._sent, "dropped": self._dropped,
                "attempted": self._attempted, "datagrams_sent": self._datagrams_sent,
                "send_errors": self._send_errors, "last_error": self._last_error,
            }


class _Expectation:
    __slots__ = ("packet", "state", "created_at", "last_attempt_at", "resends", "confirmed",
                 "recovering", "mismatch_since", "matched_at")

    def __init__(self, packet: bytes, state: tuple, now: float):
        self.packet = packet
        self.state = state
        self.created_at = now
        self.last_attempt_at = now
        self.resends = 0
        self.confirmed = False
        self.recovering = False
        self.mismatch_since: Optional[float] = None
        self.matched_at = 0.0


class BulbLinkMonitor:
    """Hold one bulb's radio awake and confirm the colour it is showing.

    Normally issue a read-only getPilot query as soon as the last one
    returns. After a long reply gap, briefly allow a second paced query
    while the first is in flight to keep a sleepy radio listening.

    Each reply also reports the bulb's current channels, so the monitor knows
    whether the latest update arrived: it asks the sender for one more copy
    when it did not, and cancels the sender's blind retries when it did.
    """

    def __init__(
        self,
        ip: str,
        resend: Optional[Callable[[bytes], bool]] = None,
        confirmed: Optional[Callable[[bytes], None]] = None,
    ):
        self.ip = ip
        self._resend = resend
        self._confirmed = confirmed
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._expected: Optional[_Expectation] = None
        self._last_activity = time.perf_counter()
        self._last_reply_at = 0.0
        self._awake_since = 0.0
        self._started_at = time.perf_counter()
        self._socket_resets = 0
        self._reconnects = 0
        self._outage_resends = 0
        self._timeout_resends = 0
        self._reply_gaps = 0
        self._longest_reply_gap = 0.0
        self._link_events: deque = deque(maxlen=50)
        self._rtts: deque = deque(maxlen=240)
        self._confirm_ms: deque = deque(maxlen=60)
        self._queries = 0
        self._superseded = 0
        self._replies = 0
        self._timeouts = 0
        self._updates = 0
        self._confirmed_count = 0
        self._stale_events = 0
        self._recoveries = 0
        self._recovery_ms: deque = deque(maxlen=60)
        self._resends = 0
        self._rssi: Optional[int] = None
        self._paused = False
        self._held = False
        self._awaiting_write = False
        self._last_error: Optional[str] = None
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"WiZLink-{ip}")
        self._thread.start()

    def expect(self, packet: bytes, state: tuple, *, defer_wake: bool = False) -> None:
        """Register the update the sender is about to deliver."""
        now = time.perf_counter()
        with self._lock:
            current = self._expected
            if current is None or current.packet != packet:
                # A getPilot racing ahead of setPilot after a pause can spend
                # an entire Wi-Fi wake cycle reporting the previous color.
                self._awaiting_write = defer_wake and self._idle()
                self._last_activity = now
                self._expected = _Expectation(packet, state, now)
                self._held = False
                self._updates += 1
            if self._awaiting_write:
                return
        self._wake_event.set()

    def on_first_write(self, packet: bytes) -> None:
        """Only the latest update may resume a paused status chain."""
        if not self._awaiting_write:
            return
        with self._lock:
            if self._expected is None or self._expected.packet != packet:
                return
            self._awaiting_write = False
        self._wake_event.set()

    def invalidate(self) -> None:
        """A capture hold cancels confirmation and recovery for the old scene."""
        with self._lock:
            self._expected = None
            self._held = True
            self._awaiting_write = False
            self._last_reply_at = 0.0
        self._wake_event.set()

    def _idle(self) -> bool:
        return (self._held or self._awaiting_write
                or time.perf_counter() - self._last_activity > _LINK_IDLE_PAUSE)

    def _fresh_match_locked(self, now: float) -> bool:
        expected = self._expected
        return (expected is not None and expected.confirmed and expected.mismatch_since is None
                and not self._paused and now - expected.matched_at < _REFRESH_SKIP_AGE)

    def shows(self, packet: bytes) -> bool:
        """Whether the bulb has just reported showing exactly this update."""
        with self._lock:
            expected = self._expected
            return (expected is not None and expected.packet == packet
                    and self._fresh_match_locked(time.perf_counter()))

    def burst_size(self) -> int:
        """One copy on a responsive link, one spare otherwise, a full burst before any reply."""
        if not self._last_reply_at:
            return _BURST_REPEATS
        return 1 if time.perf_counter() - self._last_reply_at < _LINK_HOT_WINDOW else 2

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.0)

    def _connect(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(_LINK_REPLY_TIMEOUT)
        try:
            sock.connect((self.ip, WIZ_PORT))
        except OSError:
            sock.close()
            raise
        return sock

    def _await_reply(
        self, sock: socket.socket, pending: dict[int, float]
    ) -> Optional[tuple[Optional[dict], float]]:
        """Return a reply or timeout, or None to start one overlapping read."""
        oldest = next(iter(pending))
        sent = pending[oldest]
        # A single dropped read should not stall a responsive link for
        # 300 ms. Keep the original ID valid and its full timeout intact.
        # The first read after an idle pause has no recent reply. Give a
        # newly queued color one spare read too, without keeping the link
        # awake while paused or repeating the probe throughout an outage.
        hot = self._last_reply_at > 0 and sent - self._last_reply_at < _LINK_HOT_WINDOW
        waking = (not self._last_reply_at and self._expected is not None
                  and self._started_at <= sent < self._started_at + _LINK_GAP_WINDOW)
        probe = (len(pending) == 1 and (hot or waking)
                 and time.perf_counter() < sent + _LINK_GAP_WINDOW
                 and _LINK_GAP_WINDOW < _LINK_REPLY_TIMEOUT)
        deadline = sent + (_LINK_GAP_WINDOW if probe else _LINK_REPLY_TIMEOUT)
        while not self._stop_event.is_set():
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                break
            sock.settimeout(remaining)
            try:
                data = sock.recv(2048)
            except TimeoutError:
                break
            except ConnectionError:
                # ICMP port-unreachable from an earlier datagram: the socket
                # is fine. Treat it as "no reply" but keep the chain moving.
                self._socket_resets += 1
                probe = False
                deadline = min(deadline, time.perf_counter() + _LINK_RESET_PACE)
                continue
            try:
                reply = json.loads(data)
            except ValueError:
                continue
            sequence = reply.get("id") if isinstance(reply, dict) else None
            if type(sequence) is not int or sequence not in pending:
                continue
            # A newer snapshot supersedes the older one, including at ID wrap.
            # Never process the older reply as a change back to an old color.
            if sequence != oldest:
                pending.pop(oldest)
                self._superseded += 1
            result = reply.get("result") if (
                "error" not in reply and reply.get("method", "getPilot") == "getPilot"
            ) else None
            return (result if isinstance(result, dict) else {}), pending.pop(sequence)
        if probe and not self._stop_event.is_set():
            return None
        return None, pending.pop(oldest)

    def _run(self) -> None:
        sock: Optional[socket.socket] = None
        sequence = 0
        pending: dict[int, float] = {}
        overlap_until = last_query = 0.0
        replace_expired = replaced = False
        pacer = FramePacer()
        error_delay = _LINK_ERROR_BACKOFF_MIN
        reconnecting = False
        try:
            while not self._stop_event.is_set():
                if self._idle():
                    if not self._paused:
                        pending.clear()
                        overlap_until = 0.0
                        with self._lock:
                            self._last_reply_at = 0.0
                            self._paused = True
                    self._wake_event.clear()
                    if self._idle() and not self._stop_event.is_set():
                        self._wake_event.wait(0.5)
                    continue
                if self._paused:
                    with self._lock:
                        # Silence is measured from the resume, not the pause.
                        replace_expired = replaced = False
                        self._started_at = time.perf_counter()
                        self._outage_resends = 0
                        self._paused = False
                try:
                    if sock is None:
                        sock = self._connect()
                        if reconnecting:
                            self._reconnects += 1
                    overlap = replace_expired or time.perf_counter() < overlap_until
                    replace_expired = False
                    while len(pending) < (2 if overlap else 1):
                        if overlap:
                            pacer.sleep(last_query + _LINK_OVERLAP_INTERVAL - time.perf_counter())
                        if self._stop_event.is_set():
                            return
                        if self._held or self._awaiting_write:
                            break
                        sequence = sequence % 1_000_000 + 1
                        last_query = pending[sequence] = time.perf_counter()
                        self._queries += 1
                        try:
                            sock.send(_LINK_QUERY % sequence)
                        except ConnectionError:
                            self._socket_resets += 1
                            overlap_until = 0.0
                            break
                    if not pending or self._held or self._awaiting_write:
                        continue
                    response = self._await_reply(sock, pending)
                    if response is None:
                        overlap_until = time.perf_counter() + _LINK_OVERLAP_DURATION
                        continue
                    result, sent_at = response
                    error_delay = _LINK_ERROR_BACKOFF_MIN
                except OSError as exc:
                    self._last_error = str(exc)
                    if sock is not None:
                        try:
                            sock.close()
                        except OSError:
                            pass
                        sock = None
                    reconnecting = True
                    pending.clear()
                    overlap_until = 0.0
                    with self._lock:
                        self._timeouts += 1
                    if self._stop_event.wait(error_delay):
                        return
                    error_delay = min(error_delay * 2.0, _LINK_ERROR_BACKOFF_MAX)
                    continue
                now = time.perf_counter()
                resend_action = None
                resend_packet = b""
                with self._lock:
                    if self._held or self._awaiting_write:
                        # A read in flight when capture went blank must not
                        # re-arm the link or schedule old-color recovery.
                        continue
                    if result is None:
                        overlap_until = 0.0
                        # Keep the spare's ID until its own deadline. Fill the
                        # expired slot once per silence, never a sliding burst.
                        if pending and not replaced and now - max(self._last_reply_at, self._started_at) < _LINK_SLOW_AFTER:
                            replace_expired = replaced = True
                        self._link_events.append({"stage": "timeout", "at_s": now,
                                                  "duration_ms": round((now - sent_at) * 1000, 3)})
                        self._timeouts += 1
                        expected = self._expected
                        if (expected is not None and not expected.confirmed
                                and self._resend is not None
                                and self._outage_resends < _OUTAGE_MAX_RESENDS
                                and now - expected.last_attempt_at >= _OUTAGE_RESEND_INTERVAL):
                            expected.last_attempt_at = now
                            self._outage_resends += 1
                            self._timeout_resends += 1
                            resend_action = self._resend
                            resend_packet = expected.packet
                    else:
                        self._outage_resends = 0
                        replaced = False
                        self._replies += 1
                        if now - (self._last_reply_at or sent_at) >= _LINK_GAP_WINDOW:
                            overlap_until = now + _LINK_OVERLAP_DURATION
                            self._awake_since = now
                        # Include timeouts before the first reply on wake.
                        # The intentional pause itself is outside this window.
                        gap = now - (self._last_reply_at or self._started_at)
                        if gap >= 0.050:
                            self._link_events.append({"stage": "reply_gap", "at_s": now,
                                                      "duration_ms": round(gap * 1000, 3)})
                        self._longest_reply_gap = max(self._longest_reply_gap, gap)
                        self._reply_gaps += int(gap >= 1.0)
                        self._last_reply_at = now
                        self._last_error = None
                        self._rtts.append((now - sent_at) * 1000.0)
                        rssi = result.get("rssi")
                        if isinstance(rssi, int):
                            self._rssi = rssi
                # Callbacks take the sender's lock; never call them holding ours.
                if resend_action is not None:
                    resend_action(resend_packet)
                if result:
                    self._check(result, now, sent_at)
                elif result is None:
                    reference = max(self._last_reply_at, self._started_at)
                    if now - reference >= _LINK_SLOW_AFTER:
                        # Long silence: the bulb is gone or asleep. Poll slowly.
                        if self._stop_event.wait(max(0.0, sent_at + _LINK_SLOW_INTERVAL - time.perf_counter())):
                            return
        finally:
            pacer.close()
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    def _check(self, result: dict, now: float, sent_at: Optional[float] = None) -> None:
        # An error/incomplete response is not evidence that an off command
        # succeeded, or that a previously confirmed bulb changed state.
        if not isinstance(result.get("state"), bool):
            return
        action = None
        with self._lock:
            expected = self._expected
            # A query sent before this update cannot confirm or retry it.
            if expected is None or (sent_at is not None and sent_at < expected.created_at):
                return
            if pilot_state_matches(result, expected.state):
                expected.mismatch_since = None
                expected.matched_at = now
                if expected.confirmed:
                    return
                expected.confirmed = True
                elapsed_ms = (now - expected.created_at) * 1000.0
                if expected.recovering:
                    self._recoveries += 1
                    self._recovery_ms.append(elapsed_ms)
                else:
                    self._confirmed_count += 1
                    self._confirm_ms.append(elapsed_ms)
                action = self._confirmed
            else:
                if expected.confirmed:
                    # Require a sustained mismatch: a single delayed report
                    # must not cause flicker or inflate recovery statistics.
                    if expected.mismatch_since is None:
                        expected.mismatch_since = now
                        return
                    if now - expected.mismatch_since < _STALE_CONFIRM_AFTER:
                        return
                    expected.confirmed = False
                    expected.recovering = True
                    expected.created_at = expected.mismatch_since
                    expected.last_attempt_at = now - _CONFIRM_RESEND_AFTER - 0.001
                    expected.resends = 0
                    self._stale_events += 1
                if (expected.resends >= _CONFIRM_MAX_RESENDS
                        and now - expected.last_attempt_at >= _CONFIRM_RETRY_COOLDOWN):
                    expected.resends = 0
                # Allow one wake grace period. A slow link can report a gap
                # on every reply, but it cannot move the first mismatch.
                if expected.mismatch_since is None:
                    expected.mismatch_since = now
                wake = min(self._awake_since, expected.mismatch_since)
                if (expected.resends < _CONFIRM_MAX_RESENDS
                        and now - max(expected.last_attempt_at, wake) >= _CONFIRM_RESEND_AFTER):
                    expected.resends += 1
                    expected.last_attempt_at = now
                    self._resends += 1
                    action = self._resend
            packet = expected.packet
        # Callbacks take the sender's lock; never call them holding ours.
        if action is not None:
            action(packet)

    @property
    def stats(self) -> dict[str, object]:
        """Round-trip and confirmation figures for diagnostics."""
        now = time.perf_counter()
        with self._lock:
            rtts = sorted(self._rtts)
            confirms = sorted(self._confirm_ms)
            return {
                "ip": self.ip,
                # Seconds without any reply (since start if it never replied);
                # None while the chain is paused for lack of colour updates.
                "silent_for_s": (
                    None if self._held or self._paused else now - max(self._last_reply_at, self._started_at)
                ),
                "socket_resets": self._socket_resets,
                "reconnects": self._reconnects,
                "timeout_resends": self._timeout_resends,
                "reachable": bool(self._last_reply_at) and now - self._last_reply_at < 1.5,
                "paused": self._held or self._paused,
                "link_events": list(self._link_events),
                "reply_gaps_over_1s": self._reply_gaps,
                "max_reply_gap_ms": self._longest_reply_gap * 1000 if self._longest_reply_gap else None,
                "current_reply_gap_ms": (now - self._last_reply_at) * 1000 if self._last_reply_at else None,
                "queries": self._queries,
                "superseded_queries": self._superseded,
                "replies": self._replies,
                "timeouts": self._timeouts,
                "rtt_ms": rtts[len(rtts) // 2] if rtts else None,
                "rtt_p95_ms": rtts[min(len(rtts) - 1, int(len(rtts) * 0.95))] if rtts else None,
                "awake_pct": (
                    100.0 * sum(1 for value in rtts if value < _LINK_FAST_RTT_MS) / len(rtts)
                ) if rtts else None,
                "rssi": self._rssi,
                "updates": self._updates,
                "confirmed": self._confirmed_count,
                "stale_events": self._stale_events,
                "recoveries": self._recoveries,
                "state_confirmed": self._fresh_match_locked(now),
                "recovery_ms": (
                    sorted(self._recovery_ms)[len(self._recovery_ms) // 2]
                ) if self._recovery_ms else None,
                "resends": self._resends,
                "confirm_ms": confirms[len(confirms) // 2] if confirms else None,
                "confirm_p95_ms": (
                    confirms[min(len(confirms) - 1, int(len(confirms) * 0.95))] if confirms else None
                ),
                "last_error": self._last_error,
            }


class FastBulbSenderPool:
    """Thread-safe pool of latest-wins UDP senders."""

    def __init__(
        self,
        max_send_hz: float = DEFAULT_MAX_SEND_HZ,
        prewarm_ips: Optional[Sequence[str]] = None,
        keep_awake: bool = False,
    ):
        self.max_send_hz = max_send_hz
        self.keep_awake = bool(keep_awake)
        self._senders: dict[str, BulbUDPSocket] = {}
        self._monitors: dict[str, BulbLinkMonitor] = {}
        self._lock = threading.Lock()
        self._closed = False
        if prewarm_ips:
            try:
                for ip in prewarm_ips:
                    self._get(ip)
            except Exception:
                self.close()
                raise

    def _get(self, ip: str) -> Optional[BulbUDPSocket]:
        with self._lock:
            if self._closed:
                return None
            sender = self._senders.get(ip)
            if sender is None:
                sender = BulbUDPSocket(ip, max_send_hz=self.max_send_hz)
                self._senders[ip] = sender
                if self.keep_awake:
                    monitor = BulbLinkMonitor(
                        ip,
                        resend=sender.resend_if_latest,
                        confirmed=sender.mark_confirmed,
                    )
                    sender.burst_size = monitor.burst_size
                    sender.on_first_write = monitor.on_first_write
                    sender.linked = True
                    self._monitors[ip] = monitor
            return sender

    def invalidate(self) -> None:
        with self._lock:
            for monitor in self._monitors.values():
                monitor.invalidate()
            for sender in self._senders.values():
                sender.invalidate()

    def send_payload_map(
        self,
        payloads_by_ip: dict[str, SyncPayload],
        brightness: Optional[int] | Mapping[str, int] = None,
    ) -> None:
        """Queue one payload per bulb; brightness may be shared or per bulb."""
        for ip, payload in payloads_by_ip.items():
            sender = self._get(ip)
            if sender is None:
                continue
            level = brightness.get(ip) if isinstance(brightness, Mapping) else brightness
            packet = encode_set_pilot_payload(payload, level)
            monitor = self._monitors.get(ip)
            if monitor is not None:
                if monitor.shows(packet):
                    continue
                # Register first: the monitor may only re-send what the
                # sender still considers the latest update.
                monitor.expect(packet, expected_pilot_state(payload, level), defer_wake=True)
            sender.send(packet)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            senders = list(self._senders.values())
            monitors = list(self._monitors.values())
            self._senders.clear()
            self._monitors.clear()
        for monitor in monitors:
            monitor.stop()
        for sender in senders:
            sender.stop()

    @property
    def link_stats(self) -> list[dict[str, object]]:
        """Per-bulb link figures; empty unless keep_awake is enabled."""
        with self._lock:
            monitors = list(self._monitors.values())
        return [monitor.stats for monitor in monitors]

    @property
    def stats(self) -> list[dict[str, int | str | None]]:
        with self._lock:
            return [sender.stats for sender in self._senders.values()]
