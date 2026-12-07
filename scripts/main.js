/* ============================================================
   应用主逻辑 · 转写流式引擎 + 纪要状态机 + 视图切换
   替换点见 README「接真实服务」
   ============================================================ */
(function () {
  "use strict";

  var D = window.DEMO;
  var UI = window.UI;
  var $ = UI.$;

  /* 演示参数 */
  var SPEED = 8; // 1 秒真实时间 = 8 秒会议时间
  var CPS = 42; // 打字机速度：字/秒

  var S = {
    status: "idle", // idle | playing | paused | ended
    mt: 0, // 会议内秒数
    slideIndex: 0,
    segments: [],
    summaries: [],
    highlights: [],
    minutesStatus: "idle", // idle | generating | ready | error
    generatedAt: null,
    cursor: 0,
    summaryCursor: 0,
    fullSync: true,
    silent: false,
    live: false,
  };

  var dom = {};
  var last = 0;
  var lastSecond = -1;

  /* ---------------- 初始化 ---------------- */
  function init() {
    dom.tlines = $("#tlines");
    dom.emptyBox = $("#transcriptEmpty");
    dom.clock = $("#meetingClock");
    dom.slideStage = $("#slideStage");
    dom.slideKicker = $("#slideKicker");
    dom.slideDots = $("#slideDots");
    dom.avatarRow = $("#avatarRow");
    dom.recPill = $("#recPill");
    dom.recText = $("#recText");
    dom.segCount = $("#segCount");
    dom.sumCount = $("#sumCount");
    dom.btnRecord = $("#btnRecord");
    dom.btnRecordText = $("#btnRecordText");
    dom.btnReset = $("#btnReset");
    dom.btnGenerate = $("#btnGenerate");
    dom.failToggle = $("#failToggle");
    dom.viewLive = $("#viewLive");
    dom.viewPoster = $("#viewPoster");
    dom.posterRoot = $("#posterRoot");
    dom.pluginBody = $("#pluginBody");
    dom.paneTranscript = $("#paneTranscript");
    dom.paneMinutes = $("#paneMinutes");
    dom.minutesStateWrap = $("#minutesStateWrap");
    dom.summaryList = $("#summaryList");
    dom.conclusionList = $("#conclusionList");
    dom.todoList = $("#todoList");
    dom.highlightList = $("#highlightList");
    dom.summaryHint = $("#summaryHint");
    dom.conclusionHint = $("#conclusionHint");
    dom.todoHint = $("#todoHint");
    dom.highlightHint = $("#highlightHint");
    dom.toastWrap = $("#toastWrap");

    $("#meetingTitle").textContent = D.meeting.title;
    $("#meetingSub").textContent = D.meeting.subtitle;

    /* 参会人头像 */
    if (dom.avatarRow) {
      D.participants.forEach(function (p) {
        var a = UI.el("span", "avatar", p.name.slice(0, 1));
        a.style.background = p.color;
        a.title = p.name + " · " + p.role;
        dom.avatarRow.appendChild(a);
      });
    }

    /* 幻灯片指示点 */
    if (dom.slideDots) {
      D.slides.forEach(function (s, i) {
        var d = UI.el("span", "slide-dot");
        d.dataset.index = String(i);
        d.title = s.title;
        dom.slideDots.appendChild(d);
      });
    }

    renderSlide(true);
    renderMinutes();
    renderFoot();
    renderCounts();
    setRecordState("idle");

    bindEvents();
    initBridge();
    requestAnimationFrame(loop);

    applyQueryParams();
  }

  /* ---------------- 腾讯会议客户端接入 ----------------
     plugin.html 作为「扩展应用」在腾讯会议侧边栏加载时，若客户端注入了
     wemeet JSAPI 且已授权「获取会议信息」，这里用真实会议主题替换演示数据。
  ------------------------------------------------------ */
  function initBridge() {
    var bridge = window.WemeetBridge;
    if (!bridge) return;

    bridge.enter().then(function (info) {
      if (info && info.meetingSubject) {
        D.meeting.title = info.meetingSubject;
        D.meeting.subtitle =
          "腾讯会议 " +
          (info.meetingCode || info.meetingId || "") +
          " · 会中实时记录";
        $("#meetingTitle").textContent = D.meeting.title;
        $("#meetingSub").textContent = D.meeting.subtitle;
        setSource("已接入腾讯会议", "ok");
      } else if (bridge.detected) {
        setSource("客户端已识别，会议信息未授权", "warn");
      } else {
        setSource("演示数据 · 未在腾讯会议内运行", "muted");
      }
    });
  }

  function setSource(text, tone) {
    var chip = $("#sourceBadge");
    if (!chip) return;
    chip.hidden = false;
    chip.textContent = text;
    chip.dataset.tone = tone || "muted";
  }

  /* ---------------- 便捷参数 ----------------
     写法：index.html#fast=200&tab=minutes  或  index.html?fast=200&tab=minutes
     fast=秒数    直接把会议快进到指定时间点（便于演示 / 截图）
     tab=minutes  打开 AI 纪要标签
     ready=1      直接把纪要置为已生成
     gen=1        载入后自动触发一次生成
     fail=1       预置「演示异常」，配合 gen=1 展示失败态
     autoplay=1   载入后自动开始录制
     view=poster  直接打开会后纪要
  --------------------------------------------- */
  function queryParams() {
    var q = new URLSearchParams(location.search);
    var hash = location.hash.replace(/^#/, "");
    if (hash) {
      new URLSearchParams(hash).forEach(function (v, k) {
        if (!q.has(k)) q.set(k, v);
      });
    }
    return q;
  }

  function applyQueryParams() {
    var q = queryParams();
    var fast = Number(q.get("fast") || 0);
    if (fast > 0) fastForward(fast);

    if (q.get("ready") === "1") {
      S.minutesStatus = "ready";
      S.generatedAt = nowLabel();
      renderMinutes();
      renderFoot();
      renderPoster();
    }
    if (q.get("tab") === "minutes") setTab("minutes");
    if (q.get("view") === "poster") setView("poster");
    if (q.get("fail") === "1" && dom.failToggle) dom.failToggle.checked = true;
    if (q.get("gen") === "1") generate();
    if (q.get("autoplay") === "1") startRecording();
  }

  /** 快进：一次性推进到指定会议秒数，静默生成转写与摘要 */
  function fastForward(target) {
    S.silent = true;
    S.status = "playing";
    var guard = 0;
    while (S.mt < target && guard < 20000) {
      S.mt += 0.1;
      step(0.1);
      guard += 1;
    }
    /* 补齐最后一句 */
    S.segments.forEach(function (seg) {
      seg.vis = seg.text.length;
      if (!seg.settled) {
        seg.settled = true;
        if (seg.key) autoHighlight(seg);
      }
    });
    S.silent = false;
    var lastSeg = S.segments[S.segments.length - 1];
    S.status = lastSeg && target > lastSeg.mt + 8 ? "ended" : "paused";
    S.fullSync = true;
    setRecordState(S.status);
    renderSlide();
    renderTranscript();
    renderCounts();
    renderMinutes();
    renderFoot();
  }

  /* ---------------- 事件绑定 ----------------
     全部走可选绑定：plugin.html（扩展应用页面）里没有演示外壳的元素，
     缺失的节点直接跳过，避免报错。
  --------------------------------------------- */
  function on(node, evt, fn) {
    if (node) node.addEventListener(evt, fn);
  }

  function bindEvents() {
    on($("#viewSwitch"), "click", function (e) {
      var btn = e.target.closest("[data-view]");
      if (!btn) return;
      setView(btn.dataset.view);
    });

    on($("#pluginTabs"), "click", function (e) {
      var btn = e.target.closest("[data-tab]");
      if (!btn) return;
      setTab(btn.dataset.tab);
    });

    on(dom.btnRecord, "click", function () {
      var ctl = window.LiveControl;
      if (ctl && ctl.available) {
        if (S.status === "playing") {
          toast("正在停止采集并生成报告…", "ok");
          ctl.stop().then(function (r) {
            if (r && r.ok) {
              toast("已停止，报告已生成", "ok");
              if (r.report) window.open(r.report, "_blank");
            } else {
              toast("已停止采集", "muted");
            }
          });
        } else {
          toast("正在启动采集…", "ok");
          ctl.start().then(function (r) {
            if (r && r.ok) toast("已开始采集，请确认会议有声音", "ok");
            else toast("启动失败：" + ((r && r.message) || "未知错误"), "danger");
          });
        }
        return;
      }
      if (S.live) {
        toast("当前由本地采集管线驱动，需在终端里控制采集进程", "muted");
        return;
      }
      if (S.status === "idle" || S.status === "ended") {
        if (S.status === "ended") reset(true);
        startRecording();
      } else if (S.status === "playing") {
        pauseRecording();
      } else if (S.status === "paused") {
        resumeRecording();
      }
    });

    on(dom.btnReset, "click", function () {
      reset(false);
      toast("已重置演示", "muted");
    });

    on(dom.btnGenerate, "click", function () {
      var ctl = window.LiveControl;
      if (ctl && ctl.available) {
        toast("正在生成完整报告…", "ok");
        ctl.report().then(function (r) {
          if (r && r.ok && r.report) {
            window.open(r.report, "_blank");
            toast("报告已生成", "ok");
          } else {
            toast("报告生成失败：" + String((r && r.log) || "").slice(0, 60), "danger");
          }
        });
        return;
      }
      if (S.live) {
        toast("真实转写与截图已接入；结论/待办抽取需接入模型", "muted");
        return;
      }
      if (S.minutesStatus === "ready") {
        openPoster();
        return;
      }
      generate();
    });

    /* 转写区：标记重点 / 截图 */
    on(dom.tlines, "click", function (e) {
      var btn = e.target.closest(".mark-btn");
      if (!btn) return;
      var li = btn.closest(".tline");
      toggleMark(li.dataset.id);
    });

    /* 空状态里的「开始录制」 */
    on(dom.paneTranscript, "click", function (e) {
      var btn = e.target.closest("[data-action='start']");
      if (btn) startRecording();
    });

    /* 纪要状态卡里的重试 / 重新生成 */
    on(dom.minutesStateWrap, "click", function (e) {
      if (e.target.closest("[data-action='retry']") || e.target.closest("[data-action='regen']")) {
        generate();
      }
    });

    /* 导航跳转 */
    on(dom.posterRoot, "click", function (e) {
      var jump = e.target.closest("[data-jump]");
      if (!jump) return;
      var key = jump.dataset.jump;
      var target = $(key === "shots" ? "#sec-shots" : "#sec-" + key, dom.posterRoot);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    on($("#btnExport"), "click", exportMarkdown);
    on($("#btnPrint"), "click", function () {
      setView("poster");
      setTimeout(function () {
        window.print();
      }, 260);
    });
  }

  /* ---------------- 视图 / 标签订阅 ---------------- */
  function setView(view) {
    if (!dom.viewLive || !dom.viewPoster) return;
    var isPoster = view === "poster";
    dom.viewLive.classList.toggle("is-hidden", isPoster);
    dom.viewPoster.classList.toggle("is-hidden", !isPoster);
    Array.prototype.forEach.call(document.querySelectorAll("#viewSwitch .seg-btn"), function (b) {
      b.classList.toggle("is-on", b.dataset.view === view);
    });
    if (isPoster) renderPoster();
  }

  /** 打开会后纪要：演示外壳内切视图；插件页面则在新窗口打开详情页 */
  function openPoster() {
    if (dom.posterRoot) {
      setView("poster");
      return;
    }
    window.open("index.html#view=poster&ready=1", "_blank");
    toast("已在浏览器打开会后纪要", "ok");
  }

  function setTab(tab) {
    var isMinutes = tab === "minutes";
    dom.paneTranscript.classList.toggle("is-hidden", isMinutes);
    dom.paneMinutes.classList.toggle("is-hidden", !isMinutes);
    Array.prototype.forEach.call(document.querySelectorAll("#pluginTabs .tab"), function (b) {
      b.classList.toggle("is-on", b.dataset.tab === tab);
    });
    dom.pluginBody.scrollTop = 0;
    if (isMinutes) {
      renderMinutes();
    } else {
      /* 回到转写标签时贴回最新一行 */
      dom.pluginBody.scrollTop = dom.pluginBody.scrollHeight;
    }
  }

  /* ---------------- 录制控制 ---------------- */
  function startRecording() {
    S.status = "playing";
    last = 0;
    setRecordState("playing");
    renderFoot();
    toast("录制已开始，实时转写同步进行", "ok");
  }

  function pauseRecording() {
    S.status = "paused";
    setRecordState("paused");
    renderFoot();
    toast("已暂停录制");
  }

  function resumeRecording() {
    S.status = "playing";
    last = 0;
    setRecordState("playing");
    renderFoot();
    toast("已继续录制", "ok");
  }

  function setRecordState(state) {
    dom.recPill.dataset.state = state;
    var label = { idle: "待开始", playing: "录制中", paused: "已暂停", ended: "已结束" }[state] || "待开始";
    dom.recText.textContent = label;
  }

  function reset(keepView) {
    S.status = "idle";
    S.mt = 0;
    S.slideIndex = 0;
    S.segments = [];
    S.summaries = [];
    S.highlights = [];
    S.minutesStatus = "idle";
    S.generatedAt = null;
    S.cursor = 0;
    S.summaryCursor = 0;
    S.fullSync = true;
    last = 0;
    lastSecond = -1;

    dom.tlines.innerHTML = "";
    dom.emptyBox.classList.remove("is-hidden");
    dom.clock.textContent = "00:00";
    setRecordState("idle");
    renderSlide(true);
    renderCounts();
    renderMinutes();
    renderFoot();
    if (!keepView) setView("live");
  }

  /* ---------------- 主循环：时间推进 ---------------- */
  function loop(now) {
    var dt = last ? Math.min(0.12, (now - last) / 1000) : 0;
    last = now;

    if (S.live) {
      /* 真实数据模式：转写与时间由本地采集管线驱动，不推进演示脚本 */
    } else if (S.status === "playing" && dt > 0) {
      S.mt += dt * SPEED;
      step(dt);
    }

    renderLive();
    requestAnimationFrame(loop);
  }

  /** 推进转写：起句 → 打字机 → 摘要 → 结束 */
  function step(dt) {
    /* 1. 切换共享画面 */
    var idx = 0;
    for (var i = 0; i < D.slides.length; i++) {
      if (D.slides[i].mt <= S.mt) idx = i;
    }
    if (idx !== S.slideIndex) {
      S.slideIndex = idx;
      renderSlide();
    }

    /* 2. 起新句 */
    while (S.cursor < D.script.length && D.script[S.cursor].mt <= S.mt) {
      var raw = D.script[S.cursor];
      S.segments.push({
        id: "seg-" + S.cursor,
        sp: raw.sp,
        mt: raw.mt,
        text: raw.text,
        key: !!raw.key,
        vis: 0,
        marked: false,
        auto: false,
        settled: false,
      });
      S.cursor += 1;
    }

    /* 3. 打字机：历史句补齐，最后一句逐字显示 */
    for (var k = 0; k < S.segments.length; k++) {
      var seg = S.segments[k];
      if (k < S.segments.length - 1) {
        seg.vis = seg.text.length;
      } else if (seg.vis < seg.text.length) {
        seg.vis = Math.min(seg.text.length, seg.vis + CPS * dt);
      }
      if (!seg.settled && seg.vis >= seg.text.length) {
        seg.settled = true;
        if (seg.key) autoHighlight(seg);
      }
    }

    /* 4. 阶段摘要 */
    while (
      S.summaryCursor < D.summaries.length &&
      D.summaries[S.summaryCursor].mt <= S.mt
    ) {
      S.summaries.push(D.summaries[S.summaryCursor]);
      S.summaryCursor += 1;
      renderMinutes();
      toast("已生成一张阶段摘要", "ok");
    }

    /* 5. 结束判定 */
    if (S.status === "playing" && S.cursor >= D.script.length) {
      var lastSeg = S.segments[S.segments.length - 1];
      if (lastSeg && lastSeg.vis >= lastSeg.text.length && S.mt > lastSeg.mt + 6) {
        S.status = "ended";
        setRecordState("ended");
        renderFoot();
        toast("会议已结束，可以生成纪要了", "ok");
      }
    }
  }

  /* ---------------- 重点截图 ---------------- */
  function slideIndexAt(mt) {
    var idx = 0;
    for (var i = 0; i < D.slides.length; i++) {
      if (D.slides[i].mt <= mt) idx = i;
    }
    return idx;
  }

  function addHighlight(seg, tag) {
    S.highlights.push({
      segId: seg.id,
      mt: seg.mt,
      speaker: UI.speaker(seg.sp).name,
      text: seg.text,
      tag: tag,
      shot: UI.shot({ mt: seg.mt, slideIndex: slideIndexAt(seg.mt) }),
    });
    S.highlights.sort(function (a, b) {
      return a.mt - b.mt;
    });
  }

  function autoHighlight(seg) {
    seg.marked = true;
    seg.auto = true;
    addHighlight(seg, "自动识别");
    S.fullSync = true;
    renderMinutes();
    toast("检测到重点，已自动截图归档");
  }

  function toggleMark(id) {
    var seg = null;
    for (var i = 0; i < S.segments.length; i++) {
      if (S.segments[i].id === id) seg = S.segments[i];
    }
    if (!seg) return;

    if (seg.marked) {
      seg.marked = false;
      seg.auto = false;
      S.highlights = S.highlights.filter(function (h) {
        return h.segId !== id;
      });
      toast("已取消重点标记");
    } else {
      seg.marked = true;
      seg.auto = false;
      addHighlight(seg, "手动标记");
      toast("已截图并加入重点片段", "ok");
    }
    S.fullSync = true;
    renderMinutes();
    renderCounts();
  }

  /* ---------------- 会中渲染 ---------------- */
  function renderLive() {
    /* 计时 */
    var sec = Math.floor(S.mt);
    if (sec !== lastSecond) {
      lastSecond = sec;
      if (dom.clock) dom.clock.textContent = UI.clock(S.mt);
    }

    renderTranscript();
  }

  function renderSlide(force) {
    if (!dom.slideStage) return;
    var slide = D.slides[S.slideIndex];
    var built = UI.slideStage(slide);
    dom.slideStage.innerHTML = "";
    dom.slideStage.appendChild(built.node);
    dom.slideStage.style.background = built.background;
    dom.slideKicker.textContent = slide.kicker;
    Array.prototype.forEach.call(dom.slideDots.children, function (d, i) {
      d.classList.toggle("is-on", i === S.slideIndex);
    });
  }

  function renderTranscript() {
    if (!S.segments.length) return;
    if (dom.emptyBox) dom.emptyBox.classList.add("is-hidden");

    while (dom.tlines.children.length < S.segments.length) {
      var seg = S.segments[dom.tlines.children.length];
      dom.tlines.appendChild(UI.transcriptLine(seg));
      S.fullSync = true;
    }

    var start = S.fullSync ? 0 : Math.max(0, S.segments.length - 3);
    for (var i = start; i < S.segments.length; i++) {
      syncLine(dom.tlines.children[i], S.segments[i]);
    }
    S.fullSync = false;

    renderCounts();

    /* 自动滚底：仅在转写标签可见，且用户没有向上翻看时 */
    if (dom.paneTranscript.classList.contains("is-hidden")) return;
    var box = dom.pluginBody;
    var nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
    if (nearBottom) box.scrollTop = box.scrollHeight;
  }

  function syncLine(li, seg) {
    if (!li) return;
    var textEl = li.querySelector(".tline-text");
    var shown = seg.text.slice(0, Math.floor(seg.vis));
    if (textEl.dataset.shown !== shown) {
      textEl.dataset.shown = shown;
      textEl.textContent = shown;
    }
    var typing = seg.vis < seg.text.length;
    if (textEl.classList.contains("is-typing") !== typing) {
      textEl.classList.toggle("is-typing", typing);
    }

    if (li.classList.contains("is-marked") !== !!seg.marked) {
      li.classList.toggle("is-marked", !!seg.marked);
    }
    if (li.classList.contains("is-auto") !== !!seg.auto) {
      li.classList.toggle("is-auto", !!seg.auto);
    }

    /* 标记角标与按钮文案 */
    var who = li.querySelector(".tline-who");
    var flag = who.querySelector(".hl-flag");
    if (seg.marked && !flag) {
      flag = UI.el("span", "hl-flag", seg.auto ? "自动" : "重点");
      flag.dataset.tag = seg.auto ? "自动识别" : "手动标记";
      who.insertBefore(flag, who.querySelector(".mark-btn"));
    } else if (!seg.marked && flag) {
      flag.remove();
    }

    var btn = who.querySelector(".mark-btn");
    var label = seg.marked ? "已截图" : "截图";
    if (btn.textContent !== label) btn.textContent = label;
  }

  function renderCounts() {
    dom.segCount.textContent = String(S.segments.length);
    dom.sumCount.textContent = String(S.summaries.length);
  }

  function renderFoot() {
    var live = window.LiveControl && window.LiveControl.available;
    var labels = live
      ? { idle: "开始录制", playing: "停止录制", paused: "继续录制", ended: "开始新录制" }
      : { idle: "开始录制", playing: "暂停录制", paused: "继续录制", ended: "重新录制" };
    dom.btnRecordText.textContent = labels[S.status] || "开始录制";

    if (live) {
      var ready = S.segments.length > 0 || S.highlights.length > 0;
      dom.btnGenerate.textContent = ready ? "生成完整报告" : "生成纪要";
      dom.btnGenerate.disabled = false;
      return;
    }

    if (S.minutesStatus === "generating") {
      dom.btnGenerate.textContent = "生成中…";
      dom.btnGenerate.disabled = true;
    } else if (S.minutesStatus === "ready") {
      dom.btnGenerate.textContent = dom.posterRoot ? "查看完整纪要" : "打开会后纪要";
      dom.btnGenerate.disabled = false;
    } else {
      dom.btnGenerate.textContent = "生成纪要";
      dom.btnGenerate.disabled = false;
    }
  }

  /* ---------------- AI 纪要渲染 ---------------- */
  function renderMinutes() {
    renderMinutesState();
    renderSummaries();
    renderConclusions();
    renderTodos();
    renderHighlights();
    renderCounts();
  }

  function renderMinutesState() {
    var wrap = dom.minutesStateWrap;
    wrap.innerHTML = "";

    if (S.minutesStatus === "idle") {
      var hint = UI.el("div", "locked", "会中每 2 分钟自动出摘要，点击「生成纪要」产出完整纪要。");
      wrap.appendChild(hint);
      return;
    }

    if (S.minutesStatus === "generating") {
      var sk = UI.el("div", "skeleton");
      sk.innerHTML =
        '<div class="sk-line"></div><div class="sk-line"></div><div class="sk-line"></div><div class="sk-line"></div>';
      wrap.appendChild(sk);
      var busy = UI.el("div", "locked");
      var spin = UI.el("span", "spinner");
      busy.appendChild(spin);
      busy.appendChild(UI.el("span", null, "正在合并议题、结论与行动项…"));
      wrap.appendChild(busy);
      return;
    }

    if (S.minutesStatus === "error") {
      var box = UI.el("div", "state-box");
      box.appendChild(UI.el("h4", null, "纪要生成失败"));
      box.appendChild(
        UI.el("p", null, "转写内容已完整保留。请检查网络后重试，或稍后再生成一次。")
      );
      var retry = UI.el("button", "pill pill--primary pill--sm", "重试");
      retry.dataset.action = "retry";
      box.appendChild(retry);
      wrap.appendChild(box);
      return;
    }

    /* ready */
    var ok = UI.el("div", "locked");
    var okChip = UI.el("span", "chip", "已生成");
    okChip.dataset.tone = "ok";
    ok.appendChild(okChip);
    ok.appendChild(UI.el("span", null, "完整纪要已就绪 · " + (S.generatedAt || "")));
    var regen = UI.el("button", "pill pill--ghost pill--sm", "重新生成");
    regen.dataset.action = "regen";
    regen.style.marginLeft = "auto";
    ok.appendChild(regen);
    wrap.appendChild(ok);
  }

  function renderSummaries() {
    var list = dom.summaryList;
    list.innerHTML = "";
    if (!S.summaries.length) {
      list.appendChild(
        UI.el("div", "locked", "会议开始后会每 2 分钟生成一张摘要卡。")
      );
      dom.summaryHint.textContent = "每 2 分钟自动生成";
      return;
    }
    S.summaries.forEach(function (s, i) {
      var card = UI.summaryCard(s);
      if (i === S.summaries.length - 1) card.classList.add("is-new");
      list.appendChild(card);
    });
    dom.summaryHint.textContent = S.summaries.length + " 张 · 每 2 分钟";
  }

  function renderConclusions() {
    var list = dom.conclusionList;
    list.innerHTML = "";
    if (S.live) {
      list.appendChild(
        UI.el("div", "locked", "已接入真实转写；关键结论需要摘要模型抽取，当前版本未接入。")
      );
      dom.conclusionHint.textContent = "待接入模型";
      return;
    }
    if (S.minutesStatus !== "ready") {
      list.appendChild(UI.el("div", "locked", "点击「生成纪要」后输出关键结论。"));
      dom.conclusionHint.textContent = "待生成";
      return;
    }
    D.conclusions.forEach(function (c, i) {
      list.appendChild(UI.conclusionItem(c, i));
    });
    dom.conclusionHint.textContent = D.conclusions.length + " 条";
  }

  function renderTodos() {
    var list = dom.todoList;
    list.innerHTML = "";
    if (S.live) {
      list.appendChild(
        UI.el("div", "locked", "已接入真实转写；待办抽取（负责人/截止）需要模型，当前版本未接入。")
      );
      dom.todoHint.textContent = "待接入模型";
      return;
    }
    if (S.minutesStatus !== "ready") {
      list.appendChild(UI.el("div", "locked", "行动项会从发言中抽取负责人与截止时间。"));
      dom.todoHint.textContent = "待生成";
      return;
    }
    D.todos.forEach(function (t) {
      list.appendChild(UI.todoItem(t));
    });
    dom.todoHint.textContent = D.todos.length + " 项";
  }

  function renderHighlights() {
    var list = dom.highlightList;
    list.innerHTML = "";
    if (!S.highlights.length) {
      list.appendChild(
        UI.el("div", "locked", "在转写里点「截图」标记重点，画面会自动归档到这里。")
      );
      dom.highlightHint.textContent = "0 张";
      return;
    }
    S.highlights.forEach(function (h) {
      list.appendChild(UI.highlightItem(h));
    });
    dom.highlightHint.textContent = S.highlights.length + " 张截图";
  }

  /* ---------------- 生成纪要 ---------------- */
  function generate() {
    if (S.minutesStatus === "generating") return;
    var willFail = dom.failToggle ? dom.failToggle.checked : false;

    S.minutesStatus = "generating";
    renderMinutes();
    renderFoot();

    setTimeout(function () {
      if (willFail) {
        S.minutesStatus = "error";
        renderMinutes();
        renderFoot();
        if (dom.failToggle) dom.failToggle.checked = false;
        toast("生成失败：网络中断，请重试", "danger");
        return;
      }
      S.minutesStatus = "ready";
      S.generatedAt = nowLabel();
      renderMinutes();
      renderFoot();
      renderPoster();
      toast("纪要已生成，可在「会后纪要」查看", "ok");
    }, 1500);
  }

  /* ---------------- 会后纪要 ---------------- */
  function posterData() {
    var live = S.segments.length > 0;
    var highlights;
    if (live) {
      highlights = S.highlights.map(function (h) {
        return h;
      });
    } else {
      highlights = D.fallback.highlights.map(function (h) {
        return {
          mt: h.mt,
          speaker: h.speaker,
          text: h.text,
          tag: h.tag,
          shot: UI.shot({ mt: h.mt, slideIndex: h.slideIndex }),
        };
      });
    }

    return {
      live: live,
      duration: live ? UI.clock(S.mt) : D.fallback.duration,
      segCount: live ? S.segments.length : D.fallback.segCount,
      hlCount: live ? S.highlights.length : D.fallback.hlCount,
      generatedAt: S.generatedAt || nowLabel(),
      topics: D.topics,
      conclusions: D.conclusions,
      todos: D.todos,
      highlights: highlights,
      keywords: D.keywords,
      clips: D.recordingClips,
      attachments: D.attachments,
    };
  }

  function renderPoster() {
    if (!dom.posterRoot) return;
    dom.posterRoot.innerHTML = UI.posterHTML(posterData());
  }

  /* ---------------- 导出 / 打印 ---------------- */
  function exportMarkdown() {
    var md = UI.markdown(posterData());
    var blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = "会议纪要-" + D.meeting.title.replace(/[\\/:*?"<>|]/g, "_") + ".md";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 2000);
    toast("已导出 Markdown 纪要", "ok");
  }

  /* ---------------- Toast ---------------- */
  function toast(message, tone) {
    if (S.silent) return;
    var node = UI.el("div", "toast");
    if (tone) node.dataset.tone = tone;
    node.appendChild(UI.el("span", "ico", tone === "danger" ? "⚠" : "●"));
    node.appendChild(UI.el("span", null, message));
    dom.toastWrap.appendChild(node);
    setTimeout(function () {
      node.style.transition = "opacity .2s ease, transform .2s ease";
      node.style.opacity = "0";
      node.style.transform = "translateY(6px)";
      setTimeout(function () {
        node.remove();
      }, 220);
    }, 2200);

    while (dom.toastWrap.children.length > 3) {
      dom.toastWrap.removeChild(dom.toastWrap.firstChild);
    }
  }

  function nowLabel() {
    var d = new Date();
    function p(n) {
      return (n < 10 ? "0" : "") + n;
    }
    return (
      d.getFullYear() +
      "-" +
      p(d.getMonth() + 1) +
      "-" +
      p(d.getDate()) +
      " " +
      p(d.getHours()) +
      ":" +
      p(d.getMinutes())
    );
  }

  /* ---------------- 真实数据接入（本地采集管线） ----------------
     tools/live_pipeline.py 把 loopback 音频转写 + 关键帧写进
     captures/live-state.json，server.py 暴露成 /api/live，
     scripts/live-client.js 轮询后调用这里。
  ------------------------------------------------------------- */
  function buildLiveSummaries(segs, count) {
    var out = [];
    for (var b = 0; b < count; b++) {
      var lines = segs.filter(function (s) {
        return s.t >= b * 120 && s.t < (b + 1) * 120;
      });
      if (!lines.length) continue;
      out.push({
        mt: b * 120,
        title: "第 " + (b + 1) + " 段 · " + lines.length + " 条",
        bullets: lines.slice(-3).map(function (s) {
          return s.text.length > 42 ? s.text.slice(0, 42) + "…" : s.text;
        }),
      });
    }
    return out;
  }

  function feedLive(state) {
    if (!state) return;
    S.live = true;

    /* 标题改成真实来源，避免和演示数据混淆 */
    if (!S.liveTitled) {
      S.liveTitled = true;
      var titleEl = $("#meetingTitle");
      var subEl = $("#meetingSub");
      if (titleEl) titleEl.textContent = "腾讯会议 · 实时记录";
      if (subEl) {
        subEl.textContent =
          (state.device ? "音频来源 " + state.device : "系统声音 loopback") +
          " · 本地转写 " +
          (state.model || "") +
          " · 开始于 " +
          (state.startedAt || "");
      }
    }

    if (typeof state.elapsed === "number") {
      S.mt = state.elapsed;
      lastSecond = -1;
    }
    if (state.status === "stopped") {
      S.status = "ended";
      setRecordState("ended");
      renderFoot();
    } else if (S.status !== "playing") {
      S.status = "playing";
      setRecordState("playing");
      renderFoot();
    }

    /* 转写 */
    var segs = state.segments || [];
    /* 说话人：把状态里的 speakers 注册成 UI 的发言人 */
    (state.speakers || []).forEach(function (sp) {
      var pid = "spk-" + sp.id;
      var known = D.participants.some(function (p) { return p.id === pid; });
      if (!known) {
        D.participants.push({ id: pid, name: sp.name, role: "发言", color: sp.color });
      }
    });
    var rebuilt = segs.length !== S.segments.length;
    if (rebuilt) {
      S.segments = segs.map(function (x, i) {
        return {
          id: "live-" + i,
          sp: x.spk ? "spk-" + x.spk : "remote",
          mt: x.t,
          text: x.text,
          vis: x.text.length,
          marked: false,
          auto: false,
          settled: true,
          key: false,
        };
      });
      S.fullSync = true;
    }

    /* 关键帧 */
    var hl = (state.highlights || []).map(function (h, i) {
      return {
        segId: "livehl-" + i,
        mt: h.t,
        speaker: "共享画面",
        text: h.note || "画面发生变化，已自动截图",
        tag: "自动识别",
        shot: h.url || "/captures/" + h.file,
      };
    });
    var hlChanged =
      hl.map(function (h) { return h.mt; }).join(",") !==
      S.highlights.map(function (h) { return h.mt; }).join(",");
    if (hlChanged) S.highlights = hl;

    /* 阶段摘要：按 2 分钟分桶的原文摘录 */
    var buckets = Math.floor((S.mt || 0) / 120) + 1;
    var sumChanged = false;
    if (segs.length && buckets !== S.summaries.length) {
      var next = buildLiveSummaries(segs, buckets);
      if (next.length !== S.summaries.length) {
        S.summaries = next;
        sumChanged = true;
      }
    }

    if (rebuilt || hlChanged || sumChanged) {
      renderMinutes();
      renderCounts();
    }
    renderFoot();
  }

  window.AppBridge = {
    feed: feedLive,
    isLive: function () {
      return S.live;
    },
    state: function () {
      return S;
    },
  };

  var booted = false;
  function boot() {
    if (booted) return;
    booted = true;
    init();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
