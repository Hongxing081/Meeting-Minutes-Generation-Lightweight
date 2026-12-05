"""进程内窗口截图（Win32 / ctypes，无外部进程、无 PowerShell）

为什么要自己写：
  原来每抓一帧都要 subprocess 起一次 powershell，单次 1~2 秒，
  还要把目标窗口临时置顶（会闪）。这里改成：
    1) 用 PrintWindow(PW_RENDERFULLCONTENT) 直接向窗口要画面，不需要置顶
    2) 失败再回退到 GetWindowRect + 屏幕位图拷贝
  单帧 ~10-30ms，且不打扰用户操作。

对外接口：
  shot_process(name) -> PIL.Image | None      # name 为 exe 名，如 "wemeetapp"
  save_shot(path, name) -> bool
  bench(n)                                    # 打点耗时
"""

import ctypes
import os
import sys
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

PW_RENDERFULLCONTENT = 0x00000002
TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def pids_of(exe_name):
    """按 exe 名取进程 id 列表（wemeetapp.exe → [48692, ...]）"""
    target = exe_name.lower()
    if not target.endswith(".exe"):
        target += ".exe"
    out = []
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == -1:
        return out
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    try:
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == target:
                out.append(int(entry.th32ProcessID))
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return out


def windows_of(pids):
    """枚举这些进程的可见顶层窗口，返回 [(hwnd, w, h, area)] 按面积降序"""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w > 0 and h > 0:
                    found.append((hwnd, w, h, w * h))
        return True

    user32.EnumWindows(cb, 0)
    found.sort(key=lambda x: -x[3])
    return found


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def _from_hbitmap(hbitmap, w, h):
    from PIL import Image

    hdc = user32.GetDC(0)
    try:
        bi = BITMAPINFO()
        bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.bmiHeader.biWidth = w
        bi.bmiHeader.biHeight = -h  # 负数 = 自上而下
        bi.bmiHeader.biPlanes = 1
        bi.bmiHeader.biBitCount = 32
        bi.bmiHeader.biCompression = 0
        buf_len = w * h * 4
        buf = ctypes.create_string_buffer(buf_len)
        got = gdi32.GetDIBits(hdc, hbitmap, 0, h, buf, ctypes.byref(bi), 0)
        if not got:
            return None
        img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1)
        return img.convert("RGB")
    finally:
        user32.ReleaseDC(0, hdc)


def _print_window(hwnd, w, h):
    hdc_win = user32.GetWindowDC(hwnd)
    if not hdc_win:
        return None
    hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
    hbitmap = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    try:
        gdi32.SelectObject(hdc_mem, hbitmap)
        ok = user32.PrintWindow(hwnd, hdc_mem, PW_RENDERFULLCONTENT)
        if not ok:
            user32.PrintWindow(hwnd, hdc_mem, 0)
        return _from_hbitmap(hbitmap, w, h)
    finally:
        gdi32.DeleteObject(hbitmap)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(hwnd, hdc_win)


def _screen_grab(hwnd, w, h):
    """回退方案：按窗口矩形从屏幕拷贝（要求窗口可见）"""
    from PIL import ImageGrab

    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    return ImageGrab.grab(
        bbox=(rect.left, rect.top, rect.left + w, rect.top + h), all_screens=True
    )


def _is_blank(img):
    """PrintWindow 在部分 GPU 合成窗口上会返回全黑，用极差判断"""
    try:
        from PIL import ImageStat

        stat = ImageStat.Stat(img.convert("L"))
        return stat.stddev[0] < 1.0
    except Exception:
        return False


def shot_process(exe_name="wemeetapp", min_width=600):
    """抓目标进程最大的可见窗口，返回 PIL.Image 或 None"""
    pids = set(pids_of(exe_name))
    if not pids:
        return None
    wins = windows_of(pids)
    for hwnd, w, h, _area in wins:
        if w < min_width:
            continue
        img = _print_window(hwnd, w, h)
        if img is not None and not _is_blank(img):
            return img
        img = _screen_grab(hwnd, w, h)
        if img is not None and not _is_blank(img):
            return img
    return None


def save_shot(path, exe_name="wemeetapp", min_width=600):
    img = shot_process(exe_name, min_width)
    if img is None:
        return False
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    img.save(path, format="PNG")
    return True


def bench(rounds=5, exe_name="wemeetapp"):
    times = []
    for i in range(rounds):
        t = time.time()
        img = shot_process(exe_name)
        dt = (time.time() - t) * 1000
        if img is None:
            print("抓取失败（目标窗口不存在？）")
            return
        times.append(dt)
        print(f"  #{i + 1} {img.width}x{img.height}  {dt:.0f} ms")
    print(f"平均 {sum(times) / len(times):.0f} ms / 帧（{rounds} 次）")


if __name__ == "__main__":
    exe = sys.argv[1] if len(sys.argv) > 1 else "wemeetapp"
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = os.path.join(root, "captures", "native-capture-test.png")
    print(f"目标进程: {exe}.exe")
    bench(5, exe)
    if save_shot(out, exe):
        print("已保存:", out, os.path.getsize(out), "bytes")
    else:
        print("保存失败")
