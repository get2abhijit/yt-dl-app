"use strict";
// All dynamic text is inserted with textContent (video titles are untrusted input).
const $ = (id) => document.getElementById(id);
const state = { filter: "all", version: null, rows: new Map(), cfg: null, lastState: null };

function el(tag, props, ...kids) {
  const e = document.createElement(tag);
  if (props) for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v; else if (k === "text") e.textContent = v; else e.setAttribute(k, v);
  }
  for (const k of kids) if (k) e.append(k);
  return e;
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    cache: "no-store",
    headers: opts.body ? { "Content-Type": "application/json" } : undefined,
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401) { showLogin(); throw new Error("auth"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

function fmtDuration(s) {
  if (s == null) return "-";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
}
function fmtBytes(n) {
  if (n == null) return "-";
  const u = ["B", "KiB", "MiB", "GiB", "TiB"]; let i = 0, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (i ? v.toFixed(1) : v.toFixed(0)) + " " + u[i];
}

// ---------------------------------------------------------------- setup
async function init() {
  const [cfg, terms] = await Promise.all([api("/api/config"), api("/api/terms")]).catch(() => [null, null]);
  if (cfg) {
    state.cfg = cfg;
    $("version").textContent = "v" + cfg.version;
    for (const q of cfg.qualities) $("quality").append(el("option", { value: q, text: q === "best" ? "Best available" : q + "p" }));
    for (const f of cfg.audio_formats) $("audio_format").append(el("option", { value: f, text: f.toUpperCase() }));
  }
  if (terms) { $("notice").textContent = terms.short; $("terms-text").textContent = terms.full; }
  $("accept").checked = localStorage.getItem("ytdl_accept") === "1";
  buildTabs();
  poll();
}

function buildTabs() {
  const tabs = [["all", "All"], ["active", "Active"], ["failed", "Failed"], ["done", "Done"]];
  const box = $("tabs");
  box.replaceChildren(...tabs.map(([key, label]) => {
    const b = el("button", { type: "button", role: "tab", "data-key": key, "aria-selected": String(state.filter === key), text: label });
    b.addEventListener("click", () => { state.filter = key; state.version = null; buildTabs(); refresh(); });
    return b;
  }));
}

// ---------------------------------------------------------------- polling
let timer = null;
async function poll() {
  clearTimeout(timer);
  try { await refresh(); } catch (e) { /* retried below */ }
  timer = setTimeout(poll, document.hidden ? 5000 : 1000);
}

async function refresh() {
  const q = new URLSearchParams({ status: state.filter });
  if (state.version != null) q.set("since", state.version);
  const s = await api("/api/state?" + q);
  if (s.unchanged) return;
  state.version = s.version;
  state.lastState = s;
  render(s);
}

// ---------------------------------------------------------------- render
function render(s) {
  const sum = s.summary;
  $("headline").textContent = sum.headline;
  $("overall-bar").style.width = sum.percent + "%";
  const bits = [`${sum.percent.toFixed(0)}% overall`];
  if (sum.speed) bits.push(fmtBytes(sum.speed) + "/s");
  if (sum.eta_seconds != null) bits.push("ETA " + fmtDuration(sum.eta_seconds));
  $("overall-meta").textContent = bits.join(" · ");

  const cd = $("cooldown");
  cd.hidden = !(s.cooldown_seconds > 0);
  if (!cd.hidden) cd.textContent = `The server asked us to slow down (HTTP 429/503). Downloads resume automatically in ${s.cooldown_seconds}s. No action needed.`;
  $("paused").hidden = !s.paused;
  $("pause").textContent = s.paused ? "Resume" : "Pause";

  const failed = s.counts.failed + s.counts.cancelled;
  $("retry").textContent = failed ? `Retry failed (${failed})` : "Retry failed";
  $("retry").disabled = !failed;
  $("zip").hidden = !s.downloadable;
  $("zip").textContent = `Download everything (ZIP, ${s.downloadable} file${s.downloadable === 1 ? "" : "s"})`;

  renderRows(s.tasks);
  $("rows-note").textContent = s.total_rows > s.tasks.length ? `Showing ${s.tasks.length} of ${s.total_rows} items. Use the filters above to narrow down.` : "";
  $("log").textContent = (s.logs || []).map((l) => `${new Date(l.time * 1000).toLocaleTimeString()}  ${l.level.toUpperCase().padEnd(7)} ${l.message}`).join("\n");
}

function renderRows(tasks) {
  const body = $("rows");
  const seen = new Set();
  let prev = null;
  tasks.forEach((t, i) => {
    seen.add(t.id);
    let r = state.rows.get(t.id);
    if (!r) { r = makeRow(t); state.rows.set(t.id, r); }
    updateRow(r, t, i + 1);
    // keep DOM order == data order with minimal moves
    const want = prev ? prev.nextSibling : body.firstChild;
    if (r.tr !== want) body.insertBefore(r.tr, want);
    prev = r.tr;
  });
  for (const [id, r] of state.rows) if (!seen.has(id)) { r.tr.remove(); state.rows.delete(id); }
}

function makeRow() {
  const r = {
    tr: el("tr"), n: el("td"), title: el("td", { class: "title" }), type: el("td"),
    status: el("td", { class: "status" }), bar: el("div"), prog: el("td"), act: el("td"), sig: "",
  };
  r.prog.append(el("div", { class: "bar" }, r.bar));
  r.tr.append(r.n, r.title, r.type, r.status, r.prog, r.act);
  return r;
}

function updateRow(r, t, n) {
  const sig = JSON.stringify([n, t.label, t.status, t.status_text, t.percent, t.playlist, t.file, t.hint]);
  if (sig === r.sig) return;
  r.sig = sig;
  r.tr.className = "s-" + t.status;
  r.n.textContent = n;
  r.title.replaceChildren(document.createTextNode(t.label), ...(t.playlist ? [el("small", { text: t.playlist })] : []));
  r.title.title = t.label;
  r.type.textContent = t.kind_label;
  r.status.replaceChildren(document.createTextNode(t.status === "failed" || t.status === "retrying" ? t.status_label : t.status_text),
    ...(t.status === "failed" && t.hint ? [el("small", { text: t.hint })] : []),
    ...(t.status === "failed" ? [el("small", { text: t.error })] : []),
    ...(t.status === "retrying" ? [el("small", { text: t.status_text })] : []));
  r.bar.style.width = (t.status === "done" ? 100 : t.percent) + "%";
  r.act.replaceChildren();
  if (t.file) { const a = el("a", { class: "btn small primary", href: t.file, download: t.filename || "", text: "Save" }); r.act.append(a); }
  if (t.status === "failed" || t.status === "cancelled") r.act.append(actionBtn("Retry", () => api("/api/retry", { method: "POST", body: { ids: [t.id] } }).then(afterAction)));
  if (t.status === "running" || t.status === "retrying" || t.status === "queued") r.act.append(actionBtn("Cancel", () => api("/api/cancel", { method: "POST", body: { ids: [t.id] } }).then(afterAction)));
}
function actionBtn(text, fn) { const b = el("button", { class: "btn small", type: "button", text }); b.addEventListener("click", fn); return b; }
function afterAction() { state.version = null; return refresh(); }

// ---------------------------------------------------------------- actions
function countLinks() {
  const n = ($("links").value.match(/https?:\/\/[^\s<>"']+/gi) || []).length;
  $("link-count").textContent = n ? `${n} link${n === 1 ? "" : "s"} detected` : "";
}
$("links").addEventListener("input", countLinks);
$("file").addEventListener("change", async (e) => {
  const f = e.target.files[0]; if (!f) return;
  const text = await f.text();
  $("links").value = ($("links").value.trim() ? $("links").value.trim() + "\n" : "") + text.trim();
  countLinks(); e.target.value = "";
});
$("accept").addEventListener("change", () => localStorage.setItem("ytdl_accept", $("accept").checked ? "1" : "0"));

$("add").addEventListener("click", async () => {
  const msg = $("add-msg"); msg.className = "msg"; msg.textContent = "";
  try {
    const mode = document.querySelector("input[name=mode]:checked").value;
    const r = await api("/api/jobs", { method: "POST", body: {
      text: $("links").value, mode, quality: $("quality").value || "best", audio_format: $("audio_format").value || "mp3",
      noplaylist: $("noplaylist").checked, accept_terms: $("accept").checked,
      playlist_start: $("pl-start").value ? Number($("pl-start").value) : null,
      playlist_end: $("pl-end").value ? Number($("pl-end").value) : null,
    } });
    const parts = [`${r.added} item${r.added === 1 ? "" : "s"} queued`];
    if (r.duplicates) parts.push(`${r.duplicates} already queued/downloaded`);
    if (r.invalid.length) parts.push(`${r.invalid.length} unsupported link${r.invalid.length === 1 ? "" : "s"} ignored`);
    msg.className = "msg ok"; msg.textContent = parts.join(" · ");
    $("links").value = ""; countLinks(); afterAction();
  } catch (e) { if (e.message !== "auth") { msg.className = "msg err"; msg.textContent = e.message; } }
});

$("pause").addEventListener("click", () => api(state.lastState && state.lastState.paused ? "/api/resume" : "/api/pause", { method: "POST" }).then(afterAction));
$("cancel").addEventListener("click", () => { if (confirm("Cancel all waiting and running items?")) api("/api/cancel", { method: "POST", body: {} }).then(afterAction); });
$("retry").addEventListener("click", () => api("/api/retry", { method: "POST", body: {} }).then(afterAction));
$("clear").addEventListener("click", () => {
  if (!confirm("Remove finished items from the list?")) return;
  const del = confirm("Also delete the downloaded files from the server?\n\nOK = delete files too, Cancel = keep files on the server.");
  api("/api/clear", { method: "POST", body: { delete_files: del } }).then(afterAction);
});

$("open-terms").addEventListener("click", () => $("terms-dialog").showModal());
function showLogin() { if (!$("login-dialog").open) $("login-dialog").showModal(); }
$("login").addEventListener("click", async () => {
  try {
    await api("/api/login", { method: "POST", body: { token: $("token").value } });
    $("login-dialog").close(); $("token").value = ""; init();
  } catch (e) { $("login-msg").className = "msg err"; $("login-msg").textContent = e.message; }
});
$("token").addEventListener("keydown", (e) => { if (e.key === "Enter") $("login").click(); });

init();
