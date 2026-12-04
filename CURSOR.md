# Using this repo with Cursor

This project ships a **Cursor project rule** so the audio-diagnosis workflow is available when you work here.

## In this repository

1. Open the folder in Cursor.
2. The rule [`.cursor/rules/audio-problem-analysis.mdc`](.cursor/rules/audio-problem-analysis.mdc) is committed with `alwaysApply: false` and a `description`, so Cursor surfaces it on relevant requests (Agent Requested rules) rather than on every edit.
3. Confirm it under **Settings → Rules** — you should see `audio-problem-analysis`.

## What the rule does

It sets the diagnostic order (metadata → digital-layer sweep → spectral profile → echo path → mechanism), enforces the linear-vs-nonlinear-vs-spur discriminator, and points Cursor at the bundled CLI:

```bash
python skills/audio-problem-analysis/audio_diag.py <file> [--mics .. --loopback ..]
```

## Use the same workflow in another project

- **Cursor:** copy `.cursor/rules/audio-problem-analysis.mdc` (and `skills/audio-problem-analysis/`) into that project.
- **Tools that read a root instruction file:** copy [`CLAUDE.md`](CLAUDE.md) or merge its rules into your existing instructions.

## For contributors

When you change the workflow or the mechanism criteria, keep **SKILL.md**, **CLAUDE.md**, and **`.cursor/rules/audio-problem-analysis.mdc`** in sync.