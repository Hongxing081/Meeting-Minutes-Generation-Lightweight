# 打包「会议记录器 · 原生界面版」（PySide6）
# 用法： powershell -NoProfile -ExecutionPolicy Bypass -File build_exe_native.ps1
# 产物： dist\会议记录器-原生\会议记录器-原生.exe
#
# 与网页版打包的区别：
#   - 入口换成 app_native.py，排除 webview / pythonnet（不再需要 WebView2）
#   - 内存从约 460 MB 降到约 200 MB
#   - 报告仍在浏览器打开（HTML 自包含）

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

Write-Host "[1/4] 检查依赖 ..."
C:\Windows\py.exe -m pip install --quiet --disable-pip-version-check pyinstaller PySide6
if ($LASTEXITCODE -ne 0) { throw "依赖安装失败" }

Write-Host "[2/4] 清理旧产物 ..."
Remove-Item -Recurse -Force "$root\build-native", "$root\dist\会议记录器-原生" -ErrorAction SilentlyContinue

Write-Host "[3/4] 打包中（约 1-3 分钟）..."
$pyArgs = @(
  "-m", "PyInstaller",
  "--noconfirm", "--clean", "--noconsole",
  "--name", "会议记录器-原生",
  "--distpath", "dist",
  "--workpath", "build-native",
  "--add-data", "plugin.html;.",
  "--add-data", "index.html;.",
  "--add-data", "styles;styles",
  "--add-data", "scripts;scripts",
  "--add-data", "tools;tools",
  # tools/*.py 是数据文件，静态分析看不到其 import
  "--hidden-import", "wave",
  "--hidden-import", "soundcard",
  "--hidden-import", "sherpa_onnx",
  "--hidden-import", "pypinyin",
  "--hidden-import", "numpy",
  "--hidden-import", "PIL.Image",
  "--hidden-import", "PIL.ImageGrab",
  "--hidden-import", "PIL.ImageStat",
  "--hidden-import", "paths",
  "--collect-submodules", "soundcard",
  "--collect-submodules", "sherpa_onnx",
  # 原生版不需要 webview 与 .NET 绑定
  "--exclude-module", "webview",
  "--exclude-module", "clr_loader",
  "--exclude-module", "pythonnet",
  "--exclude-module", "torch",
  "--exclude-module", "torchaudio",
  "--exclude-module", "funasr",
  "--exclude-module", "modelscope",
  "--exclude-module", "faster_whisper",
  "--exclude-module", "ctranslate2",
  "--exclude-module", "transformers",
  "--exclude-module", "sentencepiece",
  "--exclude-module", "matplotlib",
  "--exclude-module", "scipy",
  "--exclude-module", "pandas",
  "--exclude-module", "tkinter",
  "app_native.py"
)
C:\Windows\py.exe @pyArgs
if ($LASTEXITCODE -ne 0) { throw "打包失败" }

$dist = Join-Path $root "dist\会议记录器-原生"
$exe = Join-Path $dist "会议记录器-原生.exe"
if (-not (Test-Path $exe)) { throw "没有生成 exe" }

Write-Host "[4/4] 复制离线模型 ..."
$modelsSrc = Join-Path $root ".models\sensevoice"
if (Test-Path $modelsSrc) {
  $modelsDst = Join-Path $dist ".models\sensevoice"
  New-Item -ItemType Directory -Force -Path $modelsDst | Out-Null
  Copy-Item "$modelsSrc\*" $modelsDst -Force
  Write-Host "  模型已复制"
} else {
  Write-Warning "  未找到 .models\sensevoice，打包后需手动放入模型"
}

# 说话人分离模型（CAM++ 嵌入 + pyannote 分割）
$spkSrc = Join-Path $root ".models\speaker"
if (Test-Path $spkSrc) {
  $spkDst = Join-Path $dist ".models\speaker"
  New-Item -ItemType Directory -Force -Path $spkDst | Out-Null
  Copy-Item "$spkSrc\*" $spkDst -Force
  Write-Host "  说话人模型已复制"
} else {
  Write-Warning "  未找到 .models\speaker，说话人分离将不可用"
}

$size = [math]::Round((Get-ChildItem $dist -Recurse | Measure-Object Length -Sum).Sum / 1MB, 1)
Write-Host ""
Write-Host "打包完成： $exe"
Write-Host "目录体积： $size MB（含模型）"
Write-Host "提示：报告仍在浏览器中打开；数据写在 exe 同目录 captures\ 下"
