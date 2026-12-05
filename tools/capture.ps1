# 抓取指定进程「最大的可见窗口」的画面（Windows）
# 腾讯会议是 Qt 多窗口（class=Q），MainWindowHandle 往往指向小浮窗，
# 所以这里枚举该进程所有可见顶层窗口，取面积最大的那个。
# 抓取前临时置顶，抓完恢复层级，避免被别的窗口遮挡。
# 用法： powershell -NoProfile -ExecutionPolicy Bypass -File tools/capture.ps1 -ProcessName wemeetapp -Count 3 -IntervalSec 8

param(
  [string]$ProcessName = "wemeetapp",
  [string]$OutDir = "F:\会议记录工具\captures",
  [int]$Count = 1,
  [int]$IntervalSec = 8,
  [int]$MinWidth = 600
)

Add-Type -AssemblyName System.Drawing

Add-Type @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class WinCap {
  public delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr p);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern int GetWindowThreadProcessId(IntPtr h, out int pid);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }

  public static List<IntPtr> VisibleWindowsOf(int[] pids) {
    var list = new List<IntPtr>();
    EnumWindows((h, p) => {
      if (!IsWindowVisible(h)) return true;
      int pid; GetWindowThreadProcessId(h, out pid);
      if (Array.IndexOf(pids, pid) >= 0) list.Add(h);
      return true;
    }, IntPtr.Zero);
    return list;
  }
}
"@

$HWND_TOPMOST = New-Object IntPtr(-1)
$HWND_NOTOPMOST = New-Object IntPtr(-2)
$FLAGS = 0x0013   # NOMOVE | NOSIZE | NOACTIVATE
$SW_RESTORE = 9

$pids = @((Get-Process -Name $ProcessName -ErrorAction SilentlyContinue).Id)
if ($pids.Count -eq 0) { Write-Error "进程未运行: $ProcessName"; exit 1 }

$candidates = [WinCap]::VisibleWindowsOf($pids)
if ($candidates.Count -eq 0) { Write-Error "$ProcessName 没有可见窗口"; exit 1 }

$best = [IntPtr]::Zero; $bestArea = 0; $bestRect = New-Object WinCap+RECT
foreach ($h in $candidates) {
  $r = New-Object WinCap+RECT
  if ([WinCap]::GetWindowRect($h, [ref]$r)) {
    $w = $r.Right - $r.Left; $ht = $r.Bottom - $r.Top
    $area = $w * $ht
    if ($area -gt $bestArea) { $bestArea = $area; $best = $h; $bestRect = $r }
  }
}
if ($best -eq [IntPtr]::Zero) { Write-Error "没找到可用窗口"; exit 1 }

$winW = $bestRect.Right - $bestRect.Left
$winH = $bestRect.Bottom - $bestRect.Top
if ($winW -lt $MinWidth) { Write-Error "最大窗口只有 ${winW}x${winH}，会议窗口可能已隐藏或最小化"; exit 2 }
Write-Host ("目标窗口 {0}x{1} @ {2},{3} (共 {4} 个可见窗口)" -f $winW, $winH, $bestRect.Left, $bestRect.Top, $candidates.Count)

if ([WinCap]::IsIconic($best)) { [void][WinCap]::ShowWindow($best, $SW_RESTORE); Start-Sleep -Milliseconds 600 }

if (-not (Test-Path $OutDir)) { New-Item -ItemType Directory -Force -Path $OutDir | Out-Null }

for ($i = 1; $i -le $Count; $i++) {
  $r = New-Object WinCap+RECT
  [void][WinCap]::GetWindowRect($best, [ref]$r)
  $w = $r.Right - $r.Left; $ht = $r.Bottom - $r.Top

  [void][WinCap]::SetWindowPos($best, $HWND_TOPMOST, 0, 0, 0, 0, $FLAGS)
  Start-Sleep -Milliseconds 500

  $bmp = New-Object System.Drawing.Bitmap($w, $ht)
  $g = [System.Drawing.Graphics]::FromImage($bmp)
  try {
    $g.CopyFromScreen($r.Left, $r.Top, 0, 0, $bmp.Size)
    $stamp = Get-Date -Format "HHmmss"
    $file = Join-Path $OutDir ("frame-{0}-{1}.png" -f $stamp, $i)
    $bmp.Save($file, [System.Drawing.Imaging.ImageFormat]::Png)
    Write-Host ("已保存 {0}  {1}x{2}" -f $file, $w, $ht)
  } catch {
    Write-Error "截屏失败: $($_.Exception.Message)"
  } finally {
    $g.Dispose(); $bmp.Dispose()
  }

  [void][WinCap]::SetWindowPos($best, $HWND_NOTOPMOST, 0, 0, 0, 0, $FLAGS)
  if ($i -lt $Count) { Start-Sleep -Seconds $IntervalSec }
}
