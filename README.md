# Audio Problem Analysis

> A Claude Code / Cursor skill that turns "this audio sounds blown / harsh / noisy" into **quantified evidence** — then tells you the most likely cause and the fix, ordered by impact.

English | [简体中文](./README.zh.md)

## The Problem

"炸麦" (blown mic), "发刺/毛刺" (harsh), 杂音, 削波, 底噪, 啸叫, 回声路径失真 — these are easy to hear and easy to blame on the wrong thing. The usual reflex is "it's clipping", but in real captures the audio is often **not** clipped: the harshness comes from a high-frequency boost, a resonance, a near-Nyquist spur, or a nonlinear speaker/mic path. Without numbers you fix the wrong layer and the sound doesn't change.

## The Solution

One skill + one script. The skill fixes the **diagnostic order**; `audio_diag.py` produces the **numbers** to back each step.

| Layer | What it answers | Why first |
|-------|-----------------|-----------|
| 1. Metadata / lossless | Is it a bit-depth / decode problem? | Rules out the cheap explanation |
| 2. Digital-layer sweep | Clipping? Plateau? DC steps? Glitches? | Most "炸" is *not* clipping — prove it |
| 3. Spectral profile | Where is the energy? Is HF playback-induced? | Localizes the harshness |
| 4. Echo path | Delay, coherence, HF added over the source | Separates "in the source" from "added by the path" |
| 5. Mechanism | Linear (resonance/EQ) vs nonlinear (distortion/aliasing) vs spur | Picks the *right* fix |

The core discriminator the skill enforces:

| Mechanism | Signature | Confirm by |
|-----------|-----------|------------|
| **Linear** (resonance / EQ / filter) | Fixed-frequency peak, **level-independent**, stays coherent with the source | Sweep / noise transfer function; vary volume, peak frequency stays |
| **Nonlinear** (clipping / overdrive / aliasing) | Grows **with level**, generates new frequencies (harmonics / images), coherence drops | Compare HF/LF ratio at low vs high drive |
| **Electrical spur** (clock / EMI) | Fixed tone, **same frequency on all mics**, present even in silence | Compare peak frequency across channels in quiet segments |

## Install

**As a plugin (recommended):** add this repo as a marketplace and enable the plugin in Claude Code.

```bash
/plugin marketplace add <path-or-git-url-to-this-repo>
/plugin install audio-problem-analysis@audio-problem-analysis
```

**As a personal skill:** copy `skills/audio-problem-analysis/` into your skills directory (`~/.claude/skills/` on Claude Code).

```bash
cp -r skills/audio-problem-analysis ~/.claude/skills/
```

Dependencies: `numpy` is required; `soundfile` is recommended (FLAC + automatic int16 comparison).

```bash
pip install numpy soundfile
```

## Usage

The skill triggers on audio-diagnosis requests. It runs the bundled CLI and reasons over the output:

```bash
python skills/audio-problem-analysis/audio_diag.py <file> \
  [--mics 2,3,4,5] [--loopback 6] [--max-seconds N]
```

Works on WAV (any PCM bit depth), FLAC and anything `libsndfile` reads. Channels are auto-classified (silent / microphone / loopback); override with `--mics` / `--loopback`.

See [EXAMPLES.md](./EXAMPLES.md) for a full worked case: a mic array that "sounded blown" but had zero clipping.

## Output format

```
## 结论速览   ## 输入与环境   ## 已排除
## 关键证据（表）   ## 机制判定   ## 建议（按见效顺序）   ## 待确认
```

## Repository layout

```
audio-problem-analysis/
├── .claude-plugin/{marketplace.json, plugin.json}
├── .cursor/rules/audio-problem-analysis.mdc
├── CLAUDE.md
├── CURSOR.md
├── EXAMPLES.md
├── README.md / README.zh.md
└── skills/audio-problem-analysis/
    ├── SKILL.md
    └── audio_diag.py
```

## License

MIT