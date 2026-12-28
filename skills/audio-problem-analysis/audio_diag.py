"""audio_diag.py — 音频问题诊断 CLI（只读，绝不修改原始文件）。

用法:
    python audio_diag.py <file> [--report [OUT.md]] [--mics 2,3,4,5] [--loopback 6] [--max-seconds N]

--report 把量化底稿 + 待填分析骨架写入 MD 报告；OUT.md 省略时默认
<音频名>-report.md（与音频同目录）。每次分析都必须产出这份 MD 报告。

支持 WAV（任意 PCM 位深，用 wave 模块）与 FLAC/其它（需 soundfile）。优先用 soundfile。
按层级输出，便于逐条核对结论：

    1. 元数据 / int16-vs-float 一致性（是否无损，排除位深/解码问题）
    2. 数字层排雷：峰值 dBFS、削波平台、台阶/DC 跳变、大跳变、crest
    3. 频域画像：分频段能量、HF/LF、近 Nyquist、每秒高频时间线
    4. 回声路径（需 loopback + mics）：GCC-PHAT 时延、分频段相干、相对源的高频多出量
    5. 机制判定：电平依赖（线性 vs 非线性）、固定单音（电学杂散/共振）

依赖：numpy 必需；soundfile 推荐（FLAC/自动 int16）。缺失时脚本会给补全提示。
"""
from __future__ import annotations

import argparse
import datetime
import io
import os
import sys

import numpy as np


# ----------------------------------------------------------------------------
# 加载
# ----------------------------------------------------------------------------
def _decode_pcm(raw: bytes, sampwidth: int) -> np.ndarray:
    if sampwidth == 1:
        return (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    if sampwidth == 2:
        return np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    if sampwidth == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = (v ^ 0x800000) - 0x800000
        return v.astype(np.float64) / 8388608.0
    if sampwidth == 4:
        return np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    raise ValueError(f"不支持的采样位宽: {sampwidth} 字节")


def load_audio(path: str):
    """返回 (data float64 [frames, ch], sr, i16 或 None, 后端名)。"""
    try:
        import soundfile as sf
    except ImportError:
        sf = None
    if sf is not None:
        data, sr = sf.read(path, dtype="float64", always_2d=True)
        i16 = None
        try:
            i16, _ = sf.read(path, dtype="int16", always_2d=True)
        except Exception:
            pass
        return data, int(sr), i16, "soundfile"
    # wave 回退（仅 PCM wav）
    import wave
    with wave.open(path, "rb") as w:
        ch, sw, sr = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    x = _decode_pcm(raw, sw)
    n = x.size // ch
    return x[: n * ch].reshape(n, ch), int(sr), None, "wave"


# ----------------------------------------------------------------------------
# 基础 DSP 工具
# ----------------------------------------------------------------------------
def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(x * x))) if x.size else 0.0


def db(x: float, floor: float = 1e-20) -> float:
    return 20.0 * np.log10(max(abs(x), floor))


def avg_psd(x: np.ndarray, sr: int, seg: int = 1 << 13):
    """Hann 窗 Welch 平均谱；返回 (freqs, psd)。"""
    x = x - x.mean()
    n = len(x)
    seg = min(seg, 1 << int(np.floor(np.log2(max(n, 16)))))
    if n < seg:
        x = np.pad(x, (0, seg - n))
        n = seg
    w = np.hanning(seg)
    psd = np.zeros(seg // 2 + 1)
    cnt = 0
    for s in range(0, n - seg + 1, seg // 2):
        psd += np.abs(np.fft.rfft(x[s:s + seg] * w)) ** 2
        cnt += 1
    return np.fft.rfftfreq(seg, 1.0 / sr), psd / max(cnt, 1)


def band_energy(freqs, psd, lo, hi):
    m = (freqs >= lo) & (freqs < hi)
    return float(psd[m].sum())


def wxcorr_delay(ref: np.ndarray, mic: np.ndarray, max_shift: int):
    """GCC-PHAT 估时延；返回 (lag, 峰值, lag 处归一化相关)。mic 相对 ref 的滞后。"""
    n = 1
    while n < len(ref) + len(mic):
        n <<= 1
    R = np.fft.rfft(ref, n) * np.conj(np.fft.rfft(mic, n))
    R /= np.abs(R) + 1e-12
    cc = np.fft.irfft(R, n)
    cc = np.concatenate((cc[-max_shift:], cc[: max_shift + 1]))
    lags = np.arange(-max_shift, max_shift + 1)
    i = int(np.argmax(cc))
    lag = int(lags[i])
    if lag >= 0:
        a, b = mic[lag:], ref[: len(ref) - lag]
    else:
        a, b = mic[: len(mic) + lag], ref[-lag:]
    den = np.sqrt((a * a).sum() * (b * b).sum()) + 1e-20
    return lag, float(cc[i]), float((a * b).sum() / den)


# ----------------------------------------------------------------------------
# 通道角色判定
# ----------------------------------------------------------------------------
def detect_roles(data: np.ndarray):
    r = np.array([rms(data[:, c]) for c in range(data.shape[1])])
    thresh = 0.02 * r.max()
    active = [c for c in range(len(r)) if r[c] > thresh]
    silent = [c for c in range(len(r)) if r[c] <= thresh]

    def corr(a, b):
        a = a - a.mean()
        b = b - b.mean()
        return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-20))

    loopback, mics = None, active
    if len(active) >= 3:
        # 与其它 active 通道的平均相关最低者视为回采（回声参考）
        score = {}
        for c in active:
            others = [corr(data[:, c], data[:, d]) for d in active if d != c]
            score[c] = float(np.mean(np.abs(others)))
        loopback = min(score, key=score.get)
        mics = [c for c in active if c != loopback]
    return active, silent, mics, loopback, r


# ----------------------------------------------------------------------------
# 各分析层
# ----------------------------------------------------------------------------
def section(title):
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


class _Tee:
    """stdout 分流：同时写终端与缓冲（用于 --report 落盘）。"""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            st.write(s)

    def flush(self):
        for st in self.streams:
            st.flush()


def analyze_meta(data, sr, i16, backend):
    section("1. 元数据 / 一致性")
    frames, ch = data.shape
    print(f"后端={backend}  声道={ch}  采样率={sr} Hz  帧数={frames}  时长={frames/sr:.2f}s")
    if i16 is not None:
        f_from = i16.astype(np.float64) / 32768.0
        d = np.abs(data - f_from).max() if data.shape == f_from.shape else float("nan")
        print(f"int16-vs-float 最大逐样本差 = {d:.6g}  "
              f"({'PCM16 无损，float==int16/32768' if d == 0 else '存在差异'})")
    else:
        print("无 int16 对照（wave 回退或非 soundfile）")


def analyze_digital(data, sr, i16):
    section("2. 数字层排雷（削波/平台/台阶/跳变）")
    cols = i16 if i16 is not None else None
    print(f"{'ch':>5} {'峰值dBFS':>9} {'|x|>=0.9FS':>11} {'平顶块':>7} {'|Δ|>1500':>9} {'crest':>7}")
    for c in range(data.shape[1]):
        x = data[:, c]
        peak = float(np.abs(x).max())
        nclip = int((np.abs(x) >= 0.9).sum())
        # 平顶：1ms 块内 >=3 个样本等于块内最大值
        blk = max(int(0.001 * sr), 4)
        flat = 0
        for s in range(0, len(x) - blk, blk):
            seg = np.abs(x[s:s + blk])
            mx = seg.max()
            if mx > 0.06 and int((seg >= mx - 1e-4).sum()) >= 3:
                flat += 1
        if i16 is not None:
            xi = i16[:, c].astype(np.int32)
            nj = int((np.abs(np.diff(xi)) > 1500).sum())
        else:
            nj = int((np.abs(np.diff(x)) > 1500 / 32768.0).sum())
        crest = db(peak) - db(rms(x))
        print(f"{c:>5} {db(peak):>9.1f} {nclip:>11} {flat:>7} {nj:>9} {crest:>+7.1f}")


def analyze_spectrum(data, sr, mics, loopback):
    section("3. 频域画像（分频段 / 高频 / 近Nyquist）")
    bands = [(100, 500), (500, 1000), (1000, 2000), (2000, 4000), (4000, 6000), (6000, 8000)]
    chans = list(mics) + ([loopback] if loopback is not None else [])
    print("分频段能量占比 %   " + "  ".join(f"{a}-{b}" for a, b in bands))
    specs = {}
    for c in chans:
        fr, psd = avg_psd(data[:, c], sr)
        specs[c] = (fr, psd)
        tot = band_energy(fr, psd, 100, 8000) + 1e-20
        row = " ".join(f"{100*band_energy(fr, psd, a, b)/tot:5.1f}" for a, b in bands)
        print(f"  ch{c:<3}: {row}")
    print("\nHF/LF(2-8k/0.1-2k) 与 近Nyquist(6-8k/0.1-2k) dB：越高越【刺/炸】")
    for c in chans:
        fr, psd = specs[c]
        lf = band_energy(fr, psd, 100, 2000) + 1e-20
        print(f"  ch{c:<3}: HF/LF={10*np.log10(band_energy(fr,psd,2000,8000)/lf):+6.1f}  "
              f"6-8k={10*np.log10(band_energy(fr,psd,6000,8000)/lf):+6.1f}")

    # 每秒高频时间线：是否【播放诱发】
    print("\n每秒 4-8k 能量（相对各通道中位，dB；>3 才打印）：判断高频是否随播放出现")
    sec = int(sr)
    for c in chans:
        vals = []
        for s in range(len(data) // sec):
            fr, psd = avg_psd(data[s*sec:(s+1)*sec, c], sr)
            vals.append(band_energy(fr, psd, 4000, 8000))
        vals = 10 * np.log10(np.array(vals) + 1e-20)
        rel = vals - np.median(vals)
        hot = [f"{i}s:{v:+.0f}" for i, v in enumerate(rel) if v > 3]
        print(f"  ch{c:<3}: " + (" ".join(hot) if hot else "无显著秒"))


def analyze_echo(data, sr, mics, loopback, max_seconds):
    section("4. 回声路径（回采 → 麦克风）")
    ref = data[:, loopback]
    # 在回声主导段（整体 RMS 最高的 2s 窗）对齐
    win = int(sr)
    en = np.array([rms(data[s:s + win, loopback]) for s in range(0, len(data) - win, win // 2)])
    if en.size == 0:
        print("音频过短，跳过")
        return
    k = int(np.argmax(en))
    a = k * (win // 2)
    b = min(a + 2 * win, len(data))
    seg_r = ref[a:b] - ref[a:b].mean()
    print(f"回声主导窗: {a/sr:.2f}-{b/sr:.2f}s")
    dly = {}
    for c in mics:
        m = data[a:b, c] - data[a:b, c].mean()
        lag, _, rv = wxcorr_delay(seg_r, m, int(0.05 * sr))
        dly[c] = lag
        print(f"  ch{c}: 时延={lag}样本({lag/sr*1000:+.1f}ms) 该lag相关={rv:+.2f}")

    # 全程回采活跃段的相干
    fr0, _ = avg_psd(data[a:b, loopback], sr)
    bnds = [(200, 1000), (1000, 2000), (2000, 4000), (4000, 6000), (6000, 8000)]
    seg = 1 << 13
    w = np.hanning(seg)
    print("\n分频段相干 γ²（1=线性回声，低=高频被失真/噪声/直达声污染）")
    for c in mics:
        lag = dly[c]
        x = data[a:b, loopback]
        y = data[a + lag:b + lag, c] if lag >= 0 else data[a:b, c]
        n = min(len(x), len(y))
        Sxy = np.zeros(seg // 2 + 1, complex); Sxx = np.zeros(seg // 2 + 1); Syy = np.zeros(seg // 2 + 1)
        for s in range(0, n - seg + 1, seg // 2):
            X = np.fft.rfft(x[s:s+seg] * w); Y = np.fft.rfft(y[s:s+seg] * w)
            Sxy += X * np.conj(Y); Sxx += np.abs(X) ** 2; Syy += np.abs(Y) ** 2
        coh = np.abs(Sxy) ** 2 / (Sxx * Syy + 1e-30)
        fr = np.fft.rfftfreq(seg, 1.0 / sr)
        prof = " ".join(f"{lo}-{hi}:{coh[(fr>=lo)&(fr<hi)].mean():.2f}" for lo, hi in bnds)
        print(f"  ch{c}: {prof}")

    # 相对源的 HF 多出量：低带(200-1k)标定增益后，麦克风HF / 预测HF
    print("\n麦克风相对回采源的【高频多出量】dB（>0=路径加出来的高频=炸的嫌疑）")
    fr, Pr = avg_psd(ref[a:b], sr)
    for c in mics:
        lag = dly[c]
        fr2, Pm = avg_psd(data[a + max(lag, 0):b + max(lag, 0), c], sr)
        g2 = band_energy(fr2, Pm, 200, 1000) / (band_energy(fr, Pr, 200, 1000) + 1e-20)
        out = []
        for lo, hi in [(1000, 2000), (2000, 4000), (4000, 6000), (6000, 8000)]:
            out.append(10 * np.log10(band_energy(fr2, Pm, lo, hi) / (g2 * band_energy(fr, Pr, lo, hi) + 1e-20)))
        print(f"  ch{c}: 1-2k:{out[0]:+.1f} 2-4k:{out[1]:+.1f} 4-6k:{out[2]:+.1f} 6-8k:{out[3]:+.1f}")


def analyze_mechanism(data, sr, mics, loopback):
    section("5. 机制判定（线性共振 vs 非线性失真/杂散）")
    ref = data[:, loopback]
    win = int(0.2 * sr)
    hop = int(0.1 * sr)

    print("A. 电平依赖：麦克风内部 HF/LF 比随驱动电平的变化")
    print("   线性(共振/EQ)=基本不变；非线性(失真/过载)=随电平上升")
    for c in mics:
        rows = []
        for s in range(0, len(data) - win, hop):
            r = ref[s:s+win] - ref[s:s+win].mean()
            fr, psd = avg_psd(r, sr)
            drive = band_energy(fr, psd, 100, 1000)
            if drive < 1e-7:
                continue
            m = data[s:s+win, c] - data[s:s+win, c].mean()
            fr2, pm = avg_psd(m, sr)
            rows.append((drive, band_energy(fr2, pm, 4000, 8000) / (band_energy(fr2, pm, 100, 1000) + 1e-20)))
        if len(rows) < 8:
            continue
        rows = np.array(rows)
        q = np.percentile(rows[:, 0], [20, 80])
        lo = np.median(rows[rows[:, 0] <= q[0]][:, 1])
        hi = np.median(rows[rows[:, 0] > q[1]][:, 1])
        cc = np.corrcoef(np.log(rows[:, 0]), np.log(rows[:, 1]))[0, 1]
        print(f"   ch{c}: 低驱动 HF/LF={10*np.log10(lo):+.1f} 高驱动={10*np.log10(hi):+.1f} "
              f"高-低={10*np.log10(hi/lo):+.1f}dB  log相关={cc:+.2f}")

    print("\nB. 近Nyquist固定单音（安静段各通道峰频）")
    print("   数值一致=电学杂散/时钟(注入所有通道)；各通道不同=各自声学共振")
    sec = int(sr)
    ch_rms = np.array([rms(data[s:s + sec, mics].ravel()) for s in range(len(data) // sec)])
    quiet = np.argsort(ch_rms)[: max(3, len(ch_rms) // 6)]
    for c in range(data.shape[1]):
        x = np.concatenate([data[s*sec:(s+1)*sec, c] for s in quiet]) if len(quiet) else data[:, c]
        fr, psd = avg_psd(x, sr)
        m = (fr >= 6500) & (fr < 8000)
        print(f"   ch{c}: 7-8k峰={fr[m][np.argmax(psd[m])]:.0f}Hz")


# ----------------------------------------------------------------------------
# MD 报告产出
# ----------------------------------------------------------------------------
def default_report_path(path: str) -> str:
    stem, _ = os.path.splitext(path)
    return stem + "-report.md"


REPORT_TEMPLATE = """# 音频问题分析报告 — {name}

- 音频：`{path}`
- 分析日期：{date}
- 生成命令：`python audio_diag.py {path} --report`

> 本报告由 audio_diag.py 自动生成量化底稿。分析者须逐层核对底稿数据后，
> 填写下方各节内容并删除「（待填）」标记与本提示；每个结论附数字。

## 结论速览（待填）

## 输入与环境（待填）

## 已排除（待填）

## 关键证据（待填）

## 机制判定（待填）

## 建议（待填）

## 待确认（待填）

---

## 附录：量化底稿（audio_diag.py）

```
{baseline}
```
"""


def write_report(out_path: str, src_path: str, baseline: str) -> None:
    md = REPORT_TEMPLATE.format(
        name=os.path.basename(src_path),
        path=src_path,
        date=datetime.date.today().isoformat(),
        baseline=baseline.rstrip(),
    )
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(md)


def main():
    ap = argparse.ArgumentParser(description="音频问题诊断（只读）")
    ap.add_argument("path")
    ap.add_argument("--report", nargs="?", const="auto", default=None,
                    help="把量化底稿+待填骨架写入 MD 报告；省略路径时用 <音频名>-report.md")
    ap.add_argument("--mics", default=None, help="麦克风通道，如 2,3,4,5")
    ap.add_argument("--loopback", type=int, default=None, help="回采通道索引")
    ap.add_argument("--max-seconds", type=float, default=None, help="只分析前 N 秒")
    args = ap.parse_args()

    data, sr, i16, backend = load_audio(args.path)
    if args.max_seconds:
        n = int(args.max_seconds * sr)
        data = data[:n]
        i16 = i16[:n] if i16 is not None else None

    active, silent, mics, loopback, r = detect_roles(data)
    if args.mics:
        mics = [int(x) for x in args.mics.split(",") if x.strip() != ""]
    if args.loopback is not None:
        loopback = args.loopback
        mics = [c for c in mics if c != loopback]

    out = sys.stdout
    buf = io.StringIO() if args.report else None
    if buf is not None:
        sys.stdout = _Tee(sys.stdout, buf)

    print(f"输入: {args.path}")
    print(f"通道角色: active={active} silent={silent} mics={mics} loopback={loopback}")

    analyze_meta(data, sr, i16, backend)
    analyze_digital(data, sr, i16)
    analyze_spectrum(data, sr, mics, loopback)
    if loopback is not None and mics:
        analyze_echo(data, sr, mics, loopback, args.max_seconds)
        analyze_mechanism(data, sr, mics, loopback)
    else:
        section("4/5. 回声/机制分析")
        print("未识别到回采通道或麦克风通道，跳过路径分析。可用 --loopback/--mics 指定。")

    if buf is not None:
        sys.stdout = out
        rep = args.report
        if rep == "auto":
            rep = default_report_path(args.path)
        write_report(rep, args.path, buf.getvalue())
        print(f"MD 报告已写入: {rep}")


if __name__ == "__main__":
    main()