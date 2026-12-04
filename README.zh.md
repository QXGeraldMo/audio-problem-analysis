# Audio Problem Analysis（音频问题分析）

> 一个 Claude Code / Cursor 技能：把「这段音频听着炸麦 / 发刺 / 有杂音」变成**可量化的证据**，再给出最可能的成因和按见效排序的修复建议。

[English](./README.md) | 简体中文

## 要解决的问题

炸麦、发刺/毛刺、杂音、削波、底噪、啸叫、回采经扬声器到麦克风的失真——这些耳朵一听就有，但很容易归错因。最常见的反应是「肯定削波了」，可实际采集里音频**往往并没有削波**：刺耳的来源可能是高频被抬高、某个共振、贴近 Nyquist 的杂散，或扬声器/麦克风的非线性路径。没有数字就会修错层，声音也不会变。

## 怎么解决

一个技能 + 一个脚本。技能规定**诊断顺序**，`audio_diag.py` 给出每一步的**数字证据**。

| 层 | 回答什么 | 为什么先做 |
|----|----------|-----------|
| 1. 元数据 / 无损校验 | 是不是位深/解码问题？ | 先排除最廉价的解释 |
| 2. 数字层排雷 | 削波？平台？DC 台阶？glitch？ | 多数「炸」并非削波，要证明它 |
| 3. 频域画像 | 能量在哪？高频是不是播放诱发？ | 定位刺耳来源 |
| 4. 回声路径 | 时延、相干、相对源多出的高频 | 区分「源里就有」vs「路径加出来的」 |
| 5. 机制判定 | 线性（共振/EQ）/ 非线性（失真/混叠）/ 杂散 | 选对修复方向 |

技能强制的核心判据：

| 机制 | 特征 | 怎么确认 |
|------|------|----------|
| **线性**（共振 / EQ / 滤波） | 固定频率峰、**与音量无关**、对源保持相干 | 扫频/白噪测传递函数；改音量峰频不变 |
| **非线性**（削波 / 过载 / 混叠） | **随电平增长**、生出新频率（谐波/镜像）、相干下降 | 比较低/高驱动下的 HF/LF 比 |
| **电学杂散**（时钟 / EMI） | 固定单音、**多个麦克风同频**、静音时也在 | 安静段比对各通道峰频 |

## 安装

**作为插件（推荐）**：把本仓库添加为 marketplace，再在 Claude Code 里启用插件。

```bash
/plugin marketplace add <本仓库的路径或 git 地址>
/plugin install audio-problem-analysis@audio-problem-analysis
```

**作为个人技能**：把 `skills/audio-problem-analysis/` 拷到你的技能目录（Claude Code 为 `~/.claude/skills/`）。

```bash
cp -r skills/audio-problem-analysis ~/.claude/skills/
```

依赖：`numpy` 必需；`soundfile` 推荐（FLAC + 自动 int16 对照）。

```bash
pip install numpy soundfile
```

## 使用

技能在「分析音频问题」类请求时触发，会跑自带 CLI 再基于输出推理：

```bash
python skills/audio-problem-analysis/audio_diag.py <file> \
  [--mics 2,3,4,5] [--loopback 6] [--max-seconds N]
```

支持 WAV（任意 PCM 位深）、FLAC 及 `libsndfile` 能读的格式。通道会自动分类（静音 / 麦克风 / 回采），可用 `--mics` / `--loopback` 覆盖。

完整案例见 [EXAMPLES.md](./EXAMPLES.md)：一个「听着炸麦、其实零削波」的麦克风阵列。

## 输出格式

```
## 结论速览   ## 输入与环境   ## 已排除
## 关键证据（表）   ## 机制判定   ## 建议（按见效顺序）   ## 待确认
```

## 目录结构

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

## 许可

MIT