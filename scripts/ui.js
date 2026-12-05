/* ============================================================
   UI 渲染层 · 纯函数 + 少量 DOM 工厂
   ============================================================ */
window.UI = (function () {
  "use strict";

  var D = window.DEMO;

  /* ---------------- 基础工具 ---------------- */
  function $(sel, root) {
    return (root || document).querySelector(sel);
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  /** 会议内秒数 → mm:ss */
  function clock(sec) {
    var s = Math.max(0, Math.floor(sec || 0));
    var m = Math.floor(s / 60);
    var r = s % 60;
    return (m < 10 ? "0" : "") + m + ":" + (r < 10 ? "0" : "") + r;
  }

  function speaker(id) {
    for (var i = 0; i < D.participants.length; i++) {
      if (D.participants[i].id === id) return D.participants[i];
    }
    return { id: id, name: "未知", role: "", color: "#8d98ac" };
  }

  function speakerByName(name) {
    for (var i = 0; i < D.participants.length; i++) {
      if (D.participants[i].name === name) return D.participants[i];
    }
    return { name: name, role: "", color: "#8d98ac" };
  }

  function statusTone(status) {
    if (status === "进行中") return "accent";
    if (status === "已完成") return "ok";
    if (status === "有风险") return "danger";
    return "muted";
  }

  /* ---------------- 模拟截图（canvas） ---------------- */
  var shotCache = {};

  function roundRect(g, x, y, w, h, r) {
    g.beginPath();
    g.moveTo(x + r, y);
    g.arcTo(x + w, y, x + w, y + h, r);
    g.arcTo(x + w, y + h, x, y + h, r);
    g.arcTo(x, y + h, x, y, r);
    g.arcTo(x, y, x + w, y, r);
    g.closePath();
  }

  function wrapText(g, text, x, y, maxWidth, lineHeight, maxLines) {
    var line = "";
    var lines = [];
    for (var i = 0; i < text.length; i++) {
      var test = line + text.charAt(i);
      if (g.measureText(test).width > maxWidth && line) {
        lines.push(line);
        line = text.charAt(i);
        if (lines.length === maxLines) break;
      } else {
        line = test;
      }
    }
    if (lines.length < maxLines && line) lines.push(line);
    if (lines.length === maxLines) {
      var lastIdx = lines.length - 1;
      var last = lines[lastIdx];
      while (last.length > 1 && g.measureText(last + "…").width > maxWidth) {
        last = last.slice(0, -1);
      }
      lines[lastIdx] = last + (last.length < text.length ? "…" : "");
    }
    for (var j = 0; j < lines.length; j++) {
      g.fillText(lines[j], x, y + j * lineHeight);
    }
    return lines.length;
  }

  /** 生成一张「重点截图」占位图（真实实现应替换为当前共享画面的帧） */
  function shot(opts) {
    var mt = opts.mt || 0;
    var idx = ((opts.slideIndex || 0) % D.slides.length + D.slides.length) % D.slides.length;
    var key = idx + "@" + mt;
    if (shotCache[key]) return shotCache[key];

    var slide = D.slides[idx];
    var W = 320;
    var H = 180;
    var c = document.createElement("canvas");
    c.width = W;
    c.height = H;
    var g = c.getContext("2d");

    var grad = g.createLinearGradient(0, 0, W, H);
    grad.addColorStop(0, slide.tone[0]);
    grad.addColorStop(1, slide.tone[1]);
    g.fillStyle = grad;
    g.fillRect(0, 0, W, H);

    g.fillStyle = "rgba(255,255,255,0.10)";
    g.beginPath();
    g.arc(272, 34, 54, 0, Math.PI * 2);
    g.fill();
    g.beginPath();
    g.arc(24, 168, 40, 0, Math.PI * 2);
    g.fill();

    g.fillStyle = "rgba(255,255,255,0.18)";
    roundRect(g, 18, 18, 52, 16, 8);
    g.fill();
    g.fillStyle = "rgba(255,255,255,0.92)";
    g.font = '500 10px "Microsoft YaHei", sans-serif';
    g.fillText(slide.kicker, 27, 29);

    g.fillStyle = "#ffffff";
    g.font = '600 19px "Microsoft YaHei", sans-serif';
    wrapText(g, slide.title, 18, 62, W - 76, 25, 2);

    g.fillStyle = "rgba(255,255,255,0.62)";
    g.font = '400 11px "Microsoft YaHei", sans-serif';
    wrapText(g, slide.bullets.join(" · "), 18, 108, W - 46, 16, 1);

    g.fillStyle = "rgba(0,0,0,0.42)";
    roundRect(g, W - 62, H - 28, 50, 18, 9);
    g.fill();
    g.fillStyle = "#ffffff";
    g.font = '500 10px Consolas, monospace';
    g.fillText(clock(mt), W - 54, H - 15);

    var url = c.toDataURL("image/png");
    shotCache[key] = url;
    return url;
  }

  /* ---------------- 会中：共享画面 ---------------- */
  function slideStage(slide) {
    var wrap = el("div", "slide");
    var grad = "linear-gradient(140deg," + slide.tone[0] + "," + slide.tone[1] + ")";
    wrap.innerHTML =
      '<span class="slide-kicker">' +
      esc(slide.kicker) +
      "</span>" +
      '<h2 class="slide-title">' +
      esc(slide.title) +
      "</h2>" +
      '<ul class="slide-bullets">' +
      slide.bullets.map(function (b) {
        return "<li>" + esc(b) + "</li>";
      }).join("") +
      "</ul>";
    return { node: wrap, background: grad };
  }

  /* ---------------- 会中：转写行 ---------------- */
  function transcriptLine(seg) {
    var sp = speaker(seg.sp);
    var li = el("li", "tline");
    li.dataset.id = seg.id;

    var time = el("span", "tline-time", clock(seg.mt));
    var body = el("div", "tline-body");

    var who = el("div", "tline-who");
    var dot = el("span", "speaker-dot");
    dot.style.background = sp.color;
    who.appendChild(dot);
    who.appendChild(el("span", "tline-name", sp.name));
    if (sp.role) who.appendChild(el("span", "tline-role", sp.role));
    who.appendChild(
      el("button", "mark-btn", "截图")
    ).title = "标记重点并截图";

    var text = el("p", "tline-text");
    text.dataset.shown = "";

    body.appendChild(who);
    body.appendChild(text);
    li.appendChild(time);
    li.appendChild(body);
    return li;
  }

  /* ---------------- 会中：AI 纪要各区块 ---------------- */
  function summaryCard(sum) {
    var card = el("article", "sum-card");
    var head = el("div", "sum-head");
    head.appendChild(el("strong", null, sum.title));
    head.appendChild(el("span", "sum-time", clock(sum.mt)));
    card.appendChild(head);
    var ul = el("ul");
    sum.bullets.forEach(function (b) {
      ul.appendChild(el("li", null, b));
    });
    card.appendChild(ul);
    return card;
  }

  function conclusionItem(item, i) {
    var li = el("li");
    li.appendChild(el("span", "conf-idx", String(i + 1).padStart(2, "0")));
    li.appendChild(el("span", null, item));
    return li;
  }

  function todoItem(todo) {
    var li = el("li");
    var sp = speakerByName(todo.owner);
    var avatar = el("span", "todo-owner", todo.owner.slice(0, 1));
    avatar.style.background = sp.color;
    var main = el("div", "todo-main");
    main.appendChild(el("p", "todo-task", todo.task));
    var meta = el("div", "todo-meta");
    meta.appendChild(el("span", null, todo.owner));
    meta.appendChild(el("span", null, "截止 " + todo.due));
    var chip = el("span", "chip", todo.status);
    chip.dataset.tone = statusTone(todo.status);
    meta.appendChild(chip);
    main.appendChild(meta);
    li.appendChild(avatar);
    li.appendChild(main);
    return li;
  }

  function highlightItem(h) {
    var item = el("article", "hl-item");
    var box = el("div", "hl-shot");
    var img = el("img");
    img.src = h.shot;
    img.alt = "重点片段截图";
    box.appendChild(img);
    box.appendChild(el("span", "t", clock(h.mt)));

    var main = el("div", "hl-main");
    main.appendChild(el("p", null, h.text));
    var meta = el("div", "hl-meta");
    meta.appendChild(el("span", null, h.speaker));
    var chip = el("span", "chip", h.tag);
    chip.dataset.tone = h.tag === "自动识别" ? "warn" : "accent";
    meta.appendChild(chip);
    main.appendChild(meta);

    item.appendChild(box);
    item.appendChild(main);
    return item;
  }

  /* ---------------- 会后：纪要详情 ---------------- */
  function posterHTML(data) {
    var members = D.participants
      .map(function (p) {
        return (
          '<div class="member">' +
          '<span class="avatar avatar--sm" style="background:' + p.color + '">' + esc(p.name.slice(0, 1)) + "</span>" +
          "<span>" + esc(p.name) + "</span>" +
          '<span class="role">' + esc(p.role) + "</span>" +
          "</div>"
        );
      })
      .join("");

    var navList = [
      ["overview", "概览"],
      ["topics", "议题讨论"],
      ["conclusions", "结论"],
      ["actions", "行动项"],
      ["shots", "重点截图"],
    ]
      .map(function (item) {
        return '<button data-jump="' + item[0] + '">' + item[1] + "</button>";
      })
      .join("");

    var metrics = [
      ["会议时长", data.duration, ""],
      ["参会人数", String(D.participants.length), "人"],
      ["转写条数", String(data.segCount), "条"],
      ["重点截图", String(data.hlCount), "张"],
    ]
      .map(function (m) {
        return (
          '<div class="metric"><div class="k">' + m[0] + "</div>" +
          '<div class="v">' + esc(m[1]) + (m[2] ? "<small>" + m[2] + "</small>" : "") + "</div></div>"
        );
      })
      .join("");

    var topics = data.topics
      .map(function (t) {
        return (
          '<article class="topic">' +
          "<h3>" + esc(t.title) + "</h3>" +
          "<ul>" + t.points.map(function (p) { return "<li>" + esc(p) + "</li>"; }).join("") + "</ul>" +
          '<div class="topic-concl"><strong>结论</strong><span>' + esc(t.conclusion) + "</span></div>" +
          "</article>"
        );
      })
      .join("");

    var conclusions = data.conclusions
      .map(function (c, i) {
        return (
          '<div class="concl"><span class="idx">' + String(i + 1).padStart(2, "0") + "</span>" +
          "<span>" + esc(c) + "</span></div>"
        );
      })
      .join("");

    var rows = data.todos
      .map(function (t) {
        var chip = '<span class="chip" data-tone="' + statusTone(t.status) + '">' + esc(t.status) + "</span>";
        return (
          "<tr>" +
          '<td class="task">' + esc(t.task) + "</td>" +
          "<td>" + esc(t.owner) + "</td>" +
          '<td class="mono">' + esc(t.due) + "</td>" +
          "<td>" + chip + "</td>" +
          "</tr>"
        );
      })
      .join("");

    var shots = data.highlights
      .map(function (h) {
        return (
          '<figure class="side-shot">' +
          '<img src="' + h.shot + '" alt="重点截图" />' +
          '<span class="t">' + clock(h.mt) + "</span>" +
          '<figcaption class="cap">' + esc(h.speaker + "：" + h.text) + "</figcaption>" +
          "</figure>"
        );
      })
      .join("");

    var keywords = data.keywords
      .map(function (k) {
        return '<span class="kw">' + esc(k.word) + "<b>" + k.count + "</b></span>";
      })
      .join("");

    var clips = data.clips
      .map(function (c) {
        return (
          '<div class="clip">' +
          '<span class="play">▶</span>' +
          '<span class="lbl">' + esc(c.label) + "</span>" +
          '<span class="t">' + esc(c.mt) + "</span>" +
          "</div>"
        );
      })
      .join("");

    var attaches = data.attachments
      .map(function (a) {
        return (
          '<div class="attach">' +
          '<span class="badge">' + esc(a.type) + "</span>" +
          '<span class="name">' + esc(a.name) + "</span>" +
          "</div>"
        );
      })
      .join("");

    var note = data.live
      ? ""
      : '<div class="demo-note">⚠︎ 当前为示例数据，会中点击「生成纪要」后会自动替换为本次会议的实录内容。</div>';

    return (
      /* 左：导航 */
      '<aside class="poster-nav">' +
      '<div class="card nav-card">' +
      '<p class="eyebrow">会议纪要</p>' +
      "<h2>" + esc(D.meeting.title) + "</h2>" +
      '<p class="meta">' + esc(D.meeting.subtitle) + "</p>" +
      '<nav class="nav-list">' + navList + "</nav>" +
      "</div>" +
      '<div class="card nav-card">' +
      '<p class="eyebrow">参会人</p>' +
      members +
      "</div>" +
      "</aside>" +

      /* 中：正文 */
      '<article class="poster-main card">' +
      '<header class="poster-head">' +
      "<h1>" + esc(D.meeting.title) + " · 会议纪要</h1>" +
      '<div class="meta">' +
      "<span>" + esc(D.meeting.subtitle) + "</span>" +
      '<span class="sep"></span>' +
      "<span>主持人 " + esc(D.meeting.organizer) + "</span>" +
      '<span class="sep"></span>' +
      "<span>" + esc(data.generatedAt) + "</span>" +
      "</div>" +
      note +
      "</header>" +

      '<div class="metrics">' + metrics + "</div>" +

      '<section class="block" id="sec-overview">' +
      '<div class="block-head"><h2>会议概览</h2><span class="hint">四段式结构</span></div>' +
      '<div class="concl"><span class="idx">◎</span><span>本次评审围绕转写体验、纪要结构与会后导出三条主线展开，共确认 ' +
      data.conclusions.length +
      " 项结论、拆出 " +
      data.todos.length +
      " 项行动项；重点画面已随发言自动截图归档，可回溯到具体时间点。</span></div>" +
      "</section>" +

      '<section class="block" id="sec-topics">' +
      '<div class="block-head"><h2>议题讨论</h2><span class="hint">' + data.topics.length + " 个议题</span></div>" +
      topics +
      "</section>" +

      '<section class="block" id="sec-conclusions">' +
      '<div class="block-head"><h2>结论</h2><span class="hint">已达成一致</span></div>' +
      '<div class="concl-grid">' + conclusions + "</div>" +
      "</section>" +

      '<section class="block" id="sec-actions">' +
      '<div class="block-head"><h2>行动项</h2><span class="hint">共 ' + data.todos.length + " 项 · 含负责人与截止时间</span></div>" +
      '<div class="table-wrap"><table class="act-table">' +
      "<colgroup><col class=\"c-task\" /><col class=\"c-owner\" /><col class=\"c-due\" /><col class=\"c-status\" /></colgroup>" +
      "<thead><tr><th>任务</th><th>负责人</th><th>截止</th><th>状态</th></tr></thead>" +
      "<tbody>" + rows + "</tbody>" +
      "</table></div>" +
      "</section>" +
      "</article>" +

      /* 右：智能索引与关联资源 */
      '<aside class="poster-side">' +
      '<div class="card side-card">' +
      "<h3>关键词索引</h3>" +
      '<div class="kw-cloud">' + keywords + "</div>" +
      "</div>" +
      '<div class="card side-card" id="sec-shots">' +
      '<h3>重点截图 · ' + data.highlights.length + " 张</h3>" +
      '<div style="margin-top:12px">' + shots + "</div>" +
      "</div>" +
      '<div class="card side-card">' +
      "<h3>关键录音片段</h3>" +
      '<div style="margin-top:8px">' + clips + "</div>" +
      "</div>" +
      '<div class="card side-card">' +
      "<h3>关联资源</h3>" +
      '<div style="margin-top:8px">' + attaches + "</div>" +
      "</div>" +
      "</aside>"
    );
  }

  /* ---------------- 导出 Markdown ---------------- */
  function markdown(data) {
    var L = [];
    L.push("# " + D.meeting.title + " · 会议纪要");
    L.push("");
    L.push("> " + D.meeting.subtitle + " ｜ 主持人 " + D.meeting.organizer);
    L.push("> 生成时间：" + data.generatedAt + (data.live ? "" : "（示例数据）"));
    L.push("");
    L.push("## 一、会议概览");
    L.push("");
    L.push("- 会议时长：" + data.duration);
    L.push("- 参会人数：" + D.participants.length + " 人（" + D.participants.map(function (p) { return p.name; }).join("、") + "）");
    L.push("- 转写条数：" + data.segCount + " 条");
    L.push("- 重点截图：" + data.hlCount + " 张");
    L.push("- 行动项：" + data.todos.length + " 项");
    L.push("");
    L.push("## 二、议题讨论");
    data.topics.forEach(function (t) {
      L.push("");
      L.push("### " + t.title);
      t.points.forEach(function (p) {
        L.push("- " + p);
      });
      L.push("");
      L.push("**结论：** " + t.conclusion);
    });
    L.push("");
    L.push("## 三、结论");
    L.push("");
    data.conclusions.forEach(function (c, i) {
      L.push(i + 1 + ". " + c);
    });
    L.push("");
    L.push("## 四、行动项");
    L.push("");
    L.push("| 任务 | 负责人 | 截止 | 状态 |");
    L.push("| --- | --- | --- | --- |");
    data.todos.forEach(function (t) {
      L.push("| " + t.task + " | " + t.owner + " | " + t.due + " | " + t.status + " |");
    });
    L.push("");
    L.push("## 五、重点截图与时间点");
    L.push("");
    data.highlights.forEach(function (h) {
      L.push("- `" + clock(h.mt) + "` " + h.speaker + "：" + h.text + "（" + h.tag + "）");
    });
    L.push("");
    L.push("## 六、关键词");
    L.push("");
    L.push(data.keywords.map(function (k) { return k.word + "(" + k.count + ")"; }).join("、"));
    L.push("");
    L.push("---");
    L.push("");
    L.push("_由「会议记录器」插件原型生成 · 转写与纪要为演示数据_");
    L.push("");
    return L.join("\n");
  }

  return {
    $: $,
    el: el,
    esc: esc,
    clock: clock,
    speaker: speaker,
    speakerByName: speakerByName,
    statusTone: statusTone,
    shot: shot,
    slideStage: slideStage,
    transcriptLine: transcriptLine,
    summaryCard: summaryCard,
    conclusionItem: conclusionItem,
    todoItem: todoItem,
    highlightItem: highlightItem,
    posterHTML: posterHTML,
    markdown: markdown,
  };
})();
