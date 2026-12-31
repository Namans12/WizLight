# Windows timing follow-up

The [approved baseline](2026-12-31-windows-baseline.md) is commit `7097694`.
The comparison used live Windows screen capture on the Samsung display, the
same calibrated WiZ lamp and the same Follow settings in both versions. Each
version ran in its own process. These are small paired observations under
variable background load. They cannot establish optical latency.

## Mixed scenes

Run order was baseline, candidate, candidate, baseline. Each run presented
three identical 16.5-second sequences of white, gray, dark gray, green, dark
green, red, rose, blue, guarded black and green. The last green remained
static for ten seconds. Start-up frames are excluded from timing. The
ordinary group excludes wake-ups and returns from black.

| Metric in ms | Baseline median | Candidate median | Baseline p95 | Candidate p95 |
|---|---:|---:|---:|---:|
| Ordinary color send, 42 changes | 43.7 | 39.5 | 104.3 | 73.9 |
| Ordinary matching status | 79.4 | 68.7 | 295.4 | 207.6 |
| All sends, 52 changes | 48.0 | 42.5 | 125.9 | 103.0 |
| All matching statuses | 121.3 | 75.0 | 295.4 | 282.4 |

Both versions produced identical first color and dimming commands on 54
patches, including startup. Both held through all six blank sections. The
first status request followed the new command on 5/10 baseline and 10/10
candidate wake-ups. The candidate reduced median time to send after black
from 122.9 to 101.5 ms. Median reply time after black rose from 222.5 to
236.7 ms and the slowest reply took 500.5 ms. Median reply time on four
returns from idle also rose from 129.2 to 168.8 ms.

The original 587 ms delay before a dark-green send did not recur in either
version. The longest ordinary send fell from 109.1 to 89.3 ms. Future
diagnostic exports include peak GPU poll, capture, processing and excess
frame wait times to help isolate a recurrence.

## Rose to blue

The six rose-to-blue cuts per version in the mixed test had median matching
status times of 58.4 and 198.2 ms respectively. The follow-up varied patch
durations between 0.85 and 1.33 seconds with a fixed random seed (4193).
Each run showed ten red → rose → blue sequences. Run order was candidate,
baseline, baseline, candidate.

| Focused run in ms | Baseline median | Candidate median | Baseline p95 | Candidate p95 |
|---|---:|---:|---:|---:|
| Rose to blue, send | 42.1 | 44.7 | 65.1 | 73.1 |
| Rose to blue, matching status | 83.8 | 90.7 | 200.8 | 238.1 |
| All 58 sends | 43.5 | 44.7 | 77.4 | 80.5 |
| All 58 matching statuses | 90.6 | 79.2 | 314.9 | 299.4 |

Both versions sent the same color and brightness on all 60 patches, and
every patch had a matching status. The worst matching status across these
cuts was 812.1 ms on the baseline and 373.2 ms on the candidate. The
rose-to-blue subset was slower on the candidate. These runs do not show
a consistent rose-to-blue speedup. Keep this branch separate during review.

## Measurement limits

Elapsed time starts after the test window repaints. Send refers to the
first socket attempt following the engine output. Matching status refers
to receipt of a bulb report consistent with that first command during
the same patch. Polling and return traffic can delay a reply after the
light has already changed. Percentiles use nearest rank. Both builds ran
under varying CPU and network load. The test used no camera or protected
stream. A simulated blank is only a regression check for the capture guard.
The color comparison checks the commands, not optical accuracy.
