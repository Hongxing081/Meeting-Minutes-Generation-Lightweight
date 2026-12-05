"""会议记录器 · 本地服务（零依赖，Python 标准库）

职责：
  - 托管原型页面（index.html / plugin.html / styles / scripts / captures）
  - GET  /api/status   采集状态 {running, elapsed, segments, highlights}
  - GET  /api/live     最新一次采集的完整数据（供插件界面轮询渲染）
  - POST /api/start    启动采集管线（自动归档上一场）
  - POST /api/stop     停止采集 + 收尾 + 生成完整报告
  - POST /api/report   仅重新生成报告

跑法：
  C:\\Windows\\py.exe server.py            # http://127.0.0.1:4400
  C:\\Windows\\py.exe server.py 8080
"""

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

def _bootstrap():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)


_bootstrap()
import paths  # noqa: E402

ROOT = paths.APP_DIR
CAP = paths.CAP
STATE = os.path.join(CAP, "live-state.json")
ARCHIVE = paths.ARCHIVE


def _port_from_argv(default=4400):
    """从命令行取端口；被 app.py 导入时 sys.argv 不含端口，必须安全回退。"""
    try:
        return int(sys.argv[1])
    except (IndexError, ValueError):
        return default


PORT = _port_from_argv()

PY = sys.executable
PIPELINE = os.path.join(ROOT, "tools", "live_pipeline.py")
FINALIZE = os.path.join(ROOT, "tools", "finalize.py")
REPORT = os.path.join(ROOT, "tools", "report.py")
proc = None  # 当前采集进程


MANUAL = os.path.join(CAP, "manual-highlights.json")


def read_state():
    st = None
    if os.path.exists(STATE):
        try:
            with open(STATE, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            st = None
    # 合并手工标记的重点（单独存一个文件，避免和采集管线互相覆盖）
    if os.path.exists(MANUAL):
        try:
            with open(MANUAL, encoding="utf-8") as f:
                manual = json.load(f)
            if st is None:
                st = {"status": "stopped", "elapsed": 0, "segments": [], "highlights": []}
            st["highlights"] = list(st.get("highlights", [])) + list(manual)
            st["highlights"].sort(key=lambda h: h.get("t", 0))
        except Exception:
            pass
    return st


def mark_highlight(text=""):
    """手动标记重点：抓一张会议窗口截图，追加到 manual-highlights.json"""
    img = None
    try:
        paths.ensure_import_paths()
        from capture_native import shot_process

        img = shot_process("wemeetapp")
    except Exception:
        img = None

    st = read_state() or {}
    name = ""
    if img is not None:
        name = f"key-manual-{datetime.now():%H%M%S}.png"
        try:
            os.makedirs(CAP, exist_ok=True)
            img.save(os.path.join(CAP, name), format="PNG")
        except Exception:
            name = ""

    items = []
    if os.path.exists(MANUAL):
        try:
            with open(MANUAL, encoding="utf-8") as f:
                items = json.load(f)
        except Exception:
            items = []
    items.append({
        "t": round(st.get("elapsed", 0) or 0, 1),
        "file": name,
        "url": f"/captures/{name}" if name else "",
        "stamp": datetime.now().strftime("%H:%M:%S"),
        "note": (text or "手动标记")[:48],
        "manual": True,
    })
    try:
        with open(MANUAL, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001
        return False, {"message": str(exc)}
    return True, {"file": name}


def running():
    return proc is not None and proc.poll() is None


def list_sessions():
    """历史会议列表：archive/<时间戳>/ 下每场一份，按时间倒序"""
    out = []
    if not os.path.isdir(ARCHIVE):
        return out
    for name in sorted(os.listdir(ARCHIVE), reverse=True):
        d = os.path.join(ARCHIVE, name)
        if not os.path.isdir(d):
            continue
        st = None
        p = os.path.join(d, "live-state.json")
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8") as f:
                    st = json.load(f)
            except Exception:
                st = None
        has_report = os.path.exists(os.path.join(d, "report.html"))
        out.append({
            "id": name,
            "startedAt": (st or {}).get("startedAt", name),
            "elapsed": (st or {}).get("elapsed", 0),
            "segments": len((st or {}).get("segments", [])),
            "highlights": len((st or {}).get("highlights", [])),
            "report": f"/captures/archive/{name}/report.html" if has_report else None,
        })
    return out


def archive_previous():
    """把上一场的状态、报告与截图打包进 archive/<时间戳>/，避免被新一场覆盖。"""
    if not os.path.exists(STATE) and not os.path.exists(os.path.join(CAP, "report.html")):
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(ARCHIVE, stamp)
    os.makedirs(dest, exist_ok=True)
    for name in ("live-state.json", "live-report.md", "live-transcript.md",
                 "report.md", "report.html", "live-transcript.wav"):
        src = os.path.join(CAP, name)
        if os.path.exists(src):
            shutil.move(src, os.path.join(dest, name))
    frames = os.path.join(CAP, "frames")
    os.makedirs(frames, exist_ok=True)
    for name in os.listdir(CAP):
        if name.startswith("key-") and name.endswith(".png"):
            shutil.move(os.path.join(CAP, name), os.path.join(dest, name))
    return stamp


def run_tool(name, timeout=300):
    """在**本进程内**运行 tools/<name>.py

    为什么不用子进程：打包成 exe 后 `sys.executable` 变成 exe 本身，
    再起子进程会遇到「父子同 exe + 无控制台」的收尾问题（实测会挂住/带崩主窗口）。
    这两个工具都是秒级任务，进程内跑更稳。
    返回 (ok, stdout, stderr)
    """
    import io
    import contextlib
    import runpy
    import threading

    script = os.path.join(paths.TOOLS_DIR, f"{name}.py")
    if not os.path.exists(script):
        return False, "", f"找不到 {script}"

    result = {"ok": False, "out": "", "err": "超时未完成"}

    def worker():
        buf_out, buf_err = io.StringIO(), io.StringIO()
        try:
            paths.ensure_import_paths()
            sys.argv = [script]
            with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
                runpy.run_path(script, run_name="__main__")
            result["ok"] = True
            result["err"] = ""
        except SystemExit as exc:
            code = exc.code
            result["ok"] = code in (0, None)
            if not result["ok"]:
                result["err"] = buf_err.getvalue() or f"exit {code}"
        except Exception:
            import traceback as tb

            result["ok"] = False
            result["err"] = buf_err.getvalue() + tb.format_exc()
        finally:
            result["out"] = buf_out.getvalue().strip()
            if buf_err.getvalue().strip() and not result["err"]:
                result["err"] = buf_err.getvalue().strip()

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    t.join(timeout)
    return result["ok"], result["out"], result["err"]


def start_pipeline():
    """启动采集管线（供 HTTP 接口与原生 UI 共用）。返回 (ok, info)"""
    global proc
    if running():
        return True, {"ok": True, "running": True, "message": "已在录制中"}
    stamp = archive_previous()
    for junk in ("live-report.md", "report.md", "report.html"):
        p = os.path.join(CAP, junk)
        if os.path.exists(p):
            os.remove(p)
    log_path = os.path.join(CAP, "pipeline.log")
    log = open(log_path, "a", encoding="utf-8")
    log.write(f"\n===== 开始采集 {datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
    log.flush()
    try:
        proc = subprocess.Popen(
            paths.tool_command("live_pipeline", ["--chunk", "4", "--shot-every", "12"]),
            cwd=paths.DATA_DIR, stdout=log, stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                 "MEETINGREC_DIR": paths.DATA_DIR},
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    except Exception as exc:  # noqa: BLE001
        return False, {"ok": False, "message": f"启动失败：{exc}"}
    return True, {"ok": True, "running": True, "pid": proc.pid, "archived": stamp}


def stop_pipeline():
    """停止采集 + 收尾 + 生成报告。返回 (ok, info)"""
    global proc
    if not running():
        return True, {"ok": True, "running": False, "message": "当前没有在录制"}
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:
            pass
    proc = None
    ok1, out1, err1 = run_tool("finalize")
    ok2, out2, err2 = run_tool("report")
    return ok2, {
        "ok": ok2,
        "running": False,
        "finalize": out1 or err1,
        "report": "/captures/report.html" if ok2 else None,
        "reportLog": out2 or err2,
        "reportPath": os.path.join(CAP, "report.html"),
    }


def regenerate_report():
    ok, out, err = run_tool("report")
    return ok, {
        "ok": ok,
        "report": "/captures/report.html" if ok else None,
        "reportPath": os.path.join(CAP, "report.html"),
        "log": out or err,
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=paths.APP_DIR, **kwargs)

    def translate_path(self, path):
        """captures/ 在可写数据目录，其余静态资源在程序资源目录"""
        from urllib.parse import unquote

        clean = unquote(path.split("?")[0]).lstrip("/")
        if clean.startswith("captures/"):
            rel = clean[len("captures/"):].replace("/", os.sep)
            return os.path.join(paths.CAP, rel)
        return super().translate_path(path)

    # ---------- GET ----------
    def do_GET(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/api/status":
            st = read_state() or {}
            self._json(200, {
                "running": running(),
                "elapsed": st.get("elapsed", 0),
                "segments": len(st.get("segments", [])),
                "highlights": len(st.get("highlights", [])),
                "status": st.get("status", "idle"),
                "report": "/captures/report.html" if os.path.exists(os.path.join(CAP, "report.html")) else None,
            })
            return
        if path == "/api/live":
            self._live()
            return
        if path == "/api/health":
            self._json(200, {"ok": True})
            return
        if path == "/api/sessions":
            self._json(200, {"sessions": list_sessions()})
            return
        super().do_GET()

    def _live(self):
        st = read_state()
        if st is None:
            self._json(503, {"status": "idle"})
            return
        self._json(200, st)

    # ---------- POST ----------
    def do_POST(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/api/start":
            self._start()
        elif path == "/api/stop":
            self._stop()
        elif path == "/api/report":
            self._report()
        else:
            self._json(404, {"ok": False, "message": "unknown endpoint"})

    def _start(self):
        _, info = start_pipeline()
        self._json(200 if info.get('ok') else 500, info)

    def _stop(self):
        _, info = stop_pipeline()
        self._json(200, info)

    def _report(self):
        ok, info = regenerate_report()
        self._json(200 if ok else 500, info)

    # ---------- 工具 ----------
    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        if self.path.split("?")[0].startswith("/captures/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):  # noqa: A003
        line = args[0] if args else ""
        if "/api/live" in str(line) or "/api/status" in str(line):
            return
        super().log_message(fmt, *args)


if __name__ == "__main__":
    os.makedirs(CAP, exist_ok=True)
    print(f"服务已启动： http://127.0.0.1:{PORT}")
    print(f"插件页面：   http://127.0.0.1:{PORT}/plugin.html?live=1")
    print(f"演示外壳：   http://127.0.0.1:{PORT}/index.html?live=1")
    print("起停接口：   POST /api/start  /api/stop  /api/report")
    try:
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    finally:
        if running():
            proc.terminate()
