/* ============================================================
   实时数据客户端
   轮询本地管线（tools/live_pipeline.py）写出的 /api/live，
   把真实会议转写与关键截图喂给插件界面。
   没有服务（例如直接 file:// 打开）时静默退回演示数据。
   ============================================================ */
(function () {
  "use strict";

  var POLL_MS = 2000;
  var live = false;
  var failures = 0;

  function badge(text, tone) {
    var chip = document.getElementById("sourceBadge");
    if (!chip) return;
    chip.hidden = false;
    chip.textContent = text;
    chip.dataset.tone = tone || "muted";
  }

  /* ---------------- 起停控制 ---------------- */
  function post(path) {
    return fetch(path, { method: "POST", cache: "no-store" })
      .then(function (r) {
        return r.json().catch(function () {
          return { ok: r.ok };
        });
      });
  }

  window.LiveControl = {
    available: false,
    start: function () {
      return post("/api/start");
    },
    stop: function () {
      return post("/api/stop");
    },
    report: function () {
      return post("/api/report");
    },
  };

  function adopt(state) {
    if (!window.AppBridge || typeof window.AppBridge.feed !== "function") return;
    window.AppBridge.feed(state);
    live = true;
    failures = 0;
    window.LiveControl.available = true;
    document.body.classList.add("is-live");
    var n = (state.segments || []).length;
    var k = (state.highlights || []).length;
    if (state.status === "stopped") {
      badge("采集已结束 · " + n + " 条转写 / " + k + " 张截图", "warn");
    } else {
      badge("实时采集中 · " + n + " 条转写 / " + k + " 张截图", "ok");
    }
  }

  function poll() {
    fetch("/api/live", { cache: "no-store" })
      .then(function (r) {
        if (r.status === 503) {
          /* 服务在，但还没有采集数据 */
          window.LiveControl.available = true;
          return null;
        }
        if (!r.ok) throw new Error("bad");
        return r.json();
      })
      .then(function (state) {
        if (state) {
          adopt(state);
        } else {
          failures += 1;
          badge("演示数据 · 点击「开始录制」启动真实采集", "muted");
        }
      })
      .catch(function () {
        failures += 1;
        if (!live) badge("演示数据 · 未连接采集管线", "muted");
        else if (failures > 2) badge("采集管线已断开 · 显示最后一次数据", "warn");
      })
      .then(function () {
        setTimeout(poll, POLL_MS);
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", poll);
  } else {
    poll();
  }
})();
