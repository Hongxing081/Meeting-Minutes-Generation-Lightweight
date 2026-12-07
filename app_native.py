"""会议记录器 · 原生界面版（PySide6）

为什么有这个文件：
  pywebview 版要带一个 WebView2，光渲染层就 330 MB 内存。
  这个版本用 Qt 原生控件重画侧栏，同样的功能，内存降到 ~100 MB 级。

跑法：
  C:\\Windows\\py.exe app_native.py

特点：
  - 不启 HTTP 服务，直接调用 server.py 的控制函数（同进程）
  - 录音/转写/词库/报告全部复用原逻辑，只换了界面层
  - 报告仍在浏览器里打开（HTML 是自包含的，打印成 PDF 方便）
"""

import os
import sys
import threading
import time
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import paths  # noqa: E402

paths.ensure_import_paths()

try:
    from PySide6.QtCore import Qt, QThread, QTimer, Signal
    from PySide6.QtGui import QFont, QPixmap
    from PySide6.QtWidgets import (
        QApplication,
        QButtonGroup,
        QFrame,
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QStackedWidget,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    print("缺少 PySide6：请执行  py -m pip install PySide6")
    sys.exit(1)

import server  # noqa: E402

ACCENT = "#014DB2"
INK = "#0E1626"
INK2 = "#33415C"
MUTED = "#6B7891"
LINE = "#E5E9F1"
BG = "#F3F5F9"
OK = "#1E9E6A"
WARN = "#D98324"
DANGER = "#D64545"

QSS = f"""
* {{ font-family: "Microsoft YaHei", "Noto Sans SC", sans-serif; }}
QMainWindow, QWidget#root {{ background: {BG}; }}
QLabel#title {{ color: {INK}; font-size: 15px; font-weight: 600; }}
QLabel#sub   {{ color: {MUTED}; font-size: 11px; }}
QLabel#pill  {{ border-radius: 10px; padding: 3px 10px; font-size: 11px; font-weight: 600; }}
QLabel#chip  {{ background: #EEF3FB; color: {ACCENT}; border-radius: 9px;
               padding: 3px 9px; font-size: 10px; font-weight: 600; }}
QLabel#sec   {{ color: {MUTED}; font-size: 11px; font-weight: 700; }}
QLabel#time  {{ color: #8D98AC; font-family: Consolas, monospace; font-size: 10px; }}
QLabel#speaker {{ color: {INK2}; font-size: 12px; font-weight: 600; }}
QLabel#text  {{ color: {INK}; font-size: 13px; }}
QLabel#muted {{ color: {MUTED}; font-size: 11px; }}
QFrame#card  {{ background: #FFFFFF; border: 1px solid {LINE}; border-radius: 12px; }}
QFrame#row   {{ border-bottom: 1px solid {LINE}; }}
QPushButton  {{ border: 1px solid {LINE}; background: #FFFFFF; color: {INK2};
                border-radius: 15px; padding: 6px 14px; font-size: 12px; }}
QPushButton:hover {{ background: #FAFBFD; border-color: #D6DDEA; }}
QPushButton#primary {{ background: {ACCENT}; color: #FFFFFF; border: none;
                       font-weight: 600; padding: 7px 16px; }}
QPushButton#primary:hover {{ background: #013F92; }}
QPushButton#ghost {{ background: transparent; border: none; color: {MUTED}; padding: 6px 8px; }}
QPushButton#ghost:hover {{ background: #EEF1F7; color: {INK2}; }}
QPushButton#tab {{ border: none; background: transparent; color: {MUTED};
                   font-size: 12px; font-weight: 600; border-radius: 0; padding: 8px 2px; }}
QPushButton#tab:checked {{ color: {ACCENT}; border-bottom: 2px solid {ACCENT}; }}
QPushButton#mark {{ border: none; background: #F5F7FB; color: {MUTED};
                    font-size: 10px; border-radius: 8px; padding: 2px 7px; }}
QPushButton#mark:hover {{ background: #E8F0FB; color: {ACCENT}; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #D6DDEA; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
"""


class WrapLabel(QLabel):
    """可换行标签。

    Qt 默认把整行文字宽度当作 minimumSizeHint，长中文句子会把布局撑宽，
    导致右侧内容（截图按钮、状态胶囊）被裁掉。这里放开最小宽度。
    """

    def minimumSizeHint(self):  # noqa: N802
        from PySide6.QtCore import QSize

        return QSize(40, super().minimumSizeHint().height())


def fmt_time(sec):
    sec = max(0, int(sec or 0))
    return f"{sec // 60:02d}:{sec % 60:02d}"


class Worker(QThread):
    """后台执行耗时操作（停止录制要收尾+生成报告，2~5 秒）"""

    done = Signal(bool, object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            ok, info = self.fn()
        except Exception as exc:  # noqa: BLE001
            ok, info = False, {"message": str(exc)}
        self.done.emit(ok, info)


class Row(QFrame):
    """一条转写记录"""

    def __init__(self, seg, on_mark, speakers=None):
        super().__init__()
        self.setObjectName("row")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setSpacing(8)

        t = QLabel(fmt_time(seg.get("t")))
        t.setObjectName("time")
        t.setFixedWidth(38)
        t.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        lay.addWidget(t)

        body = QVBoxLayout()
        body.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(6)
        spk_id = seg.get("spk") or 0
        info = (speakers or {}).get(spk_id) or {}
        name = info.get("name") or "会议语音"
        color = info.get("color") or ACCENT
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {color}; font-size: 8px;")
        head.addWidget(dot)
        who = QLabel(name)
        who.setObjectName("speaker")
        head.addWidget(who)
        role = QLabel("发言" if spk_id else "loopback")
        role.setObjectName("muted")
        head.addWidget(role)
        head.addStretch(1)
        btn = QPushButton("截图")
        btn.setObjectName("mark")
        btn.setFixedWidth(40)
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(lambda: on_mark(seg))
        head.addWidget(btn)
        body.addLayout(head)

        text = WrapLabel(seg.get("text", ""))
        text.setObjectName("text")
        text.setWordWrap(True)
        text.setMinimumWidth(1)
        text.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.addWidget(text)

        lay.addLayout(body, 1)


class SummaryCard(QFrame):
    def __init__(self, title, bullets, stamp):
        super().__init__()
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(5)
        head = QHBoxLayout()
        h = QLabel(title)
        h.setObjectName("speaker")
        head.addWidget(h)
        head.addStretch(1)
        s = QLabel(stamp)
        s.setObjectName("time")
        head.addWidget(s)
        lay.addLayout(head)
        for b in bullets:
            item = WrapLabel("· " + b)
            item.setObjectName("text")
            item.setWordWrap(True)
            item.setStyleSheet(f"color: {INK2}; font-size: 12px;")
            lay.addWidget(item)


class ShotCard(QFrame):
    """重点片段：缩略图 + 说明"""

    def __init__(self, shot):
        super().__init__()
        self.setObjectName("card")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(9)
        thumb = QLabel()
        thumb.setFixedSize(84, 48)
        thumb.setStyleSheet("background:#EEF1F7;border-radius:6px;")
        path = os.path.join(paths.CAP, shot.get("file", ""))
        if os.path.exists(path):
            pm = QPixmap(path).scaled(84, 48, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            thumb.setPixmap(pm)
        lay.addWidget(thumb)
        col = QVBoxLayout()
        col.setSpacing(3)
        note = WrapLabel((shot.get("note") or "画面变化")[:44])
        note.setObjectName("text")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {INK2}; font-size: 11px;")
        col.addWidget(note)
        meta = QLabel(f"{shot.get('stamp', '')} · {fmt_time(shot.get('t'))} · 自动识别")
        meta.setObjectName("muted")
        col.addWidget(meta)
        lay.addLayout(col, 1)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("会议记录器")
        self.setStyleSheet(QSS)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.resize(460, 560)
        self.move(0, 0)

        self.seg_count = 0
        self.hl_count = 0
        self.status = "idle"
        self.worker = None
        self.tab_index = 0

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(14, 12, 14, 10)
        outer.setSpacing(9)

        # ---- 头部 ----
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(2)
        self.lbl_title = QLabel("会议记录器 · 实时记录")
        self.lbl_title.setObjectName("title")
        self.lbl_sub = QLabel("音频来源：系统声音（WASAPI loopback）")
        self.lbl_sub.setObjectName("sub")
        col.addWidget(self.lbl_title)
        col.addWidget(self.lbl_sub)
        head.addLayout(col, 1)
        self.lbl_pill = QLabel("待开始")
        self.lbl_pill.setObjectName("pill")
        head.addWidget(self.lbl_pill, 0, Qt.AlignTop)
        outer.addLayout(head)

        self.lbl_chip = QLabel("等待开始")
        self.lbl_chip.setObjectName("chip")
        chip_row = QHBoxLayout()
        chip_row.addWidget(self.lbl_chip)
        chip_row.addStretch(1)
        outer.addLayout(chip_row)

        # ---- 标签 ----
        tabs = QHBoxLayout()
        tabs.setSpacing(14)
        self.btn_t1 = QPushButton("实时转写 0")
        self.btn_t1.setObjectName("tab")
        self.btn_t1.setCheckable(True)
        self.btn_t1.setChecked(True)
        self.btn_t2 = QPushButton("AI 纪要 0")
        self.btn_t2.setObjectName("tab")
        self.btn_t2.setCheckable(True)
        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.btn_t1, 0)
        group.addButton(self.btn_t2, 1)
        group.idClicked.connect(self.switch_tab)
        tabs.addWidget(self.btn_t1)
        tabs.addWidget(self.btn_t2)
        tabs.addStretch(1)
        outer.addLayout(tabs)

        # ---- 内容 ----
        self.stack = QStackedWidget()

        self.scroll_t = QScrollArea()
        self.scroll_t.setWidgetResizable(True)
        self.scroll_t.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_t.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self.wrap_t = QWidget()
        self.lay_t = QVBoxLayout(self.wrap_t)
        self.lay_t.setContentsMargins(0, 4, 0, 4)
        self.lay_t.setSpacing(0)
        self.empty_t = QLabel("还没有转写内容\n\n点击下方「开始录制」，会议语音会实时出现在这里。")
        self.empty_t.setObjectName("muted")
        self.empty_t.setAlignment(Qt.AlignCenter)
        self.lay_t.addWidget(self.empty_t)
        self.lay_t.addStretch(1)
        self.scroll_t.setWidget(self.wrap_t)
        self.stack.addWidget(self.scroll_t)

        self.scroll_m = QScrollArea()
        self.scroll_m.setWidgetResizable(True)
        self.scroll_m.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_m.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self.wrap_m = QWidget()
        self.lay_m = QVBoxLayout(self.wrap_m)
        self.lay_m.setContentsMargins(0, 4, 0, 4)
        self.lay_m.setSpacing(9)
        self.lay_m.addStretch(1)
        self.scroll_m.setWidget(self.wrap_m)
        self.stack.addWidget(self.scroll_m)

        self.stack.setMinimumHeight(120)
        outer.addWidget(self.stack, 1)

        # ---- 底栏 ----
        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.btn_rec = QPushButton("开始录制")
        self.btn_rec.clicked.connect(self.toggle_record)
        foot.addWidget(self.btn_rec)

        self.btn_reset = QPushButton("↺")
        self.btn_reset.setObjectName("ghost")
        self.btn_reset.setFixedWidth(30)
        self.btn_reset.setToolTip("刷新显示")
        self.btn_reset.clicked.connect(lambda: self.refresh(force=True))
        foot.addWidget(self.btn_reset)

        self.btn_export = QPushButton("⇩")
        self.btn_export.setObjectName("ghost")
        self.btn_export.setFixedWidth(30)
        self.btn_export.setToolTip("生成完整报告")
        self.btn_export.clicked.connect(self.make_report)
        foot.addWidget(self.btn_export)

        foot.addStretch(1)
        self.btn_report = QPushButton("生成完整报告")
        self.btn_report.setObjectName("primary")
        self.btn_report.clicked.connect(self.make_report)
        foot.addWidget(self.btn_report)
        outer.addLayout(foot)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh(force=True)

    # ---------------- 交互 ----------------
    def switch_tab(self, idx):
        self.tab_index = idx
        self.stack.setCurrentIndex(idx)

    def set_status(self, status):
        self.status = status
        text, color, bg = {
            "idle": ("待开始", MUTED, "#F5F7FB"),
            "recording": ("录制中", DANGER, "#FCEAEA"),
            "stopped": ("已结束", OK, "#E7F6EF"),
            "busy": ("处理中…", WARN, "#FDF1E3"),
        }.get(status, ("待开始", MUTED, "#F5F7FB"))
        self.lbl_pill.setText(("● " if status == "recording" else "") + text)
        self.lbl_pill.setStyleSheet(
            f"background:{bg};color:{color};border-radius:10px;padding:3px 10px;"
            f"font-size:11px;font-weight:600;"
        )
        self.btn_rec.setText("停止录制" if status == "recording" else "开始录制")
        self.btn_rec.setEnabled(status != "busy")

    def toggle_record(self):
        if self.status == "recording":
            self.set_status("busy")
            self.lbl_chip.setText("正在收尾并生成报告…")
            self.worker = Worker(server.stop_pipeline)
            self.worker.done.connect(self.on_stopped)
            self.worker.start()
        else:
            ok, info = server.start_pipeline()
            if ok:
                self.set_status("recording")
                self.lbl_chip.setText("实时采集中…")
            else:
                self.set_status("stopped")
                self.lbl_chip.setText("启动失败：" + str(info.get("message", ""))[:40])

    def on_stopped(self, ok, info):
        self.set_status("stopped")
        if ok:
            self.lbl_chip.setText("报告已生成，正在打开…")
            self.open_report()
        else:
            self.lbl_chip.setText("报告生成失败：" + str(info.get("log", ""))[:40])

    def make_report(self):
        self.lbl_chip.setText("正在生成报告…")
        QApplication.processEvents()
        ok, info = server.regenerate_report()
        self.lbl_chip.setText("报告已生成，正在打开…" if ok else "报告生成失败")
        if ok:
            self.open_report()

    def open_report(self):
        path = os.path.join(paths.CAP, "report.html")
        if os.path.exists(path):
            webbrowser.open("file:///" + path.replace("\\", "/"))
        else:
            self.lbl_chip.setText("还没有报告，先录一场会议")

    def mark_now(self):
        st = server.read_state() or {}
        segs = st.get("segments", [])
        text = segs[-1].get("text", "") if segs else "手动标记"
        self.mark_shot({"text": text})

    def mark_shot(self, seg):
        """标记重点：抓一张当前会议窗口截图，写进 highlights"""
        ok, info = server.mark_highlight(seg.get("text", ""))
        self.lbl_chip.setText("已标记重点并截图" if ok else "已标记重点（截图失败，会议窗口没找到）")
        self.refresh(force=True)

    # ---------------- 数据刷新 ----------------
    def clear_layout(self, layout, keep_last_stretch=True):
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def refresh(self, force=False):
        st = server.read_state() or {}
        segs = st.get("segments", [])
        shots = st.get("highlights", [])
        elapsed = st.get("elapsed", 0)
        raw_status = st.get("status", "idle")

        if self.status != "busy":
            self.set_status("recording" if raw_status == "recording" else
                            ("stopped" if raw_status == "stopped" and segs else
                             ("recording" if server.running() else "idle")))

        self.lbl_sub.setText(
            f"时长 {fmt_time(elapsed)} · 音频来源：系统声音（loopback）" if segs
            else "音频来源：系统声音（WASAPI loopback）"
        )
        spk_n = st.get("speakerCount") or 0
        spk_part = f" / {spk_n} 个说话人" if spk_n else ""
        self.lbl_chip.setText(
            (f"实时采集中 · {len(segs)} 条转写 / {len(shots)} 张截图"
             if raw_status == "recording"
             else f"采集已结束 · {len(segs)} 条转写 / {len(shots)} 张截图") + spk_part
        )
        self.btn_t1.setText(f"实时转写 {len(segs)}")
        self.btn_t2.setText(f"AI 纪要 {len(shots)}")

        # 转写增量追加
        if force or len(segs) != self.seg_count:
            self.clear_layout(self.lay_t)
            if not segs:
                self.empty_t = QLabel("还没有转写内容\n\n点击下方「开始录制」，会议语音会实时出现在这里。")
                self.empty_t.setObjectName("muted")
                self.empty_t.setAlignment(Qt.AlignCenter)
                self.lay_t.addWidget(self.empty_t)
            else:
                spk_map = {}
                for item in (st.get("speakers") or []):
                    try:
                        spk_map[int(item.get("id"))] = item
                    except Exception:
                        pass
                for s in segs[-200:]:
                    self.lay_t.addWidget(Row(s, self.mark_shot, spk_map))
            self.lay_t.addStretch(1)
            self.seg_count = len(segs)

        # 纪要页
        if force or len(shots) != self.hl_count or len(segs) != getattr(self, "_sum_n", -1):
            self.rebuild_minutes(segs, shots)
            self.hl_count = len(shots)
            self._sum_n = len(segs)

    def rebuild_minutes(self, segs, shots):
        self.clear_layout(self.lay_m)

        self.lay_m.addWidget(self._section("阶段摘要（原文摘录，按 5 分钟分段）"))
        if not segs:
            self.lay_m.addWidget(self._hint("开始录制后会自动生成阶段摘要。"))
        else:
            blocks = {}
            for s in segs:
                blocks.setdefault(int(s.get("t", 0) // 300), []).append(s)
            for b in sorted(blocks):
                lines = blocks[b][-3:]
                self.lay_m.addWidget(SummaryCard(
                    f"{fmt_time(b * 300)} 起 · {len(blocks[b])} 条",
                    [x.get("text", "")[:46] for x in lines],
                    fmt_time(lines[0].get("t", 0)),
                ))

        self.lay_m.addWidget(self._section("关键结论"))
        self.lay_m.addWidget(self._hint("已接入真实转写；结论抽取需接入模型，当前版本未实现。"))

        self.lay_m.addWidget(self._section("待办事项"))
        self.lay_m.addWidget(self._hint("待办抽取（负责人/截止）需接入模型，当前版本未实现。"))

        self.lay_m.addWidget(self._section(f"重点片段（{len(shots)} 张）"))
        if not shots:
            self.lay_m.addWidget(self._hint("画面发生明显变化时会自动截图；也可在转写里点「截图」。"))
        else:
            for h in shots[-12:]:
                self.lay_m.addWidget(ShotCard(h))

        self.lay_m.addStretch(1)

    def _section(self, text):
        lbl = QLabel(text)
        lbl.setObjectName("sec")
        return lbl

    def _hint(self, text):
        frame = QFrame()
        frame.setObjectName("card")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(12, 9, 12, 9)
        lbl = QLabel(text)
        lbl.setObjectName("muted")
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        return frame

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        pass

    def closeEvent(self, event):  # noqa: N802
        if server.running():
            try:
                server.proc.terminate()
            except Exception:
                pass
        event.accept()


def _debug_dump(win):
    """把关键控件几何写到 captures/native-debug.log，用于排查布局问题"""
    try:
        lines = [f"client={win.width()}x{win.height()}"]
        outer = win.centralWidget().layout()
        for i in range(outer.count()):
            it = outer.itemAt(i)
            wd = it.widget()
            if wd is None:
                g = it.geometry()
                lines.append(f"  [{i}] layout geom={g.x()},{g.y()} {g.width()}x{g.height()}")
            else:
                g = wd.geometry()
                lines.append(f"  [{i}] {type(wd).__name__} geom={g.x()},{g.y()} {g.width()}x{g.height()} "
                             f"minH={wd.minimumSizeHint().height()} visible={wd.isVisible()}")
        rows = [win.lay_t.itemAt(i).widget() for i in range(win.lay_t.count())]
        rows = [r for r in rows if isinstance(r, Row)]
        lines.append(f"  rows={len(rows)}")
        if rows:
            r0 = rows[0]
            lines.append(f"  row0 geom={r0.width()}x{r0.height()} minW={r0.minimumSizeHint().width()}")
            head = r0.layout().itemAt(1).layout().itemAt(0).layout()
            for i in range(head.count()):
                wd = head.itemAt(i).widget()
                if wd is not None:
                    lines.append(f"    head[{i}] {type(wd).__name__} x={wd.x()} w={wd.width()} "
                                 f"right={wd.x() + wd.width()} visible={wd.isVisible()} "
                                 f"text={getattr(wd, 'text', lambda: '')()[:10]}")
        try:
            win.grab().save(os.path.join(paths.CAP, "native-grab.png"), "PNG")
        except Exception:
            pass
        path = os.path.join(paths.CAP, "native-debug.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except Exception as exc:  # noqa: BLE001
        try:
            with open(os.path.join(paths.CAP, "native-debug.log"), "a", encoding="utf-8") as f:
                f.write(f"dump error: {exc}\n")
        except Exception:
            pass


def main():
    os.environ.setdefault("MEETINGREC_DIR", paths.DATA_DIR)
    app = QApplication(sys.argv)
    app.setApplicationName("会议记录器")
    font = QFont("Microsoft YaHei", 9)
    app.setFont(font)
    win = MainWindow()
    # 调试用：--tab minutes 直接打开 AI 纪要页
    if "--tab" in sys.argv:
        try:
            idx = sys.argv.index("--tab")
            if sys.argv[idx + 1].startswith("min"):
                win.btn_t2.setChecked(True)
                win.switch_tab(1)
        except Exception:
            pass
    win.show()
    win.resize(480, 600)
    if os.environ.get("MEETINGREC_DEBUG") == "1":
        QTimer.singleShot(3000, lambda: _debug_dump(win))
    return app.exec()


if __name__ == "__main__":
    if paths.is_tool_invocation(sys.argv):
        os.environ.setdefault("MEETINGREC_DIR", paths.DATA_DIR)
        sys.exit(paths.run_tool_entry(sys.argv))
    sys.exit(main())
