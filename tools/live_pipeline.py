"""会议记录器 · 实时采集管线（长跑）

每 N 秒一块：
  1) 从 WASAPI loopback 抓「系统正在播放的声音」= 腾讯会议里其他人的语音
  2) faster-whisper 本地转写（CPU int8，无需联网、无需密钥）
  3) 定时抓会议窗口画面，帧差去重后保留关键帧
  4) 持续把结果写进 captures/live-state.json，供 server.py /api/live 暴露给插件界面

跑法：
  C:\\Windows\\py.exe -u tools\\live_pipeline.py --model small --chunk 6 --shot-every 12
  （Ctrl+C 结束；会输出 live-report.md）

依赖：soundcard、numpy、pillow、faster-whisper（ctranslate2 必须是 4.5.x，4.9 在本机会崩）
"""

import argparse
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import wave
from datetime import datetime

import numpy as np

try:
    import soundcard as sc
except ImportError:
    print("NO_SOUNDCARD: py -m pip install soundcard")
    sys.exit(1)

try:
    from faster_whisper import WhisperModel
except ImportError:  # 打包版不带 whisper，只有没装 SenseVoice 时才需要
    WhisperModel = None

try:
    from PIL import Image
except ImportError:
    Image = None

# 原生截图（进程内，~60ms/帧）；取不到再回退 PowerShell 脚本
try:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
    from capture_native import shot_process as native_shot
except Exception:  # noqa: BLE001
    native_shot = None

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import paths  # noqa: E402

ROOT = paths.APP_DIR
CAP = paths.CAP
STATE = os.path.join(CAP, "live-state.json")
MD = os.path.join(CAP, "live-transcript.md")
WAV = os.path.join(CAP, "live-transcript.wav")
REPORT = os.path.join(CAP, "live-report.md")
os.makedirs(CAP, exist_ok=True)

parser = argparse.ArgumentParser()
parser.add_argument("--chunk", type=float, default=4, help="每块音频秒数（越小延迟越低）")
parser.add_argument("--model", default="small", help="whisper 模型")
parser.add_argument("--shot-every", type=float, default=12, help="截图间隔秒数")
parser.add_argument("--diff-threshold", type=float, default=4.0, help="帧差阈值")
parser.add_argument("--process", default="wemeetapp", help="截图目标进程")
parser.add_argument("--seconds", type=float, default=0, help="0 表示一直跑到 Ctrl+C")
parser.add_argument("--spk-threshold", type=float, default=0.60, help="说话人聚类相似度阈值")
parser.add_argument("--spk-merge", type=float, default=0.45, help="说话人质心合并阈值")
parser.add_argument("--spk-max", type=int, default=6, help="最多识别几个说话人")
parser.add_argument("--no-spk", action="store_true", help="关闭说话人识别")
parser.add_argument("--input-wav", default="", help="用音频文件代替麦克风（离线测试用）")
parser.add_argument("--engine", default="auto", choices=["auto", "sherpa", "whisper"],
                    help="auto：有 SenseVoice 模型就用 sherpa-onnx（快 4 倍），否则用 whisper")
args = parser.parse_args()

SR = 48000
TSR = 16000

speaker = sc.default_speaker()
loopbacks = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
if not loopbacks:
    print("NO_LOOPBACK_DEVICE")
    sys.exit(2)
mic = next((m for m in loopbacks if speaker.name in m.name), loopbacks[0])

state = {
    "status": "recording",
    "startedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    "updatedAt": "",
    "elapsed": 0.0,
    "device": speaker.name,
    "model": args.model,
    "segments": [],
    "highlights": [],
}
lock = threading.Lock()


def write_state():
    with lock:
        state["updatedAt"] = datetime.now().strftime("%H:%M:%S")
        tmp = STATE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False)
            os.replace(tmp, STATE)
        except Exception as err:  # noqa: BLE001
            print("STATE_WRITE_ERROR:", err, flush=True)


def write_md():
    with lock:
        with open(MD, "w", encoding="utf-8") as f:
            f.write(f"# 会议实时记录 · {state['startedAt']}\n\n")
            f.write(f"- 音频设备：{state['device']}\n- 模型：{state['model']}（本地 CPU）\n")
            f.write(f"- 已采集：{state['elapsed']:.0f} 秒\n\n")
            f.write("| 时间 | 转写内容 |\n| --- | --- |\n")
            for s in state["segments"]:
                f.write(f"| {int(s['t'] // 60):02d}:{s['t'] % 60:04.1f} | {s['text']} |\n")
            if state["highlights"]:
                f.write("\n## 关键截图\n\n")
                for h in state["highlights"]:
                    f.write(f"- `{h['stamp']}` {h['file']} — {h['note']}\n")


print(f"[设备] 输出={speaker.name} | loopback={mic.name}", flush=True)

# ---------- 转写引擎：优先 sherpa-onnx(SenseVoice)，回退 whisper ----------
SHERPA_DIR = os.path.join(paths.MODELS, "sensevoice")
sherpa_recognizer = None
model = None

use_sherpa = args.engine in ("auto", "sherpa") and os.path.exists(
    os.path.join(SHERPA_DIR, "model.int8.onnx")
)
if args.engine == "sherpa" and not use_sherpa:
    print("[引擎] 指定的 sherpa 模型不存在，回退 whisper", flush=True)

if use_sherpa:
    try:
        import sherpa_onnx

        t0 = time.time()
        sherpa_recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=os.path.join(SHERPA_DIR, "model.int8.onnx"),
            tokens=os.path.join(SHERPA_DIR, "tokens.txt"),
            num_threads=4,
            use_itn=True,
            language="zh",
            debug=False,
        )
        print(f"[引擎] sherpa-onnx SenseVoice int8 就绪 {time.time() - t0:.1f}s", flush=True)
    except Exception as err:  # noqa: BLE001
        print(f"[引擎] sherpa 加载失败（{err}），回退 whisper", flush=True)
        sherpa_recognizer = None

if sherpa_recognizer is None:
    if WhisperModel is None:
        print("[引擎] 既没有 SenseVoice 模型，也没有 whisper 可用，无法转写。", flush=True)
        print(f"[引擎] 请把模型放到 {SHERPA_DIR}", flush=True)
        sys.exit(3)
    print(f"[引擎] 加载 whisper {args.model} ...", flush=True)
    t0 = time.time()
    model = WhisperModel(args.model, device="cpu", compute_type="int8")
    print(f"[引擎] whisper 就绪 {time.time() - t0:.1f}s", flush=True)

# ---------- 说话人识别 ----------
speaker_id = None
if not args.no_spk:
    SPEAKER_DIR = os.path.join(paths.MODELS, "speaker")
    try:
        sys.path.insert(0, paths.TOOLS_DIR)
        from speaker_id import SpeakerIdentifier, available as spk_available, speaker_meta

        if spk_available(SPEAKER_DIR):
            t0 = time.time()
            speaker_id = SpeakerIdentifier(
                SPEAKER_DIR,
                threshold=args.spk_threshold,
                merge_threshold=args.spk_merge,
                max_speakers=args.spk_max,
            )
            state["speakers"] = speaker_meta(args.spk_max)
            print(f"[说话人] CAM++ 就绪 {time.time() - t0:.1f}s"
                  f"（阈值 {args.spk_threshold} / 合并 {args.spk_merge} / 上限 {args.spk_max}）", flush=True)
        else:
            print(f"[说话人] 未找到模型 {SPEAKER_DIR}/campplus.onnx，跳过说话人识别", flush=True)
    except Exception as err:  # noqa: BLE001
        print(f"[说话人] 初始化失败（{err}），跳过", flush=True)
        speaker_id = None

print("[采集] 开始，Ctrl+C 结束。", flush=True)

write_state()

PROMPT = "术语：测头、表面形貌、波长、光路、耦合器、汇聚透镜、准直、被测物。"
FILLER = re.compile(r"^[嗯啊哦呃对行好是呀的呢了吧喂哎诶\s，,。.？?！!、…\-—]+$")


def meaningful(text):
    """过滤「嗯」「对」这类填充词与过短碎片，避免污染转写列表。"""
    if not text:
        return False
    core = re.sub(r"[\s，,。.？?！!、…\-—]", "", text)
    return len(core) >= 3 and not FILLER.match(text)


chunks: "queue.Queue" = queue.Queue()
recording = True


def _init_com():
    """打包成 exe 后，录制线程里没有 COM 初始化 → WASAPI 会报 0x800401f0。
    必须在新线程里显式 CoInitializeEx（MTA）。"""
    try:
        import ctypes

        ctypes.windll.ole32.CoInitializeEx(None, 0x0)  # COINIT_MULTITHREADED
    except Exception:
        pass


def recorder():
    _init_com()
    try:
        with mic.recorder(samplerate=SR, channels=2) as rec:
            while recording:
                data = rec.record(numframes=int(SR * args.chunk))
                if data is not None and len(data):
                    chunks.put(data.copy())
                else:
                    chunks.put(None)
    except Exception as err:  # noqa: BLE001
        print("RECORDER_ERROR:", err, flush=True)
        chunks.put(None)


def fingerprint(path):
    if Image is None:
        return None
    with Image.open(path) as img:
        return np.asarray(img.convert("RGB").resize((32, 18)), dtype=np.int16)


def powershell_exe():
    import shutil

    found = shutil.which("powershell") or shutil.which("pwsh")
    if found:
        return found
    fallback = os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"),
        "System32", "WindowsPowerShell", "v1.0", "powershell.exe",
    )
    return fallback


def shooter():
    """定时抓画面；画面没明显变化就不落盘（省 IO、省磁盘）"""
    _init_com()
    last_fp = None
    idx = 0
    ps = powershell_exe()
    while recording and args.shot_every > 0:
        time.sleep(args.shot_every)
        if not recording:
            return
        img = None
        try:
            if native_shot is not None:
                img = native_shot(args.process)
        except Exception as err:  # noqa: BLE001
            print(f"[画面] 原生截图失败（{err}），回退 PowerShell", flush=True)
            img = None

        if img is None:
            # 回退：起一次 PowerShell 抓窗口到临时文件
            try:
                subprocess.run(
                    [ps, "-NoProfile", "-ExecutionPolicy", "Bypass",
                     "-File", os.path.join(paths.TOOLS_DIR, "capture.ps1"),
                     "-ProcessName", args.process, "-OutDir", CAP, "-Count", "1"],
                    capture_output=True, timeout=40,
                )
                frames = sorted(
                    (os.path.join(CAP, f) for f in os.listdir(CAP) if f.startswith("frame-")),
                    key=os.path.getmtime,
                )
                if not frames:
                    continue
                newest = frames[-1]
                try:
                    with Image.open(newest) as im:
                        img = im.convert("RGB").copy()
                finally:
                    os.remove(newest)
            except Exception as err:  # noqa: BLE001
                print("SHOT_ERROR:", err, flush=True)
                continue

        # 直接在内存里算帧差，不需要先落盘
        small = img.resize((32, 18))
        fp = np.asarray(small, dtype=np.int16)
        keep = True
        if last_fp is not None:
            diff = float(np.abs(fp - last_fp).mean())
            keep = diff >= args.diff_threshold
            print(f"[画面] 差异 {diff:.2f} → {'保留' if keep else '重复跳过'}", flush=True)
        last_fp = fp
        if not keep:
            continue

        idx += 1
        name = f"key-{idx:02d}-{datetime.now():%H%M%S}.png"
        path = os.path.join(CAP, name)
        try:
            img.save(path, format="PNG")
        except Exception as err:  # noqa: BLE001
            print("SHOT_SAVE_ERROR:", err, flush=True)
            continue
        with lock:
            note = state["segments"][-1]["text"] if state["segments"] else "画面变化"
            state["highlights"].append({
                "t": round(state["elapsed"], 1),
                "file": name,
                "url": f"/captures/{name}",
                "stamp": datetime.now().strftime("%H:%M:%S"),
                "note": note[:48],
            })
        write_state()
        write_md()
        print(f"[画面] 关键帧 {name}", flush=True)


if args.input_wav:
    def file_feeder():
        import wave as _w

        _init_com()
        try:
            with _w.open(args.input_wav) as f:
                sr_in = f.getframerate()
                ch_in = f.getnchannels()
                while recording:
                    raw = f.readframes(int(sr_in * args.chunk))
                    if not raw:
                        break
                    arr = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
                    if ch_in > 1:
                        arr = arr.reshape(-1, ch_in).mean(axis=1)
                    # 统一到管线内部采样率，否则后面会被当成 48k 再降到 16k，音质被毁
                    if sr_in != SR:
                        n_out = int(len(arr) * SR / sr_in)
                        arr = np.interp(
                            np.linspace(0, len(arr) - 1, n_out), np.arange(len(arr)), arr
                        ).astype("float32")
                    chunks.put(arr.reshape(-1, 1))
                    time.sleep(0.02)
        except Exception as err:  # noqa: BLE001
            print("FILE_FEED_ERROR:", err, flush=True)
        chunks.put(None)

    print(f"[输入] 使用音频文件：{args.input_wav}", flush=True)
    threading.Thread(target=file_feeder, daemon=True).start()
else:
    threading.Thread(target=recorder, daemon=True).start()
threading.Thread(target=shooter, daemon=True).start()

wav = wave.open(WAV, "wb")
wav.setnchannels(1)
wav.setframerate(TSR)
wav.setsampwidth(2)

start = time.time()
elapsed = 0.0

try:
    while True:
        if args.seconds and time.time() - start > args.seconds:
            break
        try:
            data = chunks.get(timeout=args.chunk + 10)
        except queue.Empty:
            print("[警告] 音频块超时", flush=True)
            continue
        if data is None:
            break

        mono = np.clip(np.asarray(data, dtype="float32").reshape(-1), -1.0, 1.0)
        if SR != TSR:
            n = int(len(mono) * TSR / SR)
            mono = np.interp(np.linspace(0, len(mono) - 1, n), np.arange(len(mono)), mono)
        wav.writeframes((mono * 32767).astype("<i2").tobytes())

        dur = len(mono) / TSR
        rms = float(np.sqrt((mono ** 2).mean()))
        tmp_chunk = os.path.join(CAP, "_chunk.wav")
        with wave.open(tmp_chunk, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(TSR)
            wf.writeframes((mono * 32767).astype("<i2").tobytes())

        # 时间进度无条件推进，保证关键帧时间戳与转写对齐
        with lock:
            state["elapsed"] = round(elapsed + dur, 1)

        if rms >= 0.0008:
            t1 = time.time()
            if sherpa_recognizer is not None:
                # sherpa-onnx 直接吃 float32 数组，不用落临时文件
                stream = sherpa_recognizer.create_stream()
                stream.accept_waveform(TSR, mono.astype("float32"))
                sherpa_recognizer.decode_stream(stream)
                text = stream.result.text.strip()
                try:
                    os.remove(tmp_chunk)
                except OSError:
                    pass
            else:
                segments, _ = model.transcribe(
                    tmp_chunk,
                    language="zh",
                    vad_filter=True,
                    beam_size=1,
                    initial_prompt=PROMPT,
                    # 关掉上文条件：分块转写时它会让模型复读提示词，产生整段幻觉
                    condition_on_previous_text=False,
                    compression_ratio_threshold=2.4,
                    no_speech_threshold=0.6,
                )
                try:
                    os.remove(tmp_chunk)
                except OSError:
                    pass
                text = " ".join(s.text.strip() for s in segments).strip()
            cost = time.time() - t1
            if meaningful(text):
                stamp = f"{int(elapsed // 60):02d}:{elapsed % 60:04.1f}"
                print(f"[{stamp}] {text}  ({cost:.1f}s/{dur:.0f}s)", flush=True)
                spk = 0
                if speaker_id is not None:
                    try:
                        spk = speaker_id.identify(mono.astype("float32"))
                        with lock:
                            state["speakerCount"] = speaker_id.speaker_count
                    except Exception:  # noqa: BLE001
                        spk = 0
                with lock:
                    state["segments"].append({"t": round(elapsed, 1), "text": text, "spk": spk})
                write_md()
        else:
            try:
                os.remove(tmp_chunk)
            except OSError:
                pass

        write_state()
        elapsed += dur
except KeyboardInterrupt:
    print("\n[结束] 收到 Ctrl+C", flush=True)

recording = False
state["status"] = "stopped"
write_state()
write_md()
wav.close()

with open(REPORT, "w", encoding="utf-8") as f:
    f.write(f"# 会议记录报告 · {state['startedAt']}\n\n")
    f.write(f"- 采集时长：{state['elapsed']:.0f} 秒\n- 模型：{state['model']}（本地 CPU）\n")
    f.write(f"- 音频：{os.path.basename(WAV)}\n- 关键帧：{len(state['highlights'])} 张\n\n")
    f.write("## 转写\n\n")
    for s in state["segments"]:
        f.write(f"- **{int(s['t'] // 60):02d}:{s['t'] % 60:04.1f}** {s['text']}\n")
    f.write("\n## 关键截图\n\n")
    for h in state["highlights"]:
        f.write(f"- `{h['stamp']}` {h['file']} — {h['note']}\n")

print(f"完成：{state['elapsed']:.0f}s / {len(state['segments'])} 条转写 / {len(state['highlights'])} 张关键帧")
print("报告：", REPORT)
