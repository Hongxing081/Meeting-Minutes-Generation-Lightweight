# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [SemVer](https://semver.org/lang/zh-CN/)。

## [0.2.0] - 2026-12-07

### 新增

- **说话人分离**（在线）：CAM++ 说话人嵌入 + 在线聚类，逐块判定发言人
  - 两道纠偏：历史迟滞（避免逐块抖动）+ 质心合并（对抗过分裂）
  - 实测官方 4 人中文音频：聚类阈值 0.60 / 合并阈值 0.45 → 检出 4 人，与离线 diarization 约 80% 一致
  - 报告与界面均显示发言人（原生界面带颜色圆点，网页版自动注册为发言人）
- `tools/speaker_id.py`：在线说话人聚类模块（含阈值扫描说明）
- `--input-wav` 参数：可用音频文件代替麦克风跑通整条管线（离线测试/批量处理录音）

### 修复

- `--input-wav` 时音频未重采样到内部 48kHz，导致被二次降采样、识别全是乱码
- 报告 Markdown 段引用说话人名字时变量作用域错误（`SPK_NAMES` 定义晚于使用）

### 打包

- 新增 `build_exe_native.ps1`（原生版，420 MB 含模型）
- 网页版与原生版 exe 均已用 v0.2.0 重新构建

## [Unreleased]

### 新增

- **原生界面版 `app_native.py`（PySide6）**：内存从约 460 MB 降到约 200 MB
  - 不启 HTTP 服务，同进程直调 `server.py` 的控制函数
  - 转写列表、AI 纪要（阶段摘要 / 重点片段缩略图）、底栏起停与生成报告
  - 停止录制放在后台线程，收尾+出报告期间界面不卡
  - 打包脚本 `build_exe_native.ps1`（排除 webview，不再依赖 WebView2）
- `server.py` 抽出 `start_pipeline` / `stop_pipeline` / `regenerate_report` / `mark_highlight`，
  HTTP 接口改为薄封装，网页版行为不变
- 手动标记重点：抓当前会议窗口截图，写入 `manual-highlights.json`（与管线状态解耦，互不覆盖）
- 调试开关 `MEETINGREC_DEBUG=1`：转储控件几何 + Qt 自渲染窗口快照，便于排查布局

### 修复

- 原生界面长中文句会把布局撑宽（QLabel word-wrap 的 minimumSizeHint 问题）→ `WrapLabel` 覆写最小尺寸
- 滚动区最小高度会把底栏挤出窗口 → 设置垂直方向 `QSizePolicy.Ignored`

## [0.1.0] - 2026-12-04

首个可分发版本。Windows 桌面端可用，已验证「开始录制 → 停止 → 出报告」全链路。

### 新增

- 桌面端（pywebview + WebView2），460×560 置顶侧栏，底部三键：开始录制 / 停止录制 / 生成完整报告
- WASAPI loopback 录音：录系统播放的声音，戴耳机也能采到远端语音
- 本地离线转写：sherpa-onnx + SenseVoice int8（228 MB，CPU 约 19× 实时，自带句读）
- 关键帧自动截图：进程内 `PrintWindow` 抓窗口（约 62 ms/帧），帧差去重，画面无变化不落盘
- 报告生成：阶段摘要（抽取式）、术语校正表、待确认疑点、关键截图内嵌、全文转写
- 术语纠错两级机制：拼音词库（同音纠错）+ 规则表（确定错误），报告标注来源与置信度
- 幻觉过滤：剔除模型复读提示词与循环重复的假段落
- 每场会议自动归档到 `captures/archive/<时间戳>/`（含 wav、截图、报告），报告页有历史入口
- 打包脚本 `build_exe.ps1`：一次性产出可分发目录（含模型与使用说明）

### 修复 / 规避

- `ctranslate2` 4.9.x 在部分 AMD 机器上 `0xC0000005` 崩溃 → 改用 sherpa-onnx，并在文档标注后备引擎需锁 4.5.0
- 打包后 `sys.stdout` 为 `None` 导致工具脚本崩溃 → 重定向到日志文件
- 打包后录制线程缺少 COM 初始化导致 WASAPI `0x800401f0` → 线程内显式 `CoInitializeEx`
- 打包后 `report` / `finalize` 走子进程会挂住并带崩主窗口 → 改为进程内线程执行
- 界面切到 AI 纪要时，转写区的自动滚底会连带把面板滚走 → 限定只在转写标签可见时滚底
- 归档逻辑漏掉 `live-transcript.wav`，新一场会议会覆盖上一场录音 → 已一并归档

### 已知限制

- 仅 Windows（依赖 WASAPI loopback）
- 没有说话人分离，所有发言统一标记为「会议语音」
- 分块采集在块边界有采样丢失，时间戳可能秒级漂移
- 桌面壳内存约 460 MB（WebView2 占大头）

<!--
发布新版本时：
1. 在此文件顶部新增条目
2. 同步 README 的 Roadmap 勾选状态
3. git tag vX.Y.Z && git push --tags
-->
