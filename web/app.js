/* CutLog 前端：播放、定格标注、意见录入、侧边栏 */
(() => {
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));
  const video = $("#video");
  const canvas = $("#draw");
  const ctx = canvas.getContext("2d");

  const S = {
    info: null,          // 当前视频（后端 /api/open 返回）
    vid: null,           // 后端注册 id；拖入但没找到原文件时为 null（用浏览器截帧）
    name: "", version: "v1",
    fps: 30,
    comments: [],
    inT: null, outT: null,
    composing: false,
    scope: "单点",
    tStart: 0,
    category: "", priority: "建议",
    tool: "ellipse", color: "#ff2d2d", width: 5,
    shapes: [], drawing: null,
    bg: null, frameId: null, frameSource: null, frameReq: 0,
    cfg: { categories: ["文案", "画面", "配音", "字幕", "节奏", "音乐"], priorities: ["必改", "建议"] },
    pollTimer: null,
    round: null,         // 「这一版看完了」的进度（/api/round）
  };

  // ---------- 工具 ----------
  const api = async (path, body) => {
    const r = await fetch(path, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || j.error) throw new Error(j.error || r.statusText);
    return j;
  };
  const fmt = (t) => {
    t = Math.max(0, t || 0);
    const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t - h * 3600 - m * 60;
    const ss = s.toFixed(2).padStart(5, "0");
    return (h ? h + ":" + String(m).padStart(2, "0") : String(m).padStart(2, "0")) + ":" + ss;
  };
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  let toastTimer;
  const toast = (msg, err) => {
    const t = $("#toast");
    t.textContent = msg; t.className = "toast" + (err ? " err" : "");
    clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add("hidden"), err ? 5000 : 2200);
  };
  const typing = () => ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);

  // ---------- 状态 / 飞书 ----------
  async function loadState() {
    try {
      const st = await api("/api/state?auth=1");
      S.cfg = st;
      const chip = $("#feishuChip");
      const fs = st.feishu;
      if (!fs.enabled) { chip.textContent = "飞书：已关闭（只存本地）"; chip.className = "chip"; }
      else if (!fs.cli) { chip.textContent = "飞书：未安装 lark-cli（只存本地）"; chip.className = "chip"; }
      else if (fs.auth && !fs.auth.ok) { chip.textContent = "飞书：未登录"; chip.className = "chip err"; chip.title = fs.auth.message || ""; }
      else if (!fs.ready) { chip.textContent = "飞书：首次保存时自动建表"; chip.className = "chip warn"; }
      else { chip.textContent = "飞书：已连接"; chip.className = "chip ok"; }
      if (fs.url) chip.href = fs.url; else chip.removeAttribute("href");
      if (!st.ffmpeg) toast("没找到 ffmpeg，将用浏览器截帧", true);
    } catch (e) { $("#feishuChip").textContent = "后端未连接"; $("#feishuChip").className = "chip err"; }
    renderChips();
  }

  // ---------- 打开视频 ----------
  function sessionKey(path) { return "spt:" + path; }
  function applyInfo(info, src) {
    S.info = info; S.vid = info.vid || null; S.fps = info.fps || 30;
    const saved = info.path ? JSON.parse(localStorage.getItem(sessionKey(info.path)) || "null") : null;
    S.name = saved?.name || info.video_name;
    S.version = saved?.version || info.version || "v1";
    $("#videoName").value = S.name; $("#version").value = S.version;
    S.inT = S.outT = null;
    cancelCompose();
    video.src = src || info.url;
    video.load();
    $("#empty").classList.add("hidden");
    document.title = "CutLog · " + S.name;
    loadComments(); loadSession();
  }
  async function loadSession() {
    const el = $("#projectDir");
    try {
      const r = await api("/api/session?video=" + encodeURIComponent(S.name) + "&version=" + encodeURIComponent(S.version));
      showProject(r);
    } catch (e) { el.value = ""; }
  }
  function showProject(r) {
    const el = $("#projectDir");
    el.value = r.display || r.project_dir || "";
    el.classList.toggle("set", !!r.project_dir);
    el.classList.toggle("warn", !!r.project_dir && !r.under_root);
    el.title = r.project_dir
      ? (r.under_root ? "Agent 会在这个工程里改片" : "不在 " + r.root + " 下：Agent 不会领这条视频的意见")
        + (r.inherited_from ? "（沿用 " + r.inherited_from + " 的工程目录）" : "")
      : "设置后，Agent 才会领这条视频的意见去改（需在 " + r.root + " 下）";
  }
  $("#btnPickDir").onclick = async () => {
    if (!S.info) return toast("先打开一个视频");
    try {
      const p = await api("/api/pick_dir", {});
      if (p.cancel) return;
      const r = await api("/api/session", { video_name: S.name, version: S.version, project_dir: p.path });
      showProject(r);
      toast(r.under_root ? "已设置工程目录" : "已设置，但不在 " + r.root + " 下，Agent 不会领这条视频的意见", !r.under_root);
      loadComments();
    } catch (e) { toast(e.message, true); }
  };
  async function pick() {
    try {
      const info = await api("/api/pick", {});
      if (info.cancel) return;
      applyInfo(info);
    } catch (e) { toast("打开失败：" + e.message, true); }
  }
  async function openDropped(file) {
    if (!file.type.startsWith("video/") && !/\.(mp4|mov|m4v|webm|mkv)$/i.test(file.name)) return toast("不是视频文件", true);
    try {
      const info = await api("/api/resolve", { name: file.name, size: file.size });
      if (info.vid) return applyInfo(info);
    } catch (e) { /* 走浏览器兜底 */ }
    const stem = file.name.replace(/\.[^.]+$/, "");
    const m = stem.match(/[_\-\s.（(]*(?:v|V|ver|版本)\s*(\d+(?:\.\d+)?)[)）]?$/);
    const ok = m && m.index > 0;
    applyInfo({ vid: null, path: null, name: file.name, video_name: ok ? stem.slice(0, m.index) : stem, version: ok ? "v" + m[1] : "v1", fps: 30 },
      URL.createObjectURL(file));
    toast("没找到原文件路径：截图改用浏览器截帧（仍是原分辨率）");
  }
  function onSessionEdit() {
    const n = $("#videoName").value.trim(), v = $("#version").value.trim() || "v1";
    if (!S.info || (n === S.name && v === S.version)) return;
    S.name = n || S.info.video_name; S.version = v;
    if (S.info.path) localStorage.setItem(sessionKey(S.info.path), JSON.stringify({ name: S.name, version: S.version }));
    document.title = "CutLog · " + S.name;
    loadComments(); loadSession();
  }

  // ---------- 意见列表 ----------
  const STATUS_CLS = { "待改": "todo", "处理中": "doing", "已改": "done", "需确认": "ask", "已确认": "ok" };
  async function loadComments() {
    if (!S.info) return;
    try {
      S.comments = await api("/api/comments?video=" + encodeURIComponent(S.name) + "&version=" + encodeURIComponent(S.version));
    } catch (e) { S.comments = []; }
    renderList(); renderTimeline(); schedulePoll(); loadRound();
  }

  // ---------- 这一版看完了 → 渲染新版本 ----------
  const q = () => "?video=" + encodeURIComponent(S.name) + "&version=" + encodeURIComponent(S.version);
  async function loadRound() {
    if (!S.info) return;
    const key = S.name + "\n" + S.version;
    try {
      const r = await api("/api/round" + q());
      if (key !== S.name + "\n" + S.version) return; // 期间切了视频
      const changed = JSON.stringify(r) !== JSON.stringify(S.round);
      S.round = r;
      if (changed) { renderRound(); renderList(); }
    } catch (e) { S.round = null; renderRound(); }
  }
  function renderRound() {
    const bar = $("#roundBar"), r = S.round;
    if (!S.info || !r || !r.count) { bar.classList.add("hidden"); return; }
    bar.classList.remove("hidden");
    const nv = r.new_version || "新版本";
    const asks = r.asks ? `<span class="muted">· ${r.asks} 条需确认，没改</span>` : "";
    const open = (o) => `<a class="btn small-text" href="/?path=${encodeURIComponent(o.output)}" title="${esc(o.output)}">打开 ${esc(o.version)}</a>`;
    let h;
    if (r.state === "open") {
      h = `<button class="btn primary small-text" data-op="close">这一版看完了</button>
        <span class="muted">点了以后，AI 改完这一版的意见就渲染 ${esc(nv)}；不点只改代码、不渲染</span>`;
    } else if (r.state === "waiting") {
      h = `<span class="rs wait">已提交 · ${r.remaining ? `还剩 ${r.remaining} 条在改，改完自动渲染 ${esc(nv)}` : `等 AI 领渲染任务（5 分钟内）`}</span>${asks}`;
    } else if (r.state === "rendering") {
      h = `<span class="rs doing">正在渲染 ${esc(nv)}…</span>${asks}`;
    } else if (r.state === "done" && r.last) {
      h = `<span class="rs ok">已出 ${esc(r.last.version)}</span>${open(r.last)}
        <button class="btn ghost small-text" data-op="close" title="这一版又改了东西，再渲染一版">再出一版</button>${asks}`;
    } else {
      h = `<span class="rs err">渲染 ${esc(nv)} 没成功${r.note ? "：" + esc(r.note) : ""}</span>
        <button class="btn small-text" data-op="close">重新渲染</button>${r.last ? open(r.last) : ""}`;
    }
    bar.innerHTML = h;
  }
  $("#roundBar").addEventListener("click", async (e) => {
    if (e.target.dataset.op !== "close") return;
    try {
      const r = await api("/api/round/close", { video_name: S.name, version: S.version });
      S.round = r; renderRound(); renderList();
      toast(r.remaining ? `已提交：AI 改完剩下 ${r.remaining} 条就渲染 ${r.new_version || "新版本"}` : `已提交：AI 5 分钟内开始渲染 ${r.new_version || "新版本"}`);
    } catch (err) { toast(err.message, true); }
  });
  // 已改的意见有没有进新版本：在上次渲染的名单里、且渲染之后没再改过
  function renderedIn(c) {
    const last = S.round?.last;
    if (!last || !last.included.includes(c.id)) return null;
    const t = Number(c.processed_at);
    return t && last.finished_ms && t > last.finished_ms ? null : last.version;
  }
  // 从飞书拉回 Agent 的处理状态和备注（AI 改完会写回表里）
  let pulling = false;
  async function pullStatus() {
    if (pulling || !S.info || S.composing || !S.comments.some((c) => c.sync?.record_id)) return;
    pulling = true;
    try {
      const items = await api("/api/comments/pull?video=" + encodeURIComponent(S.name) + "&version=" + encodeURIComponent(S.version));
      const sig = (xs) => JSON.stringify(xs.map((c) => [c.id, c.status, c.agent_note]));
      if (sig(items) !== sig(S.comments)) { S.comments = items; renderList(); }
    } catch (e) { /* 下次再拉 */ }
    finally { pulling = false; }
    loadRound();
  }
  setInterval(() => { if (!document.hidden) pullStatus(); }, 20000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) pullStatus(); });
  let hadPending = false;
  function schedulePoll() {
    clearTimeout(S.pollTimer);
    const pending = S.comments.some((c) => c.sync?.state === "pending");
    if (pending) S.pollTimer = setTimeout(loadComments, 2000);
    else if (hadPending) loadState(); // 首次建表后刷新飞书状态和链接
    if (!pending && !hadPending) pullStatus();
    hadPending = pending;
  }
  function sortedComments() {
    return [...S.comments].sort((a, b) => (a.scope === "全局") - (b.scope === "全局") || a.t_start - b.t_start);
  }
  function renderList() {
    const list = $("#list");
    $("#count").textContent = S.comments.length;
    const n = { ok: 0, pending: 0, error: 0 };
    S.comments.forEach((c) => { const k = c.sync?.state; if (k in n) n[k]++; });
    const anySync = n.ok + n.pending + n.error > 0;
    $("#syncSummary").textContent = !S.comments.length ? "" : !anySync ? "只存本地"
      : `已同步 ${n.ok}` + (n.pending ? ` · 同步中 ${n.pending}` : "") + (n.error ? ` · 失败 ${n.error}` : "");
    if (!S.comments.length) { list.innerHTML = '<div class="muted pad">还没有意见。按 <kbd>M</kbd> 开始。</div>'; return; }
    list.innerHTML = sortedComments().map((c) => {
      const st = c.sync?.state || "off";
      const title = { ok: "已写入飞书", pending: "同步中…", error: "同步失败", off: "只存本地" }[st] || st;
      return `<div class="item${S.editing?.id === c.id ? " editing" : ""} st-${STATUS_CLS[c.status || "待改"]}" data-id="${c.id}">
        <div class="meta">
          <span class="ts">${esc(c.timestamp)}</span>
          <span class="badge">${esc(c.scope)}</span>
          ${c.category ? `<span class="badge">${esc(c.category)}</span>` : ""}
          <span class="badge ${c.priority === "必改" ? "must" : "suggest"}">${esc(c.priority)}</span>
          <span class="badge st ${STATUS_CLS[c.status || "待改"] || ""}">${esc(c.status || "待改")}</span>
          ${["已改", "已确认"].includes(c.status) ? (renderedIn(c)
            ? `<span class="badge rendered" title="这条的修改已经渲染进 ${esc(renderedIn(c))}">已进 ${esc(renderedIn(c))}</span>`
            : '<span class="badge unrendered" title="代码已改，还没渲染新版本">未渲染</span>') : ""}
          <span class="sync ${st}" title="${esc(title)}"></span>
        </div>
        ${c.marked ? `<img class="thumb" src="${c.marked}" loading="lazy">` : ""}
        <div class="text">${esc(c.text) || '<span class="muted">（无文字）</span>'}</div>
        ${c.agent_note ? `<div class="agentnote"><b>AI：</b>${esc(c.agent_note)}</div>` : ""}
        ${st === "error" ? `<div class="err">${esc(c.sync.error)}</div>` : ""}
        <div class="ops">
          ${st === "error" ? '<button data-op="retry">重试同步</button>' : ""}
          ${c.status === "已改" ? '<button data-op="st" data-v="已确认">确认改好了</button>' : ""}
          ${["已改", "需确认", "已确认"].includes(c.status) ? '<button data-op="st" data-v="待改">退回重改</button>' : ""}
          <button data-op="edit">编辑</button>
          <button data-op="del">删除</button>
        </div>
      </div>`;
    }).join("");
  }
  $("#list").addEventListener("click", async (e) => {
    const item = e.target.closest(".item"); if (!item) return;
    const c = S.comments.find((x) => x.id === item.dataset.id); if (!c) return;
    const op = e.target.dataset.op;
    if (op === "del") {
      if (!confirm("删除这条意见？" + (c.sync?.record_id ? "\n飞书里的记录也会一起删除。" : ""))) return;
      try {
        const r = await api("/api/comments/delete", { video_name: S.name, version: S.version, id: c.id });
        if (r.remote && r.remote.startsWith("error")) toast("本地已删，飞书删除失败：" + r.remote, true);
      } catch (err) { toast(err.message, true); }
      return loadComments();
    }
    if (op === "edit") return startEdit(c);
    if (op === "st") {
      try { await api("/api/comments/status", { video_name: S.name, version: S.version, id: c.id, status: e.target.dataset.v }); }
      catch (err) { toast(err.message, true); }
      return loadComments();
    }
    if (op === "retry") { await api("/api/comments/retry", { video_name: S.name, version: S.version, id: c.id }); return loadComments(); }
    if (e.target.classList.contains("thumb")) { $("#lbImg").src = c.marked; $("#lightbox").classList.remove("hidden"); return; }
    if (S.composing) return;
    $$(".item.active").forEach((x) => x.classList.remove("active"));
    item.classList.add("active");
    if (c.scope !== "全局") { video.pause(); video.currentTime = c.t_start; }
    if (c.scope === "片段") { S.inT = c.t_start; S.outT = c.t_end; renderInOut(); }
  });
  $("#list").addEventListener("dblclick", (e) => {
    const item = e.target.closest(".item"); if (!item || e.target.closest("button")) return;
    const c = S.comments.find((x) => x.id === item.dataset.id); if (c) startEdit(c);
  });
  $("#lightbox").onclick = () => $("#lightbox").classList.add("hidden");

  // ---------- 时间线 ----------
  const dur = () => (isFinite(video.duration) ? video.duration : 0);
  function renderTimeline() {
    const d = dur() || 1;
    $("#tlMarkers").innerHTML = S.comments.filter((c) => c.scope !== "全局").map((c) => {
      const cls = c.priority === "必改" ? "must" : "";
      const left = (c.t_start / d) * 100;
      const seg = c.scope === "片段" && c.t_end != null
        ? `<div class="seg ${cls}" style="left:${left}%;width:${Math.max(0.3, ((c.t_end - c.t_start) / d) * 100)}%"></div>` : "";
      return `<div class="mk ${cls}" style="left:${left}%" title="${esc(c.timestamp + " " + c.text)}"></div>` + seg;
    }).join("");
    renderInOut();
  }
  const segComposing = () => S.composing && S.scope === "片段";
  function renderInOut() {
    const d = dur() || 1, r = $("#tlRange");
    tl.classList.toggle("segmode", segComposing());
    if (segComposing()) {
      const [a, b] = segRange();
      r.style.display = "block";
      r.style.left = (a / d) * 100 + "%"; r.style.width = ((b - a) / d) * 100 + "%";
      $("#inout").textContent = `片段 ${fmt(a)} – ${fmt(b)}`;
    } else if (S.inT != null || S.outT != null) {
      const a = S.inT ?? 0, b = S.outT ?? dur();
      r.style.display = "block";
      r.style.left = (Math.min(a, b) / d) * 100 + "%";
      r.style.width = (Math.abs(b - a) / d) * 100 + "%";
      $("#inout").textContent = `I ${S.inT != null ? fmt(S.inT) : "—"}  O ${S.outT != null ? fmt(S.outT) : "—"}`;
    } else { r.style.display = "none"; $("#inout").textContent = ""; }
  }
  function tick() {
    const d = dur(), t = video.currentTime;
    $("#tCur").textContent = fmt(t); $("#tDur").textContent = fmt(d);
    const p = d ? (t / d) * 100 : 0;
    $("#tlPlayed").style.width = p + "%"; $("#tlHead").style.left = p + "%";
    // 只在图标真的变化时才改：播放中 requestAnimationFrame 每帧都会调 tick()，
    // 每帧重写按钮文字会把按钮里的文字节点不停替换，鼠标按下和松开之间节点被换掉，WebKit 就不触发 click（表现为播放中点暂停没反应）
    const icon = video.paused ? "▶" : "❚❚";
    if ($("#btnPlay").textContent !== icon) $("#btnPlay").textContent = icon;
  }
  video.addEventListener("timeupdate", tick);
  video.addEventListener("play", tick); video.addEventListener("pause", tick);
  video.addEventListener("loadedmetadata", () => { tick(); renderTimeline(); });
  video.addEventListener("error", () => S.info && toast("浏览器无法播放这个视频（编码不支持？可先转成 H.264 mp4）", true));
  // 只在播放时逐帧刷新进度条；暂停、播完就停下，不空转耗电
  let rafId = 0;
  const raf = () => { tick(); rafId = video.paused || video.ended ? 0 : requestAnimationFrame(raf); };
  video.addEventListener("play", () => { if (!rafId) rafId = requestAnimationFrame(raf); });
  const tl = $("#timeline");
  const seekFromEvent = (e) => {
    const r = tl.querySelector(".track").getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    if (dur()) video.currentTime = x * dur();
  };
  const timeAt = (e) => {
    const r = tl.querySelector(".track").getBoundingClientRect();
    return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * dur();
  };
  tl.addEventListener("pointerdown", (e) => {
    if (!dur()) return;
    if (segComposing()) {
      // 拖最近的一端；拖动时临时隐藏定格画面，看到实时画面
      tl.setPointerCapture(e.pointerId);
      const t0 = timeAt(e);
      const key = Math.abs(t0 - S.segA) <= Math.abs(t0 - S.segB) ? "segA" : "segB";
      $("#stage").classList.add("peek");
      const mv = (ev) => { const t = timeAt(ev); S[key] = t; video.currentTime = t; renderInOut(); renderComposeTime(); };
      mv(e);
      tl.addEventListener("pointermove", mv);
      // 触控板手势被系统打断时只有 pointercancel，没有 pointerup：两个都要收尾，不然一直停在实时画面
      const end = () => {
        tl.removeEventListener("pointermove", mv);
        tl.removeEventListener("pointerup", end); tl.removeEventListener("pointercancel", end);
        $("#stage").classList.remove("peek");
      };
      tl.addEventListener("pointerup", end); tl.addEventListener("pointercancel", end);
      return;
    }
    if (S.composing && S.scope !== "全局") return;
    tl.setPointerCapture(e.pointerId); seekFromEvent(e);
    const mv = (ev) => seekFromEvent(ev);
    tl.addEventListener("pointermove", mv);
    const end = () => {
      tl.removeEventListener("pointermove", mv);
      tl.removeEventListener("pointerup", end); tl.removeEventListener("pointercancel", end);
    };
    tl.addEventListener("pointerup", end); tl.addEventListener("pointercancel", end);
  });

  // ---------- 播放控制 ----------
  const togglePlay = () => {
    if (!S.info) return;
    if (video.paused || video.ended) video.play().catch((e) => toast("无法播放：" + e.message, true));
    else video.pause();
  };
  const step = (sec) => { if (!S.info) return; video.currentTime = Math.min(dur(), Math.max(0, video.currentTime + sec)); };
  const frameStep = (n) => { video.pause(); step(n / S.fps); };
  $("#btnPlay").onclick = togglePlay;
  $("#btnPrevF").onclick = () => frameStep(-1);
  $("#btnNextF").onclick = () => frameStep(1);
  $("#speed").onchange = (e) => { video.playbackRate = +e.target.value; e.target.blur(); };
  // 按钮不抢焦点：否则空格会先被我们处理、再触发一次按钮（Safari 下表现为播放/暂停互相抵消）
  document.addEventListener("mousedown", (e) => { if (e.target.closest("button")) e.preventDefault(); });
  document.addEventListener("keyup", (e) => { if (e.key === " " && e.target.closest?.("button")) e.preventDefault(); });
  $("#btnMute").onclick = () => { video.muted = !video.muted; $("#btnMute").textContent = video.muted ? "🔇" : "🔊"; };
  video.addEventListener("click", togglePlay);

  // ---------- 记意见 ----------
  function renderChips() {
    $("#catChips").innerHTML = S.cfg.categories.map((c) => `<button data-v="${c}" class="${S.category === c ? "on" : ""}">${c}</button>`).join("");
    $("#priChips").innerHTML = S.cfg.priorities.map((p) =>
      `<button data-v="${p}" class="${p === "必改" ? "must" : "suggest"} ${S.priority === p ? "on" : ""}">${p}</button>`).join("");
    $$("#scopeSeg button").forEach((b) => b.classList.toggle("on", b.dataset.v === S.scope));
    renderComposeTime();
  }
  $("#catChips").onclick = (e) => { const v = e.target.dataset.v; if (!v) return; S.category = S.category === v ? "" : v; renderChips(); $("#cText").focus(); };
  $("#priChips").onclick = (e) => { const v = e.target.dataset.v; if (!v) return; S.priority = v; renderChips(); $("#cText").focus(); };
  $("#scopeSeg").onclick = (e) => { const v = e.target.dataset.v; if (v) setScope(v); $("#cText").focus(); };

  function segRange() {
    let a = S.segA ?? S.inT ?? S.tStart, b = S.segB ?? S.outT ?? S.tStart;
    if (a > b) [a, b] = [b, a];
    return [a, b];
  }
  function initSeg() {
    if (S.segA != null) return;
    if (S.inT != null && S.outT != null) { S.segA = S.inT; S.segB = S.outT; }
    else { S.segA = S.tStart; S.segB = Math.min(dur() || S.tStart + 3, S.tStart + 3); }
  }
  const parseTime = (s) => {
    s = String(s).trim().replace("：", ":");
    if (!s) return NaN;
    return s.split(":").reduce((acc, p) => acc * 60 + parseFloat(p), 0);
  };
  ["segA", "segB"].forEach((k) => {
    const el = $("#" + k);
    el.addEventListener("change", () => {
      const t = parseTime(el.value);
      if (isFinite(t)) { S[k] = Math.min(dur() || t, Math.max(0, t)); }
      renderInOut(); renderComposeTime();
    });
    el.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); el.blur(); } });
  });
  function renderComposeTime() {
    const el = $("#cTime");
    if (!S.composing) return (el.textContent = "");
    if (S.scope === "全局") el.textContent = "整条视频";
    else if (S.scope === "片段") {
      const [a, b] = segRange();
      el.textContent = "时长 " + (b - a).toFixed(2) + " 秒";
      if (document.activeElement !== $("#segA")) $("#segA").value = fmt(a);
      if (document.activeElement !== $("#segB")) $("#segB").value = fmt(b);
    }
    else el.textContent = fmt(S.tStart);
    $("#segEdit").classList.toggle("hidden", !segComposing());
  }

  // 编辑已保存的意见：回到那一帧，带出原来的标注和文字
  async function startEdit(c) {
    if (!S.info) return;
    if (S.composing) return toast("先保存或取消正在写的意见", true);
    const frameId = c.frame ? decodeURIComponent(c.frame).split("/").pop().replace(/\.png$/, "") : null;
    S.editing = { id: c.id, frameId, shapesJSON: JSON.stringify(c.shapes || []) };
    S.composing = true; S.drawing = null;
    S.scope = c.scope; S.tStart = c.t_start;
    S.segA = c.scope === "片段" ? c.t_start : null; S.segB = c.scope === "片段" ? c.t_end : null;
    S.category = c.category || ""; S.priority = c.priority || "建议";
    $("#cText").value = c.text || "";
    $("#composer").classList.remove("hidden"); $("#composer").classList.add("editing");
    $("#cTitle").classList.remove("hidden"); $("#cTitle").textContent = "编辑意见 · " + c.timestamp;
    $("#cSave").textContent = "保存修改 ⌘↩";
    video.pause();
    if (c.scope !== "全局") video.currentTime = c.t_start;
    hideFreeze();
    S.shapes = JSON.parse(S.editing.shapesJSON);
    if (c.scope !== "全局" && c.frame) {
      const req = ++S.frameReq;
      const img = new Image();
      img.onload = () => {
        if (req !== S.frameReq || !S.editing) return;
        S.bg = img; S.frameId = frameId; S.frameSource = c.frame_source;
        showCanvas(img.naturalWidth, img.naturalHeight);
        $("#frameInfo").textContent = `${img.naturalWidth}×${img.naturalHeight} · 编辑 · ${c.timestamp}`;
      };
      img.src = c.frame;
    }
    renderChips(); renderInOut(); renderList();
    setTimeout(() => $("#cText").focus(), 0);
  }

  function startCompose(scope) {
    if (!S.info) return toast("先打开一个视频");
    if (S.composing) return $("#cText").focus();
    S.composing = true; S.shapes = []; S.drawing = null; S.text = "";
    S.segA = S.segB = null;
    S.priority = "建议";
    $("#cText").value = "";
    $("#composer").classList.remove("hidden");
    setScope(scope || (S.inT != null && S.outT != null ? "片段" : "单点"), true);
    setTimeout(() => $("#cText").focus(), 0);
  }
  function setScope(scope, initial) {
    const wasGlobal = S.scope === "全局" || initial;
    S.scope = scope;
    if (scope === "全局") hideFreeze();
    else if (wasGlobal || canvas.classList.contains("hidden")) freeze();
    if (scope === "片段") initSeg();
    renderChips(); renderInOut();
  }

  // 定格：先用浏览器画面秒开，再换成 ffmpeg 截的原分辨率帧
  async function freeze() {
    video.pause();
    S.tStart = video.currentTime;
    const req = ++S.frameReq;
    const w = video.videoWidth, h = video.videoHeight;
    if (!w) return;
    const tmp = document.createElement("canvas");
    tmp.width = w; tmp.height = h;
    tmp.getContext("2d").drawImage(video, 0, 0, w, h);
    S.bg = tmp; S.frameId = null; S.frameSource = null;
    showCanvas(w, h);
    $("#frameInfo").textContent = `${w}×${h} · 截帧中…`;
    try {
      const body = { video_name: S.name, version: S.version, vid: S.vid, t: S.tStart };
      if (!S.vid) body.data_url = tmp.toDataURL("image/png");
      const r = await api("/api/frame", body);
      if (req !== S.frameReq || !S.composing) return;
      S.frameId = r.frame_id; S.frameSource = r.source;
      if (r.source === "ffmpeg") {
        const img = new Image();
        img.onload = () => {
          if (req !== S.frameReq) return;
          S.bg = img; showCanvas(img.naturalWidth, img.naturalHeight);
          $("#frameInfo").textContent = `${img.naturalWidth}×${img.naturalHeight} · ffmpeg 原帧 · ${fmt(S.tStart)}`;
        };
        img.src = r.url;
      } else $("#frameInfo").textContent = `${w}×${h} · 浏览器截帧 · ${fmt(S.tStart)}`;
    } catch (e) {
      $("#frameInfo").textContent = `${w}×${h} · 截帧失败，用浏览器画面`;
      toast("ffmpeg 截帧失败：" + e.message, true);
      try { // 兜底：用浏览器画面落盘
        const r = await api("/api/frame", { video_name: S.name, version: S.version, data_url: tmp.toDataURL("image/png") });
        if (req === S.frameReq) { S.frameId = r.frame_id; S.frameSource = r.source; }
      } catch (_) {}
    }
    renderChips();
  }
  function showCanvas(w, h) {
    canvas.width = w; canvas.height = h;
    canvas.classList.remove("hidden"); $("#toolbar").classList.remove("hidden");
    fitCanvas(); redraw();
  }
  function hideFreeze() {
    S.frameReq++;
    canvas.classList.add("hidden"); $("#toolbar").classList.add("hidden");
    S.bg = null; S.frameId = null; S.shapes = [];
  }
  function fitCanvas() {
    if (canvas.classList.contains("hidden")) return;
    const st = $("#stage").getBoundingClientRect();
    const k = Math.min(st.width / canvas.width, st.height / canvas.height);
    canvas.style.width = canvas.width * k + "px"; canvas.style.height = canvas.height * k + "px";
  }
  window.addEventListener("resize", fitCanvas);

  function cancelCompose() {
    const wasEditing = !!S.editing;
    S.editing = null;
    $("#composer").classList.remove("editing"); $("#cTitle").classList.add("hidden");
    $("#cSave").textContent = "保存 ⌘↩";
    if (wasEditing) renderList();
    S.composing = false; // 片段起止保留，方便取消后重来
    $("#composer").classList.add("hidden");
    $("#stage").classList.remove("peek");
    hideFreeze(); renderChips(); renderInOut();
    if (document.activeElement === $("#cText")) $("#cText").blur();
  }

  async function saveCompose() {
    if (!S.composing) return;
    if (["segA", "segB"].includes(document.activeElement?.id)) document.activeElement.blur(); // 先提交正在输入的起止时间
    const text = $("#cText").value.trim();
    if (!text && !S.shapes.length) { toast("写点意见再保存", true); return $("#cText").focus(); }
    const btn = $("#cSave"); btn.disabled = true;
    try {
      const body = {
        video_name: S.name, version: S.version, vid: S.vid, video_path: S.info.path || "",
        scope: S.scope, category: S.category, priority: S.priority, text,
      };
      if (S.scope === "全局") body.t_start = 0;
      else if (S.scope === "片段") { const [a, b] = segRange(); body.t_start = a; body.t_end = b; }
      else body.t_start = S.tStart;
      if (S.scope !== "全局") {
        if (!S.bg) throw new Error("画面还没加载好，稍等再保存");
        if (!S.frameId) { // 截帧还没回来就保存：用当前画面落盘
          const r = await api("/api/frame", { video_name: S.name, version: S.version, data_url: S.bg.toDataURL ? S.bg.toDataURL("image/png") : exportPNG() });
          S.frameId = r.frame_id; S.frameSource = r.source;
        }
        body.frame_id = S.frameId; body.frame_source = S.frameSource;
        body.shapes = S.shapes;
        body.marked_data_url = exportPNG(true);
      }
      if (S.editing) {
        body.id = S.editing.id;
        // 只有画面或标注变了才重新上传标注图
        const imgChanged = S.scope !== "全局" && (S.frameId !== S.editing.frameId || JSON.stringify(S.shapes) !== S.editing.shapesJSON);
        if (!imgChanged) { delete body.marked_data_url; delete body.shapes; delete body.frame_id; }
        await api("/api/comments/update", body);
      } else await api("/api/comments", body);
      const wasEdit = !!S.editing;
      if (S.scope === "片段") { S.inT = S.outT = null; }
      cancelCompose();
      toast(wasEdit ? "已修改" : "已保存");
      loadComments();
    } catch (e) { toast("保存失败：" + e.message, true); }
    finally { btn.disabled = false; }
  }
  $("#cSave").onclick = saveCompose;
  $("#cCancel").onclick = cancelCompose;
  $("#btnMark").onclick = () => startCompose();
  $("#btnGlobal").onclick = () => startCompose("全局");

  // ---------- 标注 ----------
  const lw = (s, W, H) => (s.w / 1000) * Math.max(W, H);
  function drawShape(c, s, W, H) {
    const L = lw(s, W, H);
    c.save();
    c.strokeStyle = s.color; c.fillStyle = s.color; c.lineWidth = L;
    c.lineCap = "round"; c.lineJoin = "round";
    c.shadowColor = "rgba(0,0,0,.45)"; c.shadowBlur = L * 0.8;
    const P = s.pts.map(([x, y]) => [x * W, y * H]);
    const [a, b] = [P[0], P[P.length - 1]];
    c.beginPath();
    if (s.type === "rect") c.rect(Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.abs(b[0] - a[0]), Math.abs(b[1] - a[1]));
    else if (s.type === "ellipse") c.ellipse((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, Math.abs(b[0] - a[0]) / 2, Math.abs(b[1] - a[1]) / 2, 0, 0, Math.PI * 2);
    else if (s.type === "pen") { c.moveTo(...P[0]); P.slice(1).forEach((p) => c.lineTo(...p)); }
    else if (s.type === "arrow") {
      const ang = Math.atan2(b[1] - a[1], b[0] - a[0]), head = L * 4.2;
      const bx = b[0] - Math.cos(ang) * head * 0.8, by = b[1] - Math.sin(ang) * head * 0.8;
      c.moveTo(...a); c.lineTo(bx, by); c.stroke();
      c.beginPath();
      c.moveTo(...b);
      c.lineTo(b[0] - head * Math.cos(ang - 0.45), b[1] - head * Math.sin(ang - 0.45));
      c.lineTo(b[0] - head * Math.cos(ang + 0.45), b[1] - head * Math.sin(ang + 0.45));
      c.closePath(); c.fill();
      c.restore(); return;
    }
    c.stroke(); c.restore();
  }
  function paint(c, W, H) {
    if (S.bg) c.drawImage(S.bg, 0, 0, W, H);
    S.shapes.forEach((s) => drawShape(c, s, W, H));
    if (S.drawing) drawShape(c, S.drawing, W, H);
  }
  function redraw() { ctx.clearRect(0, 0, canvas.width, canvas.height); paint(ctx, canvas.width, canvas.height); }
  function exportPNG() {
    const W = S.bg.naturalWidth || S.bg.width, H = S.bg.naturalHeight || S.bg.height;
    const out = document.createElement("canvas"); out.width = W; out.height = H;
    paint(out.getContext("2d"), W, H);
    return out.toDataURL("image/png");
  }
  const norm = (e) => {
    const r = canvas.getBoundingClientRect();
    return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))];
  };
  canvas.addEventListener("pointerdown", (e) => {
    if (!S.composing) return;
    canvas.setPointerCapture(e.pointerId);
    const p = norm(e);
    S.drawing = { type: S.tool, color: S.color, w: S.width, pts: [p, p] };
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!S.drawing) return;
    const p = norm(e);
    if (S.drawing.type === "pen") S.drawing.pts.push(p); else S.drawing.pts[1] = p;
    redraw();
  });
  const endDraw = () => {
    const d = S.drawing; if (!d) return;
    S.drawing = null;
    const [a, b] = [d.pts[0], d.pts[d.pts.length - 1]];
    const big = d.type === "pen" ? d.pts.length > 2 : Math.hypot(b[0] - a[0], b[1] - a[1]) > 0.008;
    if (big) S.shapes.push(d);
    redraw();
  };
  canvas.addEventListener("pointerup", endDraw);
  canvas.addEventListener("pointercancel", endDraw);

  function setTool(t) { S.tool = t; $$("#tools button").forEach((b) => b.classList.toggle("on", b.dataset.tool === t)); }
  function setColor(c) { S.color = c; $$("#colors button").forEach((b) => b.classList.toggle("on", b.dataset.color === c)); }
  function setWidth(w) { S.width = w; $$("#widths button").forEach((b) => b.classList.toggle("on", +b.dataset.width === w)); }
  const undo = () => { S.shapes.pop(); redraw(); };
  $("#tools").onclick = (e) => { const b = e.target.closest("button"); if (b) setTool(b.dataset.tool); };
  $("#colors").onclick = (e) => { const b = e.target.closest("button"); if (b) setColor(b.dataset.color); };
  $("#widths").onclick = (e) => { const b = e.target.closest("button"); if (b) setWidth(+b.dataset.width); };
  $("#btnUndo").onclick = undo;
  $("#btnClear").onclick = () => { S.shapes = []; redraw(); };
  setTool("ellipse"); setColor("#ff2d2d"); setWidth(5);

  // ---------- 快捷键 ----------
  document.addEventListener("keydown", (e) => {
    const k = e.key, meta = e.metaKey || e.ctrlKey;
    if (k === "Escape") {
      if (!$("#help").classList.contains("hidden")) return $("#help").classList.add("hidden");
      if (!$("#lightbox").classList.contains("hidden")) return $("#lightbox").classList.add("hidden");
      if (S.composing) return cancelCompose();
      if (typing()) return document.activeElement.blur();
      S.inT = S.outT = null; return renderInOut();
    }
    if (meta && k === "Enter") { e.preventDefault(); return saveCompose(); }
    if (typing()) return;
    if (meta && k.toLowerCase() === "z" && S.composing) { e.preventDefault(); return undo(); }
    if (meta || e.altKey) return;
    const lk = k.toLowerCase();
    if (S.composing && S.scope !== "全局") {
      const tools = { e: "ellipse", r: "rect", a: "arrow", p: "pen" };
      if (tools[lk]) return setTool(tools[lk]);
      if (S.scope === "片段" && (lk === "i" || lk === "o")) {
        S[lk === "i" ? "segA" : "segB"] = video.currentTime; renderInOut(); return renderComposeTime();
      }
      if (k === "Enter") { e.preventDefault(); return $("#cText").focus(); }
      if (lk === "m") return $("#cText").focus();
      return;
    }
    if (k === " ") { e.preventDefault(); if (document.activeElement?.tagName === "BUTTON") document.activeElement.blur(); return togglePlay(); }
    if (k === "ArrowLeft") { e.preventDefault(); return step(e.shiftKey ? -5 : -1); }
    if (k === "ArrowRight") { e.preventDefault(); return step(e.shiftKey ? 5 : 1); }
    if (k === ",") return frameStep(-1);
    if (k === ".") return frameStep(1);
    if (lk === "m") { e.preventDefault(); return startCompose(); }
    if (lk === "g") { e.preventDefault(); return startCompose("全局"); }
    if (lk === "i" && S.info) { S.inT = video.currentTime; renderInOut(); renderComposeTime(); return toast("片段起点 " + fmt(S.inT)); }
    if (lk === "o" && S.info) { S.outT = video.currentTime; renderInOut(); renderComposeTime(); return toast("片段终点 " + fmt(S.outT)); }
    if (lk === "x") { S.inT = S.outT = null; return renderInOut(); }
    if (k === "?") return $("#help").classList.remove("hidden");
  });

  // ---------- 拖入 / 按钮 ----------
  let dragDepth = 0;
  window.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; $("#dropHint").classList.remove("hidden"); });
  window.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("#dropHint").classList.add("hidden"); } });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => {
    e.preventDefault(); dragDepth = 0; $("#dropHint").classList.add("hidden");
    const f = e.dataTransfer.files[0]; if (f) openDropped(f);
  });
  $("#btnPick").onclick = pick; $("#btnPick2").onclick = pick;

  // ---------- 审片报告 ----------
  const reportQuery = () => "video=" + encodeURIComponent(S.name) + "&version=" + encodeURIComponent(S.version);
  $("#btnPreview").onclick = () => { if (!S.info) return toast("先打开一个视频"); window.open("/report?" + reportQuery(), "_blank"); };
  $("#btnPdf").onclick = async () => {
    if (!S.info) return toast("先打开一个视频");
    if (!S.comments.length) return toast("这个版本还没有意见", true);
    const btn = $("#btnPdf"); btn.disabled = true; btn.textContent = "生成中…";
    try {
      const r = await api("/api/report/pdf", { video_name: S.name, version: S.version });
      if (r.fallback) { window.open(r.fallback, "_blank"); toast("没找到 Chrome：已打开报告页，在打印对话框里选「存储为 PDF」"); }
      else { window.open(r.url, "_blank"); api("/api/reveal", { path: r.path }).catch(() => {}); toast("已导出：" + r.name); }
    } catch (e) { toast("导出失败：" + e.message, true); }
    finally { btn.disabled = false; btn.textContent = "导出 PDF"; }
  };
  $("#btnHelp").onclick = () => $("#help").classList.remove("hidden");
  $("#btnQuit").onclick = async () => {
    const waiting = S.comments.some((c) => (c.sync || {}).state === "pending");
    if (!confirm(waiting ? "还有意见正在同步到飞书，退出后下次打开会接着同步。确定退出？" : "退出 CutLog？意见都已保存，下次从「CutLog」图标重新打开。")) return;
    try { await api("/api/quit", {}); } catch (e) {}
    document.body.innerHTML = '<div class="bye">CutLog 已退出，可以关掉这个页面了。<br>下次从「CutLog」图标打开。</div>';
  };
  $("#helpClose").onclick = () => $("#help").classList.add("hidden");
  $("#videoName").addEventListener("change", onSessionEdit);
  $("#version").addEventListener("change", onSessionEdit);
  [$("#videoName"), $("#version")].forEach((el) => el.addEventListener("keydown", (e) => { if (e.key === "Enter") el.blur(); }));

  loadState();
  // 支持 /?path=/绝对路径/视频.mp4 直接打开（方便 Agent / 脚本调用）
  const qp = new URLSearchParams(location.search).get("path");
  if (qp) api("/api/open", { path: qp }).then((info) => applyInfo(info)).catch((e) => toast("打开失败：" + e.message, true));
})();
