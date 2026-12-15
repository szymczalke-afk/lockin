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
  return `<div class="pp-slot ${group}${me ? " me" : ""}${id ? " in" : ""}">
    ${posIcon(role)}${id ? icon(id, "pp-sic") : `<span class="pp-sic pp-empty"></span>`}
    <span class="pp-sname">${id ? esc(champs[id]?.name) : me ? "You" : ""}</span></div>`;
}

function renderDraft(d) {
  $("pp-title").textContent = "Champ select";
  $("pp-sub").textContent = { PLANNING: "Declare intent", BAN_PICK: "Ban & pick", FINALIZATION: "Finalize" }[d.phase] || "";
  timerEnd = d.time_left ? Date.now() + d.time_left : null;
  const me = d.my_role, pick = d.my_pick;
  const art = pick && champs[pick] ? `https://ddragon.leagueoflegends.com/cdn/img/champion/splash/${pick}_0.jpg` : "";
  $("pp-body").innerHTML = `
    <div class="pp-hero${pick ? "" : " none"}" style="${art ? `--art:url('${art}')` : ""}">
      <div class="pp-hero-txt">
        <small>${posIcon(me)} ${ROLE_NAMES[me] || "Your role"}${d.role_source === "assigned" ? "" : " · from settings"}</small>
        <b>${pick ? esc(champs[pick]?.name) : "Pick a champion"}</b>
      </div>
      ${pick ? `<button class="pp-btn" id="pp-runes">Open in Lockin →</button>` : ""}
    </div>
    <div class="pp-teams">
      <div class="pp-col"><h4 class="ally">Your team</h4>${ROLES.map((r) => slot("ally", r, r === me ? pick : d.allies[r], r === me)).join("")}</div>
      <div class="pp-col"><h4 class="enemy">Enemy team</h4>${ROLES.map((r) => slot("enemy", r, d.enemies[r], false)).join("")}</div>
    </div>
    ${d.bans.length ? `<div class="pp-bans">${d.bans.map((b) => icon(b, "pp-ban")).join("")}</div>` : ""}
    <div id="pp-counter"></div>
    <h3 class="pp-h">Best picks <span>for ${ROLE_NAMES[me] || "you"}</span></h3>
    <div id="pp-sug" class="pp-sug"><div class="pp-skel"></div><div class="pp-skel"></div><div class="pp-skel"></div><div class="pp-skel"></div></div>
    ${pick ? `<div id="pp-build" class="pp-build"><div class="pp-skel"></div></div><div id="pp-vs"></div>` : ""}
    <p class="pp-fine">Lockin suggests, you decide. Hover a pick for the numbers.</p>`;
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

async function loadSuggestions(d) {
  const seq = ++sugSeq;
  let res;
  try {
    res = await api("/suggest", { my_role: d.my_role, allies: d.allies, enemies: d.enemies, bans: d.bans });
  } catch { if (seq === sugSeq) $("pp-sug").innerHTML = '<p class="pp-fine">Couldn\'t load suggestions.</p>'; return; }
  if (seq !== sugSeq) return;
  const mine = new Set([...res.favourites, ...res.pool].map((c) => c.id));
  const seen = new Set(), all = [...res.favourites, ...res.pool, ...res.meta]
    .filter((c) => !seen.has(c.id) && seen.add(c.id))
    .sort((a, b) => (b.score ?? -1) - (a.score ?? -1)).slice(0, 10);
  const PART = { meta: "Meta", matchup: "Lane", synergy: "Team", team_fit: "Comp", personal: "You" };
  $("pp-sug").innerHTML = all.map((c, i) => {
    const tone = c.score == null ? "none" : c.score >= 60 ? "good" : c.score >= 45 ? "ok" : "bad";
    const nums = Object.entries(c.parts).filter(([, p]) => p.score != null).map(([k, p]) => `${PART[k]} ${Math.round(p.score)}: ${p.note}`);
    return `<div class="pp-card" data-champ="${c.id}" style="animation-delay:${i * 30}ms" title="${esc([...c.reasons, "", ...nums, "", "Click: select it in the client with its runes and spells (you lock in)"].join("\n"))}">
      <i class="pp-rank">${i + 1}</i>${icon(c.id, "pp-cic")}
      <div class="pp-cbody"><div class="pp-ctitle"><b>${esc(c.name)}</b>${mine.has(c.id) ? '<span class="pp-mine">You play it</span>' : ""}</div>
        <small>${esc(c.reasons[0] || "")}</small></div>
      <span class="pp-score ${tone}">${c.score ?? "–"}</span>
    </div>`;
  }).join("") || '<p class="pp-fine">No stats yet. Open Lockin and press Refresh data.</p>';
  $("pp-sug").querySelectorAll("[data-champ]").forEach((el) => (el.onclick = () => selectChamp(el, d.my_role)));
}

// click a pick: hover it in your pick slot + set its runes and spells. You still press Lock In.
async function selectChamp(el, role) {
  if (el.classList.contains("busy")) return;
  el.classList.add("busy");
  const small = el.querySelector("small"), was = small.textContent;
  small.textContent = "Selecting…";
  const r = await api("/select-champ", { champ: el.dataset.champ, role: role || "mid" }).catch((e) => ({ ok: false, error: e.message }));
  const bad = (x) => x && !x.ok;
  small.textContent = !r.ok ? `✕ ${r.error}` : r.note ? `✓ Selected · ${r.note}` : bad(r.runes) || bad(r.spells) ? `✓ Selected · ${(r.runes?.error || r.spells?.error)}` : "✓ Selected with runes & spells — lock in when ready";
  el.classList.toggle("ok", !!r.ok); el.classList.remove("busy");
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

const LANE = { top: "top", jungle: "jungle", middle: "middle", mid: "middle", bottom: "bottom", bot: "bottom" };
const ROLE_OF = { top: "top", jungle: "jungle", middle: "mid", bottom: "adc", utility: "support" };
// the client's lane for bot and support is both "bottom", so those two never count as off-role
const offRole = (main, pos) => !!(main && pos && LANE[main] && LANE[main] !== pos && !(LANE[main] === "bottom" && pos === "utility"));
const ago = (t) => { const h = (Date.now() - t) / 36e5; return h < 1 ? "under an hour ago" : h < 48 ? `${Math.round(h)}h ago` : `${Math.round(h / 24)} days ago`; };


// one compact row per player, like a scoreboard: everything readable at a glance
const ratio = (k) => (k ? ((k[0] + k[2]) / Math.max(1, k[1])).toFixed(1) : null);
function playerRow(p, i) {
  const st = p.stats || {}, sc = p.season_champ, first = p.tags.some((t) => t.first);
  const solo = p.ranked.solo, flex = p.ranked.flex;
  const rk = (r, q) => {
    if (!r) return `<span class="lr-dim">${q} unranked</span>`;
    const known = r.wins != null, g = known ? r.wins + r.losses : 0, w = known ? pct(r.wins, g) : null;
    return `${emblem(r)}<span><b>${tierText(r)}</b> <small>${r.lp} LP</small><br><small>${known ? `<i class="${wrClass(w)}">${w}%</i> · ${g} games` : "WR hidden"}${q === "Flex" ? " · Flex" : ""}</small></span>`;
  };
  const cw = sc && sc[0] ? pct(sc[1], sc[0]) : null, rw = st.games ? pct(st.wins, st.games) : null, onWr = st.on_champ ? pct(st.on_champ_wins, st.on_champ) : null;
  const badges = [
    first ? `<em class="bad" title="${esc(p.tags.find((t) => t.first).why)}">FIRST TIME</em>` : "",
    ...p.tags.filter((t) => !t.first && !/KDA|farm|farmer|in a row/i.test(t.t)).map((t) => `<em class="${t.kind}" title="${esc(t.why)}">${esc(t.t)}</em>`),
    offRole(st.main_role, p.position) ? `<em class="mid" title="Most of their last games were ${esc(st.main_role)}">Off-role</em>` : "",
    st.streak >= 3 ? `<em class="good">🔥 ${st.streak}W streak</em>` : st.streak <= -3 ? `<em class="bad">${-st.streak}L streak</em>` : "",
  ].join("");
  return `<div class="lr ${p.me ? "me" : ""}" style="animation-delay:${i * 35}ms">
    <div class="lr-champ">${icon(p.champ, "lr-cic")}<span class="lr-sp">${(p.spells || []).map(spellImg).join("")}</span></div>
    <div class="lr-who"><b>${esc(p.name || "?")}<small>#${esc(p.tag || "")}</small></b>
      <span>${posIcon(p.position)}${esc(champs[p.champ]?.name || "")}${p.level ? ` · Lv ${p.level}` : ""}</span><div class="lr-badges">${badges}</div></div>
    <div class="lr-rank">${rk(solo || flex, solo ? "Solo" : "Flex")}</div>
    <div class="lr-c"><small>On champ (season)</small><b>${sc && sc[0] ? `${sc[0]} · <i class="${wrClass(cw)}">${cw}%</i>` : first ? '<i class="wr-low">first game</i>' : "–"}</b>
      <small>${st.on_champ ? `${st.on_champ}/${st.games} recent · <i class="${wrClass(onWr)}">${onWr}%</i>${st.champ_kda ? ` · ${ratio(st.champ_kda)} KDA` : ""}` : "none recently"}</small></div>
    <div class="lr-c"><small>Last ${st.games || 0}</small><b>${rw != null ? `<i class="${wrClass(rw)}">${rw}%</i> <small>${st.wins}W ${st.games - st.wins}L</small>` : "–"}</b>
      <span class="lr-form">${(st.form || []).map((f) => `<i class="${f}"></i>`).join("")}</span></div>
    <div class="lr-c"><small>KDA</small><b>${st.kda ? `${st.kda[0]}/<i class="wr-low">${st.kda[1]}</i>/${st.kda[2]}` : "–"}</b><small>${st.kda ? `${ratio(st.kda)} ratio` : ""}</small></div>
    <div class="lr-last">${st.last_played ? ago(st.last_played) : ""}${flex && solo ? `<br><small>Flex ${tierText(flex)}</small>` : ""}</div>
  </div>`;
}

function renderLoading(lobby) {
  $("pp-title").textContent = "Loading screen";
  $("pp-sub").textContent = lobby.queue || "";
  const avg = (team) => {
    const rs = team.map((p) => p.ranked.solo).filter((r) => r && r.wins != null);
    return rs.length ? `${rs.length} ranked · avg ${Math.round(rs.reduce((s, r) => s + pct(r.wins, r.wins + r.losses), 0) / rs.length)}% WR` : "";
  };
  const head = `<div class="lr lr-head"><span></span><span>Player</span><span>Rank</span><span>This champion</span><span>Recent form</span><span>KDA</span><span>Last game</span></div>`;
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
