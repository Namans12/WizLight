# Windows visual baseline

The approved source revision is `80f8b69` (build 52935621612). The runs used the
Windows capture engine and a separate GUI check on a 1920 × 1080 Samsung with
one calibrated RGBW bulb. The packaged application and protected streaming
services still need separate validation.

## Settings to preserve

Use single mode, Follow video, Auto source and feel, Physical mixing, orange
tuning, native 6500 K white and rose correction on the verified light. Use
GPU capture, adaptive 15–30 FPS, smoothing 0.24, predictive smoothing, boost
1.14, floor 0, ignore black bars and the low-latency link. Cinematic is the
default and local video is off for ordinary capture.

The observer approved neutral white and grays (82%, 25%, 12%), bright and
dark green (92%, 22%) and the rose-to-blue transition. No flicker or
visible lag was reported. Fixed brightness held at 40%.

In a separate blue → black → green test, Cinematic faded smoothly to off,
Ambient held a comfortable 10%, and Hold and protected capture maintained
92% blue. Green returned promptly each time. Test local black modes only
with trusted unprotected pictures. No color packets were sent during 30
simulated blank or overlay-only sections in the longer run.

## Timing and open issues

[Transitions](2026-12-31-windows-transitions.csv) are measured from the test
window repaint to the first socket send and first matching bulb status received
within the patch. Blank fields mean no send or no observed match. The first
frame includes startup. A reply includes polling and network delay and cannot
measure visible light latency. The stability sequence repeated six times with
an extra 12-second hold after the third cycle.

* All 24 rose-to-blue cuts matched. Median send and reply times were 35 ms
  and 59.5 ms. The slowest were 51 ms and 259 ms.
* A dark-green cut took 587 ms before send in cycle 1. The other five
  were much faster. Median send time was 38.5 ms.
* After the long green hold, median send and reply times were 40.5 ms and
  247 ms. One reply took 526 ms.
* A 3.6-second reply gap covered a red-to-rose transition in cycle 4.
  Its visible outcome is unknown. The next blue was confirmed in 159 ms.

[Session counters](2026-12-31-windows-sessions.csv) show 709 color datagrams
in ten minutes with zero local send errors and 76 status timeouts. Treat
reply gaps and capture delays separately.
