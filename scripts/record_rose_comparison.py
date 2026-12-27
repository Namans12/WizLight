"""Compare settled physical sync with and without the per-lamp rose trim.

Offline by default. --record uses one verified WiZ light and an external
camera operated by the user. No capture session or settings writes.
"""

import argparse
import asyncio
import json
import sys
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.validate_live_link import PilotClient
from src.core.async_runtime import configure_event_loop_policy
from src.core.bulb_controller import BulbController
from src.core.color_mapping import BulbColorProfile, BulbGamutMapper
from src.core.config import Config, ScreenSyncConfig
from src.core.device_identity import mac_identity
from src.features.fast_udp_sender import encode_set_pilot_payload
from src.features.screen_sync_v2 import OptimizedScreenSync, build_optimized_capture_config
from src.features.sync_transport import prepare_screen_sync_mapping

ROOT = Path(__file__).resolve().parents[1]
WHITE = dict(state=True, temp=6500, dimming=70)
# Interleave controls and reverse the order for the second original rose.
# Controls must be bit-identical in both mappers, so show each only once.
PATCHES = (
    ("red", (224, 0, 13), "control"),
    ("rose", (162, 67, 72), "AB"),
    ("peach", (225, 151, 119), "control"),
    ("cool pink", (201, 87, 102), "BA"),
    ("magenta", (222, 50, 170), "control"),
    ("orange", (240, 120, 8), "control"),
    ("warm pink", (169, 82, 76), "AB"),
    ("amber", (196, 134, 78), "control"),
    ("green", (27, 229, 41), "control"),
    ("blue", (17, 48, 228), "control"),
    ("dark warm", (43, 28, 17), "control"),
    ("warm brown", (165, 93, 47), "control"),
    ("rose repeat", (162, 67, 72), "BA"),
)


def plan(settings, candidate):
    if (settings.mode, settings.brightness_mode, settings.mixing_model) != ("single", "follow", "physical"):
        raise RuntimeError("Select Single, Follow brightness and Physical in WizLight.")
    if not candidate.profile.rose_trim or candidate.profile.source_color_space != "srgb":
        raise RuntimeError("Could not activate the test profile. Check lamp identity and sRGB capture.")
    baseline = BulbGamutMapper(
        replace(candidate.profile, rose_trim=False),
        calibration=candidate.calibration, tone_lut=candidate.tone_lut,
    )
    engine = OptimizedScreenSync(lambda _: None, build_optimized_capture_config(settings, ("all",)))
    steps = [
        dict(label="exposure check", mode="white 35%", lamp=dict(WHITE, dimming=35)),
        dict(label="reference", mode="white 70%", lamp=WHITE),
    ]
    for label, rgb, order in PATCHES:
        frame = np.full((90, 160, 3), rgb, dtype=np.uint8)
        # Replay a stationary RGB scene through the real desktop extractor.
        # Compare settled targets, independent of capture and frame scheduling.
        for _ in range(36):
            drive = engine._extract_colors(frame)["all"]
        packets = {}
        for key, mapper in (("A", baseline), ("B", candidate)):
            packet = encode_set_pilot_payload(mapper.map_rgb(drive), engine.output_brightness)
            packets[key] = json.loads(packet)["params"]
        if (packets["A"] == packets["B"]) != (order == "control"):
            raise RuntimeError(f"Unexpected profile response for {label}. No test started.")
        for key in ("A" if order == "control" else order):
            mode = "control" if order == "control" else {"A": "baseline", "B": "corrected"}[key]
            steps.append(dict(label=label, mode=mode, target=rgb, drive=drive, lamp=packets[key]))
    return steps


async def prepare():
    if not (Path.home() / ".wizlight" / "config.json").is_file():
        raise RuntimeError("Set up the light in WizLight first.")
    config = Config.load()
    bulbs = config.screen_sync_bulbs()
    if len(bulbs) != 1 or not (mac := mac_identity(bulbs[0].mac)):
        raise RuntimeError("Select exactly one discovered light for screen sync.")
    # Use a private settings copy. The live opt-in is never saved by this tool.
    settings = replace(config.screen_sync, rose_trim_mac=mac)
    controller = BulbController()
    try:
        ip = next((b["ip"] for b in await controller.discover()
                   if mac_identity(b.get("mac")) == mac), bulbs[0].ip)
        await prepare_screen_sync_mapping(controller, [ip], settings)
        candidate = controller._gamut_mappers[ip]
        profile = candidate.profile
        if (mac_identity(profile.mac) != mac or profile.model_name != "ESP25_SHRGB_01"
                or profile.white_channels != 1):
            raise RuntimeError("Selected light differs from the original RGBW test lamp.")
        steps = plan(settings, candidate)
        metadata = dict(model=profile.model_name, color_boost=settings.color_boost,
                        min_brightness=settings.min_brightness,
                        algorithm=settings.color_algorithm, orange_trim=settings.physical_color_trim,
                        calibration=candidate.calibration is not None, tone=candidate.tone_lut is not None)
        return ip, mac, steps, metadata
    finally:
        await controller.close_async()


def read(client, mac):
    for _ in range(5):
        state = client.ask()
        if state:
            if mac_identity(state.get("mac")) != mac:
                raise RuntimeError("Lamp identity changed. Stopping.")
            return state
        time.sleep(0.15)
    raise RuntimeError("Lamp did not reply.")


def matches(state, params):
    return all(state.get(k, 0) == v for k, v in params.items())


def apply(client, mac, params):
    for _ in range(3):
        read(client, mac)
        client.ask("setPilot", params, timeout=0.35)
        if matches(read(client, mac), params):
            return
    raise RuntimeError("Light did not confirm the requested setting.")


def record(client, mac, steps, metadata, file):
    def check_start():
        state = read(client, mac)
        if state.get("sceneId") or not matches(state, WHITE):
            raise RuntimeError("Set the lamp to steady 6500 K white at 70% in WiZ.")

    check_start()
    print("Ready. Start recording on the tablet, then press Enter here.")
    if input("Enter to begin, Q then Enter to cancel: ").strip():
        print("Cancelled. No commands sent.")
        return
    check_start()
    start = time.monotonic()

    def log(event, **info):
        row = dict(seconds=round(time.monotonic() - start, 3), event=event, **info)
        file.write(json.dumps(row) + "\n")
        file.flush()

    log("reference", lamp=WHITE, settings=metadata)
    time.sleep(5)
    try:
        for index, step in enumerate(steps, 1):
            print(f"{index:02d}/{len(steps)}  {step['label']}  {step['mode']}", flush=True)
            log("command", **step)
            apply(client, mac, step["lamp"])
            log("confirmed", index=index)
            time.sleep(3)  # Full stable window even after a slow acknowledgement.
    finally:
        print("Restoring white...")
        apply(client, mac, WHITE)
        time.sleep(0.65)
        check_start()
        log("restored", lamp=WHITE)
    time.sleep(5)
    log("end")
    print("DONE - Stop recording now.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true", help="Verify and operate the selected light.")
    args = parser.parse_args()
    if not args.record:
        print("Offline preview with a representative bulb. No hardware access.")
        settings = ScreenSyncConfig(mixing_model="physical", color_boost=1.14, min_brightness=43)
        mapper = BulbGamutMapper(BulbColorProfile(mixing_model="physical", rose_trim=True))
        for step in plan(settings, mapper):
            print(json.dumps(step))
        return
    configure_event_loop_policy()
    print("Stop sync on all devices. Checking the saved test lamp...")
    ip, mac, steps, metadata = asyncio.run(prepare())
    folder = ROOT / "output" / "tab-pro-video"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / datetime.now().strftime("rose-%Y%m%d-%H%M%S.jsonl")
    client = PilotClient(ip)
    try:
        with path.open("x", encoding="utf-8") as file:
            print(f"Timing log: {path}")
            record(client, mac, steps, metadata, file)
    finally:
        client.sock.close()


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print("Stopped.", str(exc), "Check the light in WiZ. Restore 6500 K at 70% if needed.")
        sys.exit(1)
