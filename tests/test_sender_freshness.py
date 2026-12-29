"""A newer screen colour should supersede repeats of an older colour."""

import threading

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
