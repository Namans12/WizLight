"""Make the two local playback fixtures described in docs/control-audit.md (needs FFmpeg)."""
from pathlib import Path
import subprocess

import numpy as np

FPS = 24
OUT = Path(__file__).resolve().parents[1] / "output" / "preflight"
SDR = OUT / "WizLight-SDR.mp4"
PQ = OUT / "WizLight-PQ.mp4"


def frame(n):
    t = n / FPS
    image = np.zeros((360, 640, 3), np.uint8)
    red, blue = (235, 22, 16), (18, 60, 230)
    if t < 12:
        image[:] = [red, (20, 195, 40), blue, (170, 100, 50)][int(t // 3)]
    elif t < 20:
        image[:, :320], image[:, 320:] = (red, blue) if t < 16 else (blue, red)
    elif t < 28:
        weight = abs(24 - t) / 4
        image[:] = np.array([200, 140, 80]) * (.2 + .8 * weight)
    elif t < 32:
        image[62:298] = (30, 170, 120)
    elif 34 <= t < 37:
        image[330:338, 220:420] = (80, 170, 255)
    elif 37 <= t < 40:
        image[:] = (80, 170, 255)
    elif t >= 40:
        image[:] = (20, 185, 40)
        image[:, :int((t - 40) * 80)] = (196, 45, 82)
    return image


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    ffmpeg = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    with subprocess.Popen([
        *ffmpeg, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "640x360", "-r", str(FPS), "-i", "-",
        "-vf", "scale=1280:720:out_color_matrix=bt709:out_range=tv,format=yuv420p",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:v", "libx264", "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709",
        "-preset", "veryfast", "-crf", "12", "-movflags", "+faststart", str(SDR)
    ], stdin=subprocess.PIPE) as proc:
        for n in range(48 * FPS):
            proc.stdin.write(frame(n).tobytes())
    if proc.returncode:
        raise RuntimeError("SDR encode failed")
    # Same scenes, recoded in a PQ container for testing path selection and fallback.
    # This deliberately has no mastering metadata or synthetic high-nit highlights.
    subprocess.run([
        *ffmpeg, "-i", str(SDR), "-vf",
        "zscale=pin=709:tin=709:min=709:transfer=linear:npl=100,format=gbrpf32le,"
        "zscale=primaries=2020:transfer=smpte2084:matrix=2020_ncl:range=limited:npl=203,format=yuv420p10le",
        "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:pools=3:frame-threads=2:log-level=error",
        "-tag:v", "hvc1", "-color_primaries", "bt2020", "-color_trc", "smpte2084",
        "-colorspace", "bt2020nc", "-movflags", "+faststart", str(PQ)
    ], check=True)


if __name__ == "__main__":
    main()
