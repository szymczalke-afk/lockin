// Pick list + Counter Radar, shared by the Draft screen (app.js) and the champ-select pop-up (popup.js).
// Pure rendering: callers pass the /api/suggest result and a small context. Lockin shows options, never picks.
window.Picks = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const tone = (s) => (s == null ? "none" : s >= 60 ? "good" : s >= 45 ? "ok" : "bad");
  const wr = (t) => `${((100 * t.win) / t.play).toFixed(1)}%`;
  const games = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${n}`);
  const PART = { meta: "Meta", matchup: "Lane", synergy: "Duo", team_fit: "Comp", personal: "You" };

  // favourites first (best first), then everything else (best first)
  function order(res, favIds) {
    const byScore = (a, b) => (b.score ?? -1) - (a.score ?? -1);
    const fav = new Set(favIds), seen = new Set();
    const list = [...res.favourites.filter((c) => fav.has(c.id)).sort(byScore),
      ...[...res.favourites.filter((c) => !fav.has(c.id)), ...res.pool, ...res.meta].sort(byScore)]
      .filter((c) => !seen.has(c.id) && seen.add(c.id));
    const best = list.filter((c) => c.score != null).sort(byScore)[0] || null;
    return { list, best };
  }

  function pill(r) {
    if (!r) return "";
    if (r.state === "set") return `<span class="lk-pill lk-set" title="Your lane opponent is already picked: nothing left to counter-pick">Lane set</span>`;
    if (r.state === "nodata") return `<span class="lk-pill lk-nodata" title="Only ${r.tested} of ${r.pool} likely enemy picks have enough matchup games">No data</span>`;
    return r.label === "safe"
      ? `<span class="lk-pill lk-safe" title="Even the worst likely counter-pick leaves it at ${r.worst}">Safe</span>`
      : `<span class="lk-pill lk-risky" title="A likely counter-pick drops it to ${r.worst}">Risky</span>`;
  }

  // 0-100 track: the span from the worst case to the rating now
  function bar(r) {
    if (!r || r.state !== "ok") return `<span class="lk-bar lk-empty"></span>`;
    const lo = Math.max(0, r.worst), hi = Math.min(100, r.now);
    return `<span class="lk-bar lk-${r.label}" title="Now ${r.now} · worst ${r.worst}"><i class="lk-floor"></i>
      <i class="lk-span" style="left:${lo}%;width:${Math.max(1.5, hi - lo)}%"></i><i class="lk-now" style="left:${hi}%"></i></span>`;
  }

  function tag(c, ctx) {
    if (ctx.fav?.has(c.id)) return `<em class="lk-tag lk-fav">★ Favourite</em>`;
    if (ctx.mine?.has(c.id)) return `<em class="lk-tag">You play it</em>`;
    return "";
  }

  function delta(c, ctx) {
    const d = ctx.deltas?.get(c.id);
    return d ? `<b class="lk-delta ${d > 0 ? "lk-up" : "lk-down"}">${d > 0 ? "▲" : "▼"}${Math.abs(d)}</b>` : "";
  }

  function row(c, i, ctx) {
    return `<div class="lk-row${ctx.focus === c.id ? " lk-focus" : ""}" data-tone="${tone(c.score)}" data-champ="${c.id}" tabindex="0"
        title="${esc([...c.reasons, ctx.clickHint || ""].filter(Boolean).join("\n"))}">
      <i class="lk-rank">${i + 1}</i>${ctx.icon(c.id, "lk-ic")}
      <span class="lk-who"><span class="lk-name"><b>${esc(c.name)}</b>${tag(c, ctx)}</span><small>${esc(c.reasons[0] || "No data for this draft yet")}</small></span>
      <span class="lk-rad">${c.radar?.state === "set" ? "" : pill(c.radar) + bar(c.radar)}</span>
      <span class="lk-score" data-tone="${tone(c.score)}">${c.score ?? "–"}${delta(c, ctx)}</span>
    </div>`;
  }

  function threats(r, ctx) {
    if (!r || r.state !== "ok" || !r.threats.length) return "";
    return `<div class="lk-threats"><span>${ctx.canBan ? "Ban to protect it" : "Biggest counters"}</span>${r.threats.map((t) =>
      `<button class="lk-threat" data-threat="${t.id}" ${ctx.canBan ? "" : "tabindex=-1"} title="${esc(t.name)} into it: ${wr(t)} in ${t.play.toLocaleString()} games → rating ${t.score}${ctx.canBan ? "\nClick: ban it" : ""}">
        ${ctx.icon(t.id, "lk-tic")}<b>${esc(t.name)}</b><small>${wr(t)}</small></button>`).join("")}</div>`;
  }

  function radarLine(r, names) {
    if (!r) return "";
    if (r.state === "set") return `<p class="lk-rline">Lane opponent known: the rating already includes the matchup.</p>`;
    if (r.state === "nodata") return `<p class="lk-rline lk-dimt">Counter Radar: not enough matchup data (${r.tested} of ${r.pool} likely picks have 50+ games).</p>`;
    const t = r.threats[0];
    return `<p class="lk-rline">Now <b>${r.now}</b> → worst <b class="${r.label === "safe" ? "" : "lk-riskt"}">${r.worst}</b>${t ? ` if they pick ${esc(t.name)} (${wr(t)} in ${games(t.play)} games)` : ""}
      <small>Tested against ${r.tested} of ${r.pool} likely enemy ${names || "laners"}.</small></p>`;
  }

  // the focused pick in full: big, readable in two seconds
  function inspector(c, ctx) {
    if (!c) return "";
    const chips = Object.entries(c.parts).map(([k, p]) =>
      `<span class="lk-chip${p.score == null ? " nodata" : ""}" title="${esc(p.note)}">${PART[k]} <b>${p.score != null ? Math.round(p.score) : "–"}</b></span>`).join("");
    return `<div class="lk-insp" data-tone="${tone(c.score)}" data-champ="${c.id}">
      <div class="lk-ihead"><span class="lk-kicker">${esc(ctx.kicker || "Best pick")}</span>${pill(c.radar)}</div>
      <div class="lk-imain">${ctx.icon(c.id, "lk-iic")}
        <div class="lk-itxt"><span class="lk-name"><b>${esc(c.name)}</b>${tag(c, ctx)}</span>
          <ul>${(c.reasons.length ? c.reasons : ["No data for this draft yet"]).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
        <span class="lk-big" data-tone="${tone(c.score)}">${c.score ?? "–"}</span></div>
      ${radarLine(c.radar, ctx.laners)}${bar(c.radar)}
      ${threats(c.radar, ctx)}
      <div class="lk-chips">${chips}</div>
    </div>`;
  }

  // FLIP: rows that moved slide from their old place, so you see what changed. Never blocks clicks.
  function flip(box, html) {
    const before = new Map([...box.querySelectorAll("[data-champ]")].map((el) => [el.dataset.champ, el.getBoundingClientRect().top]));
    box.innerHTML = html;
    if (!before.size || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    for (const el of box.querySelectorAll(".lk-row[data-champ]")) {
      const old = before.get(el.dataset.champ), now = el.getBoundingClientRect().top;
      if (old == null) { el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 180, easing: "ease-out" }); continue; }
      if (Math.abs(old - now) > 2) el.animate([{ transform: `translateY(${old - now}px)` }, { transform: "none" }], { duration: 220, easing: "cubic-bezier(.2,.7,.2,1)" });
    }
  }

  const skeleton = (n = 6) => `<div class="lk-skel lk-skel-insp"></div>${Array.from({ length: n }, () => '<div class="lk-skel"></div>').join("")}`;
  const state = (title, text, action = "") => `<div class="lk-state"><b>${esc(title)}</b><p>${esc(text)}</p>${action}</div>`;

  return { order, row, inspector, flip, pill, bar, tone, skeleton, state, esc, wr };
})();
