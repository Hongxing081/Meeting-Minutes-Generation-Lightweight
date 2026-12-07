# 打包「会议记录器」为免安装绿色版（PyInstaller onedir）
# 用法： powershell -NoProfile -ExecutionPolicy Bypass -File build_exe.ps1
# 产物： dist\会议记录器\会议记录器.exe   +   .models\ +  使用说明.txt
#
# 说明：
#   - onedir（目录模式）比 onefile 启动快很多、杀软误报少，适合内网分发
#   - 模型 228MB 不进 exe，构建后复制到 dist\会议记录器\.models\（便携，报告也在同级）
#   - 排除 torch / funasr / faster-whisper / ctranslate2：当前引擎用不到，能省 2GB

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

Write-Host "[1/4] 安装/检查 PyInstaller ..."
C:\Windows\py.exe -m pip install --quiet --disable-pip-version-check pyinstaller
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 安装失败" }

Write-Host "[2/4] 清理旧产物 ..."
Remove-Item -Recurse -Force "$root\build", "$root\dist\会议记录器" -ErrorAction SilentlyContinue

Write-Host "[3/4] 打包中（约 1-3 分钟）..."
$pyArgs = @(
  "-m", "PyInstaller",
  "--noconfirm", "--clean", "--noconsole",
  "--name", "会议记录器",
  "--add-data", "index.html;.",
  "--add-data", "plugin.html;.",
  "--add-data", "styles;styles",
  "--add-data", "scripts;scripts",
  "--add-data", "tools;tools",
  "--hidden-import", "webview",
  "--hidden-import", "clr_loader",
  # tools/*.py 是数据文件，PyInstaller 静态分析看不到它们的 import，必须显式声明
  "--hidden-import", "wave",
  "--hidden-import", "soundcard",
  "--hidden-import", "sherpa_onnx",
  "--hidden-import", "pypinyin",
  "--hidden-import", "numpy",
  "--hidden-import", "PIL.Image",
  "--hidden-import", "PIL.ImageGrab",
  "--hidden-import", "PIL.ImageStat",
  "--hidden-import", "paths",
  "--collect-submodules", "webview",
  "--collect-submodules", "sherpa_onnx",
  "--collect-submodules", "soundcard",
  "--exclude-module", "torch",
  "--exclude-module", "torchaudio",
  "--exclude-module", "funasr",
  "--exclude-module", "modelscope",
  "--exclude-module", "faster_whisper",
  "--exclude-module", "ctranslate2",
  "--exclude-module", "transformers",
  "--exclude-module", "sentencepiece",
  "--exclude-module", "tensorboard",
  "--exclude-module", "IPython",
  "--exclude-module", "matplotlib",
  "--exclude-module", "scipy",
  "--exclude-module", "pandas",
  "app.py"
)
C:\Windows\py.exe @pyArgs
if ($LASTEXITCODE -ne 0) { throw "打包失败" }

$dist = Join-Path $root "dist\会议记录器"
$exe = Join-Path $dist "会议记录器.exe"
if (-not (Test-Path $exe)) { throw "没有生成 exe" }

Write-Host "[4/4] 复制离线模型 + 使用说明 ..."
$modelsSrc = Join-Path $root ".models\sensevoice"
if (Test-Path $modelsSrc) {
  $modelsDst = Join-Path $dist ".models\sensevoice"
  New-Item -ItemType Directory -Force -Path $modelsDst | Out-Null
  Copy-Item "$modelsSrc\*" $modelsDst -Force
  Write-Host "  模型已复制： $modelsDst"
} else {
  Write-Warning "  未找到 .models\sensevoice，打包后需要手动放入模型，否则无法转写"
}

# 说话人分离模型（CAM++ 嵌入 + pyannote 分割）—— 与 sensevoice 是否存在无关
$spkSrc = Join-Path $root ".models\speaker"
if (Test-Path $spkSrc) {
  $spkDst = Join-Path $dist ".models\speaker"
  New-Item -ItemType Directory -Force -Path $spkDst | Out-Null
  Copy-Item "$spkSrc\*" $spkDst -Force
  Write-Host "  说话人模型已复制"
} else {
  Write-Warning "  未找到 .models\speaker，说话人分离将不可用"
}

$readme = @'
会议记录器 · 使用说明
======================

【怎么启动】
双击「会议记录器.exe」。窗口会出现在屏幕左上角，默认置顶，可拖动/缩放。

【怎么用】
1. 开会前，双击打开程序（不用先开会也能开）。
2. 点底部「开始录制」——程序录制的是"系统正在播放的声音"，
   所以腾讯会议里其他人的声音能被录到，戴耳机也一样。
3. 会中侧栏实时显示转写；屏幕上的 PPT/文档画面发生明显变化时会自动截图。
4. 会议结束，点「停止录制」——自动生成完整报告并弹出浏览器页面。
5. 报告里有：阶段摘要、技术术语校正表、待确认疑点、关键截图、全文转写。
6. 每场会议自动归档，报告页底部有【历史会议】列表，随时点回去。

【数据放在哪】
程序同目录下的 captures\ 里：
  captures\report.html      当前这场会议的报告（可用浏览器打开/打印/存 PDF）
  captures\archive\         历史会议，每场一个文件夹（含录音 wav、截图、报告）
  captures\app.log          运行日志（出问题时发给我）

【注意事项】
- 全程本地运行，不联网、不上传任何音频，录音只存在本机。
- 录制的是系统输出声音，会包含所有参会人的语音；
  留档、转发前请先征得参会人同意。
- 现在的版本还不能区分"谁在说"，所有发言统一记为「会议语音」。
- 专业术语可能识别错，报告里有【待确认疑点】表，建议人工过一遍。

【常见问题】
Q: 点开始录制后没有转写？
A: 确认会议里有人说话、声音不是静音；看 captures\app.log 有没有报错。

Q: 双击没反应？
A: 本程序需要 Windows 10/11 自带的 WebView2 运行时（绝大多数机器都有）。
   若缺失，安装微软 Edge WebView2 Runtime 后重试。

Q: 想改术语库？
A: 编辑 tools\lexicon.json（拼音词库）或 tools\glossary.json（规则表）后重启程序。
'@
Set-Content -Path (Join-Path $dist "使用说明.txt") -Value $readme -Encoding UTF8

$size = [math]::Round((Get-ChildItem $dist -Recurse | Measure-Object Length -Sum).Sum / 1MB, 1)
Write-Host ""
Write-Host "打包完成： $exe"
Write-Host "目录体积： $size MB（含模型）"
Write-Host "分发方式： 整个 dist\会议记录器 文件夹拷给别人，双击 exe 即可"