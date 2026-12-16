// Lockin pop-ups, opened by the desktop program next to the League client:
//   popup.html?mode=draft    champ select: the draft and pick suggestions only
//   popup.html?mode=loading  loading screen: rank, win rate, games, level and form of all 10 players
// Lockin never picks for you: it shows options and the reasons.
const $ = (id) => document.getElementById(id);
const MODE = new URLSearchParams(location.search).get("mode") || "draft";
const ROLES = ["top", "jungle", "mid", "adc", "support"];
const ROLE_NAMES = { top: "Top", jungle: "Jungle", mid: "Mid", adc: "Bot", support: "Support" };
const POS = { top: "top", jungle: "jungle", mid: "middle", adc: "bottom", support: "utility", middle: "middle", bottom: "bottom", utility: "utility" };
let champs = {}, byKey = {}, spells = {}, ddVersion = "", dd = {};

async function api(path, body) {
  const r = await fetch(`/api${path}`, body ? { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) } : {});
  if (!r.ok) throw new Error(r.status);
  return r.json();
}
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const icon = (id, cls = "") => (champs[id] ? `<img class="${cls}" src="${champs[id].icon}" alt="${esc(champs[id].name)}">` : `<span class="${cls} pp-noimg"></span>`);
const posIcon = (r) => (POS[r] ? `<img class="pp-pos" src="https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/assets/images/position-selector/positions/icon-position-${POS[r]}.png" alt="${ROLE_NAMES[r] || r}">` : "");
const pct = (w, n) => (n ? Math.round((100 * w) / n) : null);
const wrClass = (p) => (p == null ? "" : p >= 55 ? "wr-hi" : p >= 50 ? "wr-ok" : p >= 47 ? "wr-mid" : "wr-low");

// desktop bridge (pywebview); in a browser the buttons just do nothing harmful
const bridge = () => window.pywebview?.api;
$("pp-close").onclick = () => (bridge() ? bridge().hide_popup(MODE) : window.close());
$("pp-app").onclick = () => bridge()?.open_main("", "");

// ---------------- champ select ----------------
let lastDraftKey = null, sugSeq = 0, timerEnd = null;

function slot(group, role, id, me) {
  return `<div class="pp-slot ${group}${me ? " me" : ""}${id ? " in" : ""}" data-role="${role}">
    ${posIcon(role)}${id ? icon(id, "pp-sic") : `<span class="pp-sic pp-empty"></span>`}
    <span class="pp-sname">${id ? esc(champs[id]?.name) : me ? "You" : ""}</span></div>`;
}

function renderDraft(d) {
  $("pp-title").textContent = "Champ select";
  $("pp-sub").textContent = { PLANNING: "Declare intent", BAN_PICK: "Ban & pick", FINALIZATION: "Finalize" }[d.phase] || "";
  timerEnd = d.time_left ? Date.now() + d.time_left : null;
  const me = d.my_role, pick = d.my_pick;
  const done = !!pick && d.phase === "FINALIZATION";  // picks are locked: your build matters now, not the pick list
  const art = pick && champs[pick] ? `https://ddragon.leagueoflegends.com/cdn/img/champion/splash/${pick}_0.jpg` : "";
  $("pp-body").innerHTML = `
    <div class="pp-hero${pick ? "" : " none"}" style="${art ? `--art:url('${art}')` : ""}" ${pick ? "" : "hidden"}>
      <div class="pp-hero-txt">
        <small>${posIcon(me)} ${ROLE_NAMES[me] || "Your role"}${d.role_source === "assigned" ? "" : " · from settings"}</small>
        <b>${pick ? esc(champs[pick]?.name) : "Pick a champion"}</b>
      </div>
      ${pick ? `<button class="pp-btn" id="pp-runes">Open in Lockin →</button>` : ""}
    </div>
    ${done ? `<div id="pp-build" class="pp-build"><div class="pp-skel"></div></div><div id="pp-vs"></div>` : ""}
    <div class="lk-wrap pp-picks"${done ? " hidden" : ""}>
      <div id="pp-insp">${Picks.skeleton(0)}</div>
      <div class="pp-lhead"><span>All picks · favourites first</span><small>click = select in client</small></div>
      <div id="pp-sug" class="lk-list pp-list">${Array.from({ length: 5 }, () => '<div class="lk-skel"></div>').join("")}</div>
    </div>
    <div class="pp-teams">
      <div class="pp-col"><h4 class="ally">Your team</h4>${ROLES.map((r) => slot("ally", r, r === me ? pick : d.allies[r], r === me)).join("")}</div>
      <div class="pp-col"><h4 class="enemy">Enemy team</h4>${ROLES.map((r) => slot("enemy", r, d.enemies[r], false)).join("")}</div>
    </div>
    ${d.bans.length ? `<div class="pp-bans">${d.bans.map((b) => icon(b, "pp-ban")).join("")}</div>` : ""}
    <div id="pp-counter"></div>
    ${pick && !done ? `<div id="pp-build" class="pp-build"><div class="pp-skel"></div></div><div id="pp-vs"></div>` : ""}
    <p class="pp-fine">Lockin suggests, you decide.</p>`;
  if ($("pp-runes")) $("pp-runes").onclick = () => bridge()?.open_main("builds", pick);
  loadSuggestions(d);
  loadCounter(d);
  if (pick) { loadBuild(pick, me); loadVs(pick, d.enemies); }
}

// ---------- runes & build for your pick (OP.GG Emerald+), with one-click import ----------
const IMG = "https://ddragon.leagueoflegends.com/cdn/img/";
const itemImg = (id) => `<img class="pp-item" src="https://ddragon.leagueoflegends.com/cdn/${ddVersion}/img/item/${id}.png" title="${esc(dd.items?.[id]?.name || "")}" alt="">`;
const runeImg = (id, cls = "") => dd.runes?.[id] ? `<img class="${cls}" src="${IMG}${dd.runes[id]}" title="${esc(dd.rune_names?.[id] || "")}" alt="">`
  : dd.shards?.[id] ? `<img class="${cls} shard" src="${dd.shards[id].icon}" title="${esc(dd.shards[id].name)}" alt="">` : "";
let buildSeq = 0;
async function loadBuild(pick, role) {
  const seq = ++buildSeq, box = () => $("pp-build");
  let b;
  try { b = (await api(`/build/${pick}?role=${role || "mid"}`)).best; }
  catch { if (seq === buildSeq && box()) box().innerHTML = '<p class="pp-fine">Couldn\'t load the build from OP.GG.</p>'; return; }
  if (seq !== buildSeq || !box()) return;
  const pg = b.page, it = b.items || {}, wr = (x) => (x?.play ? `<small>${pct(x.win, x.play)}% · ${x.play.toLocaleString()}</small>` : "");
  const row = (label, x) => (x?.ids?.length ? `<div class="pp-irow"><span>${label}</span><div>${x.ids.map(itemImg).join('<i class="pp-arrow">›</i>')}</div>${wr(x)}</div>` : "");
  box().innerHTML = `
    <h3 class="pp-h">Runes & build <span>OP.GG Emerald+ · ${b.stats?.play ? `${Math.round(100 * b.stats.win_rate)}% WR` : ""}</span></h3>
    <div class="pp-rtabs" id="pp-rtabs"></div>
    <div class="pp-runes"><div id="pp-page" class="pp-page"></div>
      <div class="pp-spells">${(b.spells?.ids || []).map(spellImg).join("")}</div>
    </div>
    <div class="pp-items">${row("Start", it.starter)}${row("Boots", it.boots)}</div>${row("Core", it.core)}
    ${(it.fourth || []).length ? `<div class="pp-irow"><span>Then</span><div>${it.fourth.slice(0, 4).map((x) => x.ids.map(itemImg).join("")).join("")}</div></div>` : ""}
    ${b.skills?.max ? `<div class="pp-irow"><span>Skills</span><div class="pp-skills">${b.skills.max.map((k) => `<b>${k}</b>`).join('<i class="pp-arrow">›</i>')}</div><small>first 3: ${b.skills.order.slice(0, 3).join(" ")}</small></div>` : ""}
    <div class="pp-imp"><button class="pp-btn" id="pp-imp-runes" ${pg?.perks?.length === 9 ? "" : "disabled"}>Import runes</button>
      <button class="pp-btn" id="pp-imp-spells" ${b.spells?.ids?.length === 2 ? "" : "disabled"}>Import spells</button><span id="pp-imp-msg" class="pp-fine"></span></div>`;
  let pages = pg ? [{ ...pg, label: "Emerald+ most played" }] : [], cur = 0;
  const showPage = () => {
    const p = pages[cur];
    $("pp-page").innerHTML = p ? `<div class="pp-rtree">${runeImg(p.perks[0], "pp-key")}<div>${p.perks.slice(1, 4).map((r) => runeImg(r, "pp-rune")).join("")}</div></div>
      <div class="pp-rtree sec">${runeImg(p.secondary, "pp-style")}<div>${p.perks.slice(4, 6).map((r) => runeImg(r, "pp-rune")).join("")}</div></div>
      <div class="pp-shards">${p.perks.slice(6).map((r) => runeImg(r, "pp-shard")).join("")}</div>` : '<p class="pp-fine">No rune page.</p>';
    $("pp-rtabs").innerHTML = pages.map((x, i) => `<button class="${i === cur ? "on" : ""}" data-i="${i}" title="${esc(x.label)}">
      ${runeImg(x.perks[0], "pp-tkey")}<span><b>${esc(dd.rune_names?.[x.perks[0]] || "")}</b><small>${x.play ? `${pct(x.win, x.play)}% · ${x.play.toLocaleString()}` : esc(x.label.split(" · ")[1] || x.label)}</small></span></button>`).join("");
    // clicking a page also puts it in the client right away
    $("pp-rtabs").querySelectorAll("button").forEach((t) => (t.onclick = () => { cur = +t.dataset.i; showPage(); importPage(); }));
    $("pp-imp-runes").disabled = !p;
  };
  showPage();
  api(`/rune-pages/${pick}?role=${role || "mid"}`).then((r) => {
    if (seq !== buildSeq || !$("pp-page") || !r.pages?.length) return;
    const chosen = pages[cur]?.perks.join();
    pages = r.pages; cur = Math.max(0, pages.findIndex((x) => x.perks.join() === chosen));
    showPage();
  }).catch(() => {});
  const msg = (t) => ($("pp-imp-msg").textContent = t);
  async function importPage() {
    const p = pages[cur];
    msg("Setting runes…");
    const r = await api("/import/runes", { name: champs[pick].name, primary: p.primary, secondary: p.secondary, perks: p.perks }).catch((e) => ({ error: e.message }));
    msg(r.ok ? `Rune page set: ${dd.rune_names?.[p.perks[0]] || ""}.` : `Couldn't import: ${r.error}`);
  }
  $("pp-imp-runes").onclick = importPage;
  $("pp-imp-spells").onclick = async () => {
    const [s1, s2] = b.spells.ids;
    const r = await api("/import/spells", { spell1: s1, spell2: s2 }).catch((e) => ({ error: e.message }));
    msg(r.ok ? "Summoner spells set." : `Couldn't import: ${r.error}`);
  };
}

// what to build against their team: rules of thumb from their comp, not statistics
async function loadVs(pick, enemies) {
  const ids = Object.values(enemies).filter(Boolean);
  if (!ids.length) return;
  const v = await api(`/build-vs?champ=${pick}&enemies=${ids.join(",")}`).catch(() => null);
  if (!v || !$("pp-vs")) return;
  const dmg = v.damage ? `<div class="pp-dmg" title="Their damage, from each champion's damage type"><i class="ad" style="width:${100 * v.damage.ad}%">AD ${Math.round(100 * v.damage.ad)}%</i><i class="ap" style="width:${100 * v.damage.ap}%">AP ${Math.round(100 * v.damage.ap)}%</i></div>` : "";
  $("pp-vs").innerHTML = `<h3 class="pp-h" title="Rules of thumb from their champions (damage type, healing, tanks, crowd control), not win rates.">Against their team <span>${ids.length}/5 picked · rules of thumb</span></h3>${dmg}
    ${v.advice.map((a) => `<div class="pp-adv"><div><b>${esc(a.title)}</b><small>${esc(a.why)}</small></div><div>${a.items.map(itemImg).join("")}</div></div>`).join("")
      || '<p class="pp-fine">Nothing special to adapt to yet: the standard build is fine.</p>'}
`;
}

let lastSug = null;
async function loadSuggestions(d) {
  const seq = ++sugSeq;
  let res;
  try {
    res = await api("/suggest", { my_role: d.my_role, allies: d.allies, enemies: d.enemies, bans: d.bans, every: true });
  } catch {
    if (seq === sugSeq) { $("pp-insp").innerHTML = Picks.state("Couldn't load suggestions", "Lockin's engine didn't answer. It retries on the next change."); $("pp-sug").innerHTML = ""; }
    return;
  }
  if (seq !== sugSeq) return;
  const base = lastSug && lastSug.role === res.role ? lastSug : null;
  lastSug = res;
  const favIds = res.favourites.map((c) => c.id);
  const { list, best } = Picks.order(res, favIds);
  if (!list.length) {
    $("pp-insp").innerHTML = Picks.state("No stats yet", "Open Lockin once: it downloads this patch's stats by itself (about a minute).");
    $("pp-sug").innerHTML = "";
    return;
  }
  const deltas = new Map();
  if (base) {
    const old = new Map([...base.favourites, ...base.pool, ...base.meta].map((c) => [c.id, c.score]));
    for (const c of list) { const o = old.get(c.id); if (o != null && c.score != null && c.score !== o) deltas.set(c.id, c.score - o); }
  }
  const ctx = { icon, fav: new Set(favIds), mine: new Set(res.pool.map((c) => c.id)), deltas, canBan: false,
                clickHint: "Click: select it in the client with its runes and spells (you lock in)", laners: `${(ROLE_NAMES[res.role] || "").toLowerCase()} picks` };
  const showInsp = (c, kicker) => ($("pp-insp").innerHTML = Picks.inspector(c, { ...ctx, kicker }));
  showInsp(best, `Best pick for ${ROLE_NAMES[res.role] || "you"}`);
  Picks.flip($("pp-sug"), list.map((c, i) => Picks.row(c, i, ctx)).join(""));
  $("pp-sug").classList.add("fade-deltas");
  const byId = new Map(list.map((c) => [c.id, c]));
  $("pp-sug").querySelectorAll("[data-champ]").forEach((el) => {
    el.onclick = () => selectChamp(el, d.my_role);
    el.onmouseenter = () => { showInsp(byId.get(el.dataset.champ), "Preview"); previewInDraft(byId.get(el.dataset.champ), d); };
  });
  $("pp-sug").onmouseleave = () => { showInsp(best, `Best pick for ${ROLE_NAMES[res.role] || "you"}`); previewInDraft(null, d); };
}

// hovering a pick previews it in the draft: ghost in your slot, duo win rates on your allies, likely counters on the enemy laner
function previewInDraft(c, d) {
  document.querySelectorAll(".pp-pv").forEach((x) => x.remove());
  document.querySelectorAll(".pp-slot.ghost").forEach((x) => x.classList.remove("ghost"));
  if (!c) { const me = document.querySelector(".pp-slot.me"); if (me && !d.my_pick) me.outerHTML = slot("ally", d.my_role, null, true); return; }
  const me = document.querySelector(".pp-slot.me");
  if (me && !d.my_pick) { me.outerHTML = slot("ally", d.my_role, c.id, true); document.querySelector(".pp-slot.me")?.classList.add("ghost"); }
  for (const [role, p] of Object.entries(c.preview.synergy || {})) {
    const el = document.querySelector(`.pp-slot.ally[data-role="${role}"]`);
    if (el) el.insertAdjacentHTML("beforeend", `<em class="pp-pv ${p[1] / p[0] >= 0.5 ? "up" : "down"}" title="${esc(c.name)} together: ${(100 * p[1] / p[0]).toFixed(1)}% in ${p[0].toLocaleString()} games">${(100 * p[1] / p[0]).toFixed(1)}%</em>`);
  }
  const lane = document.querySelector(`.pp-slot.enemy[data-role="${d.my_role}"]`);
  if (lane && !d.enemies[d.my_role] && c.radar?.threats?.length)
    lane.insertAdjacentHTML("beforeend", `<span class="pp-pv pp-pvt" title="Most likely to counter ${esc(c.name)}">${c.radar.threats.map((t) => icon(t.id, "pp-pvic")).join("")}</span>`);
}

// click a pick: hover it in your pick slot + set its runes and spells. You still press Lock In.
async function selectChamp(el, role) {
  if (el.classList.contains("lk-busy")) return;
  el.classList.add("lk-busy");
  const small = el.querySelector("small"), was = small.textContent;
  small.textContent = "Selecting…";
  const r = await api("/select-champ", { champ: el.dataset.champ, role: role || "mid" }).catch((e) => ({ ok: false, error: e.message }));
  const bad = (x) => x && !x.ok;
  small.textContent = !r.ok ? `✕ ${r.error}` : r.note ? `✓ Selected · ${r.note}` : bad(r.runes) || bad(r.spells) ? `✓ Selected · ${(r.runes?.error || r.spells?.error)}` : "✓ Selected with runes & spells — lock in when ready";
  el.classList.toggle("lk-done", !!r.ok); el.classList.remove("lk-busy");
  setTimeout(() => { if (small.isConnected) small.textContent = was; }, 6000);
}

async function loadCounter(d) {
  const role = d.my_role, enemy = d.enemies[role], mine = d.my_pick || "";
  if (!enemy) return;
  const c = await api(`/counter?role=${role}&enemy=${enemy}&mine=${mine}`).catch(() => null);
  if (!c?.available || !$("pp-counter")) return;
  const wr = c.mine ? pct(c.mine[1], c.mine[0]) : null;
  if (mine && wr != null && wr >= 49) return;
  $("pp-counter").innerHTML = `<div class="pp-warn ${wr != null && wr < 47 ? "bad" : ""}">
    <b>${mine && wr != null ? `⚠ ${esc(champs[mine]?.name)} vs ${esc(champs[enemy]?.name)}: ${wr}% <small>(${c.mine[0].toLocaleString()} games)</small>` : `Enemy ${ROLE_NAMES[role]}: ${esc(champs[enemy]?.name)}`}</b>
    ${c.best.length ? `<div class="pp-alts"><small>Good into ${esc(champs[enemy]?.name)}</small>${c.best.slice(0, 4).map((b) => `<span title="${b.play} games">${icon(b.id)}${pct(b.win, b.play)}%</span>`).join("")}</div>` : ""}</div>`;
}

async function pollDraft() {
  try {
    const st = await api("/live");
    if (st.draft) {
      const key = JSON.stringify({ ...st.draft, time_left: 0 });
      if (key !== lastDraftKey) { lastDraftKey = key; renderDraft(st.draft); }
      else timerEnd = st.draft.time_left ? Date.now() + st.draft.time_left : timerEnd;
    } else if (lastDraftKey !== "none") {
      lastDraftKey = "none"; timerEnd = null;
      $("pp-title").textContent = "Lockin"; $("pp-sub").textContent = "";
      $("pp-body").innerHTML = `<div class="pp-idle"><span class="pp-logo big">L</span><b>Waiting for champ select</b><p class="pp-fine">${st.connected ? "This window shows your draft when champ select starts." : "Open the League client."}</p></div>`;
    }
  } catch { /* server starting */ }
  setTimeout(pollDraft, 1200);
}
setInterval(() => {
  const t = $("pp-timer");
  if (!timerEnd || MODE !== "draft") { t.hidden = true; return; }
  const s = Math.max(0, Math.round((timerEnd - Date.now()) / 1000));
  t.hidden = false; t.textContent = s; t.classList.toggle("low", s <= 10);
}, 250);

// ---------------- loading screen ----------------
const tierText = (r) => (r ? `${r.tier}${r.division && !["Master", "Grandmaster", "Challenger"].includes(r.tier) ? " " + r.division : ""}` : "Unranked");
const emblem = (r) => `<img class="pp-emb" src="https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-static-assets/global/default/images/ranked-mini-crests/${(r?.tier || "unranked").toLowerCase()}.svg" alt="" onerror="this.style.visibility='hidden'">`;
const spellImg = (k) => (spells[k] ? `<img src="https://ddragon.leagueoflegends.com/cdn/${ddVersion}/img/spell/${spells[k]}" alt="">` : "");

const ago = (t) => { const h = (Date.now() - t) / 36e5; return h < 1 ? "under an hour ago" : h < 48 ? `${Math.round(h)}h ago` : `${Math.round(h / 24)} days ago`; };


// one compact row per player, like a scoreboard: everything readable at a glance
function playerRow(p, i) {
  const r = p.ranked.solo || p.ranked.flex, q = p.ranked.solo ? "Solo" : p.ranked.flex ? "Flex" : "";
  const known = r && r.wins != null, g = known ? r.wins + r.losses : 0, w = known ? pct(r.wins, g) : null;
  const m = p.met;
  const tags = p.tags.map((t) => `<em class="${t.kind}" title="${esc(t.why)}">${esc(t.first ? "First time" : t.t)}</em>`).join("");
  return `<div class="lr ${p.me ? "me" : ""}" style="animation-delay:${i * 35}ms">
    ${icon(p.champ, "lr-cic")}
    <div class="lr-who"><b>${esc(p.name || "?")}<small>#${esc(p.tag || "")}</small></b>
      <span>${posIcon(p.position)}${esc(champs[p.champ]?.name || "")}${p.level ? ` · <b>Lv ${p.level}</b>` : ""}</span>
      <div class="lr-badges">${tags}</div></div>
    <div class="lr-rank">${r ? `${emblem(r)}<span><b>${tierText(r)}</b> <small>${r.lp} LP${q === "Flex" ? " · Flex" : ""}</small></span>` : '<span class="lr-dim">Unranked</span>'}</div>
    <div class="lr-wr">${known ? `<b class="${wrClass(w)}">${w}%</b><small>${g} games</small>` : r ? '<small>WR hidden</small>' : ""}</div>
    <div class="lr-met">${p.me ? '<span class="lr-dim">You</span>' : m
      ? `${icon(m.champ, "lr-mic")}<span><b>${ago(m.time)}</b><small>${m.with ? "with you" : "against you"} · <i class="${m.win ? "wr-hi" : "wr-low"}">${m.win ? "you won" : "you lost"}</i></small></span>`
      : '<span class="lr-dim">Never played together</span>'}</div>
  </div>`;
}

function renderLoading(lobby) {
  $("pp-title").textContent = "Loading screen";
  $("pp-sub").textContent = lobby.queue || "";
  const avg = (team) => {
    const rs = team.map((p) => p.ranked.solo).filter((r) => r && r.wins != null);
    return rs.length ? `${rs.length} ranked · avg ${Math.round(rs.reduce((s, r) => s + pct(r.wins, r.wins + r.losses), 0) / rs.length)}% WR` : "";
  };
  const head = `<div class="lr lr-head"><span></span><span>Player</span><span>Rank</span><span>Win rate</span><span>Last played with you</span></div>`;
  $("pp-body").innerHTML = `
    <div class="lt ally"><h4>Your team <small>${avg(lobby.allies)}</small></h4>${head}${lobby.allies.map(playerRow).join("")}</div>
    <div class="lt enemy"><h4>Enemy team <small>${avg(lobby.enemies)}</small></h4>${head}${lobby.enemies.map((p, i) => playerRow(p, i + 5)).join("")}</div>
    <p class="pp-fine">Last 20 games from the League client, season stats from OP.GG. Hover a badge for why.</p>`;
}

let lastLobbyKey = null;
async function pollLoading() {
  try {
    const d = await api("/loading");
    const key = d.lobby ? JSON.stringify(d.lobby).length + (d.lobby.allies[0]?.puuid || "") : "none";
    if (key !== lastLobbyKey) {
      lastLobbyKey = key;
      if (d.lobby) renderLoading(d.lobby);
      else $("pp-body").innerHTML = `<div class="pp-idle"><span class="pp-logo big">L</span><b>Waiting for the game to load</b><p class="pp-fine">Everyone's rank and form shows up here on the loading screen.</p></div>`;
    }
  } catch { /* server starting */ }
  setTimeout(pollLoading, lastLobbyKey === "none" ? 2000 : 8000);
}

// ---------------- in game: what to build against their team ----------------
const ROLE_FROM_POS = { top: "top", jungle: "jungle", middle: "mid", bottom: "adc", utility: "support" };
let ingameKey = null;
async function pollIngame() {
  try {
    const d = await api("/loading");
    const me = d.lobby?.allies.find((p) => p.me);
    const key = me ? `${me.champ}|${d.lobby.enemies.map((e) => e.champ).join(",")}` : "none";
    if (key !== ingameKey) { ingameKey = key; me ? renderIngame(me, d.lobby.enemies) : idleIngame(); }
  } catch { /* server starting */ }
  setTimeout(pollIngame, ingameKey === "none" ? 3000 : 30000);
}
function idleIngame() {
  $("pp-title").textContent = "In game";
  $("pp-body").innerHTML = `<div class="pp-idle"><span class="pp-logo big">L</span><b>Waiting for the game</b><p class="pp-fine">Your build against their team shows up here.</p></div>`;
}
async function renderIngame(me, enemies) {
  const champ = me.champ, role = ROLE_FROM_POS[me.position] || "mid", ids = enemies.map((e) => e.champ).filter((c) => champs[c]);
  $("pp-title").textContent = champs[champ]?.name || "In game";
  $("pp-sub").textContent = "Build vs their team";
  $("pp-body").innerHTML = `<div class="ig-enemies">${ids.map((c) => icon(c, "ig-e")).join("")}</div><div id="ig-vs"><div class="pp-skel"></div></div><div id="ig-build"></div>`;
  const [v, b] = await Promise.all([api(`/build-vs?champ=${champ}&enemies=${ids.join(",")}`).catch(() => null), api(`/build/${champ}?role=${role}`).then((x) => x.best).catch(() => null)]);
  if (!$("ig-vs")) return;
  $("ig-vs").innerHTML = v ? `${v.damage ? `<div class="pp-dmg"><i class="ad" style="width:${100 * v.damage.ad}%">AD ${Math.round(100 * v.damage.ad)}%</i><i class="ap" style="width:${100 * v.damage.ap}%">AP ${Math.round(100 * v.damage.ap)}%</i></div>` : ""}
    ${v.advice.map((a) => `<div class="pp-adv"><div><b>${esc(a.title)}</b><small>${esc(a.why)}</small></div><div>${a.items.map(itemImg).join("")}</div></div>`).join("") || '<p class="pp-fine">Nothing special to adapt to: the standard build is fine.</p>'}` : "";
  const it = b?.items || {};
  const row = (label, x) => (x?.ids?.length ? `<div class="pp-irow"><span>${label}</span><div>${x.ids.map(itemImg).join('<i class="pp-arrow">›</i>')}</div>${x.play ? `<small>${pct(x.win, x.play)}%</small>` : ""}</div>` : "");
  const boots = v?.boots ? { ids: [v.boots] } : it.boots;
  $("ig-build").innerHTML = b ? `<h3 class="pp-h">Core build <span>OP.GG Emerald+</span></h3>${row("Core", it.core)}${row(v?.boots ? "Boots ★" : "Boots", boots)}
    ${(it.fourth || []).length ? `<div class="pp-irow"><span>Then</span><div>${it.fourth.slice(0, 4).map((x) => x.ids.map(itemImg).join("")).join("")}</div></div>` : ""}
    <p class="pp-fine">★ adapted to their team. Rules of thumb from their champions, not win rates.</p>` : "";
}

(async () => {
  document.body.classList.add(MODE);
  const d0 = await api("/champions");
  dd = d0; champs = dd.champions; spells = dd.spells || {}; ddVersion = dd.version;
  ({ loading: pollLoading, ingame: pollIngame }[MODE] || pollDraft)();
})();
