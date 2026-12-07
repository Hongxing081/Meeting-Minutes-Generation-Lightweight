# 会议记录器 · Meeting Recorder

> 轻量、离线、纯本地的会议转写 + 关键截图 + 纪要生成工具。
> 录的是**系统正在播放的声音**（WASAPI loopback），戴耳机也能录到会议里其他人的语音；不上传任何音频。

A lightweight, fully offline meeting transcription & screenshot-notes tool for Windows.
It captures **system audio via WASAPI loopback**, transcribes locally with
[SenseVoice](https://github.com/FunAudioLLM/SenseVoice) on [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx),
auto-captures key slides as screenshots, and generates a self-contained HTML report.

---

## 它解决什么问题

开会时你既要听、又要记、还要截图保留 PPT。这套工具做四件事：

1. **会中实时转写** —— 4 秒延迟出字，带时间戳与句读
2. **区分谁在说话** —— CAM++ 说话人嵌入 + 在线聚类，逐块判定发言人（发言人1/2/3…）
3. **关键信息自动截图** —— 画面明显变化时抓帧，和转写时间点对齐
4. **会后一键报告** —— 阶段摘要 + 术语校正表 + 待确认疑点 + 关键截图 + 全文（带发言人），单文件 HTML，可直接打印成 PDF

全程本地：不联网、不需要 API Key、不上传音频。

### 说话人分离能做到什么程度

- **在线（会中）**：每块音频用 [CAM++](https://github.com/modelscope/3D-Speaker) 提取说话人嵌入，与已知质心做余弦相似度，
  超阈值归为同一人、否则新建发言人；带迟滞与质心合并两道纠偏。
  实测官方 4 人中文测试音频：**4 秒窗口 + 聚类阈值 0.60 + 合并阈值 0.45 → 检出 4 人**，与离线 diarization 约 80% 一致。
- **离线精修**：`OfflineSpeakerDiarization`（pyannote 分割 + CAM++ 嵌入 + 全局聚类）在同一音频上准确检出 4 人，RTF 0.122。
  它需要整段音频，30 分钟会议约需 4 分钟，所以**没放进实时链路**。
- **局限**：说话人只有编号（发言人1/2/3），不会自动对应真实姓名；短于 4 秒的插话可能被并入相邻发言人。

![说话人分离效果](docs/screenshots/10-native-speakers.png)

## 界面

| 会中侧栏（实时转写） | AI 纪要 |
| --- | --- |
| ![转写](docs/screenshots/02-live-transcript.png) | ![纪要](docs/screenshots/03-minutes-ready.png) |

| 会后纪要详情 | 生成中 / 失败重试 |
| --- | --- |
| ![报告](docs/screenshots/06-poster.png) | ![状态](docs/screenshots/05-minutes-error.png) |

## 架构

```
腾讯会议 / 任何播放声音的程序
        │  系统声音（WASAPI loopback，不需要麦克风）
        ▼
┌──────────────────────────┐
│ tools/live_pipeline.py   │  录音 → 4s 分块 → 本地转写 → 关键帧截图
│  sherpa-onnx SenseVoice  │  （19× 实时，CPU int8）
└───────────┬──────────────┘
            │  captures/live-state.json（滚动追加）
            ▼
┌──────────────────────────┐
│ server.py                │  静态托管 + /api/{start,stop,report,live,sessions}
└───────────┬──────────────┘
            │  轮询 2s
            ▼
┌──────────────────────────┐        ┌────────────────────────┐
│ app.py（pywebview 窗口） │        │ tools/report.py        │
│  侧栏 UI：转写 / 纪要     │◀──────▶│  词库纠错 + 摘要 + HTML │
└──────────────────────────┘        └────────────────────────┘
```

细节见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 两个版本，按需选

| | 网页版（默认） | 原生版（PySide6） |
| --- | --- | --- |
| 入口 | `app.py` | `app_native.py` |
| 内存 | 约 **460 MB**（Python 130 + WebView2 333） | 约 **200 MB** |
| 依赖 | pywebview + WebView2 运行时 | 仅 Qt（PySide6） |
| 界面 | HTML/CSS（与设计稿一致） | Qt 原生控件 |
| 功能 | 完整 | 完整（报告仍在浏览器打开） |

![原生界面](docs/screenshots/09-native-ui.png)

```powershell
py app.py            # 网页版
py app_native.py     # 原生版（内存省一半）
```

原生版不启 HTTP 服务：它直接调用 `server.py` 里的控制函数
（`start_pipeline` / `stop_pipeline` / `regenerate_report` / `mark_highlight`），
网页版则把这些函数包成 `/api/*` 接口，两者共用同一套录音、转写、词库、报告逻辑。

排查布局问题时可加 `MEETINGREC_DEBUG=1`，程序会把关键控件几何写到
`captures/native-debug.log`，并用 Qt 自渲染一张 `captures/native-grab.png`。

## 快速开始（源码运行）

环境：**Windows 10/11** + Python **3.9+**

```powershell
# 1) 安装依赖
py -m pip install -r requirements.txt

# 2) 下载离线模型（228 MB，只需一次）
#    https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models
#    取 sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2
#    解压出 model.int8.onnx 与 tokens.txt，放到：
#    .models/sensevoice/model.int8.onnx
#    .models/sensevoice/tokens.txt

# 3) 启动
py app.py
```

窗口会出现在屏幕左上角并置顶，底部三个动作：**开始录制 / 停止录制 / 生成完整报告**。

也可以只用网页版（不用桌面壳）：

```powershell
py server.py            # 然后打开 http://127.0.0.1:4400/plugin.html?live=1
```

## 打包成免安装 exe

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File build_exe.ps1
# 产物：dist\会议记录器\会议记录器.exe（约 340 MB，含模型）
```

分发方式：整个 `dist\会议记录器` 文件夹拷给别人，双击 exe 即可。数据（录音/截图/报告）写在同一目录的 `captures\` 下。

> 目标机需要 Windows 自带的 **WebView2 运行时**（Win10/11 通常已预装）。

## 术语纠错：两级机制

ASR 的错字绝大多数是**同音错字**，所以这里做了两层：

| 层 | 文件 | 干的事 | 例子 |
| --- | --- | --- | --- |
| 拼音词库 | `tools/lexicon.json` | 把术语转拼音，滑窗匹配识别结果，同音就替换 | 侧头→测头、偶和器→耦合器、机光器→激光器 |
| 规则表 | `tools/glossary.json` | 处理不同音但确定错的写法；`suggest` 只提示不改 | 多不长→多波长、绝对参加范围→绝对测量范围 |

拼音匹配的价值在于**不用穷举错法**：只要发音对上就能纠回来。实现见 `tools/lexicon_fix.py`（纯 Python + pypinyin，不需要 `pynini`）。

报告里会把这两层分开列，低置信度的疑点单独放在「待确认疑点」表里，**只标记不改**，避免把对的改成错的。

## 隐私与合规

- 录的是**系统输出声音**，包含会议里所有参会人的语音；截图可能包含参会人姓名与共享内容。
- 所有数据只存在本机 `captures\`，不联网、不上传。
- **留档、转发前请先征得参会人同意** —— 详见 [PRIVACY.md](PRIVACY.md)。

## 已知限制

- 仅支持 Windows（依赖 WASAPI loopback）。
- **没有说话人分离**：所有发言统一标记为「会议语音」，分不清是谁在说。
- 专业术语仍可能识别错，报告提供「待确认疑点」表供人工复核。
- 块与块之间有采样断点，时间戳可能与实际有秒级偏差。
- 桌面壳用 WebView2，内存约 460 MB；换原生 UI 可降到 ~100 MB（见 Roadmap）。

## Roadmap

- [ ] 说话人分离（sherpa-onnx speaker-diarization 或 pyannote）
- [ ] 原生 UI（PySide6）替换 WebView2，降低内存占用
- [ ] 词库维护界面（非技术同事也能加词）
- [ ] Word / PDF 导出模板
- [ ] 结论与待办的结构化抽取

## 参考与致谢

本项目的核心能力都建立在这些开源项目之上：

- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) —— ONNX 推理运行时，含热词、标点、VAD、说话人分离
- [SenseVoice](https://github.com/FunAudioLLM/SenseVoice) —— 多语言语音识别模型
- [FunASR](https://github.com/modelscope/FunASR) —— 中文 ASR 工具链（本项目用其模型生态）
- [pywebview](https://github.com/r0x0r/pywebview) —— 桌面壳
- [SoundCard](https://github.com/bastibe/SoundCard) —— WASAPI loopback 录音
- [pypinyin](https://github.com/mozillazg/python-pinyin) —— 拼音转换
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) / [whisper.cpp](https://github.com/ggerganov/whisper.cpp) —— 备用引擎与思路参考

## License

[MIT](LICENSE)
