"""系统声音 loopback 采集探针（Windows / WASAPI，基于 soundcard）

用途：验证能否直接录制「系统正在播放的声音」——也就是腾讯会议里其他人的语音，
而不依赖麦克风（戴耳机时麦克风录不到远端声音）。

跑法： C:\\Windows\\py.exe tools\\loopback_probe.py [秒数]
输出： captures/system-audio-probe.wav（16kHz 单声道）+ RMS/峰值统计
"""

import os
import sys
import wave

import numpy as np

try:
    import soundcard as sc
except ImportError:
    print("NO_SOUNDCARD: 需要先 pip install soundcard")
    sys.exit(1)

seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 6.0

speaker = sc.default_speaker()
print("默认输出设备:", speaker.name)

loopbacks = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
if not loopbacks:
    print("NO_LOOPBACK_DEVICE: 系统没有可用的 loopback 设备")
    sys.exit(2)

# 优先选与默认扬声器同名的 loopback 端点
mic = None
for m in loopbacks:
    if speaker.name in m.name:
        mic = m
        break
if mic is None:
    mic = loopbacks[0]
print("使用 loopback 设备:", mic.name)

sr = 48000
ch = 2
print(f"开始采集 {seconds:.0f}s：{sr}Hz / {ch}ch ...")

try:
    with mic.recorder(samplerate=sr, channels=ch) as rec:
        data = rec.record(numframes=int(sr * seconds))
except Exception as err:  # noqa: BLE001
    print("RECORD_FAILED:", err)
    sys.exit(3)

if data is None or len(data) == 0:
    print("NO_DATA")
    sys.exit(4)

rms = float(np.sqrt((data ** 2).mean()))
peak = float(np.abs(data).max())
print(f"采到 {data.shape[0]} 帧 / {data.shape[0] / sr:.2f}s | RMS={rms:.5f} | 峰值={peak:.3f}")
print("判定:", "有声（链路可用）" if rms > 0.0008 else "几乎静音（确认会议里有人说话）")

# 下采样到 16k 单声道，供 ASR 使用
mono = np.clip(data.mean(axis=1), -1.0, 1.0)
target_sr = 16000
if sr != target_sr:
    idx = np.linspace(0, len(mono) - 1, int(len(mono) * target_sr / sr))
    mono = np.interp(idx, np.arange(len(mono)), mono)

out_path = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "captures",
    "system-audio-probe.wav",
)
os.makedirs(os.path.dirname(out_path), exist_ok=True)
with wave.open(out_path, "wb") as wf:
    wf.setnchannels(1)
    wf.setsampwidth(2)
    wf.setframerate(target_sr)
    wf.writeframes((mono * 32767).astype("<i2").tobytes())
print("已保存:", out_path, f"({os.path.getsize(out_path)} bytes)")
