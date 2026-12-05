# 架构说明

## 目录职责

| 文件 | 职责 |
| --- | --- |
| `app.py` | 桌面入口：pywebview 窗口 + 内置 HTTP 服务 + 打包模式下的工具分发 |
| `paths.py` | 源码/打包双模式的路径与子进程调用（`APP_DIR` 资源、`DATA_DIR` 可写数据） |
| `server.py` | HTTP 服务与全部接口：`/api/start` `/api/stop` `/api/report` `/api/live` `/api/sessions` |
| `tools/live_pipeline.py` | 采集管线：loopback 录音 → 分块转写 → 关键帧截图 → 写 `live-state.json` |
| `tools/capture_native.py` | 进程内窗口截图（ctypes + PrintWindow），约 60 ms/帧 |
| `tools/report.py` | 报告生成：词库纠错 → 幻觉过滤 → 抽取式摘要 → 自包含 HTML |
| `tools/finalize.py` | 强制结束后的收尾（标记 stopped、生成基础报告） |
| `tools/lexicon_fix.py` | 拼音词库匹配替换（等价于 sherpa-onnx 的 homophone-replacer） |
| `plugin.html` + `scripts/*` | 侧栏界面：转写流、阶段摘要、重点片段 |
| `index.html` | 演示外壳 + 会后纪要详情页（三栏布局） |

## 数据流

```
WASAPI loopback
   │  16 kHz 单声道 float32
   ▼
[sherpa_onnx.OfflineRecognizer(SenseVoice int8)]  每 4 s 一块
   │  文本 + 时间戳
   ▼
captures/live-state.json   ← 截图线程同时写入 highlights
   │
   ├── server.py  GET /api/live（前端 2 s 轮询）
   │        └── 侧栏实时渲染
   │
   └── tools/report.py（停止录制时触发）
            ├── 幻觉过滤：剔除模型复读提示词 / 循环重复段
            ├── 拼音词库纠错（同音错字）
            ├── 规则表纠错（不同音的确定错误）
            ├── 抽取式摘要（5 分钟分桶，按领域词密度选句，不改写）
            └── captures/report.html（截图 base64 内嵌，可直接打印 PDF）
```

## 关键设计取舍

**1. 为什么录系统声音而不是麦克风**
戴耳机时麦克风录不到远端声音。WASAPI loopback 抓的是声卡播放流，与是否外放无关。

**2. 为什么选 sherpa-onnx + SenseVoice**
- 纯 ONNX 运行时，不依赖 torch/ctranslate2（后者在部分 AMD 机器上会 `0xC0000005` 崩溃）
- SenseVoice int8 模型 228 MB，CPU 约 19× 实时，自带句读
- 同一套运行时还提供热词（contextual biasing）、标点、VAD、说话人分离，后续扩展不用换栈

**3. 为什么术语纠错分两级**
ASR 错字里既有「同音不同字」（靠拼音匹配批量解决），也有「不同音的确定错」（靠规则表）。
一刀切全自动替换会把对的改成错的，所以低置信度的只进「待确认疑点」表交给人工。

**4. 为什么截图要进程内做**
早期用 `subprocess` 起 PowerShell 抓窗口：单帧 1~2 秒，还要把会议窗口临时置顶（会闪）。
改成 ctypes 直接 `PrintWindow(PW_RENDERFULLCONTENT)` 后：62 ms/帧，不置顶、不抢焦点，
且画面没变化时完全不落盘。

**5. 打包后为什么不用子进程跑工具**
打包成 exe 后 `sys.executable` 就是 exe 本身，再起子进程会遇到
「父子同 exe + `--noconsole`」的收尾问题（实测会挂住并带崩主窗口）。
所以 `report` / `finalize` 改成**进程内线程**执行；只有长跑的采集管线保留子进程
（用 `exe --run-tool live_pipeline` 分发）。

## 已知技术债

- 分块采集（`record(n)` 连续调用）在块边界会丢若干采样，导致时间戳缓慢漂移。
  更稳的做法是单流持续采集 + VAD 切句。
- `live_pipeline.py` 是脚本式结构（模块级 argparse + 主循环），
  若要在同一进程里反复启停，需要重构成 `run()` 函数 + 停止事件。
- 前端仍是原生 JS，未做组件化；状态集中在 `scripts/main.js` 的 `S` 对象里。
