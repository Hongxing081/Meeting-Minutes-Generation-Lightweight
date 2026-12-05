# 贡献指南

欢迎 Issue 与 PR。这个项目的目标是「轻量、离线、隐私友好」，提交功能时请优先考虑这三点。

## 开发环境

```powershell
py -m pip install -r requirements.txt
# 模型放到 .models/sensevoice/（见 README）
py app.py            # 桌面模式
py server.py         # 或只用网页模式：http://127.0.0.1:4400/plugin.html?live=1
```

调试时常用参数：
```powershell
py tools\live_pipeline.py --engine sherpa --chunk 4 --shot-every 12   # 只跑采集管线
py tools\report.py                                                    # 用现有数据重新出报告
py tools\capture_native.py wemeetapp                                  # 验证窗口截图
py tools\lexicon_fix.py                                               # 验证拼音词库效果
```

## 提交前请自查

1. **不要提交真实会议数据**：`captures/`、`.models/` 已在 `.gitignore` 中，请确认没有强制加入。
2. 贴日志/截图前先脱敏（参会人姓名、内部文档标题）。
3. 涉及界面改动的 PR 请附截图。
4. 词库改动（`tools/lexicon.json`、`tools/glossary.json`）请说明依据：
   哪个词是错的、正确写法是什么、凭什么判断。

## 代码风格

- Python：4 空格缩进，函数保持单一职责；面向用户的输出用中文，代码注释可中英混排。
- 前端：原生 JS（无构建步骤），样式集中在 `styles/app.css`，设计令牌在 `styles/tokens.css`。
- 新增可调参数请用 `argparse` 暴露，并在 README 或 `--help` 里说明。

## 特别欢迎的方向

- 说话人分离（区分谁在说话）
- VAD 切句替代固定分块（解决时间戳漂移）
- 词库维护界面
- 非中文会议的支持（语言切换）
- macOS / Linux 的音频采集方案（目前仅 Windows）

## 提交信息

建议格式：`类型: 简述`，例如
- `feat: 增加 VAD 切句，降低转写延迟`
- `fix: 修复打包后 WASAPI 未初始化崩溃`
- `docs: 补充术语库维护说明`
