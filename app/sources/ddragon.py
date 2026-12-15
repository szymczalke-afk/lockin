"""Champion names and icons from Riot Data Dragon (latest version), cached locally."""
import json
import re

import httpx

from app.config import CACHE_DIR

BASE = "https://ddragon.leagueoflegends.com"
CACHE = CACHE_DIR / "ddragon.json"


def norm(name: str) -> str:
    """Name key that matches across sources: "Kai'Sa" / "KaiSa" / "kaisa" -> "kaisa"."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def fetch() -> dict:
    with httpx.Client(timeout=30) as http:
        version = http.get(f"{BASE}/api/versions.json").json()[0]
        data = http.get(f"{BASE}/cdn/{version}/data/en_US/champion.json").json()["data"]
        spells = http.get(f"{BASE}/cdn/{version}/data/en_US/summoner.json").json()["data"]
        styles = http.get(f"{BASE}/cdn/{version}/data/en_US/runesReforged.json").json()
        items = http.get(f"{BASE}/cdn/{version}/data/en_US/item.json").json()["data"]
        cd = "https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/default"
        perks = http.get(f"{cd}/v1/perks.json").json()
        shards = {str(x["id"]): {"name": x["name"], "icon": cd + x["iconPath"].lower().replace("/lol-game-data/assets", "")}
                  for x in perks if "StatMods" in x.get("iconPath", "")}
    champs = {
        c["id"]: {
            "id": c["id"],
            "key": c["key"],  # numeric id used by the League client
            "name": c["name"],
            "icon": f"{BASE}/cdn/{version}/img/champion/{c['image']['full']}",
            "info": c["info"],  # Riot's 0-10 attack/magic ratings, used as AP/AD fallback
        }
        for c in data.values()
    }
    result = {"version": version, "champions": champs,
              # summoner spell key ("4") -> icon file ("SummonerFlash.png")
              "spells": {sp["key"]: sp["image"]["full"] for sp in spells.values()},
              # rune / rune tree id -> icon path under {BASE}/cdn/img/
              "runes": {str(st["id"]): st["icon"] for st in styles}
                       | {str(r["id"]): r["icon"] for st in styles for slot in st["slots"] for r in slot["runes"]},
              "shards": shards,
              # rune trees in client order: [{id, name, icon, slots: [[rune ids]]}]
              "styles": [{"id": st["id"], "name": st["name"], "icon": st["icon"],
                          "slots": [[r["id"] for r in slot["runes"]] for slot in st["slots"]]} for st in styles],
              # items: name, total gold, finished (builds into nothing), boots
              "items": {k: {"name": v["name"], "gold": v["gold"]["total"], "final": not v.get("into"),
                            "boots": "Boots" in v.get("tags", []), "consumable": "Consumable" in v.get("tags", [])}
                        for k, v in items.items() if v.get("maps", {}).get("11")},
              "rune_names": {str(st["id"]): st["name"] for st in styles}
                            | {str(r["id"]): r["name"] for st in styles for slot in st["slots"] for r in slot["runes"]}}
    CACHE.write_text(json.dumps(result), encoding="utf-8")
    return result


_mem: dict | None = None


def key_to_id() -> dict:
    """Client numeric id ("64") -> Data Dragon id ("LeeSin")."""
    return {c["key"]: cid for cid, c in load()["champions"].items()}


def load(refresh: bool = False) -> dict:
    global _mem
    if _mem and not refresh:
        return _mem
    if CACHE.exists() and not refresh:
        data = json.loads(CACHE.read_text(encoding="utf-8"))
        if "items" in data and "styles" in data and all("key" in c for c in data["champions"].values()):
            _mem = data
            return data
    try:
        _mem = fetch()
    except httpx.HTTPError:
        if not CACHE.exists():
            raise
        _mem = json.loads(CACHE.read_text(encoding="utf-8"))
    return _mem


_detail: dict = {}


def champion_detail(champ_id: str) -> dict:
    """Skins and abilities of one champion. Cached on disk per game version."""
    if champ_id in _detail:
        return _detail[champ_id]
    d = load()
    if champ_id not in d["champions"]:
        return {"skins": [], "abilities": []}
    f = CACHE_DIR / f"champ_{d['version']}.json"
    disk = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    if champ_id not in disk:
        c = httpx.get(f"{BASE}/cdn/{d['version']}/data/en_US/champion/{champ_id}.json", timeout=20).json()["data"][champ_id]
        abilities = [{"key": "P", "name": c["passive"]["name"], "icon": f"{BASE}/cdn/{d['version']}/img/passive/{c['passive']['image']['full']}"}]
        abilities += [{"key": k, "name": sp["name"], "icon": f"{BASE}/cdn/{d['version']}/img/spell/{sp['image']['full']}"}
                      for k, sp in zip("QWER", c["spells"])]
        disk[champ_id] = {"skins": [{"num": x["num"], "name": x["name"]} for x in c["skins"]], "abilities": abilities}
        f.write_text(json.dumps(disk), encoding="utf-8")
    _detail[champ_id] = disk[champ_id]
    return disk[champ_id]


def skins(champ_id: str) -> list[dict]:
    return champion_detail(champ_id)["skins"]
