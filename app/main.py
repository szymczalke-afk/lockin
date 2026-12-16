"""Lockin API. Run with:  python -m uvicorn app.main:app"""
import json
import threading
import time

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import auth, config, rating, stats_store, tier_store
from app.client.account import Account
from app.client.champselect import to_draft
from app.client.lcu import Lcu
from app.client.matches import MatchHistory
from app.client.account import Players
from app.client import importer, social, players_index, loading, played_with
from app.sources import probuilds
from app.sources import opgg as opgg_mod
from app.sources import patchnotes
from app.sources import ddragon
from app.sources.opgg import OpggSource

app = FastAPI(title="Lockin")
app.add_middleware(auth.AuthMiddleware)


@app.middleware("http")
async def _revalidate(request, call_next):
    """The window must never run an old app.js against a new page after an update: always revalidate
    (cheap: the static files answer 304 when unchanged)."""
    res = await call_next(request)
    if not request.url.path.startswith("/api/"):
        res.headers["Cache-Control"] = "no-cache"
    return res
lcu = Lcu()
account = Account(lcu, season_source=OpggSource())
history = MatchHistory(lcu)
players = Players(lcu, OpggSource())
SETTINGS = config.DATA_DIR / "settings.json"
DEFAULT_SETTINGS = {"role": "jungle", "favourites": {r: [] for r in config.ROLES}, "flash": "D", "players": {}, "auto_import": False}


def settings_file():
    """Logged in: your own settings. Not logged in: the shared guest settings."""
    u = auth.current_user.get()
    return config.DATA_DIR / "users" / u / "settings.json" if u else SETTINGS


def load_settings() -> dict:
    f = settings_file()
    if f.exists():
        return DEFAULT_SETTINGS | json.loads(f.read_text(encoding="utf-8"))
    return DEFAULT_SETTINGS


class Settings(BaseModel):
    role: str
    favourites: dict[str, list[str]]
    banner: dict | None = None  # {"champion": "Rengar", "skin": 0}
    flash: str = "D"            # which key Flash goes on when importing spells
    players: dict[str, list[dict]] = {}  # champion id -> saved players [{name, tag, region}] whose builds you follow
    auto_import: bool = False   # set runes + spells by itself when you lock in


class DraftIn(BaseModel):
    my_role: str | None = None  # set by live mode (your assigned position)
    allies: dict[str, str] = {}
    enemies: dict[str, str] = {}
    bans: list[str] = []
    every: bool = False  # pop-up: every viable champion for the role, not just the top few


@app.get("/api/champions")
def champions():
    return ddragon.load()


@app.get("/api/settings")
def get_settings():
    return load_settings()


@app.post("/api/settings")
def save_settings(s: Settings):
    champs = ddragon.load()["champions"]
    if s.role not in config.ROLES:
        raise HTTPException(400, "unknown role")
    favs = {r: [c for c in s.favourites.get(r, []) if c in champs][:5] for r in config.ROLES}
    players = {c: [{"name": str(x.get("name", ""))[:32], "tag": str(x.get("tag", ""))[:8], "region": str(x.get("region", "EUW"))[:5]}
                   for x in lst if x.get("name") and x.get("tag")][:5]
               for c, lst in s.players.items() if c in champs}
    data = {"role": s.role, "favourites": favs, "flash": "F" if s.flash == "F" else "D", "players": {c: v for c, v in players.items() if v},
            "auto_import": bool(s.auto_import)}
    if s.banner and s.banner.get("champion") in champs:
        data["banner"] = {"champion": s.banner["champion"], "skin": int(s.banner.get("skin") or 0)}
    f = settings_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


class AuthIn(BaseModel):
    username: str
    password: str


def _login_response(resp: Response, username: str) -> dict:
    resp.set_cookie(auth.COOKIE, auth.new_session(username), httponly=True, samesite="strict",
                    max_age=auth.SESSION_DAYS * 86400, path="/")
    return {"user": username}


@app.post("/api/auth/register")
def register(a: AuthIn, resp: Response):
    try:
        auth.register(a.username.strip(), a.password)
    except ValueError as e:
        raise HTTPException(400, str(e))
    # start from the settings you had as a guest
    f = config.DATA_DIR / "users" / a.username.strip() / "settings.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    if SETTINGS.exists():
        f.write_text(SETTINGS.read_text(encoding="utf-8"), encoding="utf-8")
    if account.puuid:  # the account in the client now is yours from the start
        social.link(a.username.strip(), account.puuid)
    return _login_response(resp, a.username.strip())


@app.post("/api/auth/login")
def login(a: AuthIn, resp: Response):
    try:
        name = auth.check(a.username.strip(), a.password)
    except ValueError as e:
        raise HTTPException(401, str(e))
    return _login_response(resp, name)


@app.post("/api/auth/logout")
def logout(req: Request, resp: Response):
    auth.end_session(req.cookies.get(auth.COOKIE))
    resp.delete_cookie(auth.COOKIE, path="/")
    return {"user": None}


@app.get("/api/auth/me")
def me():
    return {"user": auth.current_user.get()}


@app.post("/api/suggest")
def suggest(d: DraftIn):
    s = load_settings()
    role = d.my_role if d.my_role in config.ROLES else s["role"]
    acc = account.data if account.data and lcu.http else None  # cached; /api/live keeps it fresh
    personal = None
    if acc:
        season = acc.get("season") or {}
        personal = {"by_role": acc["champions"]["by_role"], "season": season.get("champions") or {}}
    draft = rating.Draft(my_role=role, allies=d.allies, enemies=d.enemies, bans=d.bans, personal=personal)
    stats = stats_store.load()
    cfg = config.weights()
    if d.every:
        cfg = cfg | {"suggestions": cfg["suggestions"] | {"meta_count": 999}}
    result = rating.suggest(draft, stats, cfg, config.champion_tags(),
                            ddragon.load()["champions"], s["favourites"].get(role, []))
    has_details = bool(stats.get("details", {}).get(role))
    return result | {"role": role, "has_details": has_details}


@app.get("/api/live")
def live():
    """Client state, polled by the page. Champ select becomes a draft automatically."""
    phase = lcu.get("/lol-gameflow/v1/gameflow-phase")
    if phase is None:
        return {"connected": False}
    keys = ddragon.key_to_id()
    acc = account.get(keys, force=phase == "EndOfGame" and time.time() - account.loaded_at > 60,
                      champions=ddragon.load()["champions"])
    out = {"connected": True, "phase": phase, "account": acc, "draft": None}
    if phase == "ChampSelect":
        session = lcu.get("/lol-champ-select/v1/session")
        if session:
            st = load_settings()
            out["draft"] = to_draft(session, keys, stats_store.load().get("meta", {}), st["role"])
            locked = importer.my_locked_pick(session)
            if st.get("auto_import") and locked and out["draft"]["my_pick"]:
                key = (session.get("gameId"), locked)
                if _auto["key"] != key:  # once per lock-in, in the background
                    _auto["key"] = key
                    threading.Thread(target=_auto_import, args=(out["draft"]["my_pick"], out["draft"]["my_role"], st.get("flash", "D")), daemon=True).start()
            out["auto_import"] = _auto["result"] if _auto["key"] and _auto["key"][1] == locked else None
    return out


_auto = {"key": None, "result": None}


def _auto_import(champ_id: str, role: str, flash: str):
    _auto["result"] = {"pending": True}
    try:
        _auto["result"] = _set_runes_spells(champ_id, role, flash)
    except Exception as e:
        _auto["result"] = {"error": str(e)}


def _set_runes_spells(champ_id: str, role: str, flash: str = "D") -> dict:
    """The most played rune page (Rune pages list, first one) and OP.GG's spells for this champion and role."""
    champ = ddragon.load()["champions"][champ_id]
    out = {"runes": None, "spells": None}
    page = (rune_pages(champ_id, role)["pages"] or [None])[0]
    if page:
        out["runes"] = importer.import_runes(lcu, champ["name"], page["primary"], page["secondary"], page["perks"])
    ids = (probuilds.analysis(champ["name"], role).get("spells") or {}).get("ids") or []
    if len(ids) == 2:
        out["spells"] = importer.import_spells(lcu, *importer.flash_side(ids, flash))
    return out


_lobby = {"key": None, "data": None}


@app.get("/api/loading")
def loading_screen():
    """Everyone in your current game (only while a game is loading or running)."""
    phase = lcu.get("/lol-gameflow/v1/gameflow-phase")
    if phase not in ("GameStart", "InProgress", "Reconnect"):
        return {"phase": phase, "lobby": None}
    gid = ((lcu.get("/lol-gameflow/v1/session") or {}).get("gameData") or {}).get("gameId")
    if _lobby["key"] != gid or not _lobby["data"]:
        keys = ddragon.key_to_id()
        try:  # your recent games, so "played with you" is up to date
            played_with.record(history.get(keys, account.puuid, config.weights()["match_score"]) or [], account.puuid)
        except Exception:
            pass
        data = loading.lobby(lcu, players, ddragon.load()["champions"], account.puuid, keys)
        if data:
            for p in data["allies"] + data["enemies"]:
                p["met"] = None if p["me"] else played_with.last_game(p["puuid"])
        _lobby["key"], _lobby["data"] = gid, data
    return {"phase": phase, "lobby": _lobby["data"]}


@app.get("/api/matches")
def matches():
    """Your last 20 games with all players, scores and MVP/ACE."""
    keys = ddragon.key_to_id()
    account.get(keys, champions=ddragon.load()["champions"])  # makes sure we know your puuid
    games = history.get(keys, account.puuid, config.weights()["match_score"])
    if games is None:
        raise HTTPException(503, "League client not running")
    _remember_game_players(games)
    played_with.record(games, account.puuid)
    return games


def _my_region() -> str | None:
    from app.client.account import OPGG_REGIONS
    loc = lcu.get("/riotclient/region-locale") or {}
    return OPGG_REGIONS.get(loc.get("region", ""), loc.get("region")) or None


def _remember_game_players(games):
    region = _my_region()
    if region:
        players_index.add([{"name": p["name"], "tag": p["tag"], "region": region, "puuid": p["puuid"], "source": "From your games"}
                           for g in games for p in g["players"]])


@app.post("/api/account/reload")
def reload_account():
    return account.get(ddragon.key_to_id(), force=True, champions=ddragon.load()["champions"])


@app.get("/api/tierlist")
def tierlist(tier: str = "default"):
    """default = OP.GG's lane meta list (what suggestions use); otherwise a rank bracket."""
    st = stats_store.load()
    if tier == "default" or tier not in tier_store.TIERS:
        return {"tier": "default", "patch": st.get("patch"), "fetched_at": st.get("fetched_at"), "meta": st.get("meta", {})}
    d = tier_store.load(tier)
    if d:
        return {"tier": tier, "patch": st.get("patch"), "fetched_at": d["fetched_at"], "meta": d["meta"]}
    tier_store.start(tier, ddragon.load()["champions"])
    return {"tier": tier, "loading": True, "progress": tier_store.progress.get(tier)}


@app.get("/api/player/{puuid}")
def player(puuid: str, fresh: bool = False):
    """Another player's profile (rank, OP.GG season) as the client sees it. fresh=1: the Update button."""
    if fresh:
        players.cache.pop(puuid, None)
    p = players.get(puuid, ddragon.load()["champions"])
    if p is None:
        raise HTTPException(404, "Player not found (is the League client open?)")
    return p


@app.get("/api/player/{puuid}/matches")
def player_matches(puuid: str):
    games = history.get(ddragon.key_to_id(), account.puuid, config.weights()["match_score"], of_puuid=puuid)
    if games is None:
        raise HTTPException(503, "League client not running")
    _remember_game_players(games)
    return games


@app.get("/api/accounts")
def my_accounts():
    """Your League accounts: per Lockin user when logged in, else every account seen on this PC."""
    if (u := auth.current_user.get()) and account.puuid:
        social.link(u, account.puuid)
    return {"accounts": social.accounts(), "current": account.puuid}


KNOWN = config.CONFIG_DIR / "known_players.json"


def _known() -> dict:
    return json.loads(KNOWN.read_text(encoding="utf-8")) if KNOWN.exists() else {"players": []}


class KnownIn(BaseModel):
    players: list[dict]


@app.get("/api/known-players")
def known_players():
    return _known()


@app.post("/api/known-players")
def save_known_players(k: KnownIn):
    clean = []
    for p in k.players:
        accs = [{"name": str(a.get("name", ""))[:32], "tag": str(a.get("tag", ""))[:8], "region": str(a.get("region", "EUW")).upper()[:5]}
                for a in p.get("accounts") or [] if a.get("name") and a.get("tag")]
        if p.get("label") and accs:
            clean.append({"label": str(p["label"])[:40], "kind": str(p.get("kind") or "Streamer")[:20], "accounts": accs[:15]})
    data = {**_known(), "players": clean}
    KNOWN.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


@app.get("/api/search")
def search(q: str = "", region: str = "ALL"):
    """Search-as-you-type: known streamers (config/known_players.json), OP.GG pros,
    your accounts, friends, your games and every player Lockin has seen."""
    region = region.upper()
    mine = _my_region()
    recent = [{"puuid": p["puuid"], "name": p["name"], "tag": p["tag"], "icon": None, "region": mine}
              for g in list(history.cache.values()) for p in g["players"]]
    name_q = q.split("#")[0].strip().lower()
    top = []
    for k in _known()["players"]:
        accs = k.get("accounts") or []
        hit = name_q and (name_q in str(k.get("label", "")).lower() or any(name_q in str(x.get("name", "")).lower() for x in accs))
        for x in accs if hit else []:
            top.append({"name": x["name"], "tag": x["tag"], "region": str(x.get("region", "EUW")).upper(),
                        "pro": k.get("label"), "source": k.get("kind") or "Streamer"})
    if "#" not in q:
        regs = [region] if region != "ALL" else ["KR", "EUW", "NA", "EUNE"]
        top += opgg_mod.find_pros(OpggSource(), q, regs)
    rest = social.search(lcu, q, recent, limit=12)
    out, seen = [], set()
    for r in top + rest:
        reg = (r.get("region") or mine or "").upper()
        if region != "ALL" and reg and reg != region:
            continue
        k = f"{r['name']}#{r['tag']}@{reg}".lower()
        if k not in seen:
            seen.add(k)
            out.append({**r, "region": reg or None})
    return out[:10]


_opgg_players: dict = {}


def _ids(names):
    by = {ddragon.norm(c["name"]): cid for cid, c in ddragon.load()["champions"].items()}
    return lambda n: by.get(ddragon.norm(n or ""))


@app.get("/api/lookup")
def lookup(name: str, tag: str, region: str = "ALL"):
    """Find a Riot ID on one region or every region via OP.GG."""
    found = opgg_mod.lookup(OpggSource(), name, tag, None if region.upper() == "ALL" else [region.upper()])
    players_index.add([{"name": r["name"], "tag": r["tag"], "region": r["region"], "icon": r["icon_url"], "source": "Looked up"} for r in found])
    return found


@app.get("/api/opgg-player")
def opgg_player(name: str, tag: str, region: str, fresh: bool = False):
    """Any player's public profile from OP.GG (any region). fresh=1: the Update button."""
    key = (name.lower(), tag.lower(), region)
    hit = _opgg_players.get(key)
    if hit and time.time() - hit[0] < 300 and not fresh:
        return hit[1]
    try:
        p = OpggSource().fetch_player(name, tag, region)
    except Exception as e:
        raise HTTPException(404, f"Couldn't load {name}#{tag} ({region}) from OP.GG: {e}")
    to_id = _ids(None)
    season = p["season"] or {}
    season["champions"] = {to_id(n): v for n, v in (season.get("champions") or {}).items() if to_id(n)}
    for g in p["games"]:
        g["champion_id"] = to_id(g["champion"])
    from app.client import lp_history
    p["lp_graph"] = lp_history.graph({"solo": [], "flex": []}, season.get("rank_history") or [], p["ranked"])
    _opgg_players[key] = (time.time(), p)
    players_index.add([{"name": p["summoner"]["name"], "tag": p["summoner"]["tag"], "region": region,
                        "icon": p["summoner"].get("icon_url"), "source": "Viewed"}])
    return p


@app.get("/api/player-runes")
def player_runes(name: str, tag: str, region: str, champ_id: str, role: str | None = None):
    champ = ddragon.load()["champions"].get(champ_id)
    if not champ:
        raise HTTPException(400, "Unknown champion")
    try:
        return probuilds.from_player(name, tag, region, champ["name"], role if role in config.ROLES else None)
    except Exception as e:
        raise HTTPException(502, f"Couldn't load {name}#{tag} from OP.GG: {e}")


@app.get("/api/build/{champ_id}")
def build(champ_id: str, role: str, source: str = "best", name: str = "", tag: str = "", region: str = "", mode: str = "ranked"):
    """Full build for the Builds tab. source: best (OP.GG Emerald+), pros (top one-tricks), player (a Riot ID)."""
    dd = ddragon.load()
    champ = dd["champions"].get(champ_id)
    if not champ or role not in config.ROLES or mode not in ("ranked", "flex", "aram"):
        raise HTTPException(400, "Unknown champion, role or mode")
    if mode != "ranked" and source != "best":
        raise HTTPException(400, "Only OP.GG's most popular build is available outside ranked")
    try:
        # no lanes outside ranked; OP.GG still needs a position value
        base = probuilds.analysis(champ["name"], "mid" if mode == "aram" else role, mode=mode)
        out = {"champion": champ_id, "role": role, "source": source, "best": base,
               "abilities": ddragon.champion_detail(champ_id)["abilities"]}
        if source == "pros":
            out["from"] = probuilds.build(champ["name"], role)
            players_index.add([{"name": x["name"], "tag": x["tag"], "region": x["region"], "source": "Top player"} for x in out["from"]["pros"]])
        elif source == "player":
            out["from"] = probuilds.from_player(name, tag, region, champ["name"], role)
        if "from" in out:
            out["from"]["items"] = probuilds.items_from_games(out["from"]["games"], dd["items"])
        return out
    except LookupError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(502, f"Couldn't load the build from OP.GG: {e}")


@app.get("/api/update")
def update_check(force: bool = False):
    from app import updater
    return updater.check(force)


@app.post("/api/update/install")
def update_install():
    from app import updater
    return updater.install()


@app.get("/api/build-vs")
def build_vs(champ: str, enemies: str = ""):
    """What to build against this enemy team (rules of thumb, see app/build_advice.py)."""
    from app import build_advice
    dd = ddragon.load()
    return build_advice.advise(champ, [e for e in enemies.split(",") if e][:5], dd["champions"], config.champion_tags(), dd["items"])


@app.get("/api/runes/{champ_id}")
def runes(champ_id: str, role: str):
    champ = ddragon.load()["champions"].get(champ_id)
    if not champ or role not in config.ROLES:
        raise HTTPException(400, "Unknown champion or role")
    try:
        return probuilds.build(champ["name"], role)
    except Exception as e:
        raise HTTPException(502, f"Couldn't load builds from OP.GG: {e}")


_rune_pages: dict = {}


@app.get("/api/rune-pages/{champ_id}")
def rune_pages(champ_id: str, role: str):
    """Up to 3 different rune pages for the pop-up. OP.GG gives one most-played page per rank bracket,
    so these are the different ones across brackets, then the top one-tricks' setups (their keystone and
    trees, minor runes from a bracket page with the same trees)."""
    from concurrent.futures import ThreadPoolExecutor
    champ = ddragon.load()["champions"].get(champ_id)
    if not champ or role not in config.ROLES:
        raise HTTPException(400, "Unknown champion or role")
    key = (champ_id, role)
    if key in _rune_pages and time.time() - _rune_pages[key][0] < 3600:
        return _rune_pages[key][1]
    src, name = OpggSource(), probuilds.api_name(champ["name"])
    tiers = {"emerald_plus": "Emerald+", "diamond_plus": "Diamond+", "master_plus": "Master+", "all": "All ranks"}
    with ThreadPoolExecutor(5) as ex:
        got = list(ex.map(lambda t: probuilds._page(src, name, role, t), tiers))
        pros = ex.submit(probuilds.build, champ["name"], role)
        try:
            pros = pros.result(timeout=40)
        except Exception:
            pros = None
    pages, seen = [], set()

    def add(pg, label):
        if pg and len(pg["perks"]) == 9 and tuple(pg["perks"]) not in seen:
            seen.add(tuple(pg["perks"]))
            pages.append({"primary": pg["primary"], "secondary": pg["secondary"], "perks": pg["perks"],
                          "play": pg.get("play"), "win": pg.get("win"), "label": label})
    for (t, label), pg in zip(tiers.items(), got):
        add(pg, f"{label} most played")
    for k in (pros or {}).get("keystones") or []:
        base = next((pg for pg in got if pg and pg["primary"] == k["primary"] and pg["secondary"] == k["secondary"]), None)
        if base:
            add(dict(base, perks=[k["keystone"]] + base["perks"][1:], play=None, win=None),
                f"Top one-tricks · {k['games']} of their games")
    # fill up to 3 with the League client's own recommended pages (Riot's, full pages)
    pos = {"mid": "middle", "adc": "bottom", "support": "utility"}.get(role, role)
    riot = lcu.get(f"/lol-perks/v1/recommended-pages/champion/{champ['key']}/position/{pos}/map/11") if len(pages) < 3 else None
    for r in riot or []:
        perks = [x["id"] for x in r.get("perks") or []]
        if len(perks) == 9:
            desc = (r.get("keystone") or {}).get("recommendationDescriptor") or ""
            add({"primary": r.get("primaryPerkStyleId"), "secondary": r["perks"][4].get("styleId"), "perks": perks},
                f"Riot recommended{' · ' + desc if desc else ''}")
    out = {"pages": pages[:3]}
    if len(pages) >= 3:  # only cache a full list (the client's pages need it open)
        _rune_pages[key] = (time.time(), out)
    return out


class SelectIn(BaseModel):
    champ: str
    role: str


@app.post("/api/select-champ")
def select_champ(x: SelectIn):
    """Pop-up click: hover that champion in your pick slot, then set its most played rune page and spells.
    You lock in yourself."""
    dd = ddragon.load()
    champ = dd["champions"].get(x.champ)
    if not champ or x.role not in config.ROLES:
        raise HTTPException(400, "Unknown champion or role")
    sel = importer.select_champion(lcu, int(champ["key"]))
    if not sel["ok"]:
        return sel
    try:
        return {"ok": True} | _set_runes_spells(x.champ, x.role, load_settings().get("flash", "D"))
    except Exception as e:  # the champion is selected even if OP.GG is down
        return {"ok": True, "note": f"Runes not set: {e}"}


class RunesIn(BaseModel):
    name: str
    primary: int
    secondary: int
    perks: list[int]


class SpellsIn(BaseModel):
    spell1: int
    spell2: int


@app.post("/api/import/runes")
def import_runes(r: RunesIn):
    if len(r.perks) != 9:
        raise HTTPException(400, "A rune page needs 9 runes")
    return importer.import_runes(lcu, r.name, r.primary, r.secondary, r.perks)


@app.post("/api/import/spells")
def import_spells(s: SpellsIn):
    return importer.import_spells(lcu, s.spell1, s.spell2)


@app.get("/api/skins/{champ_id}")
def skins(champ_id: str):
    return ddragon.skins(champ_id)


@app.get("/api/patches/{champ_id}")
def patches(champ_id: str):
    champ = ddragon.load()["champions"].get(champ_id)
    if not champ:
        raise HTTPException(404, "Unknown champion")
    try:
        data = patchnotes.history(champ_id, champ["name"])
        return dict(data, abilities=ddragon.champion_detail(champ_id)["abilities"])
    except Exception as e:  # wiki down or page missing
        raise HTTPException(502, f"Couldn't load patch history from the League of Legends Wiki: {e}")


def stats_stale(max_age_h: float = 24) -> bool:
    from datetime import datetime, timezone
    st = stats_store.load()
    if set(st.get("details", {})) < set(config.ROLES):  # some role has no matchup data yet
        return True
    at = st.get("fetched_at")
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(at)).total_seconds() > max_age_h * 3600
    except (TypeError, ValueError):
        return True


@app.on_event("startup")
def _seed_players():
    def run():  # in a thread: the first start downloads Data Dragon, which mustn't hold up the window
        try:
            names = [c["name"] for c in ddragon.load()["champions"].values()]
            players_index.seed_in_background(OpggSource(), [opgg_mod.api_name(n) for n in names])
        except Exception:
            pass
        if stats_stale():  # fresh install or old data: pick suggestions need the stats
            st = load_settings()
            stats_store.start_refresh(st["role"], st["favourites"])
    import threading
    threading.Thread(target=run, daemon=True).start()


@app.get("/api/counter")
def counter(role: str, enemy: str, mine: str = ""):
    """Your lane matchup vs the enemy laner + champions that do well into them (OP.GG, this patch)."""
    det = stats_store.load().get("details", {}).get(role, {})
    if not det:
        return {"available": False}
    vs = lambda cid: (det.get(cid) or {}).get("matchups", {}).get(enemy)  # noqa: E731
    pair = vs(mine) if mine else None
    best = sorted(((cid, p) for cid in det if cid not in (mine, enemy) and (p := vs(cid)) and p[0] >= 40),
                  key=lambda x: x[1][1] / x[1][0], reverse=True)[:4]
    return {"available": True, "mine": pair if pair and pair[0] >= 20 else None,
            "best": [{"id": cid, "play": p[0], "win": p[1]} for cid, p in best if p[1] / p[0] >= 0.5]}


@app.get("/api/status")
def status():
    st = stats_store.load()
    return {"region": _my_region(), "players_indexed": players_index.size(),
            "source": st.get("source"), "patch": st.get("patch"), "fetched_at": st.get("fetched_at"),
            "roles_with_details": sorted(st.get("details", {})), "progress": stats_store.progress}


@app.post("/api/refresh")
def refresh(role: str | None = None):
    """Download stats. `role` = the role to fetch matchups for (live mode may differ from settings)."""
    s = load_settings()
    role = role if role in config.ROLES else s["role"]
    started = stats_store.start_refresh(role, s["favourites"])
    return {"started": started}


app.mount("/", StaticFiles(directory=config.STATIC_DIR, html=True), name="static")
