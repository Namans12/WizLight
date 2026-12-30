"""A newer screen colour should supersede repeats of an older colour."""

import queue
import threading

import pytest

from src.features import fast_udp_sender as udp


def test_new_colour_interrupts_repeats_of_an_old_colour(monkeypatch):
    class FakeSocket:
        def __init__(self):
            self.packets = []
            self.first_sent = threading.Event()
            self.new_sent = threading.Event()

        def send(self, packet):
            self.packets.append(packet)
            self.first_sent.set()
            if packet == b"new":
                self.new_sent.set()

        def close(self):
            pass

    socket = FakeSocket()
    monkeypatch.setattr(udp.BulbUDPSocket, "_connect", lambda self: socket)
    monkeypatch.setattr(udp, "_BURST_GAP", 0.1)
    sender = udp.BulbUDPSocket("synthetic", max_send_hz=1000)
    try:
        sender.send(b"old")
        assert socket.first_sent.wait(2)
        sender.send(b"new")
        assert socket.new_sent.wait(2)
    finally:
        sender.stop()
    assert socket.packets[:2] == [b"old", b"new"]


def test_rose_burst_does_not_extend_the_rate_limit_for_blue(monkeypatch):
    # Simulate a 25 Hz stream. The two insurance copies of rose should
    # fit inside its original 40 ms slot, not extend it by another 6 ms.
    clock = [1.0]
    packets = []

    class Socket:
        def send(self, packet):
            packets.append((packet, clock[0]))
            if packet == b"blue":
                sender._stop_event.set()

        def close(self):
            pass

    def wait(pacer, stop, delay):
        clock[0] += max(0.0, delay)
        return stop.is_set()

    monkeypatch.setattr(threading.Thread, "start", lambda self: None)
    monkeypatch.setattr(udp.BulbUDPSocket, "_connect", lambda self: Socket())
    monkeypatch.setattr(udp.time, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(udp, "_precise_wait", wait)
    sender = udp.BulbUDPSocket("synthetic", max_send_hz=25)

    class Feed(queue.SimpleQueue):
        def get(self, timeout):
            if packets:
                assert len(packets) == 3
                sender.send(b"blue")
            return self.get_nowait()

    sender._queue = Feed()
    sender.send(b"rose")
    sender._run()
    assert [p for p, _ in packets] == [b"rose"] * 3 + [b"blue"]
    assert packets[-1][1] == pytest.approx(1.040)


def test_confirmation_cancels_the_remaining_burst(monkeypatch):
    packets = []
    first = threading.Event()
    repeated = threading.Event()

    class Socket:
        def send(self, packet):
            packets.append(packet)
            if len(packets) > 1:
                repeated.set()
            first.set()

        def close(self):
            pass

    monkeypatch.setattr(udp.BulbUDPSocket, "_connect", lambda self: Socket())
    monkeypatch.setattr(udp, "_BURST_GAP", 0.1)
    sender = udp.BulbUDPSocket("synthetic", max_send_hz=1000)
    try:
        sender.send(b"current")
        assert first.wait(2)
        sender.mark_confirmed(b"current")
        assert not repeated.wait(0.3)
    finally:
        sender.stop()


def test_hold_interrupts_burst_and_link_retry(monkeypatch):
    packets = []
    sent = threading.Event()
    repeated = threading.Event()

    class Socket:
        def send(self, packet):
            packets.append(packet)
            if len(packets) > 1:
                repeated.set()
            sent.set()

        def close(self):
            pass

    monkeypatch.setattr(udp.BulbUDPSocket, "_connect", lambda self: Socket())
    monkeypatch.setattr(udp, "_BURST_GAP", 0.1)
    monkeypatch.setattr(udp, "_SETTLED_RETRY_DELAYS", (0.01,))
    sender = udp.BulbUDPSocket("synthetic", max_send_hz=1000)
    try:
        sender.send(b"old")
        assert sent.wait(2)
        sender.invalidate()
        assert not sender.resend_if_latest(b"old")
        assert not repeated.wait(0.3)
        sender.send(b"new")
        assert repeated.wait(2)
        assert packets[:2] == [b"old", b"new"]
    finally:
        sender.stop()
