# Examples

Worked cases showing how the skill reasons from the CLI output to a conclusion and fixes.

---

## Example 1 — Mic array "sounds blown", but there is no clipping

### Input

- File: `s-xxx-raw8.flac` — 8 ch, 16 kHz, PCM_16, 22.6 s.
- Channels (1-based from device): ch3–6 = microphones, ch7 = loopback (回采), ch0/1/8 ignore → 0-based `mics=2,3,4,5`, `loopback=6`, silent `0,1,7`.
- Problem statement: *"麦克风有炸麦的感觉 / 人声没问题，就是回采的音频通过扬声器到麦克风有这种现象。"*

### What the CLI shows

```bash
python audio_diag.py s-xxx-raw8.flac --mics 2,3,4,5 --loopback 6
```

**1. Metadata** → `int16-vs-float 最大逐样本差 = 0` → PCM_16 lossless, so it is **not** a bit-depth/decode problem.

**2. Digital-layer sweep** → peaks only −8 dBFS, `|x|>=0.9FS = 0`, `平顶块 = 0`, no DC steps → **no digital clipping**.

**3. Spectral profile** → mics show rising HF; per-second 4–8k energy spikes exactly on playback-active seconds (3–5 s, 7–9 s), near-silent elsewhere → the harshness is **playback-induced**.

**4. Echo path (loopback → mic)**

| ch | 200–1k coherence | 4–6k | 6–8k |
|----|-----------------|------|------|
| ch2 | 0.81 | 0.39 | 0.38 |
| ch5 | 0.69 | 0.37 | 0.37 |

HF added over the source (gain calibrated on the coherent low band):

| ch | 4–6k | 6–8k |
|----|------|------|
| ch3 | +0.7 dB | +3.1 dB |
| ch4 | +3.9 dB | +6.4 dB |
| ch5 | +5.7 dB | **+8.1 dB** |

**5. Mechanism** → mic-internal HF/LF ratio is nearly constant across drive level (ch5: −9.3 dB low-drive vs −13.8 dB high-drive) → **leans linear**, not level-dependent overdrive. Fixed tone in quiet segments: ch2/3/4/5 all peak at **7088 Hz** (identical), loopback at **7770 Hz** → the near-Nyquist tone is an **electrical spur**, present on all mics.

### Verdict

1. Not clipping, not bit depth.
2. The playback path **adds 4–8 kHz that the loopback source does not have**, growing toward Nyquist (ch5 worst).
3. It is **mostly linear** (HF boost / resonance), **plus** a fixed electrical spur near 7.1 kHz. Direct voice is clean because it never drives the speaker.
4. That combination is exactly what you *hear* as "炸/刺".

### Fixes (ordered by impact)

1. Lower speaker/playback volume — if the harshness drops, it is driver/cavity overdrive.
2. Run a **sweep / white-noise transfer-function test** and vary volume: a resonance peak stays fixed and scales linearly.
3. Move the speaker/mic apart (cavity resonance shifts with distance); if the peak does not move, it is the speaker cone or electronics.
4. Check the anti-alias filter / resampling before 16 k for the 7.1 kHz spur.
5. Focus on **ch5** (worst, +8.1 dB) — likely closest to the speaker or highest gain.

---

## Example 2 — Two mics + loopback, looks suspicious, but is normal

### Input

- File: 3 ch WAV, 16 kHz, PCM16, 12.7 s.
- Channel roles auto-detected: `mics=[0,1]`, `loopback=2`.

### What the CLI shows

- `int16 == float` (lossless), peaks −38 dBFS, no clipping.
- ch0/ch1 inter-mic correlation high and stable; loopback uncorrelated with both.
- The occasional spectrogram difference between the two mics is a fixed ~1.3-sample inter-mic delay plus ordinary spatial decorrelation.

### Verdict

Normal mic-array physics (time-of-arrival delay + comb filtering + different acoustic transfer functions), **not** a recording fault. No fix needed.

> Use this as a sanity check: not every "inconsistency" is a bug. Establish the baseline before chasing it.