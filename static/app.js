// Lockin frontend: draft board, live client, account, suggestions, settings. No build step.
const ROLES = ["top", "jungle", "mid", "adc", "support"];
const ROLE_NAMES = { top: "Top", jungle: "Jungle", mid: "Mid", adc: "Bot", support: "Support" };
const BAN_SLOTS = 10;
const $ = (id) => document.getElementById(id);

let champs = {};         // id -> {id, name, icon}
let ddVersion = "";
let spellIcons = {};     // summoner spell key -> icon file
let runeIcons = {};      // rune / rune tree id -> icon path
let lpQueue = "solo";
let lastAccountKey = "";
let settings = null;
// Draft state. `target` is the slot the next champion click fills: {group, key}.
let draft = emptyDraft();
let history = [];
let live = { on: true, last: null, connected: false };
let account = null;      // your account from the client, or null
const myRole = () => draft.my_role || settings.role;

function emptyDraft() {
  return { allies: {}, enemies: {}, bans: Array(BAN_SLOTS).fill(null), target: { group: "bans", key: 0 } };
}

async function api(path, body) {
  const res = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  if (!res.ok) {
    const d = await res.json().catch(() => ({}));
    throw new Error(typeof d.detail === "string" ? d.detail : `${path}: ${res.status}`);
  }
  return res.json();
}

const icon = (id, cls = "") => `<img class="${cls}" src="${champs[id].icon}" alt="${champs[id].name}" loading="lazy">`;
const sorted = () => Object.values(champs).sort((a, b) => a.name.localeCompare(b.name));
const matches = (c, q) => c.name.toLowerCase().replace(/[^a-z0-9]/g, "").includes(q.toLowerCase().replace(/[^a-z0-9]/g, ""));

// ---------- draft board ----------
let lastRes = null;        // last /api/suggest answer for the real draft
let previewCard = null;    // pick hovered in the list: ghost in your slot, duo numbers on allies, comp change
let hoverPlace = null;     // champion hovered in the grid: shown in the target slot, ratings re-run as if placed
let dataStatus = null;     // /api/status: stats download progress
const esc = Picks.esc;

function taken() {
  return new Set([...Object.values(draft.allies), ...Object.values(draft.enemies), ...draft.bans].filter(Boolean));
}

function slotHtml(group, key, id, label) {
  const active = !draft.live && draft.target.group === group && draft.target.key === key ? " active" : "";
  const you = group === "allies" && key === myRole();
  if (you && !id && draft.my_pick) id = draft.my_pick; // your hover/lock from the client
  let ghost = null, badge = "";
  if (!id && hoverPlace && draft.target.group === group && draft.target.key === key) ghost = hoverPlace;
  if (!id && you && previewCard) ghost = previewCard.id;
  if (previewCard && group === "allies" && !you && id) {
    const p = previewCard.preview.synergy[key];
    badge = p ? `<span class="dv-syn ${p[1] / p[0] >= 0.5 ? "good" : "bad"}" title="${esc(previewCard.name)} with ${esc(champs[id].name)}: ${(100 * p[1] / p[0]).toFixed(1)}% in ${p[0].toLocaleString()} games">${(100 * p[1] / p[0]).toFixed(1)}%</span>`
      : `<span class="dv-syn none" title="No duo data for this pair">–</span>`;
  }
  if (previewCard && group === "enemies" && key === myRole() && !id && previewCard.radar?.threats?.length)
    badge = `<span class="dv-threats" title="Most likely to counter ${esc(previewCard.name)}">${previewCard.radar.threats.map((t) => icon(t.id, "dv-tic")).join("")}</span>`;
  const shown = id || ghost;
  return `<div class="slot${active}${you ? " you" : ""}${ghost && !id ? " ghost" : ""}" data-group="${group}" data-key="${key}" title="${draft.live ? "" : "Click to fill this slot · right-click to clear"}">
    ${shown ? icon(shown) : `<div class="empty"></div>`}
    <div class="slot-text"><span class="slot-role">${label}${you ? " · you" : ""}</span><span class="slot-name">${shown ? champs[shown].name : ""}</span></div>${badge}
  </div>`;
}

function renderBoard() {
  $("ally-slots").innerHTML = ROLES.map((r) => slotHtml("allies", r, draft.allies[r], ROLE_NAMES[r])).join("");
  $("enemy-slots").innerHTML = ROLES.map((r) => slotHtml("enemies", r, draft.enemies[r], ROLE_NAMES[r])).join("");
  $("ban-slots").innerHTML = draft.bans.map((id, i) => {
    const active = !draft.live && draft.target.group === "bans" && draft.target.key === i ? " active" : "";
    const ghost = !id && hoverPlace && draft.target.group === "bans" && draft.target.key === i ? hoverPlace : null;
    return `<div class="ban${active}${i === 5 ? " gap" : ""}${ghost ? " ghost" : ""}" data-group="bans" data-key="${i}" title="${i < 5 ? "Your team's" : "Enemy"} ban ${i % 5 + 1}">${id || ghost ? icon(id || ghost) : ""}</div>`;
  }).join("");
  const t = draft.target;
  $("target-label").innerHTML = draft.live ? "Following champ select in the client. Click a slot to edit by hand."
    : `Next click fills: <b>${t.group === "bans" ? `${t.key < 5 ? "your team's" : "enemy"} ban ${t.key % 5 + 1}` : `${t.group === "allies" ? "your team's" : "enemy"} ${ROLE_NAMES[t.key]}`}</b>`;
  $("live-toggle").textContent = live.on ? "● Live" : "Live: off";
  $("live-toggle").classList.toggle("on", live.on && live.connected);
  $("dv-roles").innerHTML = ROLES.map((r) => `<button role="radio" aria-checked="${r === myRole()}" class="${r === myRole() ? "active" : ""}" data-role="${r}">${ROLE_NAMES[r]}</button>`).join("");
  renderComp();
  renderGrid();
}

// your team's damage mix and what it has, plus what the hovered pick would add
function renderComp() {
  const team = Object.values(lastRes?.team?.allies || {});
  const sum = (list) => {
    let ad = 0, ap = 0, mixed = 0;
    for (const x of list) { if (x.dmg === "AD") ad++; else if (x.dmg === "AP") ap++; else if (x.dmg === "MIXED") mixed++; }
    const has = (t) => list.some((x) => x.tags.includes(t));
    return { ad, ap, mixed, front: has("frontline"), engage: has("engage"), cc: list.filter((x) => x.tags.includes("cc")).length };
  };
  const now = sum(team), add = previewCard ? sum([...team, previewCard.preview]) : null;
  if (!team.length && !add) { $("dv-comp").innerHTML = '<span class="dv-h">Your comp</span><span class="dv-dim">fills in as your team picks</span>'; return; }
  const c = add || now, tot = Math.max(1, c.ad + c.ap + c.mixed);
  const flag = (k, label) => `<span class="dv-flag${c[k] ? " on" : ""}${add && add[k] && !now[k] ? " new" : ""}">${c[k] ? "✓" : "✗"} ${label}</span>`;
  $("dv-comp").innerHTML = `<span class="dv-h">Your comp${add ? ` <b>+ ${esc(previewCard.name)}</b>` : ""}</span>
    <div class="dv-dmg" title="Physical / mixed / magic damage dealers"><i class="ad" style="width:${100 * c.ad / tot}%"></i><i class="mx" style="width:${100 * c.mixed / tot}%"></i><i class="ap" style="width:${100 * c.ap / tot}%"></i></div>
    <span class="dv-dmgtxt">AD ${c.ad} · AP ${c.ap}${c.mixed ? ` · Mixed ${c.mixed}` : ""}</span>${flag("front", "Frontline")}${flag("engage", "Engage")}
    <span class="dv-flag${c.cc ? " on" : ""}${add && add.cc > now.cc ? " new" : ""}">CC ${c.cc}</span>`;
}

function renderGrid() {
  const q = $("search").value, used = taken();
  $("grid").innerHTML = sorted().filter((c) => matches(c, q)).map((c) =>
    `<button class="champ${used.has(c.id) ? " used" : ""}" data-id="${c.id}" ${used.has(c.id) ? "disabled" : ""}>
      ${icon(c.id)}<span>${c.name}</span></button>`).join("") || `<p class="fineprint">No champion matches “${esc(q)}”.</p>`;
}

function nextTarget() {
  // Move to the next empty slot in the same group, or stay put.
  const { group, key } = draft.target;
  const keys = group === "bans" ? [...Array(BAN_SLOTS).keys()] : ROLES;
  // Your own slot is skipped: that's the pick the suggestions are for.
  const filled = (k) => (group === "bans" ? draft.bans[k] : draft[group][k] || (group === "allies" && k === myRole()));
  const start = keys.indexOf(key);
  for (let i = 1; i <= keys.length; i++) {
    const k = keys[(start + i) % keys.length];
    if (!filled(k)) return { group, key: k };
  }
  return draft.target;
}

function stopLive() {
  // A manual edit pauses live mode so the client doesn't overwrite it.
  if (draft.live) { draft.live = false; live.on = false; }
}

function placeInto(d, id) {
  const { group, key } = d.target;
  if (group === "bans") d.bans[key] = id;
  else d[group][key] = id;
}

function place(id) {
  history.push(JSON.stringify(draft));
  stopLive();
  placeInto(draft, id);
  draft.target = nextTarget();
  hoverPlace = null;
  $("search").value = "";
  update();
}

function update() {
  previewCard = null;
  hoverPlace = null;
  renderBoard();
  loadSuggestions();
}

$("grid").addEventListener("click", (e) => {
  const b = e.target.closest(".champ");
  if (b && !b.disabled) place(b.dataset.id);
});
for (const id of ["ally-slots", "enemy-slots", "ban-slots"]) {
  $(id).addEventListener("click", (e) => {
    const s = e.target.closest("[data-group]");
    if (!s) return;
    const key = s.dataset.group === "bans" ? Number(s.dataset.key) : s.dataset.key;
    if (draft.live) { history.push(JSON.stringify(draft)); stopLive(); }
    draft.target = { group: s.dataset.group, key };
    renderBoard();
    $("search").focus();
  });
  // Right-click a slot to clear it.
  $(id).addEventListener("contextmenu", (e) => {
    const s = e.target.closest("[data-group]");
    if (!s) return;
    e.preventDefault();
    history.push(JSON.stringify(draft));
    stopLive();
    if (s.dataset.group === "bans") draft.bans[Number(s.dataset.key)] = null;
    else delete draft[s.dataset.group][s.dataset.key];
    update();
  });
}
$("dv-roles").addEventListener("click", (e) => {
  const b = e.target.closest("[data-role]");
  if (!b || b.dataset.role === myRole()) return;
  history.push(JSON.stringify(draft));
  stopLive();
  draft.my_role = b.dataset.role;
  if (draft.target.group === "allies" && draft.target.key === myRole()) draft.target = { group: "enemies", key: myRole() };
  lastRes = null;  // different role: new list, so show the skeleton instead of animating
  update();
});
$("search").addEventListener("input", renderGrid);
$("search").addEventListener("keydown", (e) => {
  if (e.key === "Escape") { $("search").value = ""; renderGrid(); }
  if (e.key !== "Enter") return;  // Enter places the first match
  const first = $("grid").querySelector(".champ:not(.used)");
  if (first) place(first.dataset.id);
});
function undo() { if (history.length) { draft = JSON.parse(history.pop()); update(); } }
$("undo").addEventListener("click", undo);
$("reset").addEventListener("click", () => {
  history.push(JSON.stringify(draft));
  stopLive();
  draft = { ...emptyDraft(), my_role: draft.my_role };  // keep the role you're drafting for
  update();
});
document.addEventListener("keydown", (e) => {
  if ($("view-draft").hidden || !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "z") return;
  if (e.target.matches?.("input, textarea") && e.target.value) return;  // let the box undo its own text
  e.preventDefault(); undo();
});

// grid hover: preview the champion in the target slot and re-rate every pick as if it were placed
let hoverTimer = null;
const previewCache = new Map();
$("grid").addEventListener("mouseover", (e) => {
  const b = e.target.closest(".champ:not(.used)");
  if (!b || b.dataset.id === hoverPlace) return;
  clearTimeout(hoverTimer);
  hoverTimer = setTimeout(() => previewPlace(b.dataset.id), 140);
});
$("grid").addEventListener("mouseleave", () => { clearTimeout(hoverTimer); endPlacePreview(); });
async function previewPlace(id) {
  if (!lastRes) return;
  hoverPlace = id;
  renderBoard();
  const t = draft.target;
  if (t.group === "allies" && t.key === myRole()) {  // your own slot: just inspect that pick
    const c = [...lastRes.favourites, ...lastRes.pool, ...lastRes.meta].find((x) => x.id === id);
    if (c) renderPicks(lastRes, { focus: id, kicker: "If you pick" });
    return;
  }
  const d = JSON.parse(JSON.stringify(draft));
  placeInto(d, id);
  const body = draftBody(d), key = JSON.stringify(body);
  let res = previewCache.get(key);
  if (!res) {
    try { res = await api("/api/suggest", body); } catch { return; }
    if (previewCache.size > 60) previewCache.clear();
    previewCache.set(key, res);
  }
  if (hoverPlace !== id) return;
  const who = t.group === "bans" ? "is banned" : `goes ${t.group === "allies" ? "to your" : "enemy"} ${ROLE_NAMES[t.key]}`;
  renderPicks(res, { base: lastRes, banner: `<b>Preview:</b> if ${esc(champs[id].name)} ${who}. Click to place it.` });
}
function endPlacePreview() {
  if (!hoverPlace) return;
  hoverPlace = null;
  renderBoard();
  if (lastRes) renderPicks(lastRes);
}

// ---------- suggestions ----------
let suggestSeq = 0;
function draftBody(d = draft) {
  return {
    my_role: d.my_role || null,
    allies: Object.fromEntries(Object.entries(d.allies).filter(([, v]) => v)),
    enemies: Object.fromEntries(Object.entries(d.enemies).filter(([, v]) => v)),
    bans: d.bans.filter(Boolean),
    every: true,
  };
}
async function loadSuggestions() {
  const seq = ++suggestSeq, body = draftBody();
  if (!lastRes) { $("dv-insp").innerHTML = Picks.skeleton(7); $("dv-list").innerHTML = ""; }
  let res;
  try { res = await api("/api/suggest", body); }
  catch (e) {
    if (seq !== suggestSeq) return;
    $("dv-insp").innerHTML = Picks.state("Couldn't reach Lockin's engine", `It may be restarting. (${e.message})`, '<button id="dv-retry">Try again</button>');
    $("dv-list").innerHTML = "";
    $("dv-retry").onclick = loadSuggestions;
    return;
  }
  if (seq !== suggestSeq) return; // a newer click already asked
  const base = lastRes && lastRes.role === res.role ? lastRes : null;
  lastRes = res;
  previewCache.clear();
  $("role-label").textContent = `· ${ROLE_NAMES[res.role]}`;
  renderPicks(res, { base, fade: true });
  renderComp();
  syncRuneChamp();
  const picks = Object.keys(body.allies).length + Object.keys(body.enemies).length;
  $("sug-live").textContent = `${draft.live ? "Live" : "Manual"} · ${picks} picked · ${body.bans.length} banned`;
}

// opts: base (older result: show ▲▼ changes), focus (champion for the inspector), banner, kicker, fade
function renderPicks(res, opts = {}) {
  const fav = settings.favourites[res.role] || [];
  const { list, best } = Picks.order(res, fav);
  const insp = $("dv-insp"), box = $("dv-list");
  renderBanner(res, opts.banner);
  if (!list.length) {
    const none = !dataStatus?.patch;
    insp.innerHTML = Picks.state(none ? "No stats yet" : `No ${ROLE_NAMES[res.role]} champions left`,
      none ? "Lockin needs this patch's stats from OP.GG once (about a minute for your role)." : "Everything playable is picked or banned.",
      none ? '<button class="primary" id="dv-dl">Download stats</button>' : "");
    box.innerHTML = "";
    if ($("dv-dl")) $("dv-dl").onclick = startRefresh;
    return;
  }
  const deltas = new Map();
  if (opts.base) {
    const old = new Map([...opts.base.favourites, ...opts.base.pool, ...opts.base.meta].map((c) => [c.id, c.score]));
    for (const c of list) { const o = old.get(c.id); if (o != null && c.score != null && c.score !== o) deltas.set(c.id, c.score - o); }
  }
  const ctx = { icon, fav: new Set(fav), mine: new Set(res.pool.map((c) => c.id)), deltas, canBan: draft.bans.some((b) => !b),
                clickHint: "Click: runes & spells", laners: `${ROLE_NAMES[res.role].toLowerCase()} picks`, focus: opts.focus };
  const focus = (opts.focus && list.find((c) => c.id === opts.focus)) || best;
  insp.innerHTML = Picks.inspector(focus, { ...ctx, kicker: opts.kicker || (focus === best ? `Best pick for ${ROLE_NAMES[res.role]}` : "Preview") });
  const nFav = list.filter((c) => ctx.fav.has(c.id)).length;
  const rows = list.map((c, i) => (i === 0 && nFav ? '<div class="lk-sep">Your favourites</div>' : "")
    + (i === nFav ? `<div class="lk-sep">Best for this draft${nFav ? "" : ""}</div>` : "") + Picks.row(c, i, ctx)).join("");
  Picks.flip(box, rows);
  box.classList.toggle("fade-deltas", !!opts.fade);
}

function renderBanner(res, extra) {
  const el = $("dv-banner"), p = dataStatus?.progress;
  let html = "";
  if (extra) html = `<div class="lk-banner lk-preview">${extra}</div>`;
  else if (p?.running) html = `<div class="lk-banner"><span>Downloading matchups${p.role ? ` · <b>${ROLE_NAMES[p.role] || p.role}</b>` : ""}</span>
      <span class="lk-prog"><i style="width:${Math.round(100 * p.done / Math.max(1, p.total))}%"></i></span><span>${p.done}/${p.total}</span></div>`;
  else if (res && !res.has_details) html = `<div class="lk-banner"><span>No matchup data for ${ROLE_NAMES[res.role]} yet: Lane, Duo and Counter Radar are empty.</span><button id="dv-dl2">Download</button></div>`;
  if (el.innerHTML !== html) el.innerHTML = html;
  if ($("dv-dl2")) $("dv-dl2").onclick = startRefresh;
}

// list hover: preview that pick in the draft (ghost in your slot, duo numbers, comp change, likely counters)
let rowLeave = null;
$("dv-list").addEventListener("mouseover", (e) => {
  const r = e.target.closest(".lk-row");
  if (!r || !lastRes || hoverPlace) return;
  clearTimeout(rowLeave);
  if (previewCard?.id === r.dataset.champ) return;
  previewCard = [...lastRes.favourites, ...lastRes.pool, ...lastRes.meta].find((c) => c.id === r.dataset.champ) || null;
  if (!previewCard) return;
  renderBoard();
  const fav = settings.favourites[lastRes.role] || [];
  $("dv-insp").innerHTML = Picks.inspector(previewCard, { icon, fav: new Set(fav), mine: new Set(lastRes.pool.map((c) => c.id)),
    canBan: draft.bans.some((b) => !b), kicker: "Preview", laners: `${ROLE_NAMES[lastRes.role].toLowerCase()} picks` });
});
$("dv-list").addEventListener("mouseleave", () => {
  rowLeave = setTimeout(() => { if (!previewCard || !lastRes) return; previewCard = null; renderBoard(); renderPicks(lastRes); }, 120);
});
$("dv-insp").addEventListener("mouseenter", () => clearTimeout(rowLeave));
$("dv-insp").addEventListener("mouseleave", () => $("dv-list").dispatchEvent(new Event("mouseleave")));
// a threat in the inspector: ban it (manual drafting)
$("dv-insp").addEventListener("click", (e) => {
  const t = e.target.closest("[data-threat]");
  if (!t) return;
  e.stopPropagation();
  const i = draft.bans.findIndex((b) => !b);
  if (i < 0 || taken().has(t.dataset.threat)) return;
  history.push(JSON.stringify(draft));
  stopLive();
  draft.bans[i] = t.dataset.threat;
  update();
});
$("dv-list").addEventListener("click", (e) => {
  const r = e.target.closest(".lk-row");
  if (r) { runePicked = true; loadRunes(r.dataset.champ); showSide("runes"); }
});
$("dv-insp").addEventListener("click", (e) => {
  const r = e.target.closest(".lk-insp");
  if (r && !e.target.closest("[data-threat]")) { runePicked = true; loadRunes(r.dataset.champ); showSide("runes"); }
});
async function startRefresh() {
  await api(`/api/refresh?role=${myRole()}`, {}).catch(() => null);
  loadStatus();
}

// ---------- runes & spells ----------
let runeChamp = null, runeShown = null, runeData = null, runePicked = false, runeFrom = null, runeFromManual = false;  // runeFrom = {name, tag, region}
const REGIONS = ["EUW", "EUNE", "NA", "KR", "BR", "LAN", "LAS", "OCE", "JP", "TR", "RU", "ME", "SG", "TW", "VN"];
function runeSourceBar() {
  $("rune-src").innerHTML = `<button data-src="pros" class="${runeFrom ? "" : "active"}">Top players</button>
    <input id="rf-id" placeholder="Player: Name#TAG" value="${runeFrom ? `${runeFrom.name}#${runeFrom.tag}` : ""}">
    <select id="rf-region">${REGIONS.map((r) => `<option ${r === (runeFrom?.region || "EUW") ? "selected" : ""}>${r}</option>`).join("")}</select>
    <button data-src="player" class="${runeFrom ? "active" : ""}">Use player</button>`;
  $("rune-src").querySelector('[data-src="pros"]').onclick = () => { runeFrom = null; runeFromManual = true; runeSourceBar(); if (runeShown) loadRunes(runeShown); };
  const go = () => {
    const [name, tag] = $("rf-id").value.split("#").map((x) => x.trim());
    if (!name || !tag) { $("rf-id").focus(); return; }
    runeFrom = { name, tag, region: $("rf-region").value }; runeFromManual = true; runeSourceBar(); if (runeShown) loadRunes(runeShown);
  };
  $("rune-src").querySelector('[data-src="player"]').onclick = go;
  $("rf-id").onkeydown = (e) => { if (e.key === "Enter") go(); };
}
let runeNames = {}, shards = {};
const runeImg = (id, cls = "ri") => runeIcons[id] ? `<img class="${cls}" title="${runeNames[id] || ""}" src="https://ddragon.leagueoflegends.com/cdn/img/${runeIcons[id]}" alt="">`
  : shards[id] ? `<img class="${cls} shard" title="${shards[id].name}" src="${shards[id].icon}" alt="">` : `<span class="${cls}"></span>`;
// Flash (id 4) goes on the key you chose in Settings: D = first spell, F = second
const orderSpells = (sp) => { if (!sp || sp.length !== 2 || !sp.includes(4)) return sp || []; const o = sp.find((x) => x !== 4); return (settings.flash || "D") === "D" ? [4, o] : [o, 4]; };
const spellImg = (k) => spellIcons[k] ? `<img class="ri" src="${DD()}/img/spell/${spellIcons[k]}" alt="">` : "";

function syncRuneChamp() {
  const want = draft.my_pick || (runePicked ? runeChamp : null);
  if (want && want !== runeShown) loadRunes(want);
}
async function loadRunes(id) {
  runeChamp = runeShown = id; runeData = null;
  const role = myRole();
  $("runes-for").textContent = `for ${champs[id].name} · ${ROLE_NAMES[role]}`;
  $("runes-tab-champ").textContent = `· ${champs[id].name}`;
  $("runes-body").innerHTML = `<p class="fineprint">Looking at what ${runeFrom ? runeFrom.name : `the best ${champs[id].name} players`} run (OP.GG, ~5 s)…</p>`;
  const saved = !runeFromManual && (settings.players || {})[id]?.[0];
  if (!runeFromManual) { runeFrom = saved || null; runeSourceBar(); }
  try {
    runeData = runeFrom ? await api(`/api/player-runes?name=${encodeURIComponent(runeFrom.name)}&tag=${encodeURIComponent(runeFrom.tag)}&region=${runeFrom.region}&champ_id=${id}&role=${role}`)
      : await api(`/api/runes/${id}?role=${role}`);
  } catch (e) { runeData = { error: e.message }; }
  if (runeShown === id) renderRunes();
}
function renderRunes(el = $("runes-body"), d = runeData, champId = runeShown) {
  if (d.error) { el.innerHTML = `<p class="fineprint">${d.error}</p>`; return; }
  const pg = d.page;
  const total = d.keystones.reduce((n, k) => n + k.games, 0);
  const pageHtml = pg ? `<div class="rp">
      <div class="rp-tree">${runeImg(pg.primary, "ri tree")}${pg.perks.slice(0, 4).map((x, i) => runeImg(x, i ? "ri" : "ri key")).join("")}</div>
      <div class="rp-tree">${runeImg(pg.secondary, "ri tree")}${pg.perks.slice(4, 6).map((x) => runeImg(x)).join("")}</div>
      <div class="rp-tree">${pg.perks.slice(6).map((x) => runeImg(x, "ri sm")).join("")}</div>
      <div class="rp-tree">${orderSpells(d.spells).map(spellImg).join("")}<span class="fineprint">Flash on ${settings.flash || "D"}</span></div></div>
    <p class="fineprint">${d.note} Spells: most common among ${d.spells_from}.</p>
    <div class="rp-btns"><button class="imp-runes primary">Import runes</button><button class="imp-spells">Import spells</button><span class="imp-msg fineprint"></span></div>` : '<p class="fineprint">No rune page found on OP.GG.</p>';
  const pros = d.pros.map((p) => `<span class="pro">${p.name}<small>${p.region} · ${p.play} games</small></span>`).join("");
  const ks = d.keystones.map((k) => `<div class="ks">${runeImg(k.keystone, "ri key")}${runeImg(k.secondary, "ri sm")}<span>${runeNames[k.keystone] || k.keystone}</span>
    <div class="ks-bar"><i style="width:${(100 * k.games) / Math.max(1, total)}%"></i></div><b>${Math.round((100 * k.games) / Math.max(1, total))}%</b></div>`).join("");
  const games = d.games.slice(0, 12).map((g) => `<div class="pg ${g.win ? "w" : "l"}"><span class="pg-who">${g.player}<small>${g.region}</small></span>
    ${runeImg(g.keystone, "ri key")}${runeImg(g.secondary, "ri sm")}${orderSpells(g.spells).map(spellImg).join("")}<span class="fineprint">${g.win ? "Win" : "Loss"} · ${ago(new Date(g.time).getTime())}</span></div>`).join("");
  el.innerHTML = `<div class="runes-grid">
    <div class="pcard"><h4>Recommended page</h4>${pageHtml}</div>
    <div class="pcard"><h4>${d.player ? `What ${d.pros[0]?.name} runs on ${champs[champId].name}` : `What the best ${champs[champId].name} players run`} <small class="fineprint">(${total} recent games)</small></h4>${ks || '<p class="fineprint">No recent games found.</p>'}
      <div class="pros">${pros}</div></div>
    <div class="pcard"><h4>Their latest games</h4>${games || '<p class="fineprint">–</p>'}</div></div>`;
  if (!pg) return;
  el.querySelector(".imp-runes").onclick = async () => {
    const r = await api("/api/import/runes", { name: champs[champId].name, primary: pg.primary, secondary: pg.secondary, perks: pg.perks });
    el.querySelector(".imp-msg").textContent = r.ok ? `Rune page set${r.replaced ? ` (replaced “${r.replaced}”)` : ""}.` : `Couldn't import: ${r.error}`;
  };
  el.querySelector(".imp-spells").onclick = async () => {
    const [s1, s2] = orderSpells(d.spells);
    const r = await api("/api/import/spells", { spell1: s1, spell2: s2 });
    el.querySelector(".imp-msg").textContent = r.ok ? "Summoner spells set." : `Couldn't import: ${r.error}`;
  };
}

function showSide(which) {
  document.querySelectorAll(".side-tabs [data-side]").forEach((b) => b.classList.toggle("active", b.dataset.side === which));
  document.querySelector("#view-draft .suggestions").hidden = which !== "sug";
  $("runes-sec").hidden = which !== "runes";
}
document.querySelector(".side-tabs").addEventListener("click", (e) => { const b = e.target.closest("[data-side]"); if (b) showSide(b.dataset.side); });

// ---------- builds (Blitz-style build page) ----------
let bChamp = null, bRole = null, bSel = { kind: "best" }, bData = {}, bFollowed = null;
const SHARD_ROWS = [[5008, 5005, 5007], [5008, 5010, 5001], [5011, 5013, 5001]];
let styles = [], itemsInfo = {};
let bMode = "ranked";
// URF / Nexus Blitz: OP.GG's API rejects every position value for them, so they aren't offered
const B_MODES = [["ranked", "Ranked Solo"], ["flex", "Ranked Flex"], ["aram", "ARAM"]];
const bKey = () => `${bChamp}|${bMode === "aram" ? "" : bRole}|${bMode}`;

function followPick(id) {
  if (!id || id === bFollowed) return;
  bFollowed = id;
  bChamp = id; bRole = myRole(); bSel = defaultSel(id);
  if (!$("view-draft").hidden && live.on) document.querySelector('nav [data-view="builds"]').click();
  else if (!$("view-builds").hidden) renderBuilds();
}
function defaultSel(id) {
  const p = (settings.players || {})[id]?.[0];
  return p ? { kind: "player", p } : { kind: "best" };
}
async function bLoad(kind, p) {
  const k = `${bKey()}|${kind}|${p ? `${p.name}#${p.tag}@${p.region}` : ""}`;
  if (bData[k]) return bData[k];
  const q = kind === "player" ? `&name=${encodeURIComponent(p.name)}&tag=${encodeURIComponent(p.tag)}&region=${p.region}` : "";
  bData[k] = api(`/api/build/${bChamp}?role=${bRole}&mode=${bMode}&source=${kind === "game" ? "pros" : kind}${q}`).catch((e) => ({ error: e.message }));
  return bData[k];
}

async function renderBuilds() {
  bRole ||= myRole();
  $("b-roles").innerHTML = ROLES.map((r) => `<button data-brole="${r}" class="${r === bRole ? "active" : ""}" title="${ROLE_NAMES[r]}">${posIcon(r)}</button>`).join("")
;
  $("b-roles").hidden = bMode === "aram";
  $("b-modes").innerHTML = B_MODES.map(([k, l]) => `<button data-bmode="${k}" class="${bMode === k ? "active" : ""}">${l}</button>`).join("");
  if (bMode !== "ranked") bSel = { kind: "best" };  // pro / player builds come from ranked solo games
  $("b-champ-btn").innerHTML = bChamp ? `${icon(bChamp)}<b>${champs[bChamp].name}</b> ▾` : "Pick a champion ▾";
  $("b-follow").textContent = live.on && live.connected ? "● follows your pick in champ select" : "";
  $("view-builds").classList.toggle("empty", !bChamp);  // nothing but the pickers until a champion is chosen
  if (!bChamp) return;
  const k = bKey();
  $("b-list").innerHTML = '<p class="fineprint">Loading…</p>';
  $("b-main").innerHTML = '<p class="fineprint">Loading build from OP.GG…</p>';
  const best = await bLoad("best");
  if (bKey() !== k) return;
  if (best.error) { $("b-main").innerHTML = `<p class="fineprint">${best.error}</p>`; $("b-list").innerHTML = ""; return; }
  renderBList(best, null);
  let view = null;
  if (bSel.kind === "best") view = bestView(best.best);
  else {
    $("b-main").innerHTML = `<p class="fineprint">Loading ${bSel.kind === "player" ? `${bSel.p.name}'s` : "pro"} builds (OP.GG, ~5 s)…</p>`;
    const d = await bLoad(bSel.kind === "game" ? "pros" : bSel.kind, bSel.p);
    if (bKey() !== k) return;
    if (d.error) { $("b-main").innerHTML = `<p class="fineprint">${d.error}</p>`; return; }
    view = bSel.kind === "game" ? gameView(bSel.g, d, best.best) : fromView(d.from, best.best, bSel.kind === "player" ? `${bSel.p.name}#${bSel.p.tag}` : "Top one-tricks");
  }
  renderBMain(view, best);
  if (bMode === "ranked") bLoad("pros").then((pros) => { if (bKey() === k && !pros.error) renderBList(best, pros); });
}

function bestView(b) {
  return { label: `OP.GG ${b.mode && b.mode !== "ranked" ? B_MODES.find((m) => m[0] === b.mode)?.[1] : "Emerald+"} most popular`, page: b.page, spells: b.spells?.ids || [], partial: false,
    items: { starter: b.items.starter?.ids || [], core: b.items.core?.ids || [], boots: b.items.boots?.ids || [],
      situational: [...new Set([...(b.items.fourth || []), ...(b.items.last || [])].flatMap((x) => x?.ids || []))].filter((x) => !(b.items.core?.ids || []).includes(x)) },
    wr: b.page?.play ? b.page.win / b.page.play : null, games: b.page?.play, note: "" };
}
function fromView(f, best, label) {
  return { label, page: f.page, spells: f.spells, partial: false, note: f.note,
    items: { starter: best.items.starter?.ids || [], core: f.items.core.slice(0, 3).map((x) => x.id), boots: f.items.boots.slice(0, 1).map((x) => x.id),
      situational: f.items.core.slice(3).map((x) => x.id), shares: Object.fromEntries([...f.items.core, ...f.items.boots].map((x) => [x.id, x.share])) },
    games: f.games.length, wr: f.games.length ? f.games.filter((g) => g.win).length / f.games.length : null, starterFrom: "OP.GG" };
}
function gameView(g, d, best) {
  const pg = d.from.page;
  const same = pg && pg.primary === g.primary && pg.secondary === g.secondary;
  return { label: `${g.player} · ${g.win ? "Win" : "Loss"} · ${ago(new Date(g.time).getTime())}`, spells: g.spells,
    page: same ? { ...pg, perks: [g.keystone, ...pg.perks.slice(1)] } : { primary: g.primary, secondary: g.secondary, perks: [g.keystone] },
    partial: !same, note: same ? "Keystone and trees from this game; minor runes from the most common page with the same trees." : "OP.GG only tells the keystone and trees of this game.",
    items: { final: g.items } };
}

function renderBList(best, pros) {
  const b = best.best, sel = bSel;
  const row = (attrs, active, iconsHtml, title, sub) => `<button class="b-row${active ? " active" : ""}" ${attrs}><span class="b-row-t"><b>${title}</b><small>${sub}</small></span><span class="b-row-i">${iconsHtml}</span></button>`;
  const ks = (id) => runeImg(id, "ri sm");
  const saved = (settings.players || {})[bChamp] || [];
  const wr = b.page?.play ? `${Math.round((100 * b.page.win) / b.page.play)}%` : "";
  let html = `<h5>OP.GG builds</h5>` + row('data-bsel="best"', sel.kind === "best", `${ks(b.page?.perks?.[0])}${(b.items.core?.ids || []).slice(0, 3).map(itemIcon).join("")}<em>${wr}</em>`, "Most popular", `Emerald+ · ${(b.page?.play || 0).toLocaleString()} games`)
    + row('data-bsel="pros"', sel.kind === "pros", pros ? `${ks(pros.from.page?.perks?.[0])}${pros.from.items.core.slice(0, 3).map((x) => itemIcon(x.id)).join("")}` : "", "Top one-tricks", pros ? `${pros.from.pros.length} players · ${pros.from.games.length} games` : "loading…");
  html += `<h5>Saved players</h5>` + (saved.map((p, i) => row(`data-bsel="player" data-i="${i}"`, sel.kind === "player" && sel.p.name === p.name && sel.p.tag === p.tag, `<em>${p.region}</em>`, p.name, `#${p.tag}`)).join("")
    || `<p class="fineprint">None for ${champs[bChamp].name}.</p>`)
    + `<div class="b-save"><input id="b-save-id" placeholder="Save player: Name#TAG"><select id="b-save-region">${REGIONS.map((r) => `<option>${r}</option>`).join("")}</select><button id="b-save-btn">＋</button></div>`;
  html += `<h5>Pro builds <small class="fineprint">(latest games of the best ${champs[bChamp].name} players)</small></h5>`
    + (pros ? pros.from.games.slice(0, 15).map((g, i) => row(`data-bsel="game" data-i="${i}"`, sel.kind === "game" && sel.g === g, `${ks(g.keystone)}${(g.items || []).filter((x) => itemsInfo[x]?.final && itemsInfo[x]?.gold >= 2000).slice(0, 3).map(itemIcon).join("")}`,
      g.player, `${g.region} · ${g.win ? "Win" : "Loss"} · ${ago(new Date(g.time).getTime())}`)).join("") : '<p class="fineprint">Loading pro games…</p>');
  $("b-list").innerHTML = html;
  $("b-list").querySelectorAll("[data-bsel]").forEach((el) => (el.onclick = () => {
    const k = el.dataset.bsel;
    bSel = k === "player" ? { kind: k, p: saved[Number(el.dataset.i)] } : k === "game" ? { kind: k, g: pros.from.games[Number(el.dataset.i)] } : { kind: k };
    renderBuilds();
  }));
  $("b-save-btn").onclick = async () => {
    const [name, tag] = $("b-save-id").value.split("#").map((x) => x.trim());
    if (!name || !tag) return $("b-save-id").focus();
    const p = { name, tag, region: $("b-save-region").value };
    settings.players = { ...(settings.players || {}), [bChamp]: [...saved, p] };
    settings = await api("/api/settings", settings);
    bSel = { kind: "player", p }; renderBuilds();
  };
}

function runeTree(styleId, picked, secondary) {
  const st = styles.find((x) => x.id === styleId);
  if (!st) return "";
  const rows = secondary ? st.slots.slice(1) : st.slots;
  return `<div class="rt${secondary ? " sec" : ""}"><div class="rt-head">${styles.map((x) => `<img class="${x.id === styleId ? "on" : ""}" src="https://ddragon.leagueoflegends.com/cdn/img/${x.icon}" title="${x.name}" alt="">`).join("")}</div>
    ${rows.map((r, ri) => `<div class="rt-row${!secondary && ri === 0 ? " keys" : ""}">${r.map((id) => `<img class="${picked.includes(id) ? "on" : ""}" title="${runeNames[id] || ""}" src="https://ddragon.leagueoflegends.com/cdn/img/${runeIcons[id]}" alt="">`).join("")}</div>`).join("")}</div>`;
}

function renderBMain(v, best) {
  const pg = v.page;
  const shardsHtml = pg && pg.perks.length === 9 ? `<div class="rt shards">${SHARD_ROWS.map((r, i) => `<div class="rt-row">${r.map((id) => `<img class="${pg.perks[6 + i] === id ? "on" : ""}" title="${shards[id]?.name || ""}" src="${shards[id]?.icon || ""}" alt="">`).join("")}</div>`).join("")}</div>` : "";
  const runes = pg ? `${runeTree(pg.primary, pg.perks.slice(0, 4), false)}${runeTree(pg.secondary, pg.perks.slice(4, 6), true)}${shardsHtml}` : '<p class="fineprint">No rune data.</p>';
  const it = v.items;
  const share = (id) => (it.shares?.[id] != null ? `<small>${Math.round(100 * it.shares[id])}%</small>` : "");
  const itemRow = (label, ids, arrows) => ids?.length ? `<div class="b-items"><span>${label}</span><div>${ids.map((id) => `<span class="b-item" title="${itemsInfo[id]?.name || ""}">${itemIcon(id)}${share(id)}</span>`).join(arrows ? '<i class="arr">›</i>' : "")}</div></div>` : "";
  const items = it.final ? itemRow("Final items (this game)", it.final.filter(Boolean)) :
    itemRow("Starting items", it.starter) + itemRow("Core build", it.core, true) + itemRow("Boots", it.boots) + itemRow("Situational", it.situational);
  const sk = best.best.skills, ab = Object.fromEntries((best.abilities || []).map((a) => [a.key, a]));
  const skills = sk.order.length ? `<div class="b-skills"><div class="b-max"><b>Skill max order</b><div>${sk.max.map((k) => `<span class="sk">${ab[k] ? `<img src="${ab[k].icon}" alt="">` : ""}<i>${k}</i></span>`).join('<i class="arr">›</i>')}</div>
      <small class="fineprint">OP.GG ${bMode === "ranked" ? "Emerald+" : B_MODES.find((m) => m[0] === bMode)[1]} · ${sk.play ? `${Math.round((100 * sk.win) / sk.play)}% WR · ${sk.play.toLocaleString()} games` : ""}</small></div>
    <table class="sk-grid"><tr><td></td>${Array.from({ length: 18 }, (_, i) => `<th>${i + 1}</th>`).join("")}</tr>
      ${["Q", "W", "E", "R"].map((k) => `<tr><td>${ab[k] ? `<img src="${ab[k].icon}" alt="">` : k}</td>${Array.from({ length: 18 }, (_, i) => `<td class="${sk.order[i] === k ? `on k${k}` : ""}">${sk.order[i] === k ? k : ""}</td>`).join("")}</tr>`).join("")}</table></div>` : "";
  $("b-main").innerHTML = `
    <div class="b-head"><div><b>${v.label}</b>${v.wr != null ? `<span class="${v.wr >= 0.5 ? "good" : "bad"}"> ${Math.round(100 * v.wr)}% WR</span>` : ""}${v.games ? `<span class="fineprint"> · ${v.games.toLocaleString()} games</span>` : ""}</div>
      <span class="fineprint">Patch ${best.best.tier ? "" : ""}${$("status-text").textContent.match(/patch ([\d.]+)/)?.[1] || ""}</span></div>
    <div class="b-body">
      <div class="b-runes"><h5>Runes</h5><div class="rt-wrap">${runes}</div>${v.note ? `<p class="fineprint">${v.note}</p>` : ""}${v.partial ? '<p class="fineprint">Import is off: the full page isn\'t known.</p>' : ""}</div>
      <div class="b-right"><h5>Summoner spells</h5><div class="b-spells">${orderSpells(v.spells).map(spellImg).join("")}<span class="fineprint">Flash on ${settings.flash || "D"}</span></div>
        <h5>Items</h5>${items}</div>
    </div>${skills}`;
  $("b-imp-runes").disabled = !pg || v.partial || pg.perks.length !== 9;
  $("b-imp-runes").onclick = async () => {
    const r = await api("/api/import/runes", { name: champs[bChamp].name, primary: pg.primary, secondary: pg.secondary, perks: pg.perks });
    $("b-msg").textContent = r.ok ? `Rune page set${r.replaced ? ` (replaced “${r.replaced}”)` : ""}.` : `Couldn't import: ${r.error}`;
  };
  $("b-imp-spells").disabled = (v.spells || []).length !== 2;
  $("b-imp-spells").onclick = async () => {
    const [s1, s2] = orderSpells(v.spells);
    const r = await api("/api/import/spells", { spell1: s1, spell2: s2 });
    $("b-msg").textContent = r.ok ? "Summoner spells set." : `Couldn't import: ${r.error}`;
  };
}

$("b-modes").addEventListener("click", (e) => { const b = e.target.closest("[data-bmode]"); if (b) { bMode = b.dataset.bmode; renderBuilds(); } });
$("b-roles").addEventListener("click", (e) => { const b = e.target.closest("[data-brole]"); if (b) { bRole = b.dataset.brole; renderBuilds(); } });
$("b-champ-btn").onclick = () => {
  const d = $("b-champ-drop"); d.hidden = !d.hidden;
  if (!d.hidden) { $("b-champ-search").value = ""; drawBChamps(); $("b-champ-search").focus(); }
};
function drawBChamps() {
  $("b-champ-grid").innerHTML = sorted().filter((c) => matches(c, $("b-champ-search").value)).map((c) => `<button class="champ" data-id="${c.id}">${icon(c.id)}<span>${c.name}</span></button>`).join("");
}
$("b-champ-search").oninput = drawBChamps;
$("b-champ-search").onkeydown = (e) => { if (e.key === "Enter") $("b-champ-grid").querySelector("[data-id]")?.click(); };
$("b-champ-grid").onclick = (e) => {
  const b = e.target.closest("[data-id]");
  if (!b) return;
  $("b-champ-drop").hidden = true; bChamp = b.dataset.id; bSel = defaultSel(bChamp);
  const main = Object.entries(tierData?.meta || {}).find(([, m]) => (m[bChamp]?.role_rate || 0) >= 0.5)?.[0];
  if (main) bRole = main;
  renderBuilds();
};

// ---------- saved players (settings) ----------
let knownPlayers = { players: [] };
async function renderKnown() {
  knownPlayers = await api("/api/known-players");
  $("known-list").innerHTML = knownPlayers.players.map((p, i) => `<div class="kp-row"><b>${p.label}</b><span class="sd-kind ${p.kind.toLowerCase()}">${p.kind}</span>
      <span class="kp-accs">${p.accounts.map((a, j) => `<span class="kp-acc">${a.name}<small>#${a.tag} · ${a.region}</small><button data-kdel="${i}|${j}" title="Remove account">✕</button></span>`).join("")}</span></div>`).join("")
    || '<p class="fineprint">Nobody yet. Add a streamer and each of their accounts (Riot ID + region); they then show at the top of the search bar.</p>';
  $("kp-region").innerHTML = REGIONS.map((r) => `<option>${r}</option>`).join("");
}
async function saveKnown() { knownPlayers = await api("/api/known-players", knownPlayers); renderKnown(); }
$("known-list").addEventListener("click", (e) => {
  const b = e.target.closest("[data-kdel]");
  if (!b) return;
  const [i, j] = b.dataset.kdel.split("|").map(Number);
  knownPlayers.players[i].accounts.splice(j, 1);
  if (!knownPlayers.players[i].accounts.length) knownPlayers.players.splice(i, 1);
  saveKnown();
});
$("kp-add").onclick = () => {
  const label = $("kp-label").value.trim(), [name, tag] = $("kp-id").value.split("#").map((x) => x.trim());
  if (!label) return $("kp-label").focus();
  if (!name || !tag) return $("kp-id").focus();
  let p = knownPlayers.players.find((x) => x.label.toLowerCase() === label.toLowerCase());
  if (!p) { p = { label, kind: $("kp-kind").value, accounts: [] }; knownPlayers.players.push(p); }
  p.accounts.push({ name, tag, region: $("kp-region").value });
  $("kp-id").value = "";
  saveKnown();
};
function renderSavedPlayers() {
  const sp = settings.players || {};
  $("saved-players").innerHTML = Object.entries(sp).map(([c, list]) => list.map((p, i) => `<div class="sp-row">${champs[c] ? icon(c) : ""}<b>${champs[c]?.name || c}</b><span>${p.name}<small>#${p.tag}</small></span><em>${p.region}</em><button data-del="${c}|${i}" title="Remove">✕</button></div>`).join("")).join("")
    || '<p class="fineprint">No saved players yet. Example: Rengar → a Rengar one-trick you like.</p>';
  $("sp-champs").innerHTML = sorted().map((c) => `<option value="${c.name}">`).join("");
  $("sp-region").innerHTML = REGIONS.map((r) => `<option>${r}</option>`).join("");
}
$("saved-players").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-del]");
  if (!b) return;
  const [c, i] = b.dataset.del.split("|");
  settings.players[c] = settings.players[c].filter((_, j) => j !== Number(i));
  settings = await api("/api/settings", settings); renderSavedPlayers();
});
$("sp-add").onclick = async () => {
  const c = sorted().find((x) => x.name.toLowerCase() === $("sp-champ").value.trim().toLowerCase());
  const [name, tag] = $("sp-id").value.split("#").map((x) => x.trim());
  if (!c) return $("sp-champ").focus();
  if (!name || !tag) return $("sp-id").focus();
  settings.players = { ...(settings.players || {}), [c.id]: [...((settings.players || {})[c.id] || []), { name, tag, region: $("sp-region").value }] };
  settings = await api("/api/settings", settings);
  $("sp-id").value = ""; renderSavedPlayers();
};

// ---------- accounts & player search ----------
const profIcon = (i) => i != null ? `<img src="https://ddragon.leagueoflegends.com/cdn/${ddVersion}/img/profileicon/${i}.png" alt="">` : `<span class="noicon"></span>`;
$("acct-btn").onclick = async () => {
  const m = $("acct-menu");
  if (!m.hidden) { m.hidden = true; return; }
  const r = await api("/api/accounts");
  m.innerHTML = (r.accounts.length ? r.accounts.map((a) => `<button data-puuid="${a.puuid}">${profIcon(a.icon)}<span>${a.name}<small>#${a.tag}</small></span>${a.puuid === r.current ? '<em>logged in</em>' : ""}</button>`).join("")
    : '<p class="fineprint">Log in to the League client with each account once and it shows up here.</p>')
    + '<p class="fineprint">Accounts appear after you log in with them once while Lockin runs.</p>';
  m.hidden = false;
};
$("acct-menu").onclick = (e) => { const b = e.target.closest("[data-puuid]"); if (b) { $("acct-menu").hidden = true; openPlayer(b.dataset.puuid); } };
let searchSeq = 0, searchTimer = null, myRegion = null;
api("/api/status").then((st) => (myRegion = st.region || null)).catch(() => {});
$("player-search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    const q = $("player-search").value, seq = ++searchSeq, drop = $("search-drop");
    if (!q.trim()) { drop.hidden = true; return; }
    const reg = $("search-region").value;
    const res = await api(`/api/search?q=${encodeURIComponent(q)}&region=${reg}`);
    if (seq !== searchSeq) return;
    const [n, t] = q.split("#").map((x) => x.trim());
    const ic = (r) => (typeof r.icon === "string" && r.icon.startsWith("http") ? `<img src="${r.icon}" alt="">` : profIcon(r.icon));
    const btn = (r) => (r.region && !(r.puuid && r.region === myRegion)
      ? `<button data-opgg="${r.region}" data-name="${r.name.replace(/"/g, "&quot;")}" data-tag="${r.tag}">`
      : `<button data-puuid="${r.puuid}">`) + `${ic(r)}<span>${r.name}<small>#${r.tag}</small></span><em>${r.region ? r.region + " · " : ""}${r.pro ? "" : r.source}</em></button>`;
    // people (streamers / pros) first, each with all their accounts
    const groups = {};
    res.filter((r) => r.pro).forEach((r) => ((groups[`${r.pro}|${r.source}|${r.team || ""}`] ||= []).push(r)));
    const people = Object.entries(groups).map(([k, rows]) => { const [label, kind, team] = k.split("|");
      return `<div class="sd-person"><div class="sd-ph"><b>${label}</b><span class="sd-kind ${kind.toLowerCase()}">${kind}</span>${team ? `<small>${team}</small>` : ""}<small>${rows.length} account${rows.length > 1 ? "s" : ""}</small></div>${rows.map(btn).join("")}</div>`; }).join("");
    const others = res.filter((r) => !r.pro);
    drop.innerHTML = people + (others.length ? `${people ? '<div class="sd-sep">Players</div>' : ""}${others.map(btn).join("")}` : "")
      + (n && t ? `<button data-global="1">🌍<span>Search <b>${n}#${t}</b> on ${reg === "ALL" ? "every region" : reg}</span><em>OP.GG</em></button>`
        : `<p class="fineprint">Type the full Riot ID (Name#TAG) to search every region.</p>`);
    drop.hidden = false;
  }, 150);
});
$("search-region").innerHTML = ["ALL", ...REGIONS].map((r) => `<option value="${r}">${r === "ALL" ? "All regions" : r}</option>`).join("");
$("search-region").onchange = () => $("player-search").dispatchEvent(new Event("input"));
$("player-search").addEventListener("keydown", (e) => { if (e.key === "Enter") $("search-drop").querySelector("[data-puuid],[data-global],[data-opgg]")?.click(); if (e.key === "Escape") $("search-drop").hidden = true; });
$("search-drop").addEventListener("click", async (e) => {
  const gl = e.target.closest("[data-global]"), hit = e.target.closest("[data-opgg]");
  if (hit) { $("search-drop").hidden = true; $("player-search").value = ""; openOpgg(hit.dataset.name, hit.dataset.tag, hit.dataset.opgg); return; }
  if (!gl) return;
  e.stopPropagation();
  const [n, t] = $("player-search").value.split("#").map((x) => x.trim());
  gl.outerHTML = `<p class="fineprint" id="gl-wait">Searching ${REGIONS.length} regions…</p>`;
  const res = await api(`/api/lookup?name=${encodeURIComponent(n)}&tag=${encodeURIComponent(t)}&region=${$("search-region").value}`);
  $("gl-wait").outerHTML = res.length ? res.map((r) => `<button data-opgg="${r.region}" data-name="${r.name}" data-tag="${r.tag}">
      <img src="${r.icon_url}" alt=""><span>${r.name}<small>#${r.tag}</small><small> · ${r.ranked.solo ? rankText(r.ranked.solo) : "Unranked"}</small></span><em>${r.region}</em></button>`).join("")
    : `<p class="fineprint">No ${n}#${t} on any region.</p>`;
}, true);
$("search-drop").onclick = (e) => { const b = e.target.closest("[data-puuid]"); if (b) { $("search-drop").hidden = true; $("player-search").value = ""; openPlayer(b.dataset.puuid); } };
document.addEventListener("click", (e) => {
  if (!e.target.closest(".search-wrap")) $("search-drop").hidden = true;
  if (!e.target.closest(".acct-wrap")) $("acct-menu").hidden = true;
});

// ---------- data status / refresh ----------
async function loadStatus() {
  const st = await api("/api/status").catch(() => null);
  if (!st) { setTimeout(loadStatus, 3000); return; }
  const roles = (dataStatus?.roles_with_details || []).join();
  dataStatus = st;
  const p = st.progress;
  const btn = $("refresh");
  if (p.running) {
    $("status-text").textContent = `Downloading stats… ${p.done}/${p.total}${p.role ? ` (${ROLE_NAMES[p.role] || p.role})` : ""}`;
    btn.disabled = true;
    if (st.roles_with_details.join() !== roles) loadSuggestions();  // a role's matchups just arrived
    else if (lastRes && !$("dv-banner").querySelector(".lk-preview")) renderBanner(lastRes);
    setTimeout(loadStatus, 1500);
    return;
  }
  btn.disabled = false;
  if (p.error) $("status-text").textContent = `Refresh failed: ${p.error}`;
  else if (!st.patch) $("status-text").textContent = "No stats yet";
  else {
    const when = new Date(st.fetched_at).toLocaleString();
    $("status-text").textContent = `Patch ${st.patch} · ${st.source} · last downloaded ${when}`;
  }
  loadSuggestions();
}
$("refresh").addEventListener("click", startRefresh);

// ---------- live client ----------
function fromLive(d) {
  const bans = Array(BAN_SLOTS).fill(null);
  d.bans.slice(0, BAN_SLOTS).forEach((b, i) => (bans[i] = b));
  return { allies: { ...d.allies }, enemies: { ...d.enemies }, bans, my_role: d.my_role, my_pick: d.my_pick,
           role_source: d.role_source, live: true, target: { group: "bans", key: 0 } };
}

const PHASES = { None: "in client", Lobby: "in lobby", Matchmaking: "in queue", ReadyCheck: "match found",
  ChampSelect: "champ select", InProgress: "in game", WaitingForStats: "post-game", PreEndOfGame: "post-game", EndOfGame: "post-game" };

async function pollLive() {
  try {
    const st = await api("/api/live");
    const hadAccount = !!account;
    live.connected = st.connected;
    account = st.connected ? st.account : null;
    renderClientBadge(st);
    // a new champ select turns live back on, even if a click paused it last time
    if (st.draft && !live.inSelect) { live.on = true; live.last = null; }
    live.inSelect = !!st.draft;
    if (st.draft && live.on) {
      const key = JSON.stringify(st.draft);
      if (key !== live.last) { live.last = key; draft = fromLive(st.draft); history = []; update(); followPick(draft.my_pick); }
    } else if (!!account !== hadAccount) loadSuggestions(); // your stats appeared/disappeared
    const accKey = JSON.stringify(account);
    if (accKey !== lastAccountKey) { lastAccountKey = accKey; matchCache = null; if (!$("view-account").hidden) renderAccount(); }
    $("live-toggle").classList.toggle("on", live.on && live.connected);
  } catch (e) { /* server restarting */ }
  setTimeout(pollLive, 2000);
}

function rankText(r) {
  return r ? `${r.tier} ${r.division && !["Master", "Grandmaster", "Challenger"].includes(r.tier) ? r.division + " " : ""}${r.lp} LP` : "Unranked";
}

// ---------- phase changes: notifications + live game ----------
let lastPhase = null;
const NOTIFY = { ReadyCheck: "Match found!", ChampSelect: "Champ select started", GameStart: "Game is loading", EndOfGame: "Game over — see your analysis" };
function beep() {
  try { const c = new AudioContext(), o = c.createOscillator(), g = c.createGain();
    o.connect(g); g.connect(c.destination); o.frequency.value = 880; g.gain.setValueAtTime(0.15, c.currentTime);
    g.gain.exponentialRampToValueAtTime(0.001, c.currentTime + 0.6); o.start(); o.stop(c.currentTime + 0.6); } catch {}
}
function onPhase(phase) {
  if (phase === lastPhase) return;
  const prev = lastPhase;
  lastPhase = phase;
  if (prev === null) return; // page just opened
  if (NOTIFY[phase] && localStorage.notif !== "off") {
    beep();
    if (window.Notification && Notification.permission === "granted") new Notification("Lockin", { body: NOTIFY[phase] });
  }
  if (["GameStart", "InProgress"].includes(phase) && live.on) document.querySelector('nav [data-view="live"]').click();
  if (phase === "EndOfGame" && live.on) { matchCache = null; postGameNext = true; document.querySelector('nav [data-view="live"]').click(); }
}
document.getElementById("notif-seg").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-notif]");
  if (!b) return;
  localStorage.notif = b.dataset.notif;
  if (b.dataset.notif === "on" && window.Notification && Notification.permission === "default") await Notification.requestPermission();
  renderNotif();
});
function renderNotif() {
  const on = localStorage.notif !== "off";
  document.querySelectorAll("#notif-seg [data-notif]").forEach((x) => x.classList.toggle("active", (x.dataset.notif === "on") === on));
}

// ---------- live game (loading screen) ----------
let postGameNext = false;
const tierShort = (r) => (r ? `${r.tier}${r.division ? " " + r.division : ""} · ${r.lp} LP` : "Unranked");
const emblem = (r) => `<img class="lg-emb" src="https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-static-assets/global/default/images/ranked-emblem/emblem-${(r?.tier || "unranked").toLowerCase()}.png" alt="">`;
function lgCard(p) {
  const r = p.ranked.solo, wr = r && r.wins != null ? r.wins / Math.max(1, r.wins + r.losses) : null, sc = p.season_champ;
  const splash = champs[p.champ] ? `https://ddragon.leagueoflegends.com/cdn/img/champion/loading/${champs[p.champ].id}_0.jpg` : "";
  return `<div class="lg-card${p.me ? " me" : ""}" style="--bg:url('${splash}')" ${p.puuid ? `data-puuid="${p.puuid}"` : ""}>
    <div class="lg-art"></div>
    <div class="lg-info">
      <b class="lg-name">${p.name || "?"}<small>#${p.tag || ""}</small></b>
      <div class="lg-rank">${emblem(r)}<span>${tierShort(r)}${wr != null ? `<small>${Math.round(100 * wr)}% · ${r.wins + r.losses} games</small>` : ""}</span></div>
      <div class="lg-champ">${champs[p.champ]?.name || ""}${sc ? `<small>${sc[0]} games · ${Math.round((100 * sc[1]) / Math.max(1, sc[0]))}% this season</small>` : "<small>no ranked games on it this season</small>"}</div>
      <div class="lg-tags">${p.tags.map((t) => `<span class="lg-tag ${t.kind}" title="${t.why}">${t.t}</span>`).join("")}</div>
    </div></div>`;
}
async function renderLive() {
  const box = $("live-body");
  if (postGameNext) { postGameNext = false; return renderPostGame(); }
  box.innerHTML = '<p class="fineprint lg-wait">Loading players…</p>';
  let d;
  try { d = await api("/api/loading"); } catch { d = { lobby: null }; }
  if (!d.lobby) {
    box.innerHTML = `<div class="lg-empty"><h2>No game running</h2><p class="fineprint">When your game starts, everyone's rank and a few facts about them show up here (Main, Good farmer, win streak…). After the game you get an analysis.</p>
      <button id="lg-last" class="primary">Analyse my last game</button></div>`;
    $("lg-last").onclick = renderPostGame;
    return;
  }
  box.innerHTML = `<h2 class="lg-h">${d.lobby.queue || "Live game"}</h2>
    <div class="lg-team ally"><h3>Your team</h3><div class="lg-row">${d.lobby.allies.map(lgCard).join("")}</div></div>
    <div class="lg-team enemy"><h3>Enemy team</h3><div class="lg-row">${d.lobby.enemies.map(lgCard).join("")}</div></div>
    <p class="fineprint">Tags come from each player's last 20 games (League client) and this season's ranked stats (OP.GG). Hover a tag to see the numbers.</p>`;
  box.querySelectorAll("[data-puuid]").forEach((x) => (x.onclick = () => openPlayer(x.dataset.puuid)));
}

// ---------- post-game analysis ----------
const PG_STATS = [
  ["CS / min", (p) => p.cs_min, 1, true],
  ["Damage / min", (p, m) => p.damage / m, 0, true],
  ["Gold / min", (p, m) => p.gold / m, 0, true],
  ["Vision / min", (p, m) => p.vision / m, 2, true],
  ["Kill participation", (p) => 100 * p.kp, 0, true, "%"],
  ["Deaths", (p) => p.kda[1], 0, false],
  ["Damage taken / min", (p, m) => p.taken / m, 0, null],
];
async function renderPostGame() {
  const box = $("live-body");
  box.innerHTML = '<p class="fineprint lg-wait">Loading your last game…</p>';
  let games;
  try { games = matchCache || (matchCache = await api("/api/matches")); } catch { box.innerHTML = '<p class="fineprint">Open the League client to see your games.</p>'; return; }
  const real = games.filter((g) => !g.remake && g.me && g.players.length === 10);
  if (!real.length) { box.innerHTML = '<p class="fineprint">No finished 5v5 game in your last 20.</p>'; return; }
  const g = real[0], me = g.me, mins = Math.max(1, g.seconds / 60);
  const same = real.slice(1).filter((x) => x.queue === g.queue);  // ARAM numbers would skew a ranked game and vice versa
  const past = same.map((x) => ({ p: x.me, m: Math.max(1, x.seconds / 60) }));
  const fmt = (v, d, u = "") => `${v.toFixed(d)}${u}`;
  const rows = PG_STATS.map(([label, f, d, higher, u]) => {
    const mine = f(me, mins), lobby = g.players.map((p) => f(p, mins)).sort((a, b) => (higher === false ? a - b : b - a));
    const place = lobby.indexOf(mine) + 1, avg = past.length ? past.reduce((t, x) => t + f(x.p, x.m), 0) / past.length : null;
    const diff = avg ? (mine - avg) / Math.max(0.01, Math.abs(avg)) : 0, better = higher === null ? 0 : (higher ? diff : -diff);
    return { label, mine, avg, place, better, html: `<tr><td>${label}</td><td><b>${fmt(mine, d, u)}</b></td>
      <td>${avg == null ? "–" : fmt(avg, d, u)}${avg != null && higher !== null && Math.abs(better) >= 0.1 ? ` <span class="${better > 0 ? "good" : "bad"}">${better > 0 ? "▲" : "▼"} ${Math.round(100 * Math.abs(diff))}%</span>` : ""}</td>
      <td>${higher === null ? "–" : `<span class="pg-place p${place <= 3 ? "hi" : place >= 8 ? "lo" : "mid"}">#${place} of 10</span>`}</td></tr>` };
  });
  const good = rows.filter((r) => r.better >= 0.15).map((r) => r.label), bad = rows.filter((r) => r.better <= -0.15).map((r) => r.label);
  const myPlace = me.score_rank;
  box.innerHTML = `<div class="pg">
    <div class="pg-head ${me.win ? "win" : "loss"}">${icon(me.champion)}<div><h2>${me.win ? "Victory" : "Defeat"} · ${champs[me.champion]?.name || ""}</h2>
      <p class="fineprint">${g.queue} · ${Math.floor(g.seconds / 60)}:${String(g.seconds % 60).padStart(2, "0")} · ${me.kda.join(" / ")} · ${ago(g.created)}${me.score != null ? ` · Lockin score #${myPlace} of 10` : ""}</p></div></div>
    <div class="pg-sum">
      ${good.length ? `<div class="pg-box good"><b>Better than your usual</b><p>${good.join(", ")}</p></div>` : ""}
      ${bad.length ? `<div class="pg-box bad"><b>Worse than your usual</b><p>${bad.join(", ")}</p></div>` : ""}
      ${!good.length && !bad.length ? `<div class="pg-box"><b>A normal game for you</b><p>Every stat within 15% of your average.</p></div>` : ""}
    </div>
    <table class="pg-t"><thead><tr><th>Stat</th><th>This game</th><th>Your average (last ${past.length} ${g.queue})</th><th>In this lobby</th></tr></thead><tbody>${rows.map((r) => r.html).join("")}</tbody></table>
    <p class="fineprint">Compared with your own previous games and with the other 9 players. Numbers are from the League client.</p>
    <button id="pg-live">Back</button></div>`;
  $("pg-live").onclick = renderLive;
}

function renderClientBadge(st) {
  onPhase(st.connected ? st.phase : null);
  const b = $("acct-btn");
  if (!st.connected) { b.className = "me-pill off"; b.innerHTML = '<i class="dot"></i><span>League client not running</span><em>▾</em>'; return; }
  const a = st.account;
  if (!a) { b.className = "me-pill"; b.innerHTML = '<i class="dot"></i><span>Loading account…</span>'; return; }
  const r = a.ranked.solo, key = JSON.stringify([a.summoner.name, a.summoner.icon, r, st.phase]);
  if (b.dataset.k === key) return;
  b.dataset.k = key;
  b.className = "me-pill";
  b.innerHTML = `<span class="mp-ic">${profIcon(a.summoner.icon)}<i class="dot" title="${PHASES[st.phase] || st.phase}"></i></span>
    <span class="mp-txt"><b>${a.summoner.name}</b><small>${PHASES[st.phase] || st.phase}</small></span>
    ${r ? `<span class="mp-rank"><img src="https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-static-assets/global/default/images/ranked-emblem/emblem-${r.tier.toLowerCase()}.png" alt=""><span>${r.tier[0] + r.tier.slice(1).toLowerCase()}${r.division && !["MASTER", "GRANDMASTER", "CHALLENGER"].includes(r.tier.toUpperCase()) ? " " + r.division : ""}<small>${r.lp} LP</small></span></span>` : '<span class="mp-rank"><span>Unranked</span></span>'}<em>▾</em>`;
}

$("live-toggle").addEventListener("click", () => {
  live.on = !live.on;
  live.last = null; // re-apply the client's draft on the next poll
  renderBoard();
});

// ---------- account ----------
let profileTab = "overview", cmpOther = null;

// ---- header stats: things the rank cards below don't already show ----
function heroStats(a) {
  const out = [], ring = (v, c, inner) => `<div class="hs-ring" style="--v:${(Math.max(0, Math.min(1, v)) * 360).toFixed(1)}deg;--c:${c}"><div>${inner}</div></div>`;
  const tot = a.season?.total || [0, 0];
  if (tot[0]) {
    const wr = tot[1] / tot[0];
    out.push(`<div class="hs">${ring(wr, wr >= 0.5 ? "#3ecf8e" : "#ff6b6b", `<b>${Math.round(100 * wr)}%</b>`)}<div><small>Season win rate</small><b>${tot[1]}W ${tot[0] - tot[1]}L</b><span>${tot[0]} ranked games</span></div></div>`);
  }
  const rec = recentGames().slice(0, 10);
  if (rec.length) {
    let st = 0; for (const g of rec) { if (g.win !== rec[0].win) break; st++; }
    out.push(`<div class="hs"><div class="hs-form">${rec.slice().reverse().map((g) => `<i class="${g.win ? "w" : "l"}" title="${g.win ? "Win" : "Loss"} · ${champs[g.champ]?.name || ""}"></i>`).join("")}</div>
      <div><small>Last ${rec.length} games</small><b class="${rec[0].win ? "good" : "bad"}">${st} ${rec[0].win ? "win" : "loss"}${st > 1 ? (rec[0].win ? "s" : "es") : ""} in a row</b><span>${rec.filter((g) => g.win).length}W ${rec.filter((g) => !g.win).length}L</span></div></div>`);
  }
  const top = Object.entries(a.season?.champions || {}).sort((x, y) => y[1][0] - x[1][0])[0];
  if (top && champs[top[0]] && tot[0]) {
    const share = top[1][0] / tot[0];
    out.push(`<div class="hs">${ring(share, "var(--accent)", icon(top[0]))}<div><small>Main champion</small><b>${champs[top[0]].name}</b><span>${Math.round(100 * share)}% of games · ${Math.round((100 * top[1][1]) / top[1][0])}% WR</span></div></div>`);
  }
  const roles = {}; recentGames().forEach((g) => g.role && (roles[g.role] = (roles[g.role] || 0) + 1));
  const R = { middle: "mid", bottom: "adc", utility: "support" }, rTop = Object.entries(roles).sort((x, y) => y[1] - x[1])[0];
  const n = Object.values(roles).reduce((t, v) => t + v, 0);
  if (rTop) {
    const role = R[rTop[0]] || rTop[0];
    if (ROLE_NAMES[role]) out.push(`<div class="hs">${ring(rTop[1] / n, "#7b9bff", posIcon(role))}<div><small>Main role</small><b>${ROLE_NAMES[role]}</b><span>${rTop[1]} of last ${n} lane games</span></div></div>`);
  }
  return out.join("");
}

// last games in one shape, whether they came from the League client or OP.GG
function recentGames() {
  const gs = curMatches() || [];
  return gs.filter((g) => !g.remake && (g.me || g.champion_id)).map((g) => g.me
    ? { champ: g.me.champion, win: g.me.win, kda: g.me.kda, cspm: g.me.cs_min, role: /ARAM|Arena/i.test(g.queue) ? null : g.me.position || null, players: g.players, team: g.me.team, queue: g.queue, time: g.created }
    : { champ: g.champion_id, win: g.win, kda: g.kda, cspm: g.cs / Math.max(1, g.seconds / 60), role: g.position || null, players: null, queue: g.queue });
}
function champTable(a) {
  const season = a.season?.champions || {}, rec = {};
  for (const g of recentGames()) {
    const r = (rec[g.champ] ||= { n: 0, w: 0, k: 0, d: 0, as: 0, cs: 0, roles: {} });
    r.n++; r.w += g.win; r.k += g.kda[0]; r.d += g.kda[1]; r.as += g.kda[2]; r.cs += g.cspm;
    if (g.role) r.roles[g.role] = (r.roles[g.role] || 0) + 1;
  }
  const ids = [...new Set([...Object.keys(season), ...Object.keys(rec)])].filter((id) => champs[id])
    .sort((x, y) => (season[y]?.[0] || 0) - (season[x]?.[0] || 0) || (rec[y]?.n || 0) - (rec[x]?.n || 0));
  if (!ids.length) return '<p class="fineprint">No games yet.</p>';
  const pc = (w, n) => (n ? `<span class="${w / n >= 0.55 ? "good" : w / n < 0.45 ? "bad" : ""}">${Math.round((100 * w) / n)}%</span>` : "–");
  const ROLE_OPGG = { top: "top", jungle: "jungle", mid: "mid", adc: "adc", support: "support", bottom: "adc", utility: "support", middle: "mid" };
  return `<table class="ct"><thead><tr><th>Champion</th><th>Ranked games<br><small>this season</small></th><th>Win rate<br><small>this season</small></th>
    <th>Recent games</th><th>Recent WR</th><th>KDA</th><th>CS / min</th><th>Roles</th></tr></thead><tbody>${ids.map((id) => {
      const s2 = season[id], r = rec[id];
      const roles = r ? Object.entries(r.roles).sort((x, y) => y[1] - x[1]).map(([ro]) => ROLE_OPGG[ro] && posIcon(ROLE_OPGG[ro])).join("") : "";
      return `<tr><td class="t-champ">${icon(id)}<span>${champs[id].name}</span></td><td>${s2 ? s2[0] : "–"}</td><td>${s2 ? pc(s2[1], s2[0]) : "–"}</td>
        <td>${r ? r.n : "–"}</td><td>${r ? pc(r.w, r.n) : "–"}</td>
        <td>${r ? `<b>${((r.k + r.as) / Math.max(1, r.d)).toFixed(2)}</b> <small>${(r.k / r.n).toFixed(1)} / ${(r.d / r.n).toFixed(1)} / ${(r.as / r.n).toFixed(1)}</small>` : "–"}</td>
        <td>${r ? (r.cs / r.n).toFixed(1) : "–"}</td><td>${roles || "–"}</td></tr>`; }).join("")}</tbody></table>
    <p class="fineprint">Season games and win rate: OP.GG ranked. Recent: the last ${recentGames().length} games we can see (all queues).</p>`;
}
// people you queued with: same team in 2+ of the last games
function duoCard() {
  const gs = recentGames().filter((g) => g.players), mates = {};
  for (const g of gs) for (const p of g.players) {
    if (p.me || p.team !== g.team || !p.puuid || p.puuid === viewing) continue;
    const m = (mates[p.puuid] ||= { name: p.name, tag: p.tag, n: 0, w: 0, champs: {}, last: 0 });
    m.n++; m.last = Math.max(m.last, g.time || 0); m.w += g.win; m.champs[p.champion] = (m.champs[p.champion] || 0) + 1;
  }
  const list = Object.entries(mates).filter(([, m]) => m.n >= 2).sort((x, y) => y[1].n - x[1].n).slice(0, 6);
  if (!gs.length) return "";
  return `<div class="pcard"><h4>Played with <small class="fineprint">(last ${gs.length} games)</small></h4>${list.map(([puuid, m]) => {
    const top = Object.entries(m.champs).sort((x, y) => y[1] - x[1])[0][0];
    return `<div class="champ-row duo" data-puuid="${puuid}">${champs[top] ? icon(top) : ""}<span>${m.name}<small>#${m.tag}</small><small class="duo-last">last game together ${m.last ? ago(m.last) : "?"}</small></span><span>${m.n} games · ${m.w}W ${m.n - m.w}L</span><span class="${m.w / m.n >= 0.5 ? "good" : "bad"}">${Math.round((100 * m.w) / m.n)}%</span></div>`; }).join("")
    || '<p class="fineprint">Nobody twice in a row — mostly solo queue.</p>'}</div>`;
}

async function renderCompare(s, a) {
  const box = $("cmp-body");
  box.innerHTML = '<p class="fineprint">Loading both players from OP.GG…</p>';
  const left = { name: s.name, tag: s.tag, region: a.region || myRegion || "EUW" };
  const get = (x) => api(`/api/opgg-player?name=${encodeURIComponent(x.name)}&tag=${encodeURIComponent(x.tag)}&region=${x.region}`);
  let A, B;
  try { [A, B] = await Promise.all([get(left), get(cmpOther)]); } catch (e) { box.innerHTML = `<p class="fineprint">${e.message}</p>`; return; }
  const sum = (p) => {
    const g = p.games.filter((x) => !x.remake && x.seconds > 300), n = Math.max(1, g.length);
    const [k, d, as] = [0, 1, 2].map((i) => g.reduce((t, x) => t + x.kda[i], 0));
    const solo = p.ranked.solo, sg = p.season?.total || [0, 0];
    const none = !g.length;  // no recent games on OP.GG: show "–", not zeros
    return { solo, games: g.length, wr: none ? null : g.filter((x) => x.win).length / n, kda: none ? null : (k + as) / Math.max(1, d),
      deaths: none ? null : d / n, cs: none ? null : g.reduce((t, x) => t + x.cs / Math.max(1, x.seconds / 60), 0) / n,
      soloWr: solo && solo.wins != null ? solo.wins / Math.max(1, solo.wins + solo.losses) : null, season: sg,
      champs: Object.entries(p.season?.champions || {}).sort((x, y) => y[1][0] - x[1][0]) };
  };
  const x = sum(A), y = sum(B);
  const TIERS = ["Iron", "Bronze", "Silver", "Gold", "Platinum", "Emerald", "Diamond", "Master", "Grandmaster", "Challenger"];
  const rankVal = (r) => (r ? TIERS.indexOf(r.tier) * 1000 + (r.division ? (4 - ({ I: 1, II: 2, III: 3, IV: 4 }[r.division] || 4)) * 100 : 0) + (r.lp || 0) : -1);
  const pc = (v) => (v == null ? "–" : `${Math.round(100 * v)}%`), f = (v, d) => (v == null ? "–" : v.toFixed(d));
  const row = (label, a1, b1, va, vb, higher = true) => {
    const win = va == null || vb == null || va === vb ? 0 : (va > vb) === higher ? 1 : 2;
    return `<tr><td class="${win === 1 ? "cmp-win" : ""}">${a1}</td><th>${label}</th><td class="${win === 2 ? "cmp-win" : ""}">${b1}</td></tr>`;
  };
  const head = (p) => `<div class="cmp-p"><img src="${p.summoner.icon_url}" alt=""><b>${p.summoner.name}<small>#${p.summoner.tag} · ${p.region}</small></b></div>`;
  const common = x.champs.filter(([id]) => y.champs.some(([j]) => j === id)).slice(0, 6);
  const top = (c) => c.slice(0, 5).map(([id, [g, w]]) => champs[id] ? `<div class="champ-row">${icon(id)}<span>${champs[id].name}</span><span>${g} games</span>${pc(w / Math.max(1, g))}</div>` : "").join("");
  box.innerHTML = `<table class="cmp-t"><thead><tr><td>${head(A)}</td><th>vs</th><td>${head(B)}</td></tr></thead><tbody>
    ${row("Solo/Duo rank", rankText(x.solo), rankText(y.solo), rankVal(x.solo), rankVal(y.solo))}
    ${row("Solo/Duo win rate", pc(x.soloWr), pc(y.soloWr), x.soloWr, y.soloWr)}
    ${row("Ranked games this season", x.season[0], y.season[0], null, null)}
    ${row(`Win rate (last games)`, `${pc(x.wr)} <small>${x.games} games</small>`, `${pc(y.wr)} <small>${y.games} games</small>`, x.wr, y.wr)}
    ${row("KDA (last games)", f(x.kda, 2), f(y.kda, 2), x.kda, y.kda)}
    ${row("Deaths per game", f(x.deaths, 1), f(y.deaths, 1), x.deaths, y.deaths, false)}
    ${row("CS / min", f(x.cs, 1), f(y.cs, 1), x.cs, y.cs)}
    </tbody></table>
    <div class="cmp-cols"><div class="pcard"><h4>Most played</h4>${top(x.champs) || '<p class="fineprint">No season data.</p>'}</div>
      <div class="pcard"><h4>Both play</h4>${common.map(([id]) => { const a2 = x.champs.find((c) => c[0] === id)[1], b2 = y.champs.find((c) => c[0] === id)[1];
        return `<div class="champ-row">${icon(id)}<span>${champs[id]?.name}</span><span>${a2[0]} · ${pc(a2[1] / a2[0])}</span><span>${b2[0]} · ${pc(b2[1] / b2[0])}</span></div>`; }).join("") || '<p class="fineprint">No champion in common this season.</p>'}</div>
      <div class="pcard"><h4>Most played</h4>${top(y.champs) || '<p class="fineprint">No season data.</p>'}</div></div>
    <p class="fineprint">From OP.GG: ranked season and last ${Math.max(x.games, y.games)} games of each player. CS/min includes support games.</p>`;
}
let viewing = null, viewed = null;   // another player's puuid and {data, matches}
const curMatches = () => (viewing ? viewed?.matches : matchCache);

async function openOpgg(name, tag, region) {
  const key = `opgg:${region}:${name}#${tag}`;
  viewing = key; viewed = { data: null, matches: null, opgg: { name, tag, region }, runes: null };
  profileTab = "overview";
  document.querySelector('nav [data-view="account"]').click();
  window.scrollTo(0, 0);
  try { viewed.data = await api(`/api/opgg-player?name=${encodeURIComponent(name)}&tag=${encodeURIComponent(tag)}&region=${region}`); viewed.matches = viewed.data.games; }
  catch (e) { viewed.data = { error: e.message }; }
  if (viewing === key) renderAccount();
}

async function openPlayer(puuid) {
  if (!puuid) return;
  if (puuid === account?.puuid) { viewing = viewed = null; }
  else {
    viewing = puuid; viewed = { data: null, matches: null };
    profileTab = "overview";
  }
  document.querySelector('nav [data-view="account"]').click();
  window.scrollTo(0, 0);
  if (!viewing) return;
  try { viewed.data = await api(`/api/player/${puuid}`); } catch (e) { viewed.data = { error: e.message }; }
  if (viewing === puuid) renderAccount();
  try { viewed.matches = await api(`/api/player/${puuid}/matches`); } catch { viewed.matches = []; }
  if (viewing === puuid) renderAccount();
}
document.addEventListener("click", (e) => {
  const l = e.target.closest(".plink");
  if (l) { e.stopPropagation(); openPlayer(l.dataset.puuid); }
}, true);

function bannerUrl(a) {
  const b = !viewing && settings.banner;
  const top = Object.entries(a.season?.champions || {}).sort((x, y) => y[1][0] - x[1][0])[0]?.[0];
  const champ = b?.champion || top;
  return champ ? `https://ddragon.leagueoflegends.com/cdn/img/champion/splash/${champ}_${b?.skin || 0}.jpg` : "";
}

function renderAccount() {
  const el = $("account-body");
  if (viewing) {
    if (!viewed.data) { el.innerHTML = '<p class="fineprint">Loading player…</p>'; return; }
    if (viewed.data.error) { el.innerHTML = `<p class="fineprint">${viewed.data.error}</p><button id="back-me">← Back to my profile</button>`; $("back-me").onclick = () => { viewing = viewed = null; renderAccount(); }; return; }
  }
  if (!viewing && !account) {
    el.innerHTML = `<p class="fineprint">${live.connected ? "Loading your account…" : "Open the League client and log in. Lockin connects by itself."}</p>`;
    return;
  }
  const a = viewing ? viewed.data : account, s = a.summoner;
  const wr = (w, g) => `<span class="${w / g >= 0.5 ? "good" : "bad"}">${Math.round((100 * w) / Math.max(1, g))}%</span>`;
  const rankBig = (label, r, pts) => {
    if (!r) return `<div class="rcard"><div class="rc-top"><div class="rc-emb none"></div><div class="rc-main"><span class="rc-label">${label}</span><strong>Unranked</strong></div></div></div>`;
    const apex = ["Master", "Grandmaster", "Challenger"].includes(r.tier);
    const fill = apex ? 100 : Math.max(2, Math.min(100, r.lp));
    const g = r.wins + r.losses;
    const vals = (pts || []).map((p) => p.value).filter((v) => v != null).slice(-12);
    let spark = "";
    if (vals.length > 1) {
      const lo = Math.min(...vals), hi = Math.max(...vals), W = 260, H = 54;
      const xy = vals.map((v, i) => [8 + (i * (W - 16)) / (vals.length - 1), H - 8 - ((v - lo) / Math.max(1, hi - lo)) * (H - 16)]);
      spark = `<div class="rc-hist"><span>Rank history</span><svg viewBox="0 0 ${W} ${H}"><polyline points="${xy.map((p) => p.join(",")).join(" ")}" />${xy.map(([x, y]) => `<circle cx="${x}" cy="${y}" r="3.2"/>`).join("")}</svg>
        <button class="linkish" data-goto-lp>View full history</button></div>`;
    }
    return `<div class="rcard t-${r.tier.toLowerCase()}"><span class="rc-label">${label}</span><div class="rc-top">
      <img class="rc-emb" src="https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-static-assets/global/default/images/ranked-emblem/emblem-${r.tier.toLowerCase()}.png" alt="">
      <div class="rc-main"><div class="rc-line"><strong class="rc-tier">${r.tier}${r.division && !apex ? " " + r.division : ""}</strong><span>${r.lp} LP</span></div>
        <div class="rc-bar"><i style="width:${fill}%"></i></div>
        <div class="rc-line fineprint">${r.wins == null ? '<span>Win rate hidden by the client</span>' : `<span>${wr(r.wins, g)} WR</span><span>${r.wins}W - ${r.losses}L</span>`}</div></div></div>${spark}</div>`;
  };
  const rankRow = (label, r) => `<div class="rank-row"><span>${label}</span>
    <span class="rank-val">${rankText(r)}</span>${r && r.wins != null ? `<span class="fineprint">${r.wins}W ${r.losses}L · ${wr(r.wins, r.wins + r.losses)}</span>` : ""}</div>`;
  const seasonRows = (n) => Object.entries(a.season?.champions || {}).sort((x, y) => y[1][0] - x[1][0]).slice(0, n)
    .map(([id, [g, w]]) => champs[id] ? `<div class="champ-row${viewed?.opgg ? " pick" : ""}" data-pr="${id}" title="${viewed?.opgg ? "Show the runes they play on it" : ""}">${icon(id)}<span>${champs[id].name}</span><span>${g} games · ${w}W ${g - w}L</span>${wr(w, g)}</div>` : "").join("");
  const tabs = [["overview", "Overview"], ["pool", "Champion Pool"], ["lp", "LP History"], ["compare", "Compare"]]
    .map(([k, l]) => `<button data-tab="${k}" class="${profileTab === k ? "active" : ""}">${l}</button>`).join("");
  let body = "";
  if (profileTab === "overview") {
    body = `<div class="prof-grid">
      <aside>
        ${rankBig("Ranked Solo", a.ranked.solo, a.lp_graph?.solo)}${rankBig("Ranked Flex", a.ranked.flex, a.lp_graph?.flex)}
        <div class="pcard"><h4>Most played this season</h4>${seasonRows(5) || '<p class="fineprint">No season data.</p>'}</div>
        ${duoCard()}
      </aside>
      <section class="plain">${viewed?.opgg ? `<div id="their-runes"></div>` : ""}${qBar()}<div id="match-list">${viewed?.opgg ? opggMatchList(curMatches()) : matchList(curMatches())}</div>
        <p class="fineprint">The client shares the last 20 games.</p></section></div>`;
  } else if (profileTab === "pool") {
    body = `<div class="pcard"><h4>Champions</h4>${seasonHtml(a.season)}${champTable(a)}</div>`;
  } else if (profileTab === "compare") {
    body = `<div class="pcard cmp-form"><h4>Compare with</h4><div class="cmp-wrap"><input id="cmp-id" placeholder="Riot ID (Name#TAG) — type to see friends and recent players" autocomplete="off" value="${cmpOther ? `${cmpOther.name}#${cmpOther.tag}` : ""}"><div id="cmp-drop" class="cmp-drop" hidden></div></div>
      <select id="cmp-region">${REGIONS.map((r) => `<option${r === (cmpOther?.region || myRegion) ? " selected" : ""}>${r}</option>`).join("")}</select><button id="cmp-go" class="primary">Compare</button></div><div id="cmp-body"></div>`;
  } else {
    body = `<div class="pcard"><div class="lp-head"><h4>Ranked LP graph</h4>
        <div class="role-buttons small">${["solo", "flex"].map((q) => `<button data-q="${q}" class="${lpQueue === q ? "active" : ""}">${q === "solo" ? "Solo/Duo" : "Flex"}</button>`).join("")}</div>
        <span class="lp-now">${rankText(a.ranked[lpQueue])}</span></div>${lpGraph(a.lp_graph?.[lpQueue] || [])}</div>`;
  }
  const banner = bannerUrl(a);
  // re-renders (matches loading, client polling) must not wipe what you're typing in Compare
  const typing = document.activeElement?.id === "cmp-id" ? { v: $("cmp-id").value, c: $("cmp-id").selectionStart } : null;
  const typed = $("cmp-id")?.value;
  el.innerHTML = `
    <div class="prof-hero" style="${banner ? `--banner:url('${banner}')` : ""}"><div class="hero-id"><div class="hero-icon"><img src="${s.icon_url || `https://ddragon.leagueoflegends.com/cdn/${ddVersion}/img/profileicon/${s.icon}.png`}" alt=""><span>${s.level}</span></div>
        <div class="hero-name">${s.name}<span>#${s.tag || ""}</span>${a.region ? `<em class="region">${a.region}</em>` : ""}</div></div>
      <div class="hero-ranks">${heroStats(a)}</div>
      <div class="hero-btns">${viewing ? '<button id="back-me">← My profile</button><button id="acc-update" class="primary">⟳ Update</button>' : '<button id="banner-btn">Change banner</button><button id="acc-update" class="primary">⟳ Update</button>'}</div></div>
    <div id="banner-picker" hidden></div>
    <nav class="subtabs">${tabs}</nav>${body}`;
  el.querySelectorAll(".subtabs [data-tab]").forEach((b) => (b.onclick = () => { profileTab = b.dataset.tab; renderAccount(); }));
  el.querySelectorAll(".linkish[data-goto-lp], .rplate[data-goto-lp]").forEach((b) => {
    const i = b.dataset.gotoLp !== "" ? Number(b.dataset.gotoLp) : [...el.querySelectorAll(".linkish[data-goto-lp]")].indexOf(b);
    b.onclick = () => { profileTab = "lp"; lpQueue = i ? "flex" : "solo"; renderAccount(); };
  });
  el.querySelectorAll(".lp-head [data-q]").forEach((b) => (b.onclick = () => { lpQueue = b.dataset.q; renderAccount(); }));
  el.querySelectorAll(".match").forEach((m) => (m.onclick = () => toggleMatch(m)));
  el.querySelectorAll(".duo[data-puuid]").forEach((x) => (x.onclick = () => openPlayer(x.dataset.puuid)));
  el.querySelectorAll("[data-qf]").forEach((b) => (b.onclick = () => { qFilter = b.dataset.qf; renderAccount(); }));
  el.querySelectorAll("[data-pr]").forEach((r) => (r.onclick = () => viewed?.opgg && theirRunes(r.dataset.pr)));
  if (viewed?.runes) renderRunes($("their-runes"), viewed.runes.data, viewed.runes.id);
  if (profileTab === "compare") {
    if (typed != null) $("cmp-id").value = typed;
    if (typing) { $("cmp-id").focus(); $("cmp-id").setSelectionRange(typing.c, typing.c); }
    $("cmp-go").onclick = () => { const [n, t] = $("cmp-id").value.split("#").map((x) => x.trim()); if (n && t) { cmpOther = { name: n, tag: t, region: $("cmp-region").value }; renderCompare(s, a); } };
    $("cmp-id").onkeydown = (e) => { if (e.key === "Enter") $("cmp-go").click(); };  // returning false here would block typing
    let cmpSeq = 0, cmpTimer = null;
    $("cmp-id").oninput = () => {
      clearTimeout(cmpTimer);
      const q = $("cmp-id").value.trim(), seq = ++cmpSeq;
      if (!q) { $("cmp-drop").hidden = true; return; }
      cmpTimer = setTimeout(async () => {
        const res = await api(`/api/search?q=${encodeURIComponent(q)}&region=ALL`).catch(() => []);
        if (seq !== cmpSeq) return;
        const ic = (r) => (typeof r.icon === "string" && r.icon.startsWith("http") ? `<img src="${r.icon}" alt="">` : profIcon(r.icon));
        $("cmp-drop").innerHTML = res.map((r, i) => `<button data-ci="${i}">${ic(r)}<span>${r.pro ? `<b>${r.pro}</b> · ` : ""}${r.name}<small>#${r.tag}</small></span><em>${r.region || myRegion || ""} · ${r.pro ? r.source : r.source}</em></button>`).join("")
          || '<p class="fineprint">No suggestions — type the full Name#TAG.</p>';
        $("cmp-drop").hidden = false;
        $("cmp-drop").querySelectorAll("[data-ci]").forEach((b) => (b.onmousedown = (e) => {
          e.preventDefault();
          const r = res[b.dataset.ci];
          $("cmp-id").value = `${r.name}#${r.tag}`;
          $("cmp-region").value = r.region || myRegion || "EUW";
          $("cmp-drop").hidden = true;
          $("cmp-go").click();
        }));
      }, 150);
    };
    $("cmp-id").onblur = () => setTimeout(() => ($("cmp-drop").hidden = true), 150);
    if (cmpOther) renderCompare(s, a);
  }
  $("acc-update").onclick = updateProfile;
  if (viewing) { $("back-me").onclick = () => { viewing = viewed = null; renderAccount(); }; return; }
  if (profileTab === "overview" && !matchCache) loadMatches();
  $("banner-btn").onclick = () => bannerPicker();
}

// ⟳ Update: re-reads rank, season and games now instead of from the few-minute cache
async function updateProfile() {
  const b = $("acc-update");
  if (b) { b.disabled = true; b.textContent = "Updating…"; }
  try {
    if (!viewing) { account = await api("/api/account/reload", {}); matchCache = null; loadSuggestions(); }
    else if (viewed?.opgg) {
      const o = viewed.opgg, key = viewing;
      const d = await api(`/api/opgg-player?name=${encodeURIComponent(o.name)}&tag=${encodeURIComponent(o.tag)}&region=${o.region}&fresh=1`);
      if (viewing === key) { viewed.data = d; viewed.matches = d.games; }
    } else {
      const id = viewing, [d, m] = await Promise.all([api(`/api/player/${id}?fresh=1`), api(`/api/player/${id}/matches`).catch(() => null)]);
      if (viewing === id) { viewed.data = d; if (m) viewed.matches = m; }
    }
  } catch (e) { if (b) b.textContent = "Update failed"; return; }
  renderAccount();
}

async function theirRunes(id) {
  const o = viewed.opgg, box = $("their-runes");
  box.innerHTML = `<p class="fineprint">Loading ${o.name}'s ${champs[id].name} runes…</p>`;
  let d;
  try { d = await api(`/api/player-runes?name=${encodeURIComponent(o.name)}&tag=${encodeURIComponent(o.tag)}&region=${o.region}&champ_id=${id}`); }
  catch (e) { d = { error: e.message }; }
  viewed.runes = { id, data: d };
  renderRunes($("their-runes"), d, id);
}

let qFilter = "all";
const qOk = (q = "") => qFilter === "all" || (qFilter === "solo" ? /Solo/i.test(q) : qFilter === "flex" ? /Flex/i.test(q) : !/Ranked (Solo|Flex)/i.test(q));
const qBar = () => `<div class="q-filter">${[["all", "All"], ["solo", "Ranked Solo/Duo"], ["flex", "Ranked Flex"], ["other", "Other"]]
  .map(([k, l]) => `<button data-qf="${k}" class="${qFilter === k ? "active" : ""}">${l}</button>`).join("")}</div>`;
function opggMatchList(games) {
  if (!games) return '<p class="fineprint">Loading games…</p>';
  if (!games.length) return '<p class="fineprint">No recent games on OP.GG.</p>';
  return games.map((g) => {
    if (!qOk(g.queue)) return "";
    const id = g.champion_id, cls = g.remake ? "remake" : g.win ? "win" : "loss";
    return `<div class="match ${cls} slim" ${id ? `data-pr="${id}" title="Show their ${g.champion} runes"` : ""}>
      <div class="m-info"><strong class="m-queue">${g.queue}</strong><span class="fineprint">${ago(new Date(g.time).getTime())}</span>
        <span class="m-sep"></span><strong class="m-res">${g.remake ? "Remake" : g.win ? "Victory" : "Defeat"}</strong><span class="fineprint">${dur(g.seconds)}</span></div>
      <div class="m-main"><div class="m-top">
        <div class="m-champ">${id && champs[id] ? icon(id) : ""}</div>
        <div class="spells">${orderSpells(g.spells).map(spellIcon).join("")}</div>
        <div class="spells">${runeIcon(g.keystone, "rune key")}${runeIcon(g.secondary, "rune sub")}</div>
        <div class="m-kda"><strong>${g.kda[0]} / <span class="bad">${g.kda[1]}</span> / ${g.kda[2]}</strong><span class="fineprint">${kdaRatio(g.kda)} KDA</span></div>
        <div class="m-stats"><span>CS ${g.cs}</span><span>${g.position ? g.position.toUpperCase() : ""}</span>${g.rank_in_game ? `<span>OP.GG rank ${g.rank_in_game}/10</span>` : ""}</div></div>
        <div class="m-bottom"><div class="m-items">${g.items.map(itemIcon).join("")}</div></div></div>
      <div class="fineprint">Click: their runes</div></div>`;
  }).join("") + '<p class="fineprint">OP.GG only lists this player\'s own stats per game, not the other 9 players.</p>';
}

// ---------- banner picker ----------
async function bannerPicker(champ) {
  const box = $("banner-picker");
  box.hidden = false;
  if (!champ) {
    box.innerHTML = `<div class="pcard"><div class="bp-head"><input id="bp-search" type="search" placeholder="Pick a champion for your banner…" autocomplete="off">
      <button id="bp-close">Close</button></div><div id="bp-grid" class="grid small"></div></div>`;
    const draw = () => ($("bp-grid").innerHTML = sorted().filter((c) => matches(c, $("bp-search").value))
      .map((c) => `<button class="champ" data-id="${c.id}">${icon(c.id)}<span>${c.name}</span></button>`).join(""));
    $("bp-search").oninput = draw; draw(); $("bp-search").focus();
    $("bp-grid").onclick = (e) => { const b = e.target.closest("[data-id]"); if (b) bannerPicker(b.dataset.id); };
  } else {
    box.innerHTML = `<div class="pcard"><div class="bp-head"><strong>${champs[champ].name} skins</strong><button id="bp-back">← Champions</button><button id="bp-close">Close</button></div>
      <div class="bp-skins"><p class="fineprint">Loading skins…</p></div></div>`;
    $("bp-back").onclick = () => bannerPicker();
    const list = await api(`/api/skins/${champ}`);
    box.querySelector(".bp-skins").innerHTML = list.map((k) => `<button class="bp-skin" data-num="${k.num}">
      <img src="https://ddragon.leagueoflegends.com/cdn/img/champion/splash/${champ}_${k.num}.jpg" loading="lazy" alt=""><span>${k.name === "default" ? champs[champ].name : k.name}</span></button>`).join("");
    box.querySelector(".bp-skins").onclick = async (e) => {
      const b = e.target.closest("[data-num]");
      if (!b) return;
      settings = await api("/api/settings", { ...settings, banner: { champion: champ, skin: Number(b.dataset.num) } });
      renderAccount();
    };
  }
  $("bp-close").onclick = () => { box.hidden = true; };
}

// ---------- LP graph (SVG) ----------
const TIER_NAMES = ["Iron", "Bronze", "Silver", "Gold", "Platinum", "Emerald", "Diamond", "Master"];
const KIND_LABEL = { "season end": "Season end", "season peak": "Season peak", "peak this season": "Peak this season",
  recorded: "Recorded by Lockin", now: "Now" };
function lpGraph(points) {
  if (!points.length) return '<p class="fineprint">No ranked data for this queue.</p>';
  const W = 1400, H = 190, P = { l: 92, r: 24, t: 12, b: 26 };
  const vals = points.map((p) => p.value);
  let lo = Math.floor((Math.min(...vals) - 40) / 100) * 100, hi = Math.ceil((Math.max(...vals) + 40) / 100) * 100;
  if (hi - lo < 400) { const mid = (hi + lo) / 2; lo = Math.floor((mid - 200) / 100) * 100; hi = lo + 400; }
  const t0 = points[0].t, t1 = points[points.length - 1].t, span = Math.max(1, t1 - t0);
  const x = (t) => P.l + (points.length === 1 ? (W - P.l - P.r) / 2 : ((t - t0) * (W - P.l - P.r)) / span);
  const y = (v) => P.t + ((hi - v) * (H - P.t - P.b)) / (hi - lo);
  const step = ((H - P.t - P.b) * 100) / (hi - lo) < 16 ? 400 : 100;  // too tight for every division: one label per tier
  let grid = "";
  for (let v = lo; v <= hi; v += 100) {
    const tierLine = v % 400 === 0;
    grid += `<line x1="${P.l}" x2="${W - P.r}" y1="${y(v)}" y2="${y(v)}" class="${tierLine ? "tier-line" : "div-line"}"/>`;
    if (v < hi && v % step === 0) {
      const t = TIER_NAMES[Math.min(7, Math.floor(v / 400))], div = ["IV", "III", "II", "I"][(v % 400) / 100];
      grid += `<text x="${P.l - 8}" y="${y(v + step / 2) + 4}" class="axis">${v >= 2800 ? (v === 2800 ? "Master" : `Master ${v - 2800} LP`) : step === 400 ? t : `${t} ${div}`}</text>`;
    }
  }
  // Year ticks along the bottom.
  const y0 = new Date(t0 * 1000).getFullYear(), y1 = new Date(t1 * 1000).getFullYear();
  for (let yr = y0 + 1; yr <= y1; yr++) {
    const tt = new Date(yr, 0, 1).getTime() / 1000, xx = x(tt);
    grid += `<line x1="${xx}" x2="${xx}" y1="${P.t}" y2="${H - P.b}" class="div-line"/><text x="${xx}" y="${H - 10}" class="axis mid">${yr}</text>`;
  }
  const path = points.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.value).toFixed(1)}`).join(" ");
  const rank = (p) => `${p.tier}${p.division ? " " + p.division : ""} ${p.lp} LP`;
  const dots = points.map((p) => `<circle cx="${x(p.t)}" cy="${y(p.value)}" r="${p.kind === "now" ? 6 : 4}" class="k-${p.kind.replaceAll(" ", "-")}">
    <title>${KIND_LABEL[p.kind]} · ${new Date(p.t * 1000).toLocaleDateString()} · ${rank(p)}</title></circle>`).join("");
  const peak = points.reduce((a, b) => (b.value > a.value ? b : a));
  return `<svg class="lp-graph" viewBox="0 0 ${W} ${H}">${grid}<path d="${path}"/>${dots}</svg>
    <div class="lp-legend"><span><i class="k-season-end"></i>Season end</span><span><i class="k-season-peak"></i>Season peak</span>
      <span><i class="k-recorded"></i>Recorded by Lockin</span><span><i class="k-now"></i>Now</span>
      <span class="fineprint">Highest: ${rank(peak)} (${new Date(peak.t * 1000).toLocaleDateString()}). Hover a point for details.</span></div>
    <p class="fineprint">Season points come from OP.GG. Your game-by-game LP isn't available anywhere, so from now on Lockin records it after each change while it's running.</p>`;
}

// ---------- match history ----------
const DD = () => `https://ddragon.leagueoflegends.com/cdn/${ddVersion}`;
const itemIcon = (id) => id ? `<img class="item" src="${DD()}/img/item/${id}.png" alt="">` : `<span class="item empty"></span>`;
const spellIcon = (k) => spellIcons[k] ? `<img class="spell" src="${DD()}/img/spell/${spellIcons[k]}" alt="">` : `<span class="spell"></span>`;
const runeIcon = (id, cls) => runeIcons[id] ? `<img class="${cls}" src="https://ddragon.leagueoflegends.com/cdn/img/${runeIcons[id]}" alt="">` : `<span class="${cls}"></span>`;
const fmt = (n) => (n || 0).toLocaleString();
const dur = (s) => `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
function ago(ms) {
  const m = (Date.now() - ms) / 6e4;
  return m < 60 ? `${Math.max(1, Math.floor(m))} min ago` : m < 1440 ? `${Math.floor(m / 60)} hours ago` : `${Math.floor(m / 1440)} days ago`;
}
const kdaRatio = ([k, d, a]) => (d ? ((k + a) / d).toFixed(2) + ":1" : "Perfect");
const badge = (p) => p.badge ? `<span class="badge ${p.badge.toLowerCase()}">${p.badge}</span>`
  : p.score_rank ? `<span class="badge rank">${p.score_rank}${["st", "nd", "rd"][p.score_rank - 1] || "th"}</span>` : "";
let matchCache = null;

async function loadMatches() {
  try { matchCache = await api("/api/matches"); } catch { matchCache = []; }
  if (viewing) return;
  if (!$("view-account").hidden) renderAccount();  // header stats and "Played with" need the games too
}

function matchList(games) {
  if (!games) return '<p class="fineprint">Loading games…</p>';
  if (!games.length) return '<p class="fineprint">No games (is the League client open?).</p>';
  return games.map((g, gi) => {
    const p = g.me;
    if (!p || !champs[p.champion] || !qOk(g.queue)) return "";
    const res = g.remake ? "Remake" : p.win ? "Victory" : "Defeat", cls = g.remake ? "remake" : p.win ? "win" : "loss";
    const side = (tid) => g.players.filter((x) => x.team === tid).map((x) => `<div class="mini${x.me ? " me" : ""}">
      ${champs[x.champion] ? icon(x.champion) : ""}<a class="plink" data-puuid="${x.puuid}" title="${x.name}#${x.tag}">${x.name || "?"}</a></div>`).join("");
    return `<div class="match ${cls}" data-i="${gi}">
      <div class="m-info"><strong class="m-queue">${g.queue}</strong><span class="fineprint">${ago(g.created)}</span>
        <span class="m-sep"></span><strong class="m-res">${res}</strong><span class="fineprint">${dur(g.seconds)}</span></div>
      <div class="m-main">
        <div class="m-top">
          <div class="m-champ">${icon(p.champion)}<span class="lvl">${p.level}</span></div>
          <div class="spells">${p.spells.map(spellIcon).join("")}</div>
          <div class="spells">${runeIcon(p.keystone, "rune key")}${runeIcon(p.sub_style, "rune sub")}</div>
          <div class="m-kda"><strong>${p.kda[0]} / <span class="bad">${p.kda[1]}</span> / ${p.kda[2]}</strong><span class="fineprint">${kdaRatio(p.kda)} KDA</span></div>
          <div class="m-stats"><span class="${p.kp >= 0.5 ? "hi" : ""}">P/Kill ${Math.round(p.kp * 100)}%</span><span>CS ${p.cs} (${p.cs_min})</span>
            <span>Vision ${p.vision}</span>${p.score != null ? `<span>Score ${p.score}</span>` : ""}</div>
        </div>
        <div class="m-bottom"><div class="m-items">${p.items.map(itemIcon).join("")}</div>
          ${p.multikill ? `<span class="badge multi">${p.multikill}</span>` : ""}${badge(p)}</div>
      </div>
      <div class="m-players"><div>${side(100)}</div><div>${side(200)}</div></div>
      <div class="m-expand">▾</div>
    </div><div class="match-detail" hidden></div>`;
  }).join("");
}

function teamTable(g, t) {
  const players = g.players.filter((x) => x.team === t.id);
  const maxDmg = Math.max(...g.players.map((x) => x.damage), 1), maxTaken = Math.max(...g.players.map((x) => x.taken), 1);
  const rows = players.map((x) => `<tr class="${x.me ? "me" : ""}">
    <td class="d-champ">${champs[x.champion] ? icon(x.champion) : ""}<span class="lvl">${x.level}</span>
      <span class="spells">${x.spells.map(spellIcon).join("")}</span><span class="spells">${runeIcon(x.keystone, "rune key")}${runeIcon(x.sub_style, "rune sub")}</span>
      <a class="d-name plink" data-puuid="${x.puuid}">${x.name || "?"}<span class="fineprint">#${x.tag}</span></a></td>
    <td class="d-score">${x.score != null ? `<strong>${x.score}</strong>${badge(x)}` : "–"}</td>
    <td><strong>${x.kda.join("/")}</strong><span class="fineprint">${kdaRatio(x.kda)} · ${Math.round(x.kp * 100)}%</span></td>
    <td><div class="bar-num">${fmt(x.damage)}</div><div class="bar"><i class="dmg" style="width:${(100 * x.damage) / maxDmg}%"></i></div>
        <div class="bar-num fineprint">${fmt(x.taken)}</div><div class="bar"><i class="taken" style="width:${(100 * x.taken) / maxTaken}%"></i></div></td>
    <td>${fmt(x.gold)}</td>
    <td><span>${x.wards[2]}</span><span class="fineprint">${x.wards[0]} / ${x.wards[1]}</span></td>
    <td><span>${x.cs}</span><span class="fineprint">${x.cs_min}/m</span></td>
    <td class="m-items">${x.items.map(itemIcon).join("")}</td></tr>`).join("");
  const bans = t.bans.filter((b) => champs[b]).map((b) => icon(b, "ban-ico")).join("");
  return `<table class="det ${t.win ? "win" : "loss"}">
    <thead><tr><th class="d-head">${g.remake ? "Remake" : t.win ? "Victory" : "Defeat"} <span class="fineprint">(${t.side} Team)</span></th>
      <th>Score</th><th>KDA</th><th>Damage / Taken</th><th>Gold</th><th>Wards <span class="fineprint">ctrl · placed/killed</span></th><th>CS</th><th>Items</th></tr></thead>
    <tbody>${rows}</tbody>
    <tfoot><tr><td colspan="8"><span class="obj">Kills ${t.kills}</span><span class="obj">Gold ${fmt(t.gold)}</span>
      <span class="obj">Baron ${t.baron}</span><span class="obj">Dragon ${t.dragon}</span><span class="obj">Grubs ${t.grubs}</span>
      <span class="obj">Herald ${t.herald}</span><span class="obj">Towers ${t.tower}</span><span class="bans">Bans ${bans}</span></td></tr></tfoot></table>`;
}

function toggleMatch(m) {
  const box = m.nextElementSibling;
  box.hidden = !box.hidden;
  m.classList.toggle("open", !box.hidden);
  if (!box.hidden && !box.dataset.loaded) {
    const g = curMatches()[Number(m.dataset.i)];
    const mine = g.teams.find((t) => t.id === g.me.team), other = g.teams.find((t) => t.id !== g.me.team);
    box.innerHTML = [mine, other].filter(Boolean).map((t) => teamTable(g, t)).join("");
    box.dataset.loaded = "1";
  }
}

function seasonHtml(season) {
  if (!season) return '<p class="fineprint">Not loaded.</p>';
  if (season.error) return `<p class="fineprint">Couldn't load from OP.GG: ${season.error}</p>`;
  const [g, w] = season.total;
  const updated = season.updated_at ? new Date(season.updated_at).toLocaleDateString() : "unknown";
  return `<p class="fineprint">${g} games · ${g ? Math.round(100 * w / g) : 0}% wins · OP.GG profile updated ${updated}</p>`;
}

// ---------- tier list ----------
// OP.GG tier: 0 = OP ... 5 = weak
const TIER_BADGE = { 0: "S+", 1: "S", 2: "A", 3: "B", 4: "C", 5: "D" };
const POS_ICON = { top: "top", jungle: "jungle", mid: "middle", adc: "bottom", support: "utility" };
const posIcon = (r) => !POS_ICON[r] ? `<span class="pos-ico aram" title="ARAM">A</span>` : `<img class="pos-ico" title="${ROLE_NAMES[r]}" src="https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/assets/images/position-selector/positions/icon-position-${POS_ICON[r]}.png" alt="${ROLE_NAMES[r]}">`;
let tierRole = "all", tierSort = "tier", tierAsc = true, tierQuery = "", tierData = null, tierRank = localStorage.tierRank || "emerald_plus";
let tierView = localStorage.tierView || "grid";
const OPGG_TIER_NAMES = ["OP", "Very strong", "Strong", "Good", "Average", "Weak"];
// Blitz-style: one row per tier, champions in a grid, sorted by win rate inside the tier
function tierGrid(rows, pct) {
  const by = {};
  rows.forEach((r) => (by[r.tier ?? 9] ||= []).push(r));
  return Object.keys(by).sort((a, b) => a - b).map((t) => {
    const list = by[t].sort((a, b) => b.wr - a.wr);
    return `<div class="tg-row t${t}">
      <div class="tg-tier"><span class="tg-badge">${TIER_BADGE[t] ?? "–"}</span><small>${OPGG_TIER_NAMES[t] || "No tier"}</small><em>${list.length}</em></div>
      <div class="tg-cells">${list.map((r) => `<button class="tg-cell" data-tg="${r.id}" data-tg-role="${r.role}"
          title="${champs[r.id].name} · ${ROLE_NAMES[r.role] || "ARAM"} · ${pct(r.wr)} win · ${pct(r.pick_rate)} pick · ${pct(r.ban_rate)} ban · ${r.play.toLocaleString()} games">
          <span class="tg-ic">${icon(r.id)}<i>${posIcon(r.role)}</i></span>
          <span class="tg-txt"><b>${champs[r.id].name}</b><small class="${r.wr >= 0.53 ? "wr-hi" : r.wr >= 0.5 ? "wr-ok" : r.wr >= 0.48 ? "wr-mid" : "wr-low"}">${pct(r.wr)}</small></span>
        </button>`).join("")}</div></div>`;
  }).join("");
}
const TIER_RANKS = [["default", "OP.GG meta (all ranks)"], ["aram", "ARAM"], ["challenger", "Challenger"], ["grandmaster", "Grandmaster"], ["master", "Master"],
  ["master_plus", "Master+"], ["diamond_plus", "Diamond+"], ["emerald_plus", "Emerald+"], ["platinum_plus", "Platinum+"], ["gold_plus", "Gold+"],
  ["gold", "Gold"], ["silver", "Silver"], ["bronze", "Bronze"], ["iron", "Iron"], ["all", "All ranks"]];

async function renderTierList() {
  if (!tierData || tierData.tier !== tierRank) tierData = await api(`/api/tierlist?tier=${tierRank}`);
  const st = tierData;
  const rankSel = `<select id="tl-rank" title="Rank">${TIER_RANKS.map(([v, l]) => `<option value="${v}"${v === tierRank ? " selected" : ""}>${l}</option>`).join("")}</select>`;
  const bindRank = () => ($("tl-rank").onchange = (e) => { tierRank = localStorage.tierRank = e.target.value; tierData = null; renderTierList(); });
  if (st.loading) {
    const p = st.progress || { done: 0, total: 1 };
    $("tier-body").innerHTML = `<div class="tl-filters">${rankSel}</div><div class="tl-loading"><b>Downloading ${TIER_RANKS.find((x) => x[0] === tierRank)[1]} stats from OP.GG…</b>
      <div class="tl-bar big"><i class="b-pick" style="width:${(100 * p.done) / Math.max(1, p.total)}%"></i></div><small>${p.done}/${p.total} champions · first time only, then kept for 12 hours</small></div>`;
    bindRank();
    setTimeout(() => { if (!$("view-tierlist").hidden && tierData === st) { tierData = null; renderTierList(); } }, 1500);
    return;
  }
  const rankLabel = TIER_RANKS.find((x) => x[0] === tierRank)[1];
  const roles = tierRank === "aram" ? ["aram"] : tierRole === "all" ? ROLES : [tierRole];
  let rows = roles.flatMap((role) => Object.entries(st.meta[role] || {}).filter(([id]) => champs[id])
    .map(([id, r]) => ({ id, role, ...r, wr: st.tier === "default" ? r.win / Math.max(1, r.play) : r.win_rate, change: r.rank_prev_patch ? r.rank_prev_patch - r.rank : null })));
  if (tierRole === "all") rows = rows.filter((r) => r.role_rate >= 0.1);
  if (tierRank !== "default") { const minPlay = Math.max(10, Math.max(...rows.map((r) => r.play), 0) * 0.02); rows = rows.filter((r) => r.play >= minPlay); }
  const q = tierQuery.trim().toLowerCase();
  if (q) rows = rows.filter((r) => champs[r.id].name.toLowerCase().includes(q));
  const val = { tier: (r) => (r.tier ?? 9) * 1000 - r.wr, wr: (r) => r.wr, change: (r) => r.change ?? -999, ban: (r) => r.ban_rate || 0,
    pick: (r) => r.pick_rate, kda: (r) => r.kda || 0, games: (r) => r.play, name: (r) => champs[r.id].name }[tierSort];
  rows.sort((a, b) => { const x = val(a), y = val(b); const c = typeof x === "string" ? x.localeCompare(y) : x - y; return tierAsc ? c : -c; });
  const maxPick = Math.max(...rows.map((r) => r.pick_rate), 0.001), maxBan = Math.max(...rows.map((r) => r.ban_rate || 0), 0.001), maxPlay = Math.max(...rows.map((r) => r.play), 1);
  const pct = (v) => (v == null ? "–" : `${(100 * v).toFixed(st.tier === "default" ? 1 : 0)}%`);  // OP.GG gives rank-bracket rates as whole percents
  const bar = (v, max, cls) => `<div class="tl-bar"><i class="${cls}" style="width:${Math.min(100, (100 * v) / max)}%"></i></div>`;
  const wrCls = (w) => (w >= 0.53 ? "wr-hi" : w >= 0.5 ? "wr-ok" : w >= 0.48 ? "wr-mid" : "wr-low");
  const head = (k, l) => `<th data-sort="${k}" class="${tierSort === k ? "sorted" : ""}">${l}${tierSort === k ? (tierAsc ? " ▲" : " ▼") : ""}</th>`;
  const roleBtn = (r) => `<button data-role="${r}" class="${r === tierRole ? "active" : ""}" title="${r === "all" ? "All roles" : ROLE_NAMES[r]}">${r === "all" ? "✱" : posIcon(r)}</button>`;
  const updated = st.fetched_at ? ago(new Date(st.fetched_at).getTime()) : "never";
  $("tier-body").innerHTML = `
    <div class="tl-hero"><div class="tl-logo">★</div><div>
      <h2>Tier List <span>· ${rankLabel} · Patch ${st.patch || "?"}</span></h2>
      <p class="fineprint">${tierRank === "aram" ? "ARAM stats from OP.GG" : `Ranked Solo/Duo stats from OP.GG, ${rankLabel}`}. Updated ${updated}. Tiers are OP.GG's.</p></div></div>
    <div class="tl-filters">
      ${rankSel}
      <input id="tl-search" placeholder="Search champions" value="${tierQuery.replace(/"/g, "&quot;")}">
      ${tierRank === "aram" ? "" : `<div class="tl-roles">${["all", ...ROLES].map(roleBtn).join("")}</div>`}
      <span class="tl-chip">${rows.length} champions</span>
      <div class="seg tl-view"><button data-tv="grid" class="${tierView === "grid" ? "active" : ""}">▦ Tiers</button><button data-tv="table" class="${tierView === "table" ? "active" : ""}">☰ Table</button></div>
    </div>
    ${tierView === "grid" ? `<div class="tg">${tierGrid(rows, (v) => (v == null ? "–" : `${(100 * v).toFixed(1)}%`))}</div>` : ""}
    <div class="tl-wrap"${tierView === "grid" ? " hidden" : ""}><table class="tl">
      <thead><tr><th>Rank</th><th>Role</th>${head("name", "Champion")}${head("tier", "Tier")}${head("wr", "Win rate")}${head("change", "Rank vs last patch")}${head("ban", "Ban rate")}${head("pick", "Pick rate")}${head("kda", "KDA")}${head("games", "Matches")}</tr></thead>
      <tbody>${rows.map((r, i) => `<tr>
        <td class="tl-rank">${i + 1}</td><td>${posIcon(r.role)}</td>
        <td class="t-champ">${icon(r.id)}<span>${champs[r.id].name}</span></td>
        <td><span class="tier-badge t${r.tier ?? "x"}" title="${["OP", "Very strong", "Strong", "Good", "Average", "Weak"][r.tier] || ""}">${TIER_BADGE[r.tier] ?? "–"}</span></td>
        <td><span class="${wrCls(r.wr)}">${pct(r.wr)}</span>${bar(r.wr - 0.4, 0.2, wrCls(r.wr))}</td>
        <td class="${r.change > 0 ? "good" : r.change < 0 ? "bad" : "fineprint"}">${r.change == null ? "–" : r.change > 0 ? `▲ ${r.change}` : r.change < 0 ? `▼ ${-r.change}` : "="}</td>
        <td>${pct(r.ban_rate)}${bar(r.ban_rate || 0, maxBan, "b-ban")}</td>
        <td>${pct(r.pick_rate)}${bar(r.pick_rate, maxPick, "b-pick")}</td>
        <td>${r.kda ? r.kda.toFixed(2) : "–"}</td>
        <td>${r.play.toLocaleString()}${bar(r.play, maxPlay, "b-play")}</td></tr>`).join("")}</tbody></table></div>`;
  const box = $("tier-body");
  box.querySelectorAll("[data-role]").forEach((b) => (b.onclick = () => { tierRole = b.dataset.role; renderTierList(); }));
  box.querySelectorAll("[data-tv]").forEach((b) => (b.onclick = () => { tierView = localStorage.tierView = b.dataset.tv; renderTierList(); }));
  box.querySelectorAll("[data-tg]").forEach((b) => (b.onclick = () => { bChamp = b.dataset.tg; bRole = b.dataset.tgRole === "aram" ? null : b.dataset.tgRole; bMode = tierRank === "aram" ? "aram" : "ranked"; document.querySelector('nav [data-view="builds"]').click(); }));
  box.querySelectorAll("[data-sort]").forEach((b) => (b.onclick = () => {
    if (tierSort === b.dataset.sort) tierAsc = !tierAsc; else { tierSort = b.dataset.sort; tierAsc = ["tier", "name"].includes(tierSort); }
    renderTierList();
  }));
  const inp = $("tl-search");
  inp.oninput = () => { tierQuery = inp.value; renderTierList().then(() => { const n = $("tl-search"); n.focus(); n.setSelectionRange(n.value.length, n.value.length); }); };
  bindRank();
}

// ---------- patch notes ----------
let pnChamp = null, pnData = null;
const VERDICT = { buff: "Buff", nerf: "Nerf", adjusted: "Adjusted", change: "Change", fix: "Bug fix" };

function renderPatchPicker() {
  const q = $("pn-search").value;
  $("pn-grid").hidden = !!pnChamp && !q;
  if ($("pn-grid").hidden) return renderPatches();
  $("pn-grid").innerHTML = sorted().filter((c) => matches(c, q)).map((c) =>
    `<button class="champ" data-id="${c.id}">${icon(c.id)}<span>${c.name}</span></button>`).join("");
  if (!pnChamp) $("pn-body").innerHTML = '<p class="fineprint">Pick a champion to see every buff, nerf and change from its patch history.</p>';
}

async function openPatches(id) {
  pnChamp = id; pnData = null; $("pn-search").value = ""; $("pn-grid").hidden = true;
  $("pn-body").innerHTML = `<p class="fineprint">Loading ${champs[id].name}'s patch history…</p>`;
  try { pnData = await api(`/api/patches/${id}`); } catch (e) { pnData = { error: e.message }; }
  if (pnChamp === id) renderPatches();
}

function pnDate(d) {
  if (!d) return `<div class="pn-cal none"><b>?</b><span>no date</span></div>`;
  const x = new Date(d + "T12:00");
  return `<div class="pn-cal"><span class="m">${x.toLocaleDateString("en-GB", { month: "short" }).toUpperCase()}</span><b>${x.getDate()}</b><span class="y">${x.getFullYear()}</span></div>`;
}
let pnSimple = true;
function ability(name) {
  const n = name.toLowerCase().replace(/\s*\d+$/, "").trim();
  return (pnData.abilities || []).find((a) => a.name.toLowerCase() === n || n.startsWith(a.name.toLowerCase()));
}
function simpleLine(l) {
  const word = { buff: "Buff", nerf: "Nerf", fix: "Bug fix", change: "Change", note: "" }[l.kind];
  if (l.simple) {
    const [stat, vals] = l.simple.split(/: (?=[^:]*→)/);
    const [from, to] = (vals || "").split(" → ");
    return `<span class="sl-stat">${stat}</span> <span class="sl-from">${from}</span> <span class="sl-arrow ${l.kind}">➜</span> <span class="sl-to ${l.kind}">${to}</span>`;
  }
  return `<span class="sl-tag ${l.kind}">${word}</span> ${l.text.replace(/^(Undocumented( \/ [\w ]+)?|Bug Fix|New effect|Removed):\s*/i, "")}`;
}
function renderPatches() {
  const el = $("pn-body"), id = pnChamp;
  if (!pnData) return;
  if (pnData.error) { el.innerHTML = `<p class="fineprint">${pnData.error}</p>`; return; }
  const fixes = $("pn-fixes").checked;
  const patches = pnData.patches.map((p) => ({ ...p, topics: p.topics.map((t) => ({ ...t, lines: t.lines.filter((l) => fixes || l.kind !== "fix") })).filter((t) => t.lines.length) }))
    .filter((p) => p.topics.length);
  const recent = pnData.patches.slice(0, 15);
  const strip = recent.slice().reverse().map((p) => `<span class="pn-dot v-${p.verdict}" title="${p.patch}${p.date ? " (" + p.date + ")" : ""}: ${VERDICT[p.verdict]}"></span>`).join("");
  const nb = recent.filter((p) => p.verdict === "buff").length, nn = recent.filter((p) => p.verdict === "nerf").length;
  el.innerHTML = `
    <div class="pn-head">${icon(id)}<div><h2>${champs[id].name} <span class="fineprint">patch history</span></h2>
      <div class="pn-strip">${strip}<span class="fineprint">last ${recent.length} patches with changes: ${nb} buffs, ${nn} nerfs (oldest → newest)</span></div></div>
      <div class="pn-mode"><button data-mode="1" class="${pnSimple ? "active" : ""}">Easy to read</button><button data-mode="0" class="${pnSimple ? "" : "active"}">Original</button></div>
      <button id="pn-back">Change champion</button></div>
    ${patches.map((p) => `<div class="pn-patch v-${p.verdict}">
      <div class="pn-ph">${pnDate(p.date)}<div class="pn-title"><strong>Patch ${p.patch.replace(/^V/, "")}</strong>${p.note ? `<span class="pn-note">${p.note}</span>` : ""}
        ${p.date ? `<span class="fineprint">${new Date(p.date + "T12:00").toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" })} · ${ago(new Date(p.date + "T12:00").getTime())}</span>` : ""}</div>
        <span class="pn-badge v-${p.verdict}">${VERDICT[p.verdict]}</span></div>
      ${p.topics.map((t) => { const ab = ability(t.name); return `<div class="pn-topic"><div class="pn-ab">${ab ? `<img src="${ab.icon}" alt=""><span class="ab-key">${ab.key}</span>` : icon(id)}<h5>${t.name}</h5></div><ul>${t.lines
        .filter((l) => !pnSimple || l.depth === 1).map((l) =>
        `<li class="k-${l.kind} d${l.depth}">${l.depth === 1 ? `<span class="pn-k">${{ buff: "▲", nerf: "▼", fix: "✔", change: "◆", note: "" }[l.kind]}</span>` : ""}${pnSimple ? simpleLine(l) : l.text}</li>`).join("")}</ul></div>`; }).join("")}
    </div>`).join("")}
    <p class="fineprint">Source: <a href="${pnData.url}" target="_blank" rel="noopener">League of Legends Wiki</a> (CC BY-SA). Wiki patch numbers like V26.04 are the year-based names Riot uses.
      Buff / nerf labels are Lockin's guess from the wording (e.g. "increased", "reduced", cooldowns and costs flipped); the text is the wiki's.</p>`;
  el.querySelectorAll("[data-mode]").forEach((b) => (b.onclick = () => { pnSimple = b.dataset.mode === "1"; renderPatches(); }));
  $("pn-back").onclick = () => { $("pn-grid").hidden = false; $("pn-search").focus(); renderPatchPicker(); };
}

$("pn-search").addEventListener("input", renderPatchPicker);
$("pn-fixes").addEventListener("change", renderPatches);
$("pn-grid").addEventListener("click", (e) => { const b = e.target.closest("[data-id]"); if (b) openPatches(b.dataset.id); });

// ---------- settings ----------
let favRole = "jungle";
let favFilter = "all", roleChamps = null;
$("fav-roles").addEventListener("click", (e) => { const b = e.target.closest("[data-filter]"); if (b) { favFilter = b.dataset.filter; renderSettings(); } });
$("auto-imp").addEventListener("click", (e) => {
  const b = e.target.closest("[data-auto]");
  if (b) { settings.auto_import = b.dataset.auto === "on"; saveSettings(settings.auto_import ? "Runes and spells will be set when you lock in." : "Auto-import is off."); }
});
$("flash-buttons").addEventListener("click", (e) => {
  const b = e.target.closest("[data-flash]");
  if (b) { settings.flash = b.dataset.flash; saveSettings(`Flash will be imported on ${settings.flash}.`); }
});
async function renderSetAccounts() {
  let r = { accounts: [], current: null };
  try { r = await api("/api/accounts"); } catch {}
  const b = settings.banner, splash = (c, n) => `https://ddragon.leagueoflegends.com/cdn/img/champion/splash/${c}_${n || 0}.jpg`;
  $("set-acc-cards").innerHTML = r.accounts.map((a) => `<button class="acc-card${a.puuid === r.current ? " cur" : ""}" data-puuid="${a.puuid}"
      style="--bg:url('${a.puuid === r.current && b ? splash(b.champion, b.skin) : splash("Rengar", 0)}')">
      <span class="ac-icon">${profIcon(a.icon)}</span>${a.puuid === r.current ? '<em>logged in</em>' : ""}<b>${a.name}<small>#${a.tag}</small></b></button>`).join("")
    || '<p class="fineprint">Log in to the League client and your account appears here. Every account you log in with is remembered.</p>';
  $("set-acc-cards").querySelectorAll("[data-puuid]").forEach((x) => (x.onclick = () => openPlayer(x.dataset.puuid)));
  const me = r.accounts.find((a) => a.puuid === r.current);
  $("set-me").innerHTML = me ? `${profIcon(me.icon)}<div><b>${me.name}</b><small>#${me.tag}</small></div>` : `<div><b>Lockin</b><small>not logged in</small></div>`;
}
document.querySelector(".set-nav").addEventListener("click", (e) => {
  const b = e.target.closest("[data-go]");
  if (!b) return;
  document.querySelectorAll(".set-nav [data-go]").forEach((x) => x.classList.toggle("active", x === b));
  $(b.dataset.go).scrollIntoView({ behavior: "smooth", block: "start" });
});
// whole colour themes (style.css: html[data-palette=...]); swatch = [background, accent, accent2]
const PALETTES = [["graphite", "Graphite (Lockin)", "#0e0f11", "#ecebe5", "#3ddc84"], ["hextech", "Hextech", "#060b14", "#e3b866", "#0ac8b9"], ["neon", "Neon Rift", "#0a0614", "#ff4fa3", "#31e7ff"],
  ["ember", "Ember", "#100807", "#ff6a3d", "#ffc145"], ["venom", "Venom", "#050f0c", "#9cff57", "#2fe0c5"],
  ["frost", "Frost", "#050c16", "#4fc3ff", "#b28cff"], ["classic", "Classic", "#0c0f15", "#f2a541", "#4ea1ff"]];
function renderTheme() {
  const t = localStorage.theme || "dark", pal = localStorage.palette || "graphite";
  document.querySelectorAll("[data-theme-set]").forEach((b) => b.classList.toggle("active", b.dataset.themeSet === t));
  $("palettes").innerHTML = PALETTES.map(([id, name, bg, a, b]) => `<button class="pal${id === pal ? " active" : ""}" data-pal="${id}"
      style="--a:${a};--b:${b}"><i style="background:radial-gradient(circle at 15% 0%, ${a}55, transparent 60%), radial-gradient(circle at 100% 100%, ${b}44, transparent 60%), ${bg}"></i><span>${name}</span></button>`).join("");
}
$("theme-seg").addEventListener("click", (e) => { const b = e.target.closest("[data-theme-set]"); if (!b) return;
  localStorage.theme = document.documentElement.dataset.theme = b.dataset.themeSet; renderTheme(); });
$("palettes").addEventListener("click", (e) => { const b = e.target.closest("[data-pal]"); if (!b) return;
  localStorage.palette = document.documentElement.dataset.palette = b.dataset.pal;
  localStorage.removeItem("accent"); document.documentElement.style.removeProperty("--accent"); renderTheme(); });
function renderSettings() {
  renderNotif();
  renderTheme();
  renderSavedPlayers();
  renderKnown();
  renderSetAccounts();
  document.querySelectorAll("#flash-buttons [data-flash]").forEach((b) => b.classList.toggle("active", (settings.flash || "D") === b.dataset.flash));
  document.querySelectorAll("#auto-imp [data-auto]").forEach((b) => b.classList.toggle("active", (settings.auto_import ? "on" : "off") === b.dataset.auto));
  $("role-buttons").innerHTML = ROLES.map((r) =>
    `<button data-role="${r}" class="${settings.role === r ? "active" : ""}">${ROLE_NAMES[r]}</button>`).join("");
  $("fav-settings").innerHTML = ROLES.map((r) => {
    const favs = settings.favourites[r] || [];
    const slots = [0, 1, 2, 3, 4].map((i) => favs[i]
      ? `<button class="fav" data-role="${r}" data-id="${favs[i]}" title="Remove ${champs[favs[i]].name}">${icon(favs[i])}</button>`
      : `<span class="fav empty"></span>`).join("");
    return `<div class="fav-row${r === favRole ? " active" : ""}" data-role="${r}"><span class="slot-role">${ROLE_NAMES[r]}</span>${slots}</div>`;
  }).join("");
  const q = $("fav-search").value, cur = settings.favourites[favRole] || [];
  if (!roleChamps) api("/api/tierlist").then((t) => {
    roleChamps = Object.fromEntries(ROLES.map((r) => [r, new Set(Object.entries(t.meta[r] || {}).filter(([, x]) => x.role_rate >= 0.05).map(([id]) => id))]));
    renderSettings();
  });
  $("fav-roles").innerHTML = ["all", ...ROLES].map((r) => `<button data-filter="${r}" class="${favFilter === r ? "active" : ""}" title="${r === "all" ? "All champions" : ROLE_NAMES[r]}">${r === "all" ? "✱" : posIcon(r)}</button>`).join("");
  const inRole = (c) => favFilter === "all" || !roleChamps || roleChamps[favFilter]?.has(c.id);
  $("fav-grid").innerHTML = sorted().filter((c) => matches(c, q) && inRole(c)).map((c) =>
    `<button class="champ${cur.includes(c.id) ? " used" : ""}" data-id="${c.id}" ${cur.includes(c.id) ? "disabled" : ""}>${icon(c.id)}<span>${c.name}</span></button>`).join("");
  $("fav-search").placeholder = `Add a favourite for ${ROLE_NAMES[favRole]}…`;
}

async function saveSettings(msg) {
  settings = await api("/api/settings", settings);
  $("settings-msg").textContent = msg;
  renderSettings();
  renderBoard();
  loadSuggestions();
}

$("role-buttons").addEventListener("click", (e) => {
  const b = e.target.closest("[data-role]");
  if (!b) return;
  settings.role = favRole = b.dataset.role;
  saveSettings(`Role set to ${ROLE_NAMES[settings.role]}. Press “Refresh data” to get matchups for this role.`);
});
$("fav-settings").addEventListener("click", (e) => {
  const fav = e.target.closest(".fav[data-id]");
  if (fav) {
    const r = fav.dataset.role;
    settings.favourites[r] = settings.favourites[r].filter((c) => c !== fav.dataset.id);
    favRole = r;
    return saveSettings(`Removed ${champs[fav.dataset.id].name}.`);
  }
  const row = e.target.closest(".fav-row");
  if (row) { favRole = favFilter = row.dataset.role; renderSettings(); }
});
$("fav-grid").addEventListener("click", (e) => {
  const b = e.target.closest(".champ");
  if (!b || b.disabled) return;
  const list = settings.favourites[favRole] ||= [];
  if (list.length >= 5) { $("settings-msg").textContent = `${ROLE_NAMES[favRole]} already has 5 favourites. Remove one first.`; return; }
  list.push(b.dataset.id);
  $("fav-search").value = "";
  saveSettings(`Added ${champs[b.dataset.id].name} to ${ROLE_NAMES[favRole]}. Refresh data to get its matchups if it is new.`);
});
$("fav-search").addEventListener("input", renderSettings);

// ---------- views / startup ----------
document.querySelectorAll("nav").forEach((n) => n.addEventListener("click", (e) => {
  const b = e.target.closest("[data-view]");
  if (!b) return;
  document.querySelectorAll("nav button").forEach((x) => x.classList.toggle("active", x === b));
  $("view-draft").hidden = b.dataset.view !== "draft";
  $("view-settings").hidden = b.dataset.view !== "settings";
  $("view-account").hidden = b.dataset.view !== "account";
  $("view-tierlist").hidden = b.dataset.view !== "tierlist";
  $("view-patches").hidden = b.dataset.view !== "patches";
  $("view-builds").hidden = b.dataset.view !== "builds";
  $("view-live").hidden = b.dataset.view !== "live";
  if (b.dataset.view === "draft" && !lastRes) loadSuggestions();
  if (b.dataset.view === "live") renderLive();
  if (b.dataset.view === "builds") renderBuilds();
  if (b.dataset.view === "patches") renderPatchPicker();
  if (b.dataset.view === "tierlist") { tierData = null; renderTierList(); }
  if (b.dataset.view === "settings") renderSettings();
  if (b.dataset.view === "account") { if (e.isTrusted) viewing = viewed = null; renderAccount(); }
}));

(async function init() {
  const [dd, s] = await Promise.all([api("/api/champions"), api("/api/settings")]);
  champs = dd.champions; ddVersion = dd.version; spellIcons = dd.spells || {}; runeIcons = dd.runes || {}; runeNames = dd.rune_names || {}; shards = dd.shards || {}; styles = dd.styles || []; itemsInfo = dd.items || {}; settings = s;
  favRole = settings.role;
  runeSourceBar();
  renderBoard();
  loadSuggestions();
  loadStatus();
  pollLive();
  // ?view=builds&champ=Rengar opens a page directly (used for the website screenshots)
  const q = new URLSearchParams(location.search), v = q.get("view"), c = q.get("champ");
  if (q.has("demo")) document.body.classList.add("demo");  // screenshots: hide your account
  if (c && champs[c]) bChamp = c;
  if (v) document.querySelector(`nav [data-view="${v}"]`)?.click(); else goProfile();
  if (v === "patches" && c && champs[c]) openPatches(c);
})();
// ---------- Lockin accounts ----------
let authMode = "login", me = null;
async function loadMe() {
  me = (await api("/api/auth/me")).user;
  $("auth-btn").textContent = me ? `👤 ${me}` : "Log in";
  $("auth-btn").title = me ? "Logged in to Lockin — click to log out" : "Log in or register";
}
function setAuthMode(m) {
  authMode = m;
  document.querySelectorAll("[data-am]").forEach((b) => b.classList.toggle("active", b.dataset.am === m));
  $("auth-submit").textContent = m === "login" ? "Log in" : "Create account";
  $("auth-pass").autocomplete = m === "login" ? "current-password" : "new-password";
  $("auth-err").textContent = "";
}
$("auth-btn").onclick = async () => {
  if (me) { if (confirm(`Log out of ${me}?`)) { await api("/api/auth/logout", {}); location.reload(); } return; }
  setAuthMode("login"); $("auth-modal").hidden = false; $("auth-user").focus();
};
document.querySelectorAll("[data-am]").forEach((b) => (b.onclick = () => setAuthMode(b.dataset.am)));
$("auth-cancel").onclick = () => ($("auth-modal").hidden = true);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("auth-modal").hidden = true; });
$("auth-modal").onclick = (e) => { if (e.target.id === "auth-modal") $("auth-modal").hidden = true; };
$("auth-form").onsubmit = async (e) => {
  e.preventDefault();
  try {
    await api(`/api/auth/${authMode}`, { username: $("auth-user").value, password: $("auth-pass").value });
    location.reload();  // your own settings load fresh
  } catch (err) { $("auth-err").textContent = err.message; }
};
loadMe();
function goProfile() { viewing = viewed = null; profileTab = "overview"; document.querySelector('nav [data-view="account"]').click(); }
$("brand").onclick = goProfile;
$("brand").onkeydown = (e) => { if (e.key === "Enter") goProfile(); };

// draft fills the window below the header
const setHdr = () => document.documentElement.style.setProperty("--hdr", `${document.querySelector("header").offsetHeight}px`);
window.addEventListener("resize", setHdr); setHdr();

// ---------------- updates (GitHub Releases, see app/updater.py) ----------------
async function checkUpdate(force) {
  const txt = $("upd-text"), bar = $("upd-bar");
  let u;
  try { u = await api(`/api/update${force ? "?force=1" : ""}`); } catch { if (txt) txt.textContent = "Couldn't check for updates."; return; }
  if (txt) txt.textContent = u.available ? `v${u.current} · v${u.latest} is available` : u.error || u.note || `v${u.current} · up to date`;
  if (!u.available) { bar.hidden = true; return; }
  bar.hidden = false;
  bar.innerHTML = `<span>✨ Lockin <b>v${u.latest}</b> is out (you have v${u.current}).</span>
    ${u.can_install ? '<button class="primary" id="upd-go">Update now</button>' : "<small>Pull the new code to update.</small>"}<button id="upd-later" title="Hide">✕</button>`;
  $("upd-later").onclick = () => (bar.hidden = true);
  if ($("upd-go")) $("upd-go").onclick = async () => {
    const b = $("upd-go"); b.disabled = true; b.textContent = "Downloading…";
    const r = await api("/api/update/install", {}).catch((e) => ({ error: e.message }));
    b.textContent = r.ok ? "Installing… Lockin restarts by itself" : `Failed: ${r.error}`;
    if (!r.ok) b.disabled = false;
  };
}
$("upd-check").onclick = () => { $("upd-text").textContent = "Checking…"; checkUpdate(true); };
checkUpdate(false);
setInterval(() => checkUpdate(false), 6 * 3600 * 1000);
