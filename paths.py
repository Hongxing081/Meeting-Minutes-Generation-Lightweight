"""统一路径与子进程调用（源码运行 / PyInstaller 打包都能用）

两个目录要分清：
  APP_DIR   程序自带资源（代码、页面、样式、tools/）—— 打包后在 _MEIPASS 里，只读
  DATA_DIR  可写数据（captures/、archive/、报告、录音）—— 放在 exe 同级，便携、好找

打包后 sys.executable 是 exe 本身，不能再 `python tools/xxx.py`，
所以统一用 tool_command(name)：源码模式跑脚本，打包模式跑 `exe --run-tool name`。
"""

import os
import sys

RUNTIME_FLAG = "--run-tool"


def app_dir():
    """程序资源目录"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def data_dir():
    """可写数据目录（captures 等）"""
    env = os.environ.get("MEETINGREC_DIR")
    if env:
        os.makedirs(env, exist_ok=True)
        return env
    if getattr(sys, "frozen", False):
        d = os.path.dirname(sys.executable)
    else:
        d = os.path.dirname(os.path.abspath(__file__))
    return d


def tools_dir():
    return os.path.join(app_dir(), "tools")


def ensure_import_paths():
    """让 tools/ 与程序根目录可被 import"""
    for p in (app_dir(), tools_dir()):
        if p not in sys.path:
            sys.path.insert(0, p)


APP_DIR = app_dir()
DATA_DIR = data_dir()
TOOLS_DIR = tools_dir()
CAP = os.path.join(DATA_DIR, "captures")
ARCHIVE = os.path.join(CAP, "archive")
MODELS = os.path.join(DATA_DIR, ".models")
os.makedirs(CAP, exist_ok=True)


def tool_command(name, extra=None):
    """构造运行 tools/<name>.py 的命令行"""
    extra = extra or []
    if getattr(sys, "frozen", False):
        return [sys.executable, RUNTIME_FLAG, name] + extra
    return [sys.executable, "-u", os.path.join(TOOLS_DIR, f"{name}.py")] + extra


def is_tool_invocation(argv):
    return len(argv) > 2 and argv[1] == RUNTIME_FLAG


def run_tool_entry(argv=None):
    """打包模式下由主程序分发：exe --run-tool <name> [args...]"""
    import runpy

    argv = list(argv or sys.argv)
    name = argv[2]
    script = os.path.join(TOOLS_DIR, f"{name}.py")
    if not os.path.exists(script):
        print(f"找不到工具脚本: {script}", flush=True)
        return 2
    # 关键：--noconsole 打包后 stdout/stderr 为 None，工具里的 print 会直接崩
    if sys.stdout is None or sys.stderr is None:
        os.makedirs(CAP, exist_ok=True)
        f = open(os.path.join(CAP, f"tool-{name}.log"), "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = f
        if sys.stderr is None:
            sys.stderr = f
    ensure_import_paths()
    sys.argv = [script] + argv[3:]
    runpy.run_path(script, run_name="__main__")
    return 0


def hard_exit(code=0):
    """打包后强制退出：避免残留线程/句柄导致进程挂住不退出"""
    try:
        import sys as _sys

        for stream in (_sys.stdout, _sys.stderr):
            try:
                if stream:
                    stream.flush()
            except Exception:
                pass
    finally:
        os._exit(code)
