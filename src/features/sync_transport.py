"""Shared color/brightness handoff for GUI and standalone screen sync."""

import asyncio
from dataclasses import dataclass
from threading import RLock
from typing import Mapping, Sequence, Union

from .screen_sync_v2 import resolve_auto_display_profile
from .sync_dispatcher import CoalescingAsyncDispatcher

Brightness = Union[int, Mapping[str, int], None]


@dataclass(frozen=True)
class ScreenSyncUpdate:
    colors: dict[str, tuple[int, int, int]]
    brightness: Brightness


def brightness_for_bulbs(engine, bulb_ips: Sequence[str], mode: str, bulb_layout: Mapping[str, str]) -> Brightness:
    """Dimming to send with the engine's current colours.

    Single mode shares one level. In zone mode each bulb dims with the part of
    the picture it follows, so a dark edge is not lit like a bright one.
    """
    if mode != "zones":
        return engine.output_brightness
    return {ip: engine.output_brightness_for(bulb_layout.get(ip, "")) for ip in bulb_ips}


async def prepare_screen_sync_mapping(controller, ips, settings) -> None:
    """Use the same display/model contract in every desktop launcher."""
    resolved = resolve_auto_display_profile(settings)
    source = resolved.get("source_color_space", settings.source_color_space)
    profile = resolved.get("device_profile", "generic")
    await controller.prepare_screen_sync_mappers(
        ips,
        source_color_space="srgb" if source in (None, "", "auto") else source,
        device_profile="generic" if profile in (None, "", "auto") else profile,
        cool_mix_bias=float(resolved.get("cool_mix_bias", 0.0)),
        mixing_model=getattr(settings, "mixing_model", "heuristic"),
        native_white_mac=getattr(settings, "native_white_mac", ""),
        rose_trim_mac=getattr(settings, "rose_trim_mac", ""),
    )


class ScreenSyncTransport:
    """Own fast and fallback senders with one immutable update snapshot."""

    def __init__(self, controller, submit, fast_sender):
        self._controller = controller
        self.fast_sender = fast_sender
        self._lock = RLock()
        self._closed = False
        self._fallback_errors = 0
        self.dispatcher = CoalescingAsyncDispatcher(submit, self._apply_update)

    async def _apply_update(self, update: ScreenSyncUpdate) -> None:
        if isinstance(update.brightness, Mapping):
            requests = [
                self._controller.set_screen_sync_map({ip: color}, update.brightness.get(ip))
                for ip, color in update.colors.items()
            ]
        else:
            requests = [self._controller.set_screen_sync_map(update.colors, update.brightness)]
        results = await asyncio.gather(*requests, return_exceptions=True)
        failures = sum(1 if isinstance(item, BaseException) else (item or 0) for item in results)
        if failures:
            with self._lock:
                self._fallback_errors += failures

    @property
    def delivery(self) -> dict[str, int]:
        """Local transport counters. A successful socket write does not confirm bulb receipt."""
        stats = self.fast_sender.stats
        with self._lock:
            return {
                "datagrams_sent": sum(int(row["datagrams_sent"]) for row in stats),
                "send_errors": sum(int(row["send_errors"]) for row in stats) + self._fallback_errors,
                "dropped": sum(int(row["dropped"]) for row in stats),
            }

    def send(self, colors, brightness: Brightness) -> None:
        with self._lock:
            if self._closed or not colors:
                return
            if isinstance(brightness, Mapping):
                brightness = dict(brightness)
            update = ScreenSyncUpdate(dict(colors), brightness)
            payloads = self._controller.map_screen_sync_payloads_cached(update.colors)
            if len(payloads) == len(update.colors):
                self.fast_sender.send_payload_map(payloads, update.brightness)
            else:
                self.dispatcher.submit(update)

    def invalidate(self) -> None:
        with self._lock:
            if not self._closed:
                self.fast_sender.invalidate()
                self.dispatcher.invalidate()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self.dispatcher.close()
        finally:
            self.fast_sender.close()
