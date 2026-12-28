"use strict";
const $ = id => document.getElementById(id);
const canvas = $("canvas"), ctx = canvas.getContext("2d");
let sprite = null, state = null, images = [], frame = 0, subject = null; // subject: null = sprite, else reference name
let view = { k: 8, x: 0, y: 0 }, tool = "box", space = false, drag = null, hover = null;
let wantRef = null; // a reference to show as soon as it arrives
let replies = new Map(), sending = false; // replies: note key -> { note, box }
let drafts = [], active = null, playing = false, playAt = 0, refImage = null, refKey = "", loading = false;

async function call(url, body) {
  const reply = await fetch(url, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await reply.json().catch(() => ({ error: "The page lost its connection. Reopen the address gridiron serve printed." }));
  if (!reply.ok) throw new Error(data.error || "Request failed");
  return data;
}
function picture(url) {
  return new Promise((done, fail) => { const i = new Image(); i.onload = () => done(i); i.onerror = () => fail(new Error("Could not load a picture")); i.src = url; });
}
const base = () => "/api/sprites/" + sprite;
function el(tag, props = {}, ...kids) { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; }
function problem(e) { $("error").textContent = e ? e.message : ""; }

// loading
const GONE = "This sprite was deleted. Copy your unsent text, then pick another sprite.";
async function refreshList() {
  const list = await call("/api/sprites"), pick = $("sprites");
  const key = list.map(s => s.id + s.name).join();
  if (pick.dataset.key !== key) {
    pick.dataset.key = key;
    pick.replaceChildren(...list.map(s => el("option", { value: s.id, textContent: s.name })));
  }
  if (!list.length) { $("facts").textContent = "No sprites here yet. They appear when an agent makes one."; return; }
  if (!list.some(s => s.id === sprite) && sprite && unsent()) {
    problem(new Error(GONE)); pick.selectedIndex = -1;
    return;
  }
  if ($("error").textContent === GONE) problem(null);
  if (!list.some(s => s.id === sprite)) {
    const wanted = list.find(s => s.name === decodeURIComponent(location.hash.slice(1)));
    await open_((wanted || list.reduce((a, b) => b.time > a.time ? b : a)).id);
  }
  pick.value = sprite;
}
const unsent = () => drafts.length > 0 || !$("upload").hidden || [...replies.values()].some(r => r.box.querySelector("textarea").value.trim());
const keyOf = n => `${n.id} ${n.time}`; // a remade sprite numbers its notes from 1 again
async function open_(id) {
  if (unsent() && !confirm("Discard your unsent notes and replies?")) { $("sprites").value = sprite; return; }
  sprite = id; state = null; images = []; frame = 0; subject = null; drafts = []; active = null; refKey = "";
  replies.clear(); closeUpload(); $("notes").replaceChildren(); $("closed").hidden = true; problem(null); mode();
  $("sprites").value = id;
  drawDrafts();
  await refreshState();
  location.hash = encodeURIComponent($("sprites").selectedOptions[0]?.textContent || "");
}
async function refreshState() {
  if (!sprite || loading) return;
  loading = true;
  const id = sprite;
  try {
    const next = await call(base());
    if (id !== sprite) return;
    const fresh = !state, moved = fresh || next.version !== state.version;
    if (moved) {
      const loaded = await Promise.all(next.frames.map((_, i) => picture(`${base()}/frames/${i}?v=${next.version}`)));
      if (id !== sprite) return;
      const was = state?.frames[frame]?.id, at = next.frames.findIndex(f => f.id === was);
      images = loaded;
      frame = at >= 0 ? at : Math.min(frame, next.frames.length - 1);
      if (!fresh) { $("live").textContent = "Updated " + new Date().toLocaleTimeString(); }
    }
    const resized = state && (state.width !== next.width || state.height !== next.height);
    const notesMoved = fresh || JSON.stringify(state.notes) !== JSON.stringify(next.notes);
    state = next;
    if (moved) drawFilm();
    if (notesMoved) drawNotes();
    await refreshRefs();
    if (fresh || resized) fit();
    $("facts").textContent = `${next.width}×${next.height}, ${next.frames.length} frame${next.frames.length > 1 ? "s" : ""}`;
    paint();
  } finally { loading = false; }
}
async function refreshRefs() {
  const list = state.references, pick = $("refpick");
  const resized = $("refs").hidden === !!list.length;
  $("refs").hidden = !list.length;
  if (resized) fit(); // the panel takes room from the sprite, or gives it back
  if (!list.length) { if (subject) { subject = null; mode(); } refKey = ""; return; }
  const chosen = list.some(r => r.name === wantRef) ? wantRef : list.some(r => r.name === pick.value) ? pick.value : list[0].name;
  if (pick.dataset.key !== JSON.stringify(list)) {
    pick.dataset.key = JSON.stringify(list);
    pick.replaceChildren(...list.map(r => el("option", { value: r.name, textContent: r.name })));
    pick.value = chosen;
  }
  if (chosen === wantRef) { pick.value = chosen; wantRef = null; }
  const key = sprite + JSON.stringify(list.find(r => r.name === chosen));
  if (key !== refKey) {
    try {
      refImage = await picture(`${base()}/reference?name=${encodeURIComponent(chosen)}&v=${encodeURIComponent(key)}`);
      $("refimg").src = refImage.src;
    } catch { refImage = null; problem(new Error(`The picture for reference ${chosen} is missing or outside this folder.`)); }
    refKey = key;
    if (subject) { subject = refImage ? chosen : null; mode(); }
  }
}

// view
const size = () => subject ? [refImage.naturalWidth, refImage.naturalHeight] : [state.width, state.height];
function fit() {
  if (!state) return;
  const [w, h] = size(), cw = canvas.clientWidth, ch = canvas.clientHeight;
  let k = Math.min((cw - 32) / w, (ch - 32) / h);
  k = k > 1 ? Math.floor(k) : Math.max(k, 0.02);
  view = { k, x: Math.round((cw - w * k) / 2), y: Math.round((ch - h * k) / 2) };
  paint();
}
function cell(e) {
  const r = canvas.getBoundingClientRect();
  return [Math.floor((e.clientX - r.left - view.x) / view.k), Math.floor((e.clientY - r.top - view.y) / view.k)];
}
const clamp = ([x, y]) => { const [w, h] = size(); return [Math.max(0, Math.min(w - 1, x)), Math.max(0, Math.min(h - 1, y))]; };
function here(n) { return subject ? n.ref === subject : n.ref == null && n.frame === state.frames[frame].id; }
function outline(n, color, label) {
  const { k, x: ox, y: oy } = view, [x, y, w, h] = n.box;
  const on = (i, j) => i >= 0 && j >= 0 && i < w && j < h && (!n.mask || n.mask[j][i] === "#");
  ctx.beginPath();
  if (!n.mask) ctx.rect(ox + x * k, oy + y * k, w * k, h * k);
  else for (let j = 0; j < h; j++) for (let i = 0; i < w; i++) if (on(i, j)) {
    const a = ox + (x + i) * k, b = oy + (y + j) * k;
    if (!on(i, j - 1)) { ctx.moveTo(a, b); ctx.lineTo(a + k, b); }
    if (!on(i, j + 1)) { ctx.moveTo(a, b + k); ctx.lineTo(a + k, b + k); }
    if (!on(i - 1, j)) { ctx.moveTo(a, b); ctx.lineTo(a, b + k); }
    if (!on(i + 1, j)) { ctx.moveTo(a + k, b); ctx.lineTo(a + k, b + k); }
  }
  ctx.strokeStyle = "#000"; ctx.lineWidth = 5; ctx.stroke();
  ctx.strokeStyle = color; ctx.lineWidth = 2.5; ctx.stroke();
  if (label) {
    ctx.font = "bold 12px system-ui"; const tw = ctx.measureText(label).width + 8, a = ox + x * k, b = oy + y * k - 18;
    ctx.fillStyle = color; ctx.fillRect(a, b, tw, 16); ctx.fillStyle = "#000"; ctx.fillText(label, a + 4, b + 12);
  }
}
function paint() {
  const ratio = devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) { canvas.width = Math.round(w * ratio); canvas.height = Math.round(h * ratio); }
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0); ctx.clearRect(0, 0, w, h);
  if (!state || !images[frame]) return;
  const [sw, sh] = size(), { k, x, y } = view;
  ctx.fillStyle = "#ccccd0"; ctx.fillRect(x, y, sw * k, sh * k);
  ctx.imageSmoothingEnabled = !!subject;
  const ghost = $("onion").checked && !subject && !playing ? before(frame) : null;
  if (ghost !== null) { ctx.globalAlpha = .35; ctx.drawImage(images[ghost], x, y, sw * k, sh * k); ctx.globalAlpha = 1; }
  ctx.drawImage(subject ? refImage : images[frame], x, y, sw * k, sh * k);
  if ($("grid").checked && !subject && k >= 6) {
    ctx.beginPath(); ctx.strokeStyle = "rgba(0,0,0,.22)"; ctx.lineWidth = 1;
    for (let i = Math.max(0, Math.floor(-x / k)); i <= Math.min(sw, Math.ceil((w - x) / k)); i++) { ctx.moveTo(x + i * k + .5, y); ctx.lineTo(x + i * k + .5, y + sh * k); }
    for (let j = Math.max(0, Math.floor(-y / k)); j <= Math.min(sh, Math.ceil((h - y) / k)); j++) { ctx.moveTo(x, y + j * k + .5); ctx.lineTo(x + sw * k, y + j * k + .5); }
    ctx.stroke();
  }
  if ($("marks").checked && !playing) {
    for (const n of state.notes) if (n.open && here(n)) outline(n, n.id === active ? "#fff" : "#ffe100", "#" + n.id);
    drafts.forEach((n, i) => { if (here(n)) outline(n, "#6fd3ff", "new " + (i + 1)); });
  }
  if (drag?.note) outline(drag.note, "#6fd3ff");
  $("where").textContent = hover ? `x ${hover[0]}, y ${hover[1]}` : "";
}

// marking
function masked(cells) {
  const pts = [...cells].map(c => c.split(",").map(Number)), xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
  const min = a => a.reduce((m, v) => Math.min(m, v)), max = a => a.reduce((m, v) => Math.max(m, v));
  const x = min(xs), y = min(ys), w = max(xs) - x + 1, h = max(ys) - y + 1;
  const rows = Array.from({ length: h }, () => Array(w).fill("."));
  for (const [a, b] of pts) rows[b - y][a - x] = "#";
  return { box: [x, y, w, h], mask: rows.map(r => r.join("")) };
}
canvas.addEventListener("pointerdown", e => {
  if (!state || drag) return;
  if (e.button === 1 || space || tool === "pan") drag = { pan: true, x: e.clientX - view.x, y: e.clientY - view.y };
  else if (e.button === 0) {
    const at = cell(e), [w, h] = size();
    if (at[0] < 0 || at[1] < 0 || at[0] >= w || at[1] >= h) return;
    setPlaying(false);
    const place = subject ? { ref: subject } : { frame: state.frames[frame].id, rev: state.rev, origin: state.origin };
    drag = { start: at, last: at, cells: new Set([at.join()]), place, note: { ...place, box: [...at, 1, 1] } };
  } else return;
  canvas.setPointerCapture(e.pointerId); e.preventDefault(); canvas.focus(); paint();
});
canvas.addEventListener("pointermove", e => {
  if (!state) return;
  const at = cell(e), [w, h] = size();
  hover = at[0] >= 0 && at[1] >= 0 && at[0] < w && at[1] < h ? at : null;
  if (drag?.pan) { view.x = e.clientX - drag.x; view.y = e.clientY - drag.y; }
  else if (drag) {
    const [x, y] = clamp(at), [a, b] = drag.start;
    if (tool === "brush" && !subject) {
      const [p, q] = drag.last, n = Math.max(Math.abs(x - p), Math.abs(y - q), 1);
      for (let i = 0; i <= n; i++) drag.cells.add([Math.round(p + (x - p) * i / n), Math.round(q + (y - q) * i / n)].join());
      drag.last = [x, y]; drag.note = { ...drag.place, ...masked(drag.cells) };
    } else if (tool === "pin") { drag.note.box = [x, y, 1, 1]; }
    else drag.note.box = [Math.min(a, x), Math.min(b, y), Math.abs(x - a) + 1, Math.abs(y - b) + 1];
  }
  paint();
});
canvas.addEventListener("pointerup", () => {
  if (drag?.note) { drafts.push({ ...drag.note, text: "" }); drag = null; drawDrafts(); $("drafts").lastElementChild.querySelector("textarea").focus(); }
  drag = null; paint();
});
canvas.addEventListener("pointercancel", () => { drag = null; paint(); });
canvas.addEventListener("pointerleave", () => { hover = null; paint(); });
canvas.addEventListener("wheel", e => {
  e.preventDefault(); if (!state) return;
  const r = canvas.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
  let k = view.k * (e.deltaY < 0 ? 1.25 : 0.8);
  k = Math.max(0.02, Math.min(80, k)); if (k > 3) k = e.deltaY < 0 ? Math.ceil(k) : Math.floor(k);
  view = { k, x: px - (px - view.x) * k / view.k, y: py - (py - view.y) * k / view.k }; paint();
}, { passive: false });

// notes panel
function area(n) {
  const [x, y, w, h] = n.box;
  const f = n.ref != null ? `reference ${n.ref}` : `frame ${state.frames.findIndex(f => f.id === n.frame)}`;
  return `${f.includes("-1") ? "deleted frame" : f}, ${w === 1 && h === 1 ? `${x},${y}` : `${x},${y} to ${x + w - 1},${y + h - 1}`}`;
}
function drawDrafts() {
  $("drafts").replaceChildren(...drafts.map((n, i) => {
    const text = el("textarea", { value: n.text, maxLength: 2000, placeholder: "What should change here?", ariaLabel: `Note ${i + 1}` });
    text.oninput = () => { n.text = text.value; sendLabel(); };
    text.onkeydown = e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) send(); };
    const drop = el("button", { textContent: "Remove", onclick: () => { drafts.splice(drafts.indexOf(n), 1); drawDrafts(); paint(); } });
    return el("div", { className: "note" }, el("div", { className: "meta", textContent: `New ${i + 1}: ${area(n)}` }), text, el("div", { className: "row" }, drop));
  }));
  sendLabel();
}
function sendLabel() {
  $("send").hidden = !drafts.length; $("hint").hidden = !!drafts.length;
  $("send").textContent = drafts.length === 1 ? "Send note to the agent" : `Send ${drafts.length} notes to the agent`;
  $("send").disabled = sending || drafts.some(n => !n.text.trim());
}
async function send() {
  if (sending || !drafts.length || drafts.some(n => !n.text.trim())) return;
  const batch = [...drafts];
  sending = true; sendLabel();
  try {
    await call(base() + "/notes", { notes: batch });
    drafts = drafts.filter(n => !batch.includes(n)); problem(null); drawDrafts(); await refreshState();
  } catch (e) { problem(e); }
  finally { sending = false; sendLabel(); }
}
async function respond(home, note, body) {
  try { await call(home + "/respond", { id: note.id, ...body }); } catch (e) { problem(e); return false; }
  problem(null); replies.delete(keyOf(note));
  drawNotes(); await refreshState().catch(problem); return true;
}
function replyBox(home, note) {
  const text = el("textarea", { maxLength: 2000, ariaLabel: `Reply to note ${note.id}` });
  const go = el("button", { textContent: "Send reply" }), stop = el("button", { textContent: "Cancel" });
  go.onclick = async () => { if (!text.value.trim() || go.disabled) return; go.disabled = text.readOnly = true; if (!await respond(home, note, { text: text.value, status: "open" })) go.disabled = text.readOnly = false; };
  stop.onclick = () => { replies.delete(keyOf(note)); drawNotes(); };
  return el("div", { className: "replying" }, text, el("div", { className: "row" }, go, stop));
}
async function jump(n) {
  active = n.id; setPlaying(false);
  if (n.ref != null) {
    if (!state.references.some(r => r.name === n.ref)) return;
    $("refpick").value = n.ref; await refreshRefs(); subject = refImage ? n.ref : null; mode();
  } else {
    const i = state.frames.findIndex(f => f.id === n.frame);
    if (i < 0) return;
    if (subject) { subject = null; mode(); }
    frame = i; drawFilm();
  }
  drawNotes(); paint();
}
function card(n) {
  const home = base(); // a card always acts on the sprite it was drawn for
  const box = el("div", { className: "note" + (n.id === active ? " active" : "") },
    el("button", { className: "meta", textContent: `#${n.id} ${area(n)}`, title: "Show this area", onclick: () => jump(n) }),
    el("p", { textContent: n.text }), ...n.thread.map(t => el("p", { className: "reply", textContent: `${t.by === "user" ? "You" : "Agent"}: ${t.text}` })));
  if (n.problem && n.open) box.append(el("p", { className: "problem", textContent: "Note: " + n.problem }));
  const row = el("div", { className: "row" });
  if (replies.has(keyOf(n))) row.append(replies.get(keyOf(n)).box);
  else if (n.open) {
    row.append(el("button", { textContent: "Reply", onclick: () => {
      const box = replyBox(home, n); replies.set(keyOf(n), { note: n, box }); drawNotes(); box.querySelector("textarea").focus();
    } }), el("button", { textContent: "Resolve", onclick: () => respond(home, n, { status: "resolved" }) }));
  } else row.append(el("button", { textContent: "Reopen", onclick: () => respond(home, n, { status: "open" }) }));
  box.append(row); return box;
}
function drawNotes() {
  if (!state) return;
  const alive = new Map(state.notes.map(n => [keyOf(n), n]));
  for (const [key, r] of replies) if (!alive.get(key)?.open && !r.box.querySelector("textarea").value.trim()) replies.delete(key);
  const lost = [...replies].filter(([key]) => !alive.has(key)).map(([, r]) => {
    r.box.querySelector("button").disabled = true;
    return el("div", { className: "note" }, el("p", { className: "problem", textContent: `Note #${r.note.id} was removed. Copy your text if you need it.` }), r.box);
  });
  // A note resolved while the user is still typing a reply stays in view until they send or cancel.
  const open = state.notes.filter(n => n.open || replies.has(keyOf(n))), closed = state.notes.filter(n => !n.open && !replies.has(keyOf(n)));
  const typing = document.activeElement, at = typing?.selectionStart, to = typing?.selectionEnd;
  $("notes").replaceChildren(...lost, ...open.map(card));
  // Reply boxes are moved, not rebuilt, so half-written text survives. Put the cursor back too.
  if (typing?.tagName === "TEXTAREA" && typing.isConnected && document.activeElement !== typing) { typing.focus(); typing.setSelectionRange(at, to); }
  $("closed").hidden = !closed.length;
  $("closed").firstElementChild.textContent = `Resolved (${closed.length})`;
  $("closed").lastElementChild.replaceChildren(...closed.reverse().map(card));
}

// frames
// Frames of one named animation play together; unnamed frames form a group of their own.
const group = i => state.frames.map((f, j) => j).filter(j => state.frames[j].animation === state.frames[i].animation);
const before = i => { const g = group(i); return g.length > 1 ? g.at(g.indexOf(i) - 1) : null; };
function drawFilm() {
  const thumbs = images.map((im, i) => {
    const c = el("canvas", { width: im.naturalWidth, height: im.naturalHeight }); c.getContext("2d").drawImage(im, 0, 0);
    const b = el("button", { title: `Frame ${i}, ${state.frames[i].duration} ms`, ariaLabel: `Frame ${i}`, onclick: () => { setPlaying(false); if (subject) { subject = null; mode(); } frame = i; pressFrames(); paint(); } }, c);
    return b;
  });
  const runs = [];
  state.frames.forEach((f, i) => { if (!i || f.animation !== state.frames[i - 1].animation) runs.push({ name: f.animation, kids: [] }); runs.at(-1).kids.push(thumbs[i]); });
  const named = runs.some(r => r.name);
  $("frames").replaceChildren(...runs.map(r => el("div", { className: "anim" }, ...(named ? [r.name || "unnamed"] : []), el("div", {}, ...r.kids))));
  $("film").hidden = images.length < 2; pressFrames();
}
function pressFrames() {
  [...$("frames").querySelectorAll("button")].forEach((b, i) => b.setAttribute("aria-pressed", i === frame));
  const mates = group(frame), alone = mates.length < 2;
  $("count").textContent = alone ? "" : `Frame ${mates.indexOf(frame) + 1} of ${mates.length}`;
  $("onionlabel").hidden = $("play").disabled = alone;
  if (alone && playing) setPlaying(false);
}
function setPlaying(on) { playing = on; $("play").textContent = on ? "Stop" : "Play"; playAt = performance.now(); if (on) requestAnimationFrame(tick); }
function tick(now) {
  if (!playing || !state) return;
  if (now - playAt >= state.frames[frame].duration) { playAt = now; const g = group(frame); frame = g[(g.indexOf(frame) + 1) % g.length]; pressFrames(); paint(); }
  requestAnimationFrame(tick);
}

// controls
function mode() {
  $("refmark").textContent = subject ? "Back to the sprite" : "Mark up the reference";
  document.querySelector("[data-tool=brush]").disabled = !!subject;
  if (subject && tool === "brush") pickTool("box");
  fit();
}
function pickTool(name) { tool = name; document.querySelectorAll("[data-tool]").forEach(b => b.setAttribute("aria-pressed", b.dataset.tool === name)); canvas.style.cursor = name === "pan" ? "grab" : "crosshair"; }
document.querySelectorAll("[data-tool]").forEach(b => b.onclick = () => pickTool(b.dataset.tool));
$("sprites").onchange = e => open_(e.target.value).catch(problem);
$("refpick").onchange = () => refreshRefs().then(() => { if (subject) mode(); }).catch(problem);
$("refmark").onclick = () => { if (!refImage) return; setPlaying(false); subject = subject ? null : $("refpick").value; mode(); };
$("play").onclick = () => { if (subject) { subject = null; mode(); } setPlaying(!playing); paint(); };
$("fit").onclick = fit; $("send").onclick = send; $("grid").onchange = paint; $("marks").onchange = paint; $("onion").onchange = paint;
addEventListener("keydown", e => {
  if (e.target.matches("textarea,select,input") || e.ctrlKey || e.metaKey || e.altKey) return;
  const pick = { b: "box", p: "brush", i: "pin", h: "pan" }[e.key.toLowerCase()];
  if (pick && !(pick === "brush" && subject)) pickTool(pick);
  else if (e.key === "0") fit();
  else if (e.key.toLowerCase() === "o" && !$("onionlabel").hidden) { $("onion").checked = !$("onion").checked; paint(); }
  else if (e.key === " " && e.target === canvas) { space = true; e.preventDefault(); }
});
addEventListener("keyup", e => { if (e.key === " ") space = false; });
addEventListener("beforeunload", e => { if (drafts.some(n => n.text.trim()) || [...replies.values()].some(r => r.box.querySelector("textarea").value.trim())) e.preventDefault(); });
new ResizeObserver(() => state && paint()).observe(canvas);

// adding references: button, drop or paste
let picked = null;
function offer(file) {
  if (!sprite) return problem(new Error("Open a sprite first."));
  if (!file || !file.type.startsWith("image/")) return problem(new Error("That is not a picture."));
  if (file.size > 44e6) return problem(new Error("That picture is over 44 MB."));
  const typed = picked ? $("uptext").value : ""; // choosing another picture keeps the comment
  problem(null); picked = { file, home: base() };
  $("upfile").textContent = `For ${$("sprites").selectedOptions[0].textContent}: ${file.name}`;
  const plain = file.name.replace(/\.[^.]*$/, "");
  $("upname").value = plain === "image" ? "" : plain.slice(0, 40);
  $("uptext").value = typed; $("upload").hidden = false; $("upname").focus();
}
function offerOne(files) {
  offer(files[0]);
  if (files.length > 1 && picked) problem(new Error(`One picture at a time: using ${files[0].name}. Add the others after it.`));
}
function closeUpload() { picked = null; $("upload").hidden = true; $("file").value = ""; }
$("addref").onclick = () => $("file").click();
$("file").onchange = () => { if ($("file").files[0]) offer($("file").files[0]); };
$("upstop").onclick = closeUpload;
$("upload").onsubmit = async e => {
  e.preventDefault();
  if (!picked || $("upgo").disabled) return;
  $("upgo").disabled = true; $("upgo").textContent = "Adding…";
  const mine = picked, { file, home } = mine, name = $("upname").value, text = $("uptext").value;
  try {
    const url = await new Promise((done, fail) => { const r = new FileReader(); r.onload = () => done(r.result); r.onerror = () => fail(new Error("Could not read that file.")); r.readAsDataURL(file); });
    const added = await call(home + "/reference/add", { name, text, data: url.slice(url.indexOf(",") + 1) });
    if (picked === mine) { closeUpload(); problem(null); } // another picture may be waiting in the form by now
    if (home === base()) { wantRef = added.name; await refreshState(); }
  } catch (err) { problem(err); }
  finally { $("upgo").disabled = false; $("upgo").textContent = "Add reference"; }
};
$("refdrop").onclick = async () => {
  try { await call(base() + "/reference/remove", { name: $("refpick").value }); problem(null); await refreshState(); } catch (e) { problem(e); }
};
const carries = e => [...(e.dataTransfer?.types || [])].includes("Files");
addEventListener("dragover", e => { if (carries(e)) { e.preventDefault(); document.body.classList.add("dropping"); } });
addEventListener("dragleave", e => { if (!e.relatedTarget) document.body.classList.remove("dropping"); });
addEventListener("drop", e => { document.body.classList.remove("dropping"); if (carries(e)) { e.preventDefault(); offerOne([...e.dataTransfer.files]); } });
addEventListener("paste", e => {
  if (e.target.matches?.("textarea,input") && e.clipboardData?.getData("text/plain")) return; // text goes where it was pasted
  const f = [...(e.clipboardData?.files || [])].find(f => f.type.startsWith("image/")); if (f) { e.preventDefault(); offer(f); }
});

pickTool("box");
let beat = 0;
(async function poll() {
  try {
    if (!document.hidden) {
      if (beat++ % 6 === 0) await refreshList();
      await refreshState();
      if ($("live").dataset.lost) { $("live").dataset.lost = ""; $("live").textContent = "Reconnected"; }
    }
  } catch (e) { $("live").dataset.lost = "1"; $("live").textContent = e instanceof TypeError ? "Not connected: is gridiron serve still running?" : e.message; }
  setTimeout(poll, 500);
})();
