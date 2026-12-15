"""What to build against the enemy team: plain rules of thumb from the enemy comp
(their damage type, healing, frontline, crowd control). These are game knowledge,
not statistics, and the page says so. Items are looked up by name in Data Dragon,
so one that no longer exists is simply left out."""

# champions whose kit heals a lot (anti-heal is worth it against them)
HEALERS = {"Aatrox", "Soraka", "Vladimir", "Sylas", "Warwick", "DrMundo", "Yuumi", "Sona", "Nami", "Fiddlesticks",
           "Swain", "Olaf", "Briar", "Illaoi", "Volibear", "Maokai", "Trundle", "Senna", "Milio", "Taric", "Gwen",
           "Zac", "Irelia", "Fiora", "Kayn", "Renekton", "Seraphine", "Nidalee"}
BIG_HEALERS = {"Soraka", "Aatrox", "Vladimir", "DrMundo", "Yuumi", "Warwick", "Sylas", "Briar"}

# what each kind of champion buys for each problem
ITEMS = {
    "heal": {"ad": ["Mortal Reminder", "Chempunk Chainsword", "Executioner's Calling"],
             "ap": ["Morellonomicon", "Oblivion Orb"], "tank": ["Thornmail", "Bramble Vest"]},
    "ap": {"ad": ["Maw of Malmortius", "Wit's End", "Mercurial Scimitar"], "ap": ["Banshee's Veil"],
           "tank": ["Force of Nature", "Kaenic Rookern", "Spirit Visage"]},
    "ad": {"ad": ["Death's Dance", "Guardian Angel", "Sterak's Gage"], "ap": ["Zhonya's Hourglass"],
           "tank": ["Randuin's Omen", "Frozen Heart", "Dead Man's Plate"]},
    "tanks": {"ad": ["Lord Dominik's Regards", "Black Cleaver", "Blade of The Ruined King"],
              "ap": ["Void Staff", "Liandry's Torment"], "tank": []},
}
BOOTS = {"ap": "Mercury's Treads", "cc": "Mercury's Treads", "ad": "Plated Steelcaps"}


def _norm(s: str) -> str:
    return "".join(ch for ch in s.lower() if ch.isalnum())


def profile(cid: str, champions: dict, tags: dict) -> dict:
    """Damage type and kind (ad / ap / tank) of one champion."""
    t = tags.get(cid) or {}
    info = (champions.get(cid) or {}).get("info") or {}
    dmg = t.get("dmg") or ("AP" if info.get("magic", 0) > info.get("attack", 0) else "AD")
    tank = "frontline" in (t.get("tags") or []) and info.get("defense", 0) >= 6
    return {"dmg": dmg, "kind": "tank" if tank else "ap" if dmg == "AP" else "ad",
            "frontline": "frontline" in (t.get("tags") or []), "cc": "cc" in (t.get("tags") or [])}


def advise(me: str, enemies: list[str], champions: dict, tags: dict, items: dict) -> dict:
    enemies = [e for e in enemies if e in champions]
    by_name = {}
    for k in sorted(items, key=int):  # some items exist twice (mode copies with long ids): keep the normal one
        by_name.setdefault(_norm(items[k]["name"]), int(k))
    pick = lambda names: [by_name[_norm(n)] for n in names if _norm(n) in by_name]  # noqa: E731
    mine = profile(me, champions, tags)["kind"] if me in champions else "ad"
    ps = [profile(e, champions, tags) for e in enemies]
    w = {"AD": (1, 0), "AP": (0, 1), "MIXED": (.5, .5)}
    ad = sum(w.get(p["dmg"], (.5, .5))[0] for p in ps)
    ap = sum(w.get(p["dmg"], (.5, .5))[1] for p in ps)
    total = ad + ap or 1
    out, boots = [], None
    heal = [e for e in enemies if e in HEALERS]
    if len(heal) >= 2 or any(e in BIG_HEALERS for e in heal):
        out.append({"key": "heal", "title": "Anti-heal", "items": pick(ITEMS["heal"][mine]),
                    "why": f"{', '.join(champions[e]['name'] for e in heal)} {'heals' if len(heal) == 1 else 'heal'} a lot. Grievous Wounds cuts it."})
    if len(enemies) >= 3 and ap / total >= 0.6:
        out.append({"key": "ap", "title": "Magic resist", "items": pick(ITEMS["ap"][mine]),
                    "why": f"{round(100 * ap / total)}% of their damage is magic."})
        boots = BOOTS["ap"]
    elif len(enemies) >= 3 and ad / total >= 0.6:
        out.append({"key": "ad", "title": "Armor", "items": pick(ITEMS["ad"][mine]),
                    "why": f"{round(100 * ad / total)}% of their damage is physical."})
        boots = BOOTS["ad"]
    front = [e for e, p in zip(enemies, ps) if p["frontline"]]
    if len(front) >= 2 and ITEMS["tanks"][mine]:
        out.append({"key": "tanks", "title": "Tank shred", "items": pick(ITEMS["tanks"][mine]),
                    "why": f"{', '.join(champions[e]['name'] for e in front)} are tanky frontliners."})
    cc = [e for e, p in zip(enemies, ps) if p["cc"]]
    if len(cc) >= 3 and boots != BOOTS["cc"]:
        boots = BOOTS["cc"]
        out.append({"key": "cc", "title": "Crowd control", "items": pick([BOOTS["cc"]]),
                    "why": f"{len(cc)} of them have hard crowd control; Mercury's Treads shorten it."})
    return {"me": mine, "enemies": len(enemies),
            "damage": {"ad": round(ad / total, 2), "ap": round(ap / total, 2)} if enemies else None,
            "boots": (pick([boots]) or [None])[0] if boots else None,
            "advice": [a for a in out if a["items"]]}
