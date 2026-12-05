"""会议记录器 · 桌面版

架构：pywebview 原生窗口（WebView2）承载现有网页界面 + Python 核心
      → 页面与接口完全复用 server.py，不需要浏览器、不需要手动起服务

跑法：
  C:\\Windows\\py.exe app.py            # 正常启动
  C:\\Windows\\py.exe app.py --dev      # 打开开发者工具

说明：
  - 窗口默认置顶（会议时当侧栏用），右上角可拖动
  - 关闭窗口 = 退出程序；若还在录制，退出前会自动停止采集
"""

import argparse
import os
import socket
import sys
import threading
import time
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import paths  # noqa: E402

paths.ensure_import_paths()
LOG_PATH = os.path.join(paths.CAP, "app.log")
os.makedirs(paths.CAP, exist_ok=True)


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    try:
        if sys.stdout is not None:
            print(line, flush=True)
    except Exception:
        pass
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def work_area():
    """取桌面工作区（排除任务栏），用于把窗口限制在屏幕内"""
    try:
        import ctypes
        from ctypes import wintypes

        rect = wintypes.RECT()
        # SPI_GETWORKAREA
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return rect.right - rect.left, rect.bottom - rect.top
    except Exception:
        pass
    return 1474, 864


def start_backend(port):
    """在后台线程里跑 server.py 的 HTTP 服务（复用全部 /api 接口）"""
    from http.server import ThreadingHTTPServer

    from server import Handler

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True, name="api")
    t.start()
    return httpd


def wait_ready(port, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.15)
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dev", action="store_true", help="打开开发者工具")
    parser.add_argument("--no-top", action="store_true", help="窗口不置顶")
    parser.add_argument("--port", type=int, default=0, help="固定后端端口（默认自动）")
    args = parser.parse_args()

    # 让所有子进程（采集/报告）都写同一个数据目录
    os.environ.setdefault("MEETINGREC_DIR", paths.DATA_DIR)

    # 轻量化：限制 WebView2 的渲染进程/GPU 开销（默认会起十几个子进程）
    os.environ.setdefault(
        "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
        "--disable-gpu "
        "--disable-extensions "
        "--process-per-site "
        "--disable-background-timer-throttling "
        "--disable-renderer-backgrounding",
    )

    try:
        import webview
    except ImportError:
        log("缺少 pywebview：请执行  py -m pip install pywebview")
        return 1

    port = args.port or free_port()
    httpd = start_backend(port)
    if not wait_ready(port):
        log("后端启动失败")
        return 1
    url = f"http://127.0.0.1:{port}/plugin.html?live=1"
    log(f"桌面版启动：{url}")

    # 位置交给 Windows 自己摆（DPI 缩放下手工算坐标容易偏到屏幕外），
    # 尺寸给一个稳妥的默认值，用户自己拖动/缩放即可。
    try:
        scr = webview.screens[0]
        sh = scr.height
    except Exception:
        _, sh = work_area()

    win_w = 460
    win_h = 560

    window = webview.create_window(
        "会议记录器",
        url,
        width=win_w,
        height=win_h,
        min_size=(380, 520),
        on_top=not args.no_top,
        background_color="#F3F5F9",
    )

    def place_after_start(win):
        """Windows 缩放会让窗口尺寸/位置换算失真，启动后强制贴左上角，保证不被屏幕边缘裁掉。"""
        time.sleep(0.8)
        try:
            win.move(0, 0)
            win.resize(460, 560)
            log("窗口已贴左上角 460x560（可自行拖动/缩放）")
        except Exception as err:  # noqa: BLE001
            log(f"窗口定位失败（忽略）：{err}")

    try:
        webview.start(place_after_start, window, debug=args.dev, gui="edgechromium")
    finally:
        log("窗口关闭，正在退出…")
        try:
            import server as backend

            if backend.running() and backend.proc is not None:
                log("检测到仍在录制，自动停止采集")
                backend.proc.terminate()
        except Exception:
            pass
        try:
            httpd.shutdown()
        except Exception:
            pass
        log("已退出")
    return 0


if __name__ == "__main__":
    # 打包模式下，子进程用 `exe --run-tool <name>` 复用同一个可执行文件
    if paths.is_tool_invocation(sys.argv):
        os.environ.setdefault("MEETINGREC_DIR", paths.DATA_DIR)
        code = 1
        try:
            code = paths.run_tool_entry(sys.argv)
        except SystemExit as exc:
            code = int(exc.code or 0)
        except Exception:
            try:
                sys.stderr.write(traceback.format_exc())
            except Exception:
                pass
            code = 1
        paths.hard_exit(code)
    try:
        sys.exit(main())
    except Exception:
        log("启动异常：\n" + traceback.format_exc())
        sys.exit(1)
